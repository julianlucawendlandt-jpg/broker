"""Layer 1: the in-memory datasets and runs, and each run's event log.

One lock guards every map and every entry. Entries are mutable and are changed only under
`Registry.lock`; DTOs handed out are deep copies.
"""
from __future__ import annotations

import secrets
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, NamedTuple

from core.types import AnalysisSpec
from data.contracts import BuildResult, Manifest

from . import models as m
from .errors import Conflict, NotFound


def now() -> str:
    """The current time as an RFC 3339 UTC string."""
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


class Event(NamedTuple):
    id: int                     # 1, 2, ... within the run
    event: str
    data: Mapping[str, Any]


class EventLog:
    """A run's events in order. Every event is appended here before any client sees it, so a
    client that reconnects with Last-Event-ID misses nothing. Closed after the terminal status."""

    def __init__(self) -> None:
        self._events: list[Event] = []
        self._closed = False
        self._changed = threading.Condition()

    def append(self, event: str, data: Mapping[str, Any]) -> Event:
        with self._changed:
            if self._closed:
                raise RuntimeError("the event log is closed")
            e = Event(len(self._events) + 1, event, dict(data))
            self._events.append(e)
            self._changed.notify_all()
            return e

    def close(self) -> None:
        with self._changed:
            self._closed = True
            self._changed.notify_all()

    def after(self, last_id: int, timeout: float | None = None) -> tuple[list[Event], bool]:
        """(events with id > last_id, closed). Waits up to `timeout` seconds for one, unless the
        log is closed."""
        start = max(0, int(last_id))
        with self._changed:
            self._changed.wait_for(lambda: len(self._events) > start or self._closed, timeout)
            return self._events[start:], self._closed


@dataclass
class DatasetEntry:
    dto: m.Dataset
    manifest: Manifest
    build: BuildResult
    build_hit: bool
    workspace: str | None = None        # the upload folder, deleted with the dataset


@dataclass
class RunEntry:
    dto: m.Run
    dataset: DatasetEntry
    specs: tuple[AnalysisSpec, ...]
    events: EventLog = field(default_factory=EventLog)
    results: list | None = None         # [(spec_id, ResultSet)] once SUCCEEDED
    tables: dict | None = None          # data.export.run_tables(...) once SUCCEEDED
    record: dict | None = None          # data.export.run_record(...) once SUCCEEDED
    handle: Any = None                  # the executor's handle while RUNNING


@dataclass
class JobEntry:
    """A builder job (adapter builder spec section 8.3)."""
    id: str
    kind: str                           # "validate" or "discover"
    draft: str
    status: str = "QUEUED"
    events: EventLog = field(default_factory=EventLog)


class Registry:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self._datasets: dict[str, DatasetEntry] = {}
        self._runs: dict[str, RunEntry] = {}
        self._jobs: dict[str, JobEntry] = {}
        self._issued: set[str] = set()

    def new_id(self, prefix: str) -> str:
        """prefix + 12 random hex characters, never issued before by this registry."""
        with self.lock:
            while True:
                candidate = prefix + secrets.token_hex(6)
                if candidate not in self._issued:
                    self._issued.add(candidate)
                    return candidate

    # --- Datasets ------------------------------------------------------------------------------

    def _dataset_view(self, entry: DatasetEntry) -> m.Dataset:
        """A copy of the dataset's DTO with its current `n_runs` and `latest_run`."""
        runs = [r.dto for r in self._runs.values() if r.dto.dataset == entry.dto.id]
        latest = None if not runs else m.RunRef(id=runs[-1].id, status=runs[-1].status)
        return entry.dto.model_copy(update={"n_runs": len(runs), "latest_run": latest},
                                    deep=True)

    def add_dataset(self, entry: DatasetEntry) -> m.Dataset:
        with self.lock:
            self._datasets[entry.dto.id] = entry
            return self._dataset_view(entry)

    def get_dataset(self, id: str) -> DatasetEntry:
        with self.lock:
            try:
                return self._datasets[id]
            except KeyError:
                raise NotFound(f"no dataset {id!r}") from None

    def dataset_dto(self, id: str) -> m.Dataset:
        with self.lock:
            return self._dataset_view(self.get_dataset(id))

    def list_datasets(self) -> list[m.Dataset]:
        """In creation order."""
        with self.lock:
            return [self._dataset_view(e) for e in self._datasets.values()]

    def remove_dataset(self, id: str) -> DatasetEntry:
        """Remove a dataset and its runs; Conflict if one of them is QUEUED or RUNNING."""
        with self.lock:
            entry = self.get_dataset(id)
            active = [r.dto.id for r in self._runs.values()
                      if r.dto.dataset == id and r.dto.status not in m.TERMINAL]
            if active:
                raise Conflict(f"dataset {id!r} has active runs: {', '.join(active)}")
            self.remove_runs_of(id)
            del self._datasets[id]
            return entry

    # --- Runs ----------------------------------------------------------------------------------

    def add_run(self, entry: RunEntry) -> m.Run:
        """NotFound if the run's dataset is no longer registered."""
        with self.lock:
            self.get_dataset(entry.dto.dataset)
            self._runs[entry.dto.id] = entry
            return entry.dto.model_copy(deep=True)

    def get_run(self, id: str) -> RunEntry:
        with self.lock:
            try:
                return self._runs[id]
            except KeyError:
                raise NotFound(f"no run {id!r}") from None

    def run_dto(self, id: str) -> m.Run:
        with self.lock:
            return self.get_run(id).dto.model_copy(deep=True)

    def list_runs(self, dataset: str | None = None) -> list[m.Run]:
        """In creation order; only the runs of `dataset` if given."""
        with self.lock:
            return [e.dto.model_copy(deep=True) for e in self._runs.values()
                    if dataset is None or e.dto.dataset == dataset]

    def remove_runs_of(self, dataset: str) -> list[RunEntry]:
        with self.lock:
            gone = [e for e in self._runs.values() if e.dto.dataset == dataset]
            for e in gone:
                del self._runs[e.dto.id]
            return gone

    # --- Builder jobs --------------------------------------------------------------------------

    def add_job(self, entry: JobEntry) -> None:
        with self.lock:
            self._jobs[entry.id] = entry

    def get_job(self, id: str) -> JobEntry:
        with self.lock:
            try:
                return self._jobs[id]
            except KeyError:
                raise NotFound(f"no job {id!r}") from None

    def active_job(self, draft: str) -> JobEntry | None:
        """The draft's job that has not finished, if any."""
        with self.lock:
            return next((j for j in self._jobs.values()
                         if j.draft == draft and j.status not in m.TERMINAL), None)

    def datasets_using(self, adapter: str, version: str) -> list[str]:
        """The ids of the registered datasets built with (adapter, version)."""
        with self.lock:
            return [e.dto.id for e in self._datasets.values()
                    if tuple(e.build.adapter) == (adapter, version)]

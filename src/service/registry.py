"""Layer 1: the in-memory datasets and runs, each run's event log, and the event logs of the
pulls this process started.

One lock guards every map and every entry. Entries are mutable and are changed only under
`Registry.lock`; DTOs handed out are deep copies. Snapshots, sources and pulls themselves live
in the database (storage); the registry knows which snapshots its datasets and registrations in
progress use, so a snapshot in use cannot be deleted.
"""
from __future__ import annotations

import collections
import secrets
import threading
from collections import OrderedDict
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
    """The events of a run, a builder job or a pull, in order. Every event is appended here
    before any client sees it, so a client that reconnects with Last-Event-ID misses nothing.
    Closed after the terminal status."""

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
    snapshot_id: str                    # the COMMITTED snapshot it was built from
    label: str | None = None
    # builds with other feature selections: selection key -> (BuildResult, hit), least recently
    # used first, at most MAX_BUILDS (separation spec 8.1)
    builds: OrderedDict = field(default_factory=OrderedDict)
    # (data.explore UnitTable, DatasetProfile) of the loaded dataset, made at registration
    exploration: tuple | None = None


@dataclass
class RunEntry:
    dto: m.Run
    dataset: DatasetEntry
    specs: tuple[AnalysisSpec, ...]
    events: EventLog = field(default_factory=EventLog)
    build: BuildResult | None = None    # the build it runs on (None: the dataset's)
    build_hit: bool | None = None
    results: list | None = None         # [(spec_id, ResultSet)] once SUCCEEDED
    tables: dict | None = None          # data.export.run_tables(...) once SUCCEEDED
    record: dict | None = None          # data.export.run_record(...) once SUCCEEDED
    handle: Any = None                  # the executor's handle while RUNNING


@dataclass
class JobEntry:
    """A job (adapter builder spec section 8.3; separation spec 9.1): a draft's validation,
    or a discovery run or step discovery on a dataset."""
    id: str
    kind: str                           # "validate", "discover" or "step_discovery"
    subject: str                        # the draft or dataset id; one active job each
    status: str = "QUEUED"
    events: EventLog = field(default_factory=EventLog)
    result: Any = None                  # what a SUCCEEDED job made (a JSON object)
    problem: Any = None                 # the m.Problem of a FAILED job


class Registry:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self._datasets: dict[str, DatasetEntry] = {}
        self._runs: dict[str, RunEntry] = {}
        self._jobs: dict[str, JobEntry] = {}
        self._pull_logs: dict[str, EventLog] = {}
        self._issued: set[str] = set()
        # The snapshot ids with a registration in progress, each with how many: two
        # registrations of one snapshot may overlap.
        self.registering: collections.Counter[str] = collections.Counter()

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
        """Remove a dataset and its runs (its snapshot stays); Conflict if one of the runs is
        QUEUED or RUNNING."""
        with self.lock:
            entry = self.get_dataset(id)
            active = [r.dto.id for r in self._runs.values()
                      if r.dto.dataset == id and r.dto.status not in m.TERMINAL]
            if active:
                raise Conflict(f"dataset {id!r} has active runs: {', '.join(active)}")
            self.remove_runs_of(id)
            del self._datasets[id]
            return entry

    # --- Snapshots in use -----------------------------------------------------------------------

    def snapshot_user(self, snapshot_id: str) -> str | None:
        """What uses the snapshot in this process: "dataset <id>" for a registered dataset,
        "a registration in progress", or None."""
        with self.lock:
            used = next((e.dto.id for e in self._datasets.values()
                         if e.snapshot_id == snapshot_id), None)
            if used is not None:
                return f"dataset {used}"
            return "a registration in progress" if snapshot_id in self.registering else None

    def begin_registration(self, snapshot_id: str) -> None:
        with self.lock:
            self.registering[snapshot_id] += 1

    def end_registration(self, snapshot_id: str) -> None:
        with self.lock:
            self.registering[snapshot_id] -= 1
            if self.registering[snapshot_id] <= 0:
                del self.registering[snapshot_id]

    def snapshot_in_use(self, snapshot_id: str) -> bool:
        """A registered dataset or a registration in progress uses the snapshot."""
        return self.snapshot_user(snapshot_id) is not None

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

    def active_job(self, subject: str) -> JobEntry | None:
        """The job of a draft or dataset that has not finished, if any."""
        with self.lock:
            return next((j for j in self._jobs.values()
                         if j.subject == subject and j.status not in m.TERMINAL), None)

    # --- Pull event logs -----------------------------------------------------------------------

    def open_pull_log(self, pull_id: str) -> EventLog:
        """A new event log for a pull queued now."""
        with self.lock:
            log = self._pull_logs[pull_id] = EventLog()
            return log

    def pull_log(self, pull_id: str) -> EventLog | None:
        """The pull's event log, or None for a pull this process did not queue."""
        with self.lock:
            return self._pull_logs.get(pull_id)

    def datasets_using(self, adapter: str, version: str) -> list[str]:
        """The ids of the registered datasets built with (adapter, version)."""
        with self.lock:
            return [e.dto.id for e in self._datasets.values()
                    if tuple(e.build.adapter) == (adapter, version)]

    def feature_spec_users(self, name: str, version: str) -> list[str]:
        """The ids of the registered datasets built with the feature spec (name, version) and
        of the runs of registered datasets that used it (separation spec 9.1)."""
        def uses(rec: Any) -> bool:
            return rec is not None and (rec["name"], str(rec["version"])) == (name, version)

        def features(dto: Any) -> Any:
            f = getattr(dto, "features", None)
            return None if f is None else {"name": f.name, "version": f.version}

        with self.lock:
            found = [e.dto.id for e in self._datasets.values()
                     if uses(e.build.dataset.provenance.get("features"))]
            found += [r.dto.id for r in self._runs.values()
                      if r.dataset.dto.id in self._datasets and uses(features(r.dto))]
            return found

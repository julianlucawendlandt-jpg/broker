"""Layer 2: start-up recovery and the periodic clean-up (docs/STORAGE.md, sections 12 and 14).

`recover()` runs once at start, before anything else uses the storage: work interrupted by a
stop is marked FAILED (pulls and pull snapshots INTERRUPTED, commits COMMIT_INTERRUPTED, since
their staged files may be half moved) and stale staging folders go. The `Janitor` thread then
runs a pass at once and every gc_interval_minutes; each step logs its own errors, so one
failure does not stop the others:

    1. expire       PENDING uploads past expires_at -> FAILED / EXPIRED, staging removed
    2. staging      staging folders whose snapshot is missing or not PENDING / COMMITTING
    3. prune        COMMITTED pull snapshots beyond the newest keep_pull_snapshots per source,
                    unless in use
    4. collect      storage.gc.collect(): unreferenced blobs and orphaned build caches
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from sqlalchemy import Engine

from storage import gc
from storage.blobs import BlobStore
from storage.errors import NotFound, StatusConflict
from storage.paths import DataRoot
from storage.pulls import PullStore, SourceStore

from . import models as m
from .config import ServiceConfig
from .snapshots import Snapshots

log = logging.getLogger(__name__)


def stored_error(status: int, code: str, title: str, detail: str) -> dict[str, Any]:
    """The `error` JSON of a row failed by recovery or the janitor: a Problem."""
    return m.Problem(title=title, status=status, code=code, detail=detail).model_dump()


INTERRUPTED = stored_error(500, "INTERRUPTED", "Interrupted",
                           "the service stopped while this pull ran; start a new pull")
COMMIT_INTERRUPTED = stored_error(
    500, "COMMIT_INTERRUPTED", "Commit interrupted",
    "the service stopped while this snapshot was committed; upload its files again")
EXPIRED = stored_error(410, "EXPIRED", "Upload expired",
                       "the upload was not committed in time; upload its files again")


def recover(snapshots: Snapshots, pulls: PullStore) -> dict[str, int]:
    """Fail what a stop interrupted; counts by kind (logged)."""
    counts = {"pulls": pulls.recover(INTERRUPTED),
              **snapshots.store.recover(COMMIT_INTERRUPTED, INTERRUPTED)}
    if any(counts.values()):
        log.warning("recovered after a stop: %s", counts)
    return counts


class Janitor:
    """The clean-up thread. `run_once()` is one pass; `start()` runs a pass now and then every
    gc_interval_minutes until `stop()`."""

    def __init__(self, config: ServiceConfig, engine: Engine, root: DataRoot, blobs: BlobStore,
                 snapshots: Snapshots, sources: SourceStore):
        self.config, self.engine, self.root, self.blobs = config, engine, root, blobs
        self.snapshots, self.sources = snapshots, sources
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # --- The steps -----------------------------------------------------------------------------

    def expire(self) -> list[str]:
        return self.snapshots.store.expire(EXPIRED)

    def clean_staging(self) -> int:
        return self.snapshots.store.clean_staging()

    def prune(self) -> list[str]:
        """Delete the superseded pull snapshots of every source, skipping those in use."""
        deleted = []
        for source in self.sources.list():
            for id in self.snapshots.store.superseded(source.id, self.config.keep_pull_snapshots):
                try:
                    self.snapshots.delete(id)
                except (NotFound, StatusConflict):      # deleted meanwhile, or in use
                    continue
                deleted.append(id)
        return deleted

    def collect(self) -> gc.Collected:
        return gc.collect(self.engine, self.root, self.blobs)

    def run_once(self) -> None:
        steps: tuple[tuple[str, Callable[[], Any]], ...] = (
            ("expire", self.expire), ("staging", self.clean_staging), ("prune", self.prune),
            ("collect", self.collect))
        for name, step in steps:
            try:
                result = step()
            except Exception:                   # noqa: BLE001 - the other steps still run
                log.exception("janitor step %s failed", name)
                continue
            if result:
                log.info("janitor step %s: %s", name, result)

    # --- The thread ----------------------------------------------------------------------------

    def _loop(self) -> None:
        interval = self.config.gc_interval_minutes * 60
        while True:
            self.run_once()
            if self._stop.wait(interval):
                return

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("the janitor is running")
        self._thread = threading.Thread(target=self._loop, name="janitor", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 30.0) -> None:
        """Stop after the current pass (waiting up to `timeout` seconds for it)."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

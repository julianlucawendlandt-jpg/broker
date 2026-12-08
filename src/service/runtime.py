"""Layer 3: what the running service opens at start and closes at shutdown (docs/STORAGE.md,
section 12).

`create_app` builds the application without touching a disk or a database, so its OpenAPI
schema can be produced anywhere; the application's lifespan calls `Runtime.start()`, which runs
the start-up sequence:

    1. paths.check(data_root); take DATA_ROOT/.lock; tempfile.tempdir = DATA_ROOT/tmp; empty
       tmp/ and work/
    2. require database_url; db.migrate; create the engine
    3. read SECRETS_KEY (a malformed key fails here)
    4. resolve the adapter, learned set, feature spec and discovery homes; serve them, hooks
       through isolated_hooks(limits)
    5. janitor.recover()
    6. start the janitor thread and the pull pool

`stop()` undoes it in reverse. Until `start()` has run, the routes' services are missing and
using one raises RuntimeError.
"""
from __future__ import annotations

import logging
import tempfile
from typing import Any

from sqlalchemy import Engine

from data import discovery_runs, learned
from data.adapters import base
from data.adapters.build.drafts import DraftRepository
from data.features import build as feature_build
from data.features import load as feature_load
from storage import db, paths
from storage.blobs import LocalBlobStore
from storage.locks import RootLock
from storage.pulls import PullStore, SourceStore
from storage.snapshots import SnapshotStore

from . import convert, janitor
from .config import ServiceConfig
from .jobs import BuilderJobs, DatasetJobs, WorkerLimits, homes, isolated_hooks
from .pulls import Pulls
from .registry import Registry
from .secrets import SecretBox
from .snapshots import DATA_ROOT_LABEL, Snapshots, hide

log = logging.getLogger(__name__)
SERVICES = ("root", "engine", "box", "drafts", "builder", "feature_drafts", "feature_builder",
            "dataset_jobs", "snapshots", "pulls", "janitor")


class Runtime:
    root: paths.DataRoot
    engine: Engine
    box: SecretBox
    drafts: DraftRepository
    builder: BuilderJobs
    feature_drafts: feature_build.FeatureSpecDrafts
    feature_builder: BuilderJobs
    dataset_jobs: DatasetJobs
    snapshots: Snapshots
    pulls: Pulls
    janitor: janitor.Janitor

    def __init__(self, config: ServiceConfig, registry: Registry, limits: WorkerLimits):
        self.config, self.registry, self.limits = config, registry, limits
        self._lock: RootLock | None = None
        self._tempdir: str | None = None
        self.started = False

    def __getattr__(self, name: str) -> Any:
        # Only reached for an attribute that is not set: a service before start().
        if name in SERVICES:
            raise RuntimeError(f"the service has not started ({name} is opened at start)")
        raise AttributeError(name)

    def _describe(self, exc: BaseException) -> dict[str, Any]:
        """A snapshot's stored `error`: the exception's Problem, without the data root's
        path."""
        return hide(convert.problem(exc), self.root.path, DATA_ROOT_LABEL).model_dump()

    def start(self) -> None:
        if self.started:
            raise RuntimeError("the service has started already")
        config = self.config
        try:
            self.root = paths.check(config.data_root)
            self._lock = RootLock(self.root.lock_file).acquire()
            self._tempdir, tempfile.tempdir = tempfile.tempdir, self.root.tmp
            paths.empty_dir(self.root.tmp)
            paths.empty_dir(self.root.work)
            if not config.database_url:
                raise ValueError("no database URL: pass --database-url or set DATABASE_URL "
                                 "(postgresql+psycopg://user@host/db, PostgreSQL 16 or later)")
            db.migrate(config.database_url)
            self.engine = db.connect(config.database_url)
            self.box = SecretBox.from_env()
            home = config.resolved_adapter_home()
            hooks = isolated_hooks(self.limits)
            base.use_store(home, hooks=hooks)
            learned.use_home(config.resolved_learned_home())
            feature_home = config.resolved_featurespec_home()
            feature_load.use_store(feature_home, hooks=hooks)
            discovery_runs.use_home(config.resolved_discovery_home())
            self.drafts = DraftRepository(home, reserved=base.builtins())
            self.builder = BuilderJobs(self.registry, self.drafts, home, self.limits)
            self.feature_drafts = feature_build.FeatureSpecDrafts(feature_home)
            self.feature_builder = BuilderJobs(self.registry, self.feature_drafts, home,
                                               self.limits, task="validate_features",
                                               payload=homes())
            blobs = LocalBlobStore(self.root, verify=config.verify_blobs)
            store = SnapshotStore(self.engine, self.root, blobs, describe_error=self._describe)
            self.snapshots = Snapshots(config, self.registry, self.root, store, self.limits)
            self.dataset_jobs = DatasetJobs(self.registry, self.limits, homes(),
                                            self.snapshots.manifest_for)
            sources, pulls = SourceStore(self.engine), PullStore(self.engine)
            janitor.recover(self.snapshots, pulls)
            self.janitor = janitor.Janitor(config, self.engine, self.root, blobs,
                                           self.snapshots, sources)
            self.pulls = Pulls(config, self.registry, self.root, self.snapshots, sources, pulls,
                               self.box)
            self.janitor.start()
        except BaseException:
            self._close()
            raise
        self.started = True

    def stop(self) -> None:
        """Stop the janitor and cancel queued pulls (a running pull thread cannot be stopped;
        the next start recovers it), then release the engine and the data root."""
        self._close()
        self.started = False

    def _close(self) -> None:
        for name, close in (("janitor", lambda: self.janitor.stop()),
                            ("pulls", lambda: self.pulls.shutdown()),
                            ("engine", lambda: self.engine.dispose())):
            if name in self.__dict__:
                try:
                    close()
                except Exception:               # noqa: BLE001 - close the rest
                    log.exception("could not close %s", name)
                del self.__dict__[name]
        for name in SERVICES:
            self.__dict__.pop(name, None)
        if self._lock is not None:
            tempfile.tempdir, self._tempdir = self._tempdir, None
            self._lock.release()
            self._lock = None

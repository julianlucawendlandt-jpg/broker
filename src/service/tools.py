"""Layer 4: operator commands on a stopped service's storage (docs/STORAGE.md).

    python -m service.tools [--data-root DIR] [--database-url URL] verify [--digests]
    python -m service.tools [--data-root DIR] [--database-url URL] gc
    python -m service.tools [--data-root DIR] [--database-url URL] \\
        import-n8n-snapshot --source <id> FILE

Each takes DATA_ROOT/.lock, so the service must be stopped, and exits 0 on success, 2 on
invalid input and 1 when problems are found. The defaults are $DATA_ROOT and $DATABASE_URL.

    verify                every file of every committed snapshot has its blob, of the right
                          size (and, with --digests, the right digest); prints each problem
    gc                    one collector pass: unreferenced blobs and orphaned build caches
    import-n8n-snapshot   an n8n-snapshot/1 file of `python -m data.n8n pull` (removed) as the
                          first snapshot of an n8n source, keeping executions n8n has pruned
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from sqlalchemy import Engine

from data import learned
from data.adapters import base
from data.features import load as feature_load
from sources import base as connectors
from sources import n8n
from storage import db, gc, paths
from storage.blobs import LocalBlobStore
from storage.errors import LayoutError, NotFound, RootLocked
from storage.locks import RootLock
from storage.pulls import SourceStore
from storage.snapshots import SnapshotStore

from . import convert
from .config import ServiceConfig
from .errors import ProblemError
from .jobs import WorkerLimits, isolated_hooks
from .registry import Registry
from .snapshots import Snapshots

OK, PROBLEMS, INVALID = 0, 1, 2


class Invalid(Exception):
    """Invalid input: exit code 2."""


@dataclass
class Storage:
    config: ServiceConfig
    root: paths.DataRoot
    engine: Engine
    snapshots: Snapshots


@contextlib.contextmanager
def opened(data_root: str, database_url: str | None) -> Iterator[Storage]:
    """The storage of a stopped service: the data root locked, the database migrated."""
    if not database_url:
        raise Invalid("no database URL: pass --database-url or set DATABASE_URL")
    config = ServiceConfig(data_root=data_root, database_url=database_url)
    try:
        root = paths.check(config.data_root)
    except LayoutError as err:
        raise Invalid(str(err)) from None
    try:
        lock = RootLock(root.lock_file).acquire()
    except RootLocked as err:
        raise Invalid(f"{err}; stop the service first") from None
    engine = None
    try:
        db.migrate(database_url)
        engine = db.connect(database_url)
        limits = WorkerLimits.of(config)
        base.use_store(config.resolved_adapter_home(), hooks=isolated_hooks(limits))
        learned.use_home(config.resolved_learned_home())
        feature_load.use_store(config.resolved_featurespec_home(), hooks=isolated_hooks(limits))
        store = SnapshotStore(engine, root, LocalBlobStore(root, verify=True))
        yield Storage(config, root, engine,
                      Snapshots(config, Registry(), root, store, limits))
    finally:
        if engine is not None:
            engine.dispose()
        lock.release()


# --- Commands ----------------------------------------------------------------------------------

def verify(storage: Storage, digests: bool) -> int:
    problems = gc.verify(storage.engine, storage.root, digests=digests)
    for problem in problems:
        print(problem)
    print(f"{len(problems)} problem(s)", file=sys.stderr)
    return PROBLEMS if problems else OK


def collect(storage: Storage) -> int:
    found = gc.collect(storage.engine, storage.root, storage.snapshots.store.blobs)
    print(f"deleted {found.files} unreferenced file(s), {found.bytes} bytes; removed "
          f"{found.build_dirs} orphaned build cache(s)")
    return OK


def import_n8n_snapshot(storage: Storage, source_id: str, path: str) -> int:
    """Create the first snapshot of an n8n source from an n8n-snapshot/1 file (origin PULL, no
    pull, origin_meta.imported_from = the file's name)."""
    try:
        source = SourceStore(storage.engine).get(source_id)
    except NotFound as err:
        raise Invalid(str(err)) from None
    if source.connector != "n8n":
        raise Invalid(f"source {source_id!r} uses the {source.connector} connector, not n8n")
    store = storage.snapshots.store
    if store.list(status="COMMITTED", source_id=source_id):
        raise Invalid(f"source {source_id!r} has a committed snapshot already; the import can "
                      "only create its first one")
    try:
        with open(path, encoding="utf-8") as fh:
            legacy = json.load(fh)
        files, state = n8n.from_legacy(legacy, source.config)
    except (OSError, ValueError) as err:
        raise Invalid(f"{path}: {err}") from None
    snap = store.create(origin="PULL", source_id=source.id,
                        acquisition_hash=source.acquisition_hash,
                        origin_meta={"connector": "n8n",
                                     "connector_version": connectors.get("n8n").version,
                                     "imported_from": os.path.basename(path)})
    try:
        for rel, content in sorted(files.items()):
            storage.snapshots.stage_stream(snap.id, rel, [content], origin="PULL")
        storage.snapshots.stage_stream(snap.id, paths.MANIFEST,
                                       [source.manifest_template.encode("utf-8")],
                                       origin="PULL")
        committed = store.commit(snap.id, storage.snapshots.check(snap.id),
                                 connector_state=state).snapshot
    except BaseException as exc:
        store.fail(snap.id, "PENDING", convert.problem(exc).model_dump())
        raise
    print(f"imported {len(files)} file(s) as snapshot {committed.id} of source {source_id}")
    return OK


# --- Command line ------------------------------------------------------------------------------

def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    defaults = ServiceConfig()
    parser = argparse.ArgumentParser(prog="python -m service.tools",
                                     description="Check and maintain a stopped service's "
                                                 "storage.")
    parser.add_argument("--data-root", default=defaults.data_root, metavar="DIR")
    parser.add_argument("--database-url", default=defaults.database_url, metavar="URL")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("verify", help="check every committed snapshot's files")
    check.add_argument("--digests", action="store_true", help="also re-hash every blob")
    commands.add_parser("gc", help="delete unreferenced blobs and orphaned build caches")
    legacy = commands.add_parser("import-n8n-snapshot",
                                 help="import an n8n-snapshot/1 file into an n8n source")
    legacy.add_argument("--source", required=True, metavar="ID")
    legacy.add_argument("file", metavar="FILE")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = parse_args(argv)
    except SystemExit as stop:          # argparse: 2 for invalid arguments, 0 for --help
        return int(stop.code or 0)
    try:
        with opened(args.data_root, args.database_url) as storage:
            if args.command == "verify":
                return verify(storage, args.digests)
            if args.command == "gc":
                return collect(storage)
            return import_n8n_snapshot(storage, args.source, args.file)
    except Invalid as err:
        print(f"error: {err}", file=sys.stderr)
        return INVALID
    except ProblemError as err:
        problem = err.problem
        print(f"error: {problem.detail}", *problem.problems, sep="\n  ", file=sys.stderr)
        return INVALID


if __name__ == "__main__":
    sys.exit(main())

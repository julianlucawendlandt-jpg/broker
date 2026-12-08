"""Layer 2: snapshots as the service uses them (docs/STORAGE.md, sections 7, 8 and 10).

Uploads are staged and committed through `storage.snapshots.SnapshotStore`, with the manifest
check supplied here: `data.manifest.load` on the staged files. A dataset is registered from a
COMMITTED snapshot by copying its declared files into a work folder, loading the manifest there
and building through a per-snapshot cache in DATA_ROOT/builds/<snapshot_id>/. Errors never name
server paths: the work folder (or staging folder) becomes `snapshot:<id>`.
"""
from __future__ import annotations

import contextlib
import logging
import os
import posixpath
import re
import tempfile
import threading
from collections.abc import Hashable, Iterable, Iterator, Sequence
from datetime import timedelta
from typing import Any, BinaryIO

from data import manifest, store
from data.adapters import base
from data.contracts import BuildResult, FeatureSelection, Manifest, ManifestError
from storage import db
from storage.errors import BlobCorrupted, StatusConflict, StorageError, TooLarge
from storage.paths import MANIFEST, DataRoot, check_relpaths, remove_file
from storage.snapshots import CheckResult, Snapshot, SnapshotStore

from . import convert
from . import models as m
from .config import ServiceConfig
from .errors import ProblemError
from .jobs import WorkerLimits, homes, run_isolated
from .registry import DatasetEntry, Registry, now

MAX_BUILDS = 8                  # builds with other feature selections kept per dataset

log = logging.getLogger(__name__)
CHUNK = 1 << 20


# --- Hiding server paths -----------------------------------------------------------------------

def hide(problem: m.Problem, folder: str, label: str) -> m.Problem:
    """The problem with every occurrence of `folder` (as given and as `os.path.realpath`
    returns it) in `detail` and `problems` replaced by `label`; separators after it become
    "/"."""
    spellings = sorted({os.path.normpath(folder), os.path.realpath(folder)}, key=len,
                       reverse=True)
    pattern = re.compile("|".join(re.escape(s) for s in spellings) + r"((?:[\\/][^\s'\"]*)?)")

    def replace(text: str) -> str:
        return pattern.sub(lambda match: label + match.group(1).replace("\\", "/"), text)

    return problem.model_copy(update={"detail": replace(problem.detail),
                                      "problems": [replace(p) for p in problem.problems]})


def hidden(exc: BaseException, folder: str, label: str) -> ProblemError:
    """`exc` as a ProblemError whose Problem does not name `folder`."""
    return ProblemError(hide(convert.problem(exc), folder, label))


DATA_ROOT_LABEL = "DATA_ROOT"       # what errors show instead of the data root's path


# --- Writing files -----------------------------------------------------------------------------

class Spool:
    """A temporary file in DATA_ROOT/tmp that counts what is written; TooLarge (and the file
    removed) past `max_bytes`. `path` once `finish()`ed; `discard()` removes it."""

    def __init__(self, tmp_dir: str, max_bytes: int, what: str):
        fd, self.path = tempfile.mkstemp(dir=tmp_dir, prefix="upload-")
        self._out: BinaryIO | None = os.fdopen(fd, "wb")
        self.size, self.max_bytes, self.what = 0, max_bytes, what

    def write(self, chunk: bytes) -> None:
        if self._out is None:
            raise RuntimeError("the spool is finished")
        self.size += len(chunk)
        if self.size > self.max_bytes:
            self.discard()
            raise TooLarge(self.max_bytes, self.what)
        self._out.write(chunk)

    def finish(self) -> str:
        if self._out is None:
            raise RuntimeError("the spool is finished")
        self._out.close()
        self._out = None
        return self.path

    def discard(self) -> None:
        if self._out is not None:
            self._out.close()
            self._out = None
        if os.path.exists(self.path):
            remove_file(self.path)


def _chunks(fh: BinaryIO) -> Iterator[bytes]:
    return iter(lambda: fh.read(CHUNK), b"")


# --- The build cache ---------------------------------------------------------------------------

class KeyLocks:
    """One lock per key, made on first use and dropped when nobody holds or waits for it."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._locks: dict[Hashable, tuple[threading.Lock, list[int]]] = {}

    @contextlib.contextmanager
    def hold(self, key: Hashable) -> Iterator[None]:
        with self._lock:
            lock, users = self._locks.setdefault(key, (threading.Lock(), [0]))
            users[0] += 1
        try:
            with lock:
                yield
        finally:
            with self._lock:
                users[0] -= 1
                if users[0] == 0:
                    del self._locks[key]


# --- The service's snapshots -------------------------------------------------------------------

def declared_relpath(path: str) -> str | None:
    """The snapshot relpath of a path a manifest declares ("./a.csv" -> "a.csv"), or None for
    one that is absolute, drive-qualified, uses "\\" or leaves the snapshot."""
    if not path or "\\" in path or ":" in path or path.startswith("/"):
        return None
    rel = posixpath.normpath(path)
    return None if rel == ".." or rel.startswith("../") else rel


class Snapshots:
    """Uploads, commits, registration and deletion of snapshots for the routes and pull jobs."""

    def __init__(self, config: ServiceConfig, registry: Registry, root: DataRoot,
                 store: SnapshotStore, limits: WorkerLimits):
        self.config, self.registry, self.root, self.store = config, registry, root, store
        self.limits = limits
        self._builds = KeyLocks()

    # --- Staging -------------------------------------------------------------------------------

    def create_upload(self, label: str | None) -> Snapshot:
        """A PENDING upload, expiring after staging_ttl_hours."""
        expires = db.utcnow() + timedelta(hours=self.config.staging_ttl_hours)
        return self.store.create(origin="UPLOAD", label=label, expires_at=expires)

    def spool(self, relpath: str) -> Spool:
        return Spool(self.root.tmp, self.config.max_file_bytes, f"the file {relpath!r}")

    def stage(self, id: str, relpath: str, path: str, origin: str = "UPLOAD") -> m.SnapshotFile:
        """Move the complete file `path` (in DATA_ROOT/tmp) into the snapshot's staging."""
        rel, size = self.store.stage_file(id, relpath, path, self.config.max_snapshot_bytes,
                                          origin=origin)
        return m.SnapshotFile(relpath=rel, size=size, digest=None, declared=None)

    def stage_stream(self, id: str, relpath: str, chunks: Iterable[bytes],
                     origin: str = "UPLOAD") -> m.SnapshotFile:
        spool = self.spool(relpath)
        try:
            for chunk in chunks:
                spool.write(chunk)
            path = spool.finish()
        except BaseException:
            spool.discard()
            raise
        return self.stage(id, relpath, path, origin)

    # --- Commit --------------------------------------------------------------------------------

    def check(self, id: str) -> Any:
        """The manifest check of snapshot `id`'s commit: `data.manifest.load` on the staged
        files, after refusing declared paths that leave the snapshot (they would be read from
        outside it). Errors name `snapshot:<id>`, not the staging folder."""
        def check(files_dir: str) -> CheckResult:
            path = os.path.join(files_dir, MANIFEST)
            try:
                with open(path, "rb") as fh:
                    try:
                        text = fh.read().decode("utf-8")
                    except UnicodeDecodeError:
                        raise ManifestError([f"{MANIFEST} is not UTF-8 text"]) from None
                relpaths = {p: declared_relpath(p)
                            for p in manifest.file_paths(manifest.parse(text))}
                outside = [f"the manifest declares {p!r}, which is not a file of the snapshot"
                           for p, rel in relpaths.items() if rel is None]
                if outside:
                    raise ManifestError(outside)
                loaded = manifest.load(path)
            except Exception as exc:
                raise hidden(exc, files_dir, f"snapshot:{id}") from exc
            return CheckResult(declared={str(relpaths[p]): d for p, d in loaded.digests.items()},
                               dataset=loaded.dataset_id, adapter=loaded.adapter)
        return check

    def commit(self, id: str) -> m.Snapshot:
        """Commit a PENDING upload (422 with the manifest's problems, the snapshot back to
        PENDING)."""
        snap = self.store.get(id)
        if snap.origin != "UPLOAD":
            raise StatusConflict(f"snapshot {id!r} is a PULL snapshot; its pull commits it")
        return convert.snapshot(self.store.commit(id, self.check(id)).snapshot)

    # --- Registering ---------------------------------------------------------------------------

    def build_cached(self, loaded: Manifest, snapshot_id: str,
                     selection: FeatureSelection | None = None) -> tuple[BuildResult, bool]:
        """(BuildResult, hit) through the cache in DATA_ROOT/builds/<snapshot_id>/, with the
        feature selection (None: the manifest's [features]). Stored adapters build in a worker;
        a dataset that cannot be serialised is not cached. Builds of one (snapshot, key) are
        serialised, so identical registrations build once."""
        adapter = base.for_manifest(loaded)
        folder = self.root.builds_for(snapshot_id)
        key = store.key(loaded, adapter, selection)
        with self._builds.hold((snapshot_id, key)):
            if getattr(adapter, "kind", None) != "stored":
                return store.cached_build(loaded, folder, selection)
            found = store.load(key, folder)
            if found is not None:
                return found, True
            ds, report, exclusions = run_isolated(
                "build", {**homes(), "manifest": loaded, "features": selection}, self.limits)
            build = store.with_catalog(ds, report, adapter.name, adapter.version,
                                       exclusions=exclusions)
            with contextlib.suppress(TypeError):        # mechanistic models: not cached
                store.save(build, key, folder)
            return build, False

    def register(self, snapshot_id: str, label: str | None) -> m.Dataset:
        """Register a dataset from a COMMITTED snapshot (SNAPSHOT_NOT_COMMITTED otherwise). The
        snapshot cannot be deleted while this runs. Any error becomes a ProblemError naming
        `snapshot:<id>` instead of the work folder (and DATA_ROOT instead of the data root)."""
        self.registry.begin_registration(snapshot_id)
        try:
            snap = self.store.committed(snapshot_id)
            folder = None
            try:
                with self.store.materialize(snapshot_id) as folder:
                    loaded = manifest.load(os.path.join(folder, MANIFEST))
                    self._check_integrity(snap, loaded, folder)
                    build, hit = self.build_cached(loaded, snapshot_id)
                    exploration = self.explore(loaded)
            except (ProblemError, StorageError):        # they name no server path
                raise
            except Exception as exc:
                problem = convert.problem(exc)
                if folder is not None:
                    problem = hide(problem, folder, f"snapshot:{snapshot_id}")
                raise ProblemError(hide(problem, self.root.path, DATA_ROOT_LABEL)) from exc
            dto = convert.dataset(self.registry.new_id("ds_"), convert.snapshot_ref(snap), label,
                                  loaded, build, now(), exploration[0])
            return self.registry.add_dataset(DatasetEntry(
                dto=dto, manifest=loaded, build=build, build_hit=hit, snapshot_id=snapshot_id,
                label=label, exploration=exploration))
        finally:
            self.registry.end_registration(snapshot_id)

    def explore(self, loaded: Manifest) -> tuple:
        """(UnitTable, DatasetProfile) of a manifest's loaded dataset (`data.explore`);
        stored adapters load in a worker."""
        adapter = base.for_manifest(loaded)
        if getattr(adapter, "kind", None) != "stored":
            from data import assemble, explore
            found = assemble.load(loaded)
            return explore.unit_table(found), explore.profile(found)
        return run_isolated("explore", {**homes(), "manifest": loaded}, self.limits)

    def build_for(self, entry: DatasetEntry,
                  selection: FeatureSelection | None) -> tuple[BuildResult, bool]:
        """(BuildResult, hit) of a registered dataset with a feature selection: the dataset's
        own build when the selection is the default; else the dataset's recent builds (at most
        MAX_BUILDS, least recently used dropped), the build cache, or a build of the snapshot
        materialized again. Errors name `snapshot:<id>`, never a server path."""
        if selection is None or selection.is_default:
            return entry.build, entry.build_hit
        adapter = base.for_manifest(entry.manifest)
        try:
            k = store.key(entry.manifest, adapter, selection)
        except Exception as exc:
            raise ProblemError(convert.problem(exc)) from exc
        with self.registry.lock:
            found = entry.builds.get(k)
            if found is not None:
                entry.builds.move_to_end(k)
                return found
        folder = None
        try:
            with self.store.materialize(entry.snapshot_id) as folder:
                loaded = manifest.load(os.path.join(folder, MANIFEST))
                result = self.build_cached(loaded, entry.snapshot_id, selection)
        except (ProblemError, StorageError):
            raise
        except Exception as exc:
            problem = convert.problem(exc)
            if folder is not None:
                problem = hide(problem, folder, f"snapshot:{entry.snapshot_id}")
            raise ProblemError(hide(problem, self.root.path, DATA_ROOT_LABEL)) from exc
        with self.registry.lock:
            entry.builds[k] = result
            entry.builds.move_to_end(k)
            while len(entry.builds) > MAX_BUILDS:
                entry.builds.popitem(last=False)
        return result

    @contextlib.contextmanager
    def manifest_for(self, entry: DatasetEntry) -> Iterator[Manifest]:
        """The loaded Manifest of a registered dataset, its snapshot materialized for the
        duration (a worker loads it). Errors name `snapshot:<id>`."""
        folder = None
        try:
            with self.store.materialize(entry.snapshot_id) as folder:
                yield manifest.load(os.path.join(folder, MANIFEST))
        except (ProblemError, StorageError):
            raise
        except Exception as exc:
            problem = convert.problem(exc)
            if folder is not None:
                problem = hide(problem, folder, f"snapshot:{entry.snapshot_id}")
            raise ProblemError(hide(problem, self.root.path, DATA_ROOT_LABEL)) from exc

    @contextlib.contextmanager
    def loaded_for(self, entry: DatasetEntry) -> Iterator[Any]:
        """The LoadedDataset of a registered dataset (`data.assemble.load` on its snapshot,
        materialized for the duration). Errors name `snapshot:<id>`."""
        from data import assemble
        folder = None
        try:
            with self.store.materialize(entry.snapshot_id) as folder:
                loaded = assemble.load(manifest.load(os.path.join(folder, MANIFEST)))
                yield loaded
        except (ProblemError, StorageError):
            raise
        except Exception as exc:
            problem = convert.problem(exc)
            if folder is not None:
                problem = hide(problem, folder, f"snapshot:{entry.snapshot_id}")
            raise ProblemError(hide(problem, self.root.path, DATA_ROOT_LABEL)) from exc

    @staticmethod
    def _check_integrity(snap: Snapshot, loaded: Manifest, folder: str) -> None:
        """BlobCorrupted unless the digests the manifest computed in the work folder equal the
        snapshot's; after a verified copy a difference is a bug."""
        for path, digest in loaded.digests.items():
            entry = (snap.files or {}).get(declared_relpath(path) or "")
            if entry is None or entry["digest"] != digest:
                raise BlobCorrupted(snap.tenant_id, "" if entry is None else str(entry["digest"]),
                                    -1 if entry is None else int(entry["size"]),
                                    os.path.getsize(os.path.join(folder, path)), digest)

    def upload(self, parts: Sequence[tuple[str | None, BinaryIO]],
               label: str | None) -> m.Dataset:
        """The one-call upload: create a snapshot, stage every part, commit, register. If any
        step fails, the snapshot is deleted, so nothing is left behind."""
        relpaths = check_relpaths([name for name, _ in parts])
        snap = self.create_upload(label)
        try:
            for rel, (_, fh) in zip(relpaths, parts, strict=True):
                self.stage_stream(snap.id, rel, _chunks(fh))
            self.commit(snap.id)
            return self.register(snap.id, label)
        except BaseException:
            try:
                self.store.delete(snap.id)
            except Exception:                   # noqa: BLE001 - the first error matters
                log.exception("could not delete snapshot %s of a failed upload", snap.id)
            raise

    # --- Deleting and reading ------------------------------------------------------------------

    def delete(self, id: str) -> None:
        """Delete by the rules of docs/STORAGE.md section 7; a snapshot a registered dataset or
        a registration in progress uses is checked under the registry's lock."""
        with self.registry.lock:
            self.store.delete(id, in_use=self.registry.snapshot_user)

    @contextlib.contextmanager
    def opened(self, id: str) -> Iterator[list[tuple[str, BinaryIO]]]:
        """(relpath, open blob) of every file of a COMMITTED snapshot; closed on exit."""
        snap = self.store.committed(id)
        files: list[tuple[str, BinaryIO]] = []
        try:
            for rel, entry in (snap.files or {}).items():
                files.append((rel, self.store.blobs.open(snap.tenant_id, str(entry["digest"]))))
            yield files
        finally:
            for _, fh in files:
                fh.close()

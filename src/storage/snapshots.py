"""Snapshots: a set of relpath -> blob with manifest.toml at the root, immutable once
COMMITTED.

    (new) -> PENDING            create()
    PENDING -> COMMITTING       commit() starts; no file can be added, replaced or removed
    COMMITTING -> PENDING       the check failed (step 2 to 4); `error` holds why
    COMMITTING -> COMMITTED     the blob moves and the file map are committed (step 5 and 6)
    COMMITTING -> FAILED        an error from step 5 on, or a restart mid-commit (recover)
    PENDING -> FAILED           an upload expired, or the pull that owns it failed
    PENDING -> (deleted)        deleted by the client, or a pull found nothing changed

Every status change is a compare-and-set in the database. The meaning of the files is the
caller's: `commit` takes the manifest check as a callback, so storage never imports data.

Commits hold BLOB_LOCK from their first blob move until their file map is committed, and the
collector holds it for its whole pass (storage.gc), so the collector never deletes a blob that a
commit has just found "already stored" but not yet recorded.
"""
from __future__ import annotations

import contextlib
import logging
import os
import secrets
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, BinaryIO

from sqlalchemy import Engine, delete, func, select

from . import db
from .blobs import BlobInfo, BlobStore, file_info
from .errors import (NotFound, RelpathError, SnapshotInUse, SnapshotInvalid,
                     SnapshotNotCommitted, StatusConflict, TooLarge)
from .locks import blob_lock
from .paths import MANIFEST, DataRoot, check_relpaths, remove_file, remove_tree

log = logging.getLogger(__name__)
T = db.snapshot
DescribeError = Callable[[BaseException], Mapping[str, Any]]


def describe(exc: BaseException) -> dict[str, Any]:
    """The default `error` of a snapshot: the exception's type and message."""
    return {"code": "INTERNAL", "detail": f"{type(exc).__name__}: {exc}"}


@dataclass(frozen=True)
class CheckResult:
    """What the caller's check found in the staged files: the declared files (relpath ->
    digest, relpaths as staged) and the manifest's [dataset] id and adapter."""
    declared: Mapping[str, str]
    dataset: str
    adapter: str


Check = Callable[[str], CheckResult]          # check(<staging>/files) -> CheckResult


@dataclass(frozen=True)
class Snapshot:
    id: str
    tenant_id: str
    status: str
    origin: str
    source_id: str | None
    source_name: str | None            # None without a source, or once it is deleted
    pull_id: str | None
    parent_id: str | None
    acquisition_hash: str | None
    connector_state: Mapping[str, Any] | None
    origin_meta: Mapping[str, Any]
    label: str | None
    files: Mapping[str, Mapping[str, Any]] | None   # {relpath: {digest, size, declared}}
    manifest_dataset: str | None
    manifest_adapter: str | None
    n_files: int                       # staged files while PENDING or COMMITTING
    total_bytes: int
    error: Mapping[str, Any] | None
    created_at: datetime
    committed_at: datetime | None
    expires_at: datetime | None

    def digests(self) -> dict[str, str]:
        """relpath -> digest of a committed snapshot (empty before)."""
        return {rel: str(e["digest"]) for rel, e in (self.files or {}).items()}

    def undeclared(self) -> list[str]:
        """The committed files the manifest does not name, sorted."""
        return sorted(rel for rel, e in (self.files or {}).items() if not e["declared"])


@dataclass(frozen=True)
class CommitResult:
    snapshot: Snapshot
    unchanged: bool                   # nothing differs from `unchanged_vs`: that snapshot


class SnapshotStore:
    """Snapshot rows and their files. `describe_error(exc)` is the JSON stored as a snapshot's
    `error`; `checkpoint(name)` is called at "blobs_moved", between commit steps 5 and 6
    (tests pause a commit there)."""

    def __init__(self, engine: Engine, root: DataRoot, blobs: BlobStore, *,
                 tenant: str = db.DEFAULT_TENANT, describe_error: DescribeError = describe,
                 checkpoint: Callable[[str], None] | None = None):
        self.engine, self.root, self.blobs, self.tenant = engine, root, blobs, tenant
        self.describe_error = describe_error
        self.checkpoint = checkpoint or (lambda _name: None)

    # --- Reading -------------------------------------------------------------------------------

    def _select(self) -> Any:
        return (select(T, db.source.c.name.label("source_name"))
                .select_from(T.outerjoin(db.source, T.c.source_id == db.source.c.id))
                .where(T.c.tenant_id == self.tenant))

    def _row(self, row: Any) -> Snapshot:
        values = dict(row._mapping)
        if values["status"] in ("PENDING", "COMMITTING"):
            staged = self.staged_files(values["id"])
            values["n_files"], values["total_bytes"] = len(staged), sum(staged.values())
        else:
            values["n_files"] = values["n_files"] or 0
            values["total_bytes"] = values["total_bytes"] or 0
        return Snapshot(**values)

    def get(self, id: str) -> Snapshot:
        with self.engine.connect() as conn:
            row = conn.execute(self._select().where(T.c.id == id)).first()
        if row is None:
            raise NotFound("snapshot", id)
        return self._row(row)

    def list(self, status: str | None = None, origin: str | None = None,
             source_id: str | None = None) -> list[Snapshot]:
        """Newest first."""
        query = self._select()
        if status is not None:
            query = query.where(T.c.status == status)
        if origin is not None:
            query = query.where(T.c.origin == origin)
        if source_id is not None:
            query = query.where(T.c.source_id == source_id)
        with self.engine.connect() as conn:
            rows = conn.execute(query.order_by(T.c.created_at.desc(), T.c.id.desc())).all()
        return [self._row(r) for r in rows]

    def staged_files(self, id: str) -> dict[str, int]:
        """relpath -> size of the files in staging, sorted by relpath."""
        folder = self.root.staging_files(id)
        found = {}
        for dirpath, _, names in os.walk(folder):
            for name in names:
                path = os.path.join(dirpath, name)
                rel = os.path.relpath(path, folder).replace(os.sep, "/")
                with contextlib.suppress(FileNotFoundError):
                    found[rel] = os.path.getsize(path)
        return dict(sorted(found.items()))

    def open_file(self, id: str, relpath: str) -> tuple[BinaryIO, Mapping[str, Any]]:
        """(read-only binary file, file entry) of a committed file. SnapshotNotCommitted,
        NotFound."""
        snap = self.committed(id)
        entry = (snap.files or {}).get(relpath)
        if entry is None:
            raise NotFound("file", f"{id}/{relpath}")
        return self.blobs.open(snap.tenant_id, str(entry["digest"])), entry

    def committed(self, id: str) -> Snapshot:
        """The snapshot; SnapshotNotCommitted unless it is COMMITTED."""
        snap = self.get(id)
        if snap.status != "COMMITTED":
            raise SnapshotNotCommitted(id, snap.status)
        return snap

    # --- Creating and staging ------------------------------------------------------------------

    def create(self, *, origin: str, label: str | None = None, source_id: str | None = None,
               pull_id: str | None = None, parent_id: str | None = None,
               acquisition_hash: str | None = None,
               origin_meta: Mapping[str, Any] | None = None,
               expires_at: datetime | None = None) -> Snapshot:
        """A new PENDING snapshot."""
        if origin not in db.ORIGINS:
            raise ValueError(f"origin {origin!r} not in {db.ORIGINS}")
        id = db.insert_new(self.engine, T, "snap_", {
            "tenant_id": self.tenant, "status": "PENDING", "origin": origin,
            "source_id": source_id, "pull_id": pull_id, "parent_id": parent_id,
            "acquisition_hash": acquisition_hash, "origin_meta": dict(origin_meta or {}),
            "label": label, "created_at": db.utcnow(), "expires_at": expires_at})
        return self.get(id)

    def _lock_pending(self, conn: Any, id: str, origin: str) -> None:
        """Lock the row (FOR UPDATE); NotFound, or StatusConflict unless it is a PENDING
        snapshot of `origin`."""
        row = conn.execute(select(T.c.status, T.c.origin)
                           .where(T.c.id == id, T.c.tenant_id == self.tenant)
                           .with_for_update()).first()
        if row is None:
            raise NotFound("snapshot", id)
        if row.origin != origin:
            raise StatusConflict(f"snapshot {id!r} is a {row.origin} snapshot; its files come "
                                 + ("from its pull" if row.origin == "PULL" else "from uploads"))
        if row.status != "PENDING":
            raise StatusConflict(f"snapshot {id!r} is {row.status}; files can be changed only "
                                 "while it is PENDING")

    def writable(self, id: str, origin: str = "UPLOAD") -> None:
        """NotFound, or StatusConflict unless the snapshot is a PENDING snapshot of `origin`:
        checked before reading a file's bytes (`stage_file` checks again under the row
        lock)."""
        with self.engine.begin() as conn:
            self._lock_pending(conn, id, origin)

    def stage_file(self, id: str, relpath: str, tmp_path: str, max_total_bytes: int,
                   origin: str = "UPLOAD") -> tuple[str, int]:
        """Move the complete file tmp_path (in DATA_ROOT/tmp) into the staging of a PENDING
        snapshot of `origin` as `relpath`, replacing a staged file of that relpath; (relpath,
        size). The row lock serialises stagings of one snapshot. tmp_path is consumed: moved,
        or removed when anything fails (RelpathError, TooLarge past max_total_bytes for all
        staged files, NotFound, StatusConflict)."""
        try:
            (rel,) = check_relpaths([relpath])
            size = os.path.getsize(tmp_path)
            with self.engine.begin() as conn:
                self._lock_pending(conn, id, origin)
                staged = self.staged_files(id)
                problems = [f"{rel!r} and the staged {p!r} differ only in case"
                            for p in staged if p != rel and p.casefold() == rel.casefold()]
                problems += [f"{rel!r} and the staged {p!r} cannot both exist (one is a folder "
                             "of the other)" for p in staged
                             if p.startswith(rel + "/") or rel.startswith(p + "/")]
                if problems:
                    raise RelpathError(problems)
                total = sum(staged.values()) - staged.get(rel, 0) + size
                if total > max_total_bytes:
                    raise TooLarge(max_total_bytes, "the snapshot's files")
                target = self.root.staged(id, rel)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                os.replace(tmp_path, target)
            return rel, size
        finally:
            if os.path.exists(tmp_path):
                remove_file(tmp_path)

    def remove_staged(self, id: str, relpath: str, origin: str = "UPLOAD") -> None:
        """Remove a staged file of a PENDING snapshot of `origin`; NotFound if it is not
        staged."""
        (rel,) = check_relpaths([relpath])
        with self.engine.begin() as conn:
            self._lock_pending(conn, id, origin)
            path = self.root.staged(id, rel)
            if not os.path.isfile(path):
                raise NotFound("staged file", f"{id}/{rel}")
            remove_file(path)

    # --- Commit --------------------------------------------------------------------------------

    def _cas(self, id: str, expected: str | tuple[str, ...], new: str, **values: Any) -> bool:
        with self.engine.begin() as conn:
            return db.cas(conn, T, id, expected, new, **values)

    def commit(self, id: str, check: Check, *,
               carried: Mapping[str, Mapping[str, Any]] | None = None,
               connector_state: Mapping[str, Any] | None = None,
               unchanged_vs: str | None = None) -> CommitResult:
        """Commit a PENDING snapshot (docs/STORAGE.md, commit steps 1 to 8).

        `check(<staging>/files)` validates the manifest and hashes the declared files; any
        exception from it (or from listing and hashing the other files) is stored as the
        snapshot's `error`, the snapshot goes back to PENDING, and the exception propagates.
        `carried`: relpath -> file entry of the parent, reused without copying. With
        `unchanged_vs`, a snapshot whose {relpath: digest} and connector_state equal that
        snapshot's is deleted and that snapshot returned (`unchanged`)."""
        with self.engine.begin() as conn:
            if not db.cas(conn, T, id, "PENDING", "COMMITTING", error=None):
                current = self.get(id)
                raise StatusConflict(f"snapshot {id!r} is {current.status}; only a PENDING "
                                     "snapshot can be committed")
        try:
            staged = self.staged_files(id)
            if MANIFEST not in staged:
                raise SnapshotInvalid([f"no {MANIFEST} at the root of the snapshot"])
            result = check(self.root.staging_files(id))
            outside = sorted(set(result.declared) - set(staged))
            if outside:
                raise SnapshotInvalid([f"the manifest declares {rel!r}, which is not a file of "
                                       "the snapshot" for rel in outside])
            infos: dict[str, BlobInfo] = {}
            for rel, size in staged.items():
                infos[rel] = (BlobInfo(result.declared[rel], size) if rel in result.declared
                              else file_info(self.root.staged(id, rel)))
            files: dict[str, dict[str, Any]] = {
                rel: {"digest": info.digest, "size": info.size,
                      "declared": rel in result.declared or rel == MANIFEST}
                for rel, info in infos.items()}
            for rel, entry in (carried or {}).items():
                if rel in files:
                    raise SnapshotInvalid([f"{rel!r} is both staged and carried"])
                files[rel] = {"digest": str(entry["digest"]), "size": int(entry["size"]),
                              "declared": bool(entry["declared"])}
            files = dict(sorted(files.items()))
            state = None if connector_state is None else dict(connector_state)
            if unchanged_vs is not None:
                parent = self.get(unchanged_vs)
                if ({rel: e["digest"] for rel, e in files.items()} == parent.digests()
                        and (state or {}) == dict(parent.connector_state or {})):
                    self._drop(id, "COMMITTING")
                    return CommitResult(parent, unchanged=True)
        except BaseException as exc:
            self._cas(id, "COMMITTING", "PENDING", error=self.describe_error(exc))
            raise
        try:
            with self.engine.begin() as conn:
                blob_lock(conn)
                for rel, info in infos.items():
                    self.blobs.put_file(self.tenant, self.root.staged(id, rel), move=True,
                                        info=info)
                self.checkpoint("blobs_moved")
                if not db.cas(conn, T, id, "COMMITTING", "COMMITTED", files=files,
                              committed_at=db.utcnow(), n_files=len(files),
                              total_bytes=sum(int(e["size"]) for e in files.values()),
                              manifest_dataset=result.dataset, manifest_adapter=result.adapter,
                              connector_state=state, expires_at=None, error=None):
                    raise StatusConflict(f"snapshot {id!r} stopped being COMMITTING")
        except BaseException as exc:
            try:
                self._cas(id, "COMMITTING", "FAILED", error=self.describe_error(exc))
            except Exception:                   # noqa: BLE001 - the first error matters
                log.exception("could not mark snapshot %s FAILED", id)
            raise
        try:
            remove_tree(self.root.staging_dir(id))
        except OSError:
            log.exception("could not remove the staging folder of snapshot %s", id)
        return CommitResult(self.get(id), unchanged=False)

    def _drop(self, id: str, status: str) -> None:
        """Delete the row if it still has `status`, then its staging folder."""
        with self.engine.begin() as conn:
            conn.execute(delete(T).where(T.c.id == id, T.c.status == status))
        remove_tree(self.root.staging_dir(id))

    def fail(self, id: str, expected: str | tuple[str, ...], error: Mapping[str, Any]) -> bool:
        """CAS expected -> FAILED with `error`, then remove the staging folder; whether the
        status changed."""
        changed = self._cas(id, expected, "FAILED", error=dict(error))
        if changed:
            remove_tree(self.root.staging_dir(id))
        return changed

    # --- Reading a committed snapshot ----------------------------------------------------------

    @contextlib.contextmanager
    def materialize(self, id: str) -> Iterator[str]:
        """A new folder under DATA_ROOT/work holding the snapshot's declared files (manifest.toml
        included), each copied with its size and digest verified; removed on exit, also on
        error. SnapshotNotCommitted, BlobMissing, BlobCorrupted."""
        snap = self.committed(id)
        folder = self.root.work_dir(secrets.token_hex(16))
        os.makedirs(folder)
        try:
            for rel, entry in (snap.files or {}).items():
                if entry["declared"]:
                    self.blobs.copy_to(snap.tenant_id, str(entry["digest"]), int(entry["size"]),
                                       os.path.join(folder, *rel.split("/")))
            yield folder
        finally:
            remove_tree(folder)

    # --- Deleting ------------------------------------------------------------------------------

    def delete(self, id: str, in_use: Callable[[str], str | None] = lambda _id: None) -> None:
        """Delete a snapshot by the rules of docs/STORAGE.md: a PENDING upload or a FAILED
        snapshot at once; a PENDING pull snapshot or a COMMITTING one never (StatusConflict); a
        COMMITTED one unless `in_use(id)` names a user (a dataset, a registration in progress)
        or a QUEUED or RUNNING pull has it as parent (SnapshotInUse), its build cache with it.
        Blobs are left for the collector."""
        with self.engine.begin() as conn:
            row = conn.execute(select(T.c.status, T.c.origin)
                               .where(T.c.id == id, T.c.tenant_id == self.tenant)
                               .with_for_update()).first()
            if row is None:
                raise NotFound("snapshot", id)
            if row.status == "COMMITTING" or (row.status == "PENDING" and row.origin == "PULL"):
                raise StatusConflict(f"snapshot {id!r} is {row.status}: its "
                                     + ("pull" if row.origin == "PULL" else "commit")
                                     + " is running")
            if row.status == "COMMITTED":
                user = in_use(id)
                if user is None:
                    user = conn.execute(
                        select(func.min(db.pull.c.id))
                        .where(db.pull.c.parent_snapshot_id == id,
                               db.pull.c.status.in_(db.ACTIVE_PULL))).scalar()
                    user = None if user is None else f"pull {user}"
                if user is not None:
                    raise SnapshotInUse(id, user)
            conn.execute(delete(T).where(T.c.id == id))
        remove_tree(self.root.staging_dir(id))
        remove_tree(self.root.builds_for(id))

    # --- Maintenance (service.janitor) ---------------------------------------------------------

    def expire(self, error: Mapping[str, Any]) -> list[str]:
        """PENDING uploads past expires_at -> FAILED with `error`; their ids."""
        with self.engine.connect() as conn:
            ids = conn.execute(select(T.c.id).where(
                T.c.tenant_id == self.tenant, T.c.status == "PENDING", T.c.origin == "UPLOAD",
                T.c.expires_at < db.utcnow())).scalars().all()
        return [id for id in ids if self.fail(id, "PENDING", error)]

    def recover(self, commit_error: Mapping[str, Any],
                pull_error: Mapping[str, Any]) -> dict[str, int]:
        """At start, before anything else runs: COMMITTING snapshots -> FAILED with
        `commit_error`, PENDING pull snapshots -> FAILED with `pull_error`, then every staging
        folder of a snapshot that is not PENDING removed. Counts by kind."""
        with self.engine.begin() as conn:
            commits = conn.execute(T.update().where(T.c.status == "COMMITTING")
                                   .values(status="FAILED", error=dict(commit_error))).rowcount
            pulls = conn.execute(T.update().where(T.c.status == "PENDING", T.c.origin == "PULL")
                                 .values(status="FAILED", error=dict(pull_error))).rowcount
        return {"commits": commits, "pull_snapshots": pulls,
                "staging": self.clean_staging(keep=("PENDING",))}

    def clean_staging(self, keep: Sequence[str] = ("PENDING", "COMMITTING")) -> int:
        """Remove every staging folder whose snapshot is missing or not in `keep`; how many."""
        names = sorted(os.listdir(self.root.staging))
        if not names:
            return 0
        with self.engine.connect() as conn:
            alive = set(conn.execute(select(T.c.id).where(
                T.c.id.in_(names), T.c.status.in_(tuple(keep)))).scalars())
        removed = 0
        for name in names:
            if name not in alive:
                remove_tree(os.path.join(self.root.staging, name))
                removed += 1
        return removed

    def superseded(self, source_id: str, keep: int) -> list[str]:
        """The source's COMMITTED pull snapshots beyond the newest `keep` (by committed_at),
        newest first."""
        with self.engine.connect() as conn:
            ids = conn.execute(select(T.c.id).where(
                T.c.source_id == source_id, T.c.origin == "PULL", T.c.status == "COMMITTED")
                .order_by(T.c.committed_at.desc(), T.c.id.desc())).scalars().all()
        return list(ids[keep:])

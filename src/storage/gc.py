"""The collector and the integrity check.

`collect` deletes every blob file that no COMMITTED snapshot's file map names, holding
BLOB_LOCK for the whole pass: while it runs no commit is between moving its files and recording
them, so every blob on disk is either referenced or unused, and no grace period is needed.
Afterwards it removes build caches whose snapshot no longer exists. `verify` checks that every
file of every committed snapshot has its blob, of the right size (and digest).
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from sqlalchemy import Engine, select, text

from . import db
from .blobs import BlobStore, file_info
from .locks import blob_lock
from .paths import DataRoot, remove_tree

REFERENCED = text("SELECT DISTINCT s.tenant_id, f.value->>'digest' "
                  "FROM snapshot s, jsonb_each(s.files) AS f WHERE s.status = 'COMMITTED'")


@dataclass(frozen=True)
class Collected:
    files: int                # blob files deleted
    bytes: int                # their total size
    build_dirs: int           # build caches of deleted snapshots removed


def collect(engine: Engine, root: DataRoot, blobs: BlobStore) -> Collected:
    """One collector pass; what it freed."""
    files = freed = 0
    with engine.begin() as conn:
        blob_lock(conn)
        referenced = {(t, d) for t, d in conn.execute(REFERENCED)}
        for tenant, digest, _ in list(blobs.scan()):
            if (tenant, digest) in referenced:
                continue
            path = root.blob(tenant, digest)
            try:
                size = os.path.getsize(path)
            except FileNotFoundError:
                continue
            blobs.delete(tenant, digest)
            files, freed = files + 1, freed + size
    names = sorted(os.listdir(root.builds))
    removed = 0
    if names:
        with engine.connect() as conn:
            alive = set(conn.execute(select(db.snapshot.c.id)
                                     .where(db.snapshot.c.id.in_(names))).scalars())
        for name in names:
            if name not in alive:
                remove_tree(os.path.join(root.builds, name))
                removed += 1
    return Collected(files=files, bytes=freed, build_dirs=removed)


def verify(engine: Engine, root: DataRoot, digests: bool = False) -> list[str]:
    """Every problem of the committed snapshots' files: a missing blob, a wrong size, and with
    `digests` a wrong digest. Empty if none."""
    T = db.snapshot
    problems = []
    with engine.connect() as conn:
        rows = conn.execute(select(T.c.id, T.c.tenant_id, T.c.files)
                            .where(T.c.status == "COMMITTED").order_by(T.c.id)).all()
    for id, tenant, files in rows:
        for rel, entry in sorted(files.items()):
            path = root.blob(tenant, str(entry["digest"]))
            where = f"snapshot {id}, {rel!r} (blob {entry['digest']})"
            if not os.path.isfile(path):
                problems.append(f"{where}: missing")
                continue
            size = os.path.getsize(path)
            if size != int(entry["size"]):
                problems.append(f"{where}: {size} bytes, expected {entry['size']}")
            elif digests and file_info(path).digest != entry["digest"]:
                problems.append(f"{where}: the bytes do not match the digest")
    return problems

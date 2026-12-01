"""The locks of the storage: one file lock per data root, and two PostgreSQL advisory locks.

- `RootLock` holds DATA_ROOT/.lock exclusively (fcntl.flock on POSIX, msvcrt.locking on
  Windows), so one process at a time uses a data root: the service, or one of the
  `service.tools` commands.
- `MIGRATE_LOCK` serialises migrations of one database (`db.migrate`).
- `BLOB_LOCK` is held by a commit from its first blob move until its file map is committed,
  and by the collector for its whole pass (storage.snapshots, storage.gc). It is a transaction
  lock: commit or rollback releases it, so it cannot leak. Nothing else uses advisory locks.
"""
from __future__ import annotations

import hashlib
import os
from types import TracebackType

from sqlalchemy import Connection, text

from .errors import RootLocked


def _key(name: str) -> int:
    """A constant signed 64-bit advisory lock key."""
    return int.from_bytes(hashlib.sha256(name.encode("ascii")).digest()[:8], "big", signed=True)


MIGRATE_LOCK = _key("storage.migrate")
BLOB_LOCK = _key("storage.blobs")


def blob_lock(conn: Connection) -> None:
    """Take BLOB_LOCK in the caller's transaction; it is released when that transaction ends."""
    conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": BLOB_LOCK})


class RootLock:
    """An exclusive lock on a data root's lock file, held until `release()` (or the end of a
    `with` block). RootLocked if another process, or another RootLock, holds it."""

    def __init__(self, path: str):
        self.path = path
        self._fd: int | None = None

    def acquire(self) -> RootLock:
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            if os.name == "nt":
                import msvcrt
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            raise RootLocked(os.path.dirname(self.path)) from None
        self._fd = fd
        return self

    def release(self) -> None:
        fd, self._fd = self._fd, None
        if fd is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    def __enter__(self) -> RootLock:
        return self.acquire()

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                 tb: TracebackType | None) -> None:
        self.release()

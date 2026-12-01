"""The exceptions of the storage package. Each keeps its fields and pickles with them, so it
crosses a worker boundary unchanged (as the `data.contracts` errors do)."""
from __future__ import annotations

from collections.abc import Sequence


class StorageError(Exception):
    """Base of every storage error."""


class LayoutError(StorageError):
    """DATA_ROOT cannot be used: directories on different devices, a foreign or missing layout
    marker, a path that is not a directory."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message

    def __reduce__(self) -> tuple:
        return type(self), (self.message,)


class RootLocked(StorageError):
    """Another process holds DATA_ROOT/.lock."""

    def __init__(self, root: str):
        super().__init__(f"another process uses this data root: {root}")
        self.root = root

    def __reduce__(self) -> tuple:
        return type(self), (self.root,)


class RelpathError(StorageError):
    """Relative paths that break the rules of `paths.check_relpaths`; `.problems` lists every
    problem."""

    def __init__(self, problems: Sequence[str]):
        self.problems = tuple(str(p) for p in problems)
        super().__init__("; ".join(self.problems))

    def __reduce__(self) -> tuple:
        return type(self), (self.problems,)


class SnapshotInvalid(StorageError):
    """A snapshot cannot be committed as it is (no manifest.toml at its root); `.problems`
    lists every problem."""

    def __init__(self, problems: Sequence[str]):
        self.problems = tuple(str(p) for p in problems)
        super().__init__("; ".join(self.problems))

    def __reduce__(self) -> tuple:
        return type(self), (self.problems,)


class BlobMissing(StorageError):
    def __init__(self, tenant: str, digest: str):
        super().__init__(f"blob {digest} of tenant {tenant!r} is missing")
        self.tenant, self.digest = tenant, digest

    def __reduce__(self) -> tuple:
        return type(self), (self.tenant, self.digest)


class BlobCorrupted(StorageError):
    """A blob's bytes no longer match its digest or recorded size."""

    def __init__(self, tenant: str, digest: str, expected_size: int, actual_size: int,
                 actual_digest: str | None):
        found = f"{actual_size} bytes" + (f", digest {actual_digest}" if actual_digest else "")
        super().__init__(f"blob {digest} of tenant {tenant!r} is corrupted: expected "
                         f"{expected_size} bytes, found {found}")
        self.tenant, self.digest = tenant, digest
        self.expected_size, self.actual_size = expected_size, actual_size
        self.actual_digest = actual_digest

    def __reduce__(self) -> tuple:
        return type(self), (self.tenant, self.digest, self.expected_size, self.actual_size,
                            self.actual_digest)


class TooLarge(StorageError):
    """More bytes than `limit`; `what` names the limit (a file, a snapshot)."""

    def __init__(self, limit: int, what: str = "the data"):
        super().__init__(f"{what} exceed the limit of {limit} bytes")
        self.limit, self.what = limit, what

    def __reduce__(self) -> tuple:
        return type(self), (self.limit, self.what)


class NotFound(StorageError):
    def __init__(self, kind: str, id: str):
        super().__init__(f"no {kind} {id!r}")
        self.kind, self.id = kind, id

    def __reduce__(self) -> tuple:
        return type(self), (self.kind, self.id)


class StatusConflict(StorageError):
    """The row is not in a status that allows the change."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message

    def __reduce__(self) -> tuple:
        return type(self), (self.message,)


class SnapshotNotCommitted(StatusConflict):
    def __init__(self, snapshot_id: str, status: str):
        super().__init__(f"snapshot {snapshot_id!r} is {status}, not COMMITTED")
        self.snapshot_id, self.status = snapshot_id, status

    def __reduce__(self) -> tuple:
        return type(self), (self.snapshot_id, self.status)


class SnapshotInUse(StatusConflict):
    """A COMMITTED snapshot that a dataset, a registration in progress or an active pull
    uses."""

    def __init__(self, snapshot_id: str, by: str):
        super().__init__(f"snapshot {snapshot_id!r} is used by {by}")
        self.snapshot_id, self.by = snapshot_id, by

    def __reduce__(self) -> tuple:
        return type(self), (self.snapshot_id, self.by)


class PullActive(StatusConflict):
    def __init__(self, source_id: str):
        super().__init__(f"source {source_id!r} has a pull that is QUEUED or RUNNING")
        self.source_id = source_id

    def __reduce__(self) -> tuple:
        return type(self), (self.source_id,)


class LineageChanged(StatusConflict):
    """A merging source's acquisition fields differ from those of its latest snapshot."""

    def __init__(self, source_id: str):
        super().__init__(
            f"the acquisition fields of source {source_id!r} changed since its latest snapshot. "
            "A new lineage starts empty, and records the API no longer serves (n8n prunes old "
            "executions) cannot come back; start the pull with new_lineage true to proceed")
        self.source_id = source_id

    def __reduce__(self) -> tuple:
        return type(self), (self.source_id,)


class NameTaken(StatusConflict):
    def __init__(self, name: str):
        super().__init__(f"a source named {name!r} exists")
        self.name = name

    def __reduce__(self) -> tuple:
        return type(self), (self.name,)

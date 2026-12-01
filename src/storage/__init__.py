"""Persistent storage of the service's input data (docs/STORAGE.md).

Every file the service analyses is part of an immutable snapshot: its bytes are stored once
under their digest in a blob store on local disk (`DATA_ROOT/blobs`), and the snapshot is one
PostgreSQL row that maps each relative path to a digest. Snapshots come from uploads and from
API pulls; this package does not know which, and never reads what the files mean.

Modules (each imports only the standard library, SQLAlchemy, Alembic and psycopg, and the
modules above it; never `core`, `data`, `sources` or `service`):

    errors      the exceptions, all subclasses of StorageError
    paths       the DATA_ROOT layout and the rules for relative paths
    blobs       the BlobStore protocol, LocalBlobStore and the digest
    locks       the DATA_ROOT/.lock file lock and the PostgreSQL advisory locks
    db          the engine, the three tables, ids and migrations
    snapshots   SnapshotStore: create, stage, commit, list, delete, materialize
    pulls       SourceStore and PullStore: the source and pull rows
    gc          the collector pass and the integrity check
"""
from .errors import (BlobCorrupted, BlobMissing, LayoutError, LineageChanged, NameTaken,
                     NotFound, PullActive, RelpathError, RootLocked, SnapshotInUse,
                     SnapshotInvalid, SnapshotNotCommitted, StatusConflict, StorageError,
                     TooLarge)

__all__ = ["BlobCorrupted", "BlobMissing", "LayoutError", "LineageChanged", "NameTaken",
           "NotFound", "PullActive", "RelpathError", "RootLocked", "SnapshotInUse",
           "SnapshotInvalid", "SnapshotNotCommitted", "StatusConflict", "StorageError",
           "TooLarge"]

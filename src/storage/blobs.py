"""Blobs: the bytes of one file, stored once under (tenant, digest) and never changed.

`BlobStore` is the protocol; `LocalBlobStore` keeps blobs under DATA_ROOT/blobs, and an object
store can implement the same protocol later. Nothing outside this module touches
DATA_ROOT/blobs.

The digest is BLAKE2b-128 hex of the bytes, read in 1 MiB chunks: exactly
`data.manifest.file_digest`, duplicated here on purpose because storage never imports data
(test_digest_parity keeps the two equal). If they ever differed, manifest checksums and snapshot
digests would stop agreeing.

A blob is written once: into DATA_ROOT/tmp while hashing, fsync'ed, moved into place with
`os.replace` (the parent directory fsync'ed on POSIX) and made read-only. If the digest is
already stored, the new copy is dropped instead: same digest, same bytes.
"""
from __future__ import annotations

import hashlib
import os
import stat
import tempfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import BinaryIO, Protocol

from .errors import BlobCorrupted, BlobMissing, TooLarge
from .paths import DIGEST, TENANT, DataRoot, check_tenant, remove_file

CHUNK = 1 << 20
READ_ONLY = stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH          # 0o444


@dataclass(frozen=True)
class BlobInfo:
    digest: str          # 32 hex
    size: int            # bytes


class Hasher:
    """BLAKE2b-128 of the bytes fed to it, and their number."""

    def __init__(self) -> None:
        self._hash = hashlib.blake2b(digest_size=16)
        self.size = 0

    def update(self, chunk: bytes) -> None:
        self._hash.update(chunk)
        self.size += len(chunk)

    def hexdigest(self) -> str:
        return self._hash.hexdigest()

    def info(self) -> BlobInfo:
        return BlobInfo(self.hexdigest(), self.size)


def file_info(path: str) -> BlobInfo:
    """The digest and size of a file, read in 1 MiB chunks."""
    h = Hasher()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            h.update(chunk)
    return h.info()


def file_digest(path: str) -> str:
    """BLAKE2b-128 hex of the file's bytes (= data.manifest.file_digest)."""
    return file_info(path).digest


class BlobStore(Protocol):
    def put_file(self, tenant: str, src: str, *, move: bool,
                 info: BlobInfo | None = None) -> BlobInfo:
        """Store src. info None: hash it first. info given: the caller has hashed src and
        guarantees it has not changed since. move=True: os.replace src into place (same
        filesystem; src is gone afterwards). move=False: copy. Digest already stored: src is
        dropped (move) or not copied. Never overwrites a blob."""

    def put_stream(self, tenant: str, chunks: Iterable[bytes], max_bytes: int) -> BlobInfo:
        """Write chunks to tmp/, hashing; TooLarge past max_bytes (nothing kept)."""

    def exists(self, tenant: str, digest: str) -> bool: ...

    def open(self, tenant: str, digest: str) -> BinaryIO:
        """Read-only binary file; BlobMissing if absent."""

    def copy_to(self, tenant: str, digest: str, size: int, target: str) -> None:
        """Write the blob to target (via a temporary file and os.replace), re-hashing while
        copying; BlobCorrupted if size or digest differ, and target is not left behind."""

    def delete(self, tenant: str, digest: str) -> None:
        """Remove the file; no error if absent. Only gc.collect() calls this."""

    def scan(self) -> Iterator[tuple[str, str, float]]:
        """(tenant, digest, mtime) of every blob file, for gc and verify."""


def _fsync_file(path: str) -> None:
    fd = os.open(path, os.O_RDWR | getattr(os, "O_BINARY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _fsync_dir(path: str) -> None:
    """Make a rename in `path` durable (POSIX; Windows has no directory handles for this)."""
    if os.name != "posix":
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class LocalBlobStore:
    """Blobs under DATA_ROOT/blobs/<tenant>/<d[0:2]>/<d[2:4]>/<digest>. `verify`: re-hash
    every blob copied out (`copy_to`); the size is always checked. Holds no state, so it is safe
    to use from several threads."""

    def __init__(self, root: DataRoot, verify: bool = True):
        self.root, self.verify = root, verify

    # --- Writing -------------------------------------------------------------------------------

    def _install(self, tenant: str, src: str, info: BlobInfo) -> BlobInfo:
        """Move a complete file into place as the blob `info`, or drop it if that blob
        exists."""
        target = self.root.blob(tenant, info.digest)
        if os.path.exists(target):
            remove_file(src)
            return info
        os.makedirs(os.path.dirname(target), exist_ok=True)
        _fsync_file(src)
        try:
            os.replace(src, target)
        except PermissionError:
            if not os.path.exists(target):      # Windows: the read-only blob exists already
                raise
            remove_file(src)
            return info
        os.chmod(target, READ_ONLY)
        _fsync_dir(os.path.dirname(target))
        return info

    def _temporary(self) -> tuple[int, str]:
        return tempfile.mkstemp(dir=self.root.tmp, prefix="blob-", suffix=".part")

    def put_file(self, tenant: str, src: str, *, move: bool,
                 info: BlobInfo | None = None) -> BlobInfo:
        check_tenant(tenant)
        if move:
            return self._install(tenant, src, info or file_info(src))
        if info is not None and self.exists(tenant, info.digest):
            return info
        with open(src, "rb") as fh:
            copied = self.put_stream(tenant, iter(lambda: fh.read(CHUNK), b""), max_bytes=-1)
        if info is not None and copied != info:
            raise ValueError(f"{src} changed after it was hashed")
        return copied

    def put_stream(self, tenant: str, chunks: Iterable[bytes], max_bytes: int) -> BlobInfo:
        """As the protocol; max_bytes < 0 means no limit."""
        check_tenant(tenant)
        fd, tmp = self._temporary()
        h = Hasher()
        try:
            with os.fdopen(fd, "wb") as out:
                for chunk in chunks:
                    h.update(chunk)
                    if 0 <= max_bytes < h.size:
                        raise TooLarge(max_bytes, "the file")
                    out.write(chunk)
        except BaseException:
            remove_file(tmp)
            raise
        return self._install(tenant, tmp, h.info())

    # --- Reading -------------------------------------------------------------------------------

    def exists(self, tenant: str, digest: str) -> bool:
        return os.path.isfile(self.root.blob(tenant, digest))

    def open(self, tenant: str, digest: str) -> BinaryIO:
        try:
            return open(self.root.blob(tenant, digest), "rb")
        except FileNotFoundError:
            raise BlobMissing(tenant, digest) from None

    def copy_to(self, tenant: str, digest: str, size: int, target: str) -> None:
        folder = os.path.dirname(os.path.abspath(target))
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".", suffix=".part")
        h = Hasher()
        try:
            with os.fdopen(fd, "wb") as out, self.open(tenant, digest) as src:
                for chunk in iter(lambda: src.read(CHUNK), b""):
                    if self.verify:
                        h.update(chunk)
                    else:
                        h.size += len(chunk)
                    out.write(chunk)
            actual = h.hexdigest() if self.verify else None
            if h.size != size or (actual is not None and actual != digest):
                raise BlobCorrupted(tenant, digest, size, h.size, actual)
            os.replace(tmp, target)
        except BaseException:
            remove_file(tmp)
            raise

    # --- Collection ----------------------------------------------------------------------------

    def delete(self, tenant: str, digest: str) -> None:
        remove_file(self.root.blob(tenant, digest))

    def scan(self) -> Iterator[tuple[str, str, float]]:
        base = self.root.blobs
        for tenant in sorted(os.listdir(base)):
            if not TENANT.match(tenant):
                continue
            for dirpath, _, files in os.walk(os.path.join(base, tenant)):
                for name in files:
                    path = os.path.join(dirpath, name)
                    if DIGEST.match(name) and path == self.root.blob(tenant, name):
                        try:
                            yield tenant, name, os.stat(path).st_mtime
                        except FileNotFoundError:
                            continue


__all__ = ["BlobInfo", "BlobStore", "Hasher", "LocalBlobStore", "file_digest", "file_info"]

"""Unit sets of discovery runs (discovery spec 5.3): `unit_id64` and the sorted uint64 files.

A unit is identified by its unit id (`UnitRecord.id`), the same in every dataset of an adapter.
A run's training-unit set is stored as `units.u64`: the sorted, distinct 64-bit ids, each eight
bytes big-endian. Membership is a binary search.
"""
from __future__ import annotations

import hashlib
from collections.abc import Iterable

import numpy as np

DTYPE = np.dtype(">u8")


def unit_id64(key: str) -> int:
    """The 64-bit id of a unit key: BLAKE2b (8 bytes) of its UTF-8 bytes, big-endian."""
    return int.from_bytes(hashlib.blake2b(key.encode("utf-8"), digest_size=8).digest(), "big")


def unit_ids64(keys: Iterable[str]) -> np.ndarray:
    """`unit_id64` of every key, as a uint64 array in the keys' order."""
    return np.fromiter((unit_id64(k) for k in keys), dtype=np.uint64)


class UnitSet:
    """A set of 64-bit unit ids, held sorted and distinct."""

    def __init__(self, ids: Iterable[int] | np.ndarray):
        self.ids = np.unique(np.asarray(ids, dtype=np.uint64))
        self.ids.setflags(write=False)

    def __len__(self) -> int:
        return len(self.ids)

    def contains(self, ids: np.ndarray) -> np.ndarray:
        """Per id (uint64 array): whether it is in the set."""
        ids = np.asarray(ids, dtype=np.uint64)
        if not len(self.ids):
            return np.zeros(ids.shape, dtype=bool)
        at = np.minimum(np.searchsorted(self.ids, ids), len(self.ids) - 1)
        return self.ids[at] == ids

    def to_bytes(self) -> bytes:
        return self.ids.astype(DTYPE).tobytes()

    @classmethod
    def from_bytes(cls, data: bytes) -> UnitSet:
        """The set of a `units.u64` file's bytes; ValueError unless they are whole, strictly
        increasing eight-byte ids."""
        if len(data) % DTYPE.itemsize:
            raise ValueError(f"{len(data)} bytes is not a whole number of 8-byte unit ids")
        ids = np.frombuffer(data, dtype=DTYPE).astype(np.uint64)
        if len(ids) > 1 and not bool(np.all(ids[1:] > ids[:-1])):
            raise ValueError("the unit ids are not sorted and distinct")
        return cls(ids)


def write_units(path: str, units: UnitSet) -> None:
    with open(path, "wb") as fh:
        fh.write(units.to_bytes())


def read_units(path: str) -> UnitSet:
    with open(path, "rb") as fh:
        return UnitSet.from_bytes(fh.read())

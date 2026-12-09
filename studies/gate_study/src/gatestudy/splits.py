"""Disjoint train, validation-shard and audit index sets of a unit (SPEC 4.3)."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

import numpy as np

from .types import readonly


@dataclass(frozen=True, eq=False)
class Splits:
    train: np.ndarray
    shards: tuple
    audit: np.ndarray

    @property
    def digest(self) -> str:
        h = hashlib.sha256()
        for part in (self.train, *self.shards, self.audit):
            h.update(np.asarray(part, dtype="<i8").tobytes())
            h.update(b"|")
        return h.hexdigest()


def make(n_rows: int, sizes: tuple[int, int, int, int | str],
         gen: np.random.Generator) -> Splits:
    """sizes = (train, n_shards, shard_size, audit), audit an integer or "rest"; the sets are
    consecutive blocks of one random permutation of the rows, so they are disjoint."""
    train, n_shards, shard_size, audit = sizes
    used = train + n_shards * shard_size
    n_audit = n_rows - used if audit == "rest" else int(audit)
    if n_audit < 1 or used + n_audit > n_rows:
        raise ValueError(f"{n_rows} rows cannot hold train {train} + {n_shards} x {shard_size} "
                         f"+ audit {audit}")
    perm = gen.permutation(n_rows)
    shards = tuple(readonly(perm[train + s * shard_size: train + (s + 1) * shard_size])
                   for s in range(n_shards))
    return Splits(train=readonly(perm[:train]), shards=shards,
                  audit=readonly(perm[used: used + n_audit]))

"""Layer 1: subsample counts to a lower depth (binomial thinning)."""
from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from . import rng
from .types import ReplicatedCounts


def thin(y: np.ndarray, f: float, seed: int, keys: tuple) -> np.ndarray:
    """Binomial(y_i, f) per element, generator derive(seed, *keys)."""
    if not 0.0 <= f <= 1.0:
        raise ValueError(f"thinning fraction {f} not in [0, 1]")
    y = np.asarray(y, dtype=np.int64)
    if f == 1.0:
        return y.copy()
    if f == 0.0:
        return np.zeros_like(y)
    return rng.derive(seed, *keys).binomial(y, f).astype(np.int64)


def thin_dataset(ds: ReplicatedCounts, f: float, seed: int,
                 prefix: tuple = ()) -> ReplicatedCounts:
    """Every (replicate, channel, unit) array thinned under keys (*prefix, replicate, channel,
    unit)."""
    if f == 1.0:
        return ds
    counts = {(r, ch): [thin(y, f, seed, (*prefix, r, ch, u.id))
                        for u, y in zip(ds.units, arrays, strict=True)]
              for (r, ch), arrays in ds.counts.items()}
    return ds.with_counts(counts)


def thin_nested(ds: ReplicatedCounts, fractions: Sequence[float],
                seed: int) -> list[ReplicatedCounts]:
    """One dataset per fraction (starting at 1, decreasing), each thinned from the previous one
    by the ratio of consecutive fractions, so a lower depth is a subsample of every higher one."""
    if not fractions or fractions[0] != 1.0:
        raise ValueError("fractions must start at 1")
    out = [ds]
    for k in range(1, len(fractions)):
        prev, cur = fractions[k - 1], fractions[k]
        if cur > prev:
            raise ValueError("fractions must not increase")
        out.append(thin_dataset(out[-1], cur / prev if prev > 0 else 0.0, seed, ("nested", k)))
    return out

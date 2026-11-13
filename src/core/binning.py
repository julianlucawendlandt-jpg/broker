"""Layer 1: map positions to bins; sum counts and probabilities per bin."""
from __future__ import annotations

from collections.abc import Iterable

import numpy as np

from . import numerics
from .types import BinMap, FrozenMap, Unit, readonly


def bin_index(length: int, anchor: int, w: int) -> tuple[np.ndarray, np.ndarray]:
    """bin_of = floor((i - anchor) / w) shifted to start at 0, and the positions per bin."""
    if w < 1:
        raise ValueError(f"bin width {w} < 1")
    raw = np.floor_divide(np.arange(length) - anchor, w)
    bin_of = raw - raw[0] if length else raw
    return bin_of.astype(np.int64), np.bincount(bin_of).astype(np.int64)


def bin_map(units: Iterable[Unit], w: int) -> BinMap:
    bins, widths = {}, {}
    for u in units:
        b, n = bin_index(u.length, u.anchor, w)
        bins[u.id], widths[u.id] = readonly(b), readonly(n)
    return BinMap(w=int(w), bin_of=FrozenMap(bins), widths=FrozenMap(widths))


def bin_counts(y: np.ndarray, bin_of: np.ndarray, n_bins: int) -> np.ndarray:
    """Counts summed per bin (exact for integer counts)."""
    y = np.asarray(y)
    if y.dtype.kind in "iu":
        out = np.zeros(n_bins, dtype=np.int64)
        np.add.at(out, bin_of, y)
        return out
    return np.bincount(bin_of, weights=y, minlength=n_bins)


def bin_probs(q: np.ndarray, bin_of: np.ndarray, n_bins: int) -> np.ndarray:
    return np.bincount(bin_of, weights=np.asarray(q, dtype=np.float64), minlength=n_bins)


def bin_logprobs(logq: np.ndarray, bin_of: np.ndarray, n_bins: int) -> np.ndarray:
    return numerics.segment_logsumexp(logq, bin_of, n_bins)

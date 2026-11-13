"""Layer 1: numerical kernels shared by several modules."""
from __future__ import annotations

import math
from collections.abc import Callable

import numpy as np


def segment_logsumexp(x: np.ndarray, seg: np.ndarray, n: int) -> np.ndarray:
    """log sum exp(x) per segment; seg[i] in [0, n). Empty segments give -inf."""
    x = np.asarray(x, dtype=np.float64)
    seg = np.asarray(seg)
    sizes = np.bincount(seg, minlength=n)
    if len(x) and np.all(sizes > 0) and np.all(seg[1:] >= seg[:-1]):
        return contiguous_logsumexp(x, np.concatenate([[0], np.cumsum(sizes)[:-1]]), seg)
    m = np.full(n, -np.inf)
    np.maximum.at(m, seg, x)
    shift = np.where(np.isfinite(m), m, 0.0)
    with np.errstate(divide="ignore"):
        return shift + np.log(np.bincount(seg, weights=np.exp(x - shift[seg]), minlength=n))


def contiguous_logsumexp(x: np.ndarray, starts: np.ndarray, seg: np.ndarray) -> np.ndarray:
    """segment_logsumexp for contiguous, non-empty segments beginning at `starts` (seg[i] is the
    segment of x[i]); the fast path of the fitting loops."""
    m = np.maximum.reduceat(x, starts)
    return m + np.log(np.add.reduceat(np.exp(x - m[seg]), starts))


def segment_softmax(x: np.ndarray, seg: np.ndarray, n: int) -> np.ndarray:
    """exp(x - segment_logsumexp(x)[seg]): a probability vector per segment."""
    x = np.asarray(x, dtype=np.float64)
    return np.exp(x - segment_logsumexp(x, seg, n)[seg])


def jacobian(f: Callable[[np.ndarray], np.ndarray], theta: np.ndarray,
             step: float = 1e-5) -> np.ndarray:
    """d f / d theta by central differences, shape (len f, len theta)."""
    theta = np.asarray(theta, dtype=np.float64)
    columns = []
    for j in range(len(theta)):
        e = np.zeros_like(theta)
        e[j] = step
        columns.append((np.atleast_1d(np.asarray(f(theta + e), dtype=np.float64))
                        - np.atleast_1d(np.asarray(f(theta - e), dtype=np.float64))) / (2 * step))
    return np.stack(columns, axis=1) if columns else np.zeros((0, 0))


def percentile_interval(samples: np.ndarray, level: float = 0.95) -> tuple[float, float]:
    """Percentile interval by order statistics (no interpolation, so it is exact for constant
    samples and well defined with infinite values). NaN samples are ignored."""
    s = np.sort(np.asarray(samples, dtype=np.float64))
    s = s[~np.isnan(s)]
    if len(s) == 0:
        return (math.nan, math.nan)
    tail = (1.0 - level) / 2.0
    lo = s[int(math.floor(tail * (len(s) - 1)))]
    hi = s[int(math.ceil((1.0 - tail) * (len(s) - 1)))]
    return (float(lo), float(hi))

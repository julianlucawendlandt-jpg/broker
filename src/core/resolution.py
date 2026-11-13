"""Layer 4: how fine a position grid the data supports. Agreement of two independent replicates
on where the baseline is wrong, by bin width and depth; the effective width is the smallest
width at which they agree."""
from __future__ import annotations

import itertools
import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from . import folds, numerics, rng, thinning
from .binning import BinMap, bin_counts, bin_map, bin_probs
from .models import FitCache
from .types import FrozenMap, ReplicatedCounts, ResolutionResult


def residuals(counts: Mapping[str, np.ndarray], base_probs: Mapping[str, np.ndarray],
              bin_map: BinMap) -> dict[str, np.ndarray]:
    """Per unit y_b / n - p_b over bins; units with n = 0 are dropped."""
    out = {}
    for u, y in counts.items():
        n = int(np.sum(y))
        if n == 0:
            continue
        b, k = bin_map.bin_of[u], bin_map.n_bins(u)
        out[u] = bin_counts(y, b, k) / n - bin_probs(base_probs[u], b, k)
    return out


def pooled_baseline(ds: ReplicatedCounts, base: Any, cache: FitCache) -> Any:
    """The baseline fitted on all independent replicates pooled (the residuals' reference)."""
    view = folds.make_view(ds, tuple(ds.independent), sorted(u.id for u in ds.units),
                           bin_map(ds.units, 1), "main")
    return cache.get_or_fit(base, view)


def _parts(ds: ReplicatedCounts, rep_a: str, rep_b: str, probs: Mapping[str, np.ndarray],
           bm: BinMap, min_total: int) -> np.ndarray:
    """Per unit scored in both replicates: (<e_a, e_b>, |e_a|^2, |e_b|^2)."""
    ta, tb = folds.unit_totals(ds, rep_a), folds.unit_totals(ds, rep_b)
    ids = sorted(u for u in ta if ta[u] >= min_total and tb[u] >= min_total and ta[u] > 0
                 and tb[u] > 0)
    index = ds.unit_index
    ea = residuals({u: ds.counts[(rep_a, "main")][index[u]] for u in ids}, probs, bm)
    eb = residuals({u: ds.counts[(rep_b, "main")][index[u]] for u in ids}, probs, bm)
    return np.array([(ea[u] @ eb[u], ea[u] @ ea[u], eb[u] @ eb[u]) for u in ids]).reshape(-1, 3)


def _r(sums: np.ndarray) -> np.ndarray:
    """Correlation from summed parts (last axis: ab, aa, bb); NaN where a norm is 0."""
    denom = np.sqrt(sums[..., 1] * sums[..., 2])
    return np.divide(sums[..., 0], denom, out=np.full(denom.shape, np.nan), where=denom > 0)


def agreement(ds: ReplicatedCounts, rep_a: str, rep_b: str, base: Any, bin_map: BinMap,
              min_total: int) -> float:
    """r = <e_a, e_b> / (|e_a| |e_b|) over the residuals of the units scored in both
    replicates, concatenated; NaN if either norm is 0."""
    probs = base.position_probs(ds, [u.id for u in ds.units])
    return float(_r(_parts(ds, rep_a, rep_b, probs, bin_map, min_total).sum(axis=0)))


def pair_curve(ds: ReplicatedCounts, pair: tuple[str, str], base: Any, widths: Sequence[int],
               min_total: int, n_boot: int, seed: int,
               probs: Mapping[str, np.ndarray] | None = None) -> list[tuple]:
    """[(w, r, ci_lo, ci_hi)], 95 % percentile bootstrap over units."""
    probs = probs or base.position_probs(ds, [u.id for u in ds.units])
    out = []
    for w in widths:
        parts = _parts(ds, pair[0], pair[1], probs, bin_map(ds.units, w), min_total)
        r = float(_r(parts.sum(axis=0)))
        if n_boot == 0 or len(parts) == 0 or math.isnan(r):
            out.append((int(w), r, r, r))
            continue
        draws = rng.derive(seed, "pair_curve", pair[0], pair[1], int(w)).integers(
            0, len(parts), size=(n_boot, len(parts)))
        weights = np.stack([np.bincount(d, minlength=len(parts)) for d in draws])
        lo, hi = numerics.percentile_interval(_r(weights @ parts))
        out.append((int(w), r, lo, hi))
    return out


def effective_width(curve: Sequence[tuple], agreement_threshold: float) -> int | None:
    """The smallest w with ci_lo >= agreement_threshold; None if there is none."""
    ok = [w for w, _, lo, _ in curve if lo >= agreement_threshold]
    return min(ok) if ok else None


def _mean(values: list[float]) -> float:
    finite = [v for v in values if not math.isnan(v)]
    return float(np.mean(finite)) if finite else math.nan


def sweep(ds: ReplicatedCounts, base: Any, cache: FitCache, widths: Sequence[int],
          fractions: Sequence[float], agreement_threshold: float, min_total: int, n_boot: int,
          seed: int) -> ResolutionResult:
    """Per depth fraction: the curve averaged over unordered pairs of independent replicates and
    its effective width. Depths are nested subsamples (thinning.thin_nested); the baseline is
    fitted once, on the full data."""
    fitted = pooled_baseline(ds, base, cache)
    probs = fitted.position_probs(ds, [u.id for u in ds.units])
    pairs = list(itertools.combinations(ds.independent, 2))
    curves, eff = {}, {}
    for f, thinned in zip(fractions, thinning.thin_nested(ds, fractions, seed), strict=True):
        per_pair = [pair_curve(thinned, p, fitted, widths, min_total, n_boot, seed, probs)
                    for p in pairs]
        curve = tuple((int(w), *(_mean([c[i][j] for c in per_pair]) for j in (1, 2, 3)))
                      for i, w in enumerate(widths))
        curves[float(f)] = curve
        eff[float(f)] = effective_width(curve, agreement_threshold)
    return ResolutionResult(curves=FrozenMap(curves), effective_width=FrozenMap(eff))

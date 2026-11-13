"""Layer 3: held-out gain G of a candidate over the baseline, per (train, test) replicate pair.

The only module where a fitted model meets held-out counts. Gains are candidate minus baseline,
in nats per read. Nulls and power call `run` / `pair_gain` instead of re-implementing them.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import numpy as np

from . import folds, numerics, rng
from .models import FitCache
from .types import (BinMap, FoldAssignment, NoCrossPair, PairGain, ReplicatedCounts,
                    TransferResult, UnitGain)


def pairs(ds: ReplicatedCounts) -> list[tuple[str, str]]:
    """Ordered (train, test) pairs over independent replicates, train = test included."""
    reps = ds.independent
    return [(a, b) for a in reps for b in reps]


def fold_gains(ds: ReplicatedCounts, pair: tuple[str, str], k: int,
               assignment: FoldAssignment, base: Any, cand: Any, cache: FitCache,
               bin_map: BinMap, min_total: int) -> list[UnitGain]:
    """UnitGains of fold k: both models fitted (through the cache) on the training units of the
    train replicate, scored on the fold's test units in the test replicate."""
    train_rep, test_rep = pair
    train_ids, test_ids = folds.split(ds, assignment, k, train_rep, min_total)
    if not test_ids:
        return []
    train_view = folds.make_view(ds, train_rep, train_ids, bin_map, "main")
    test_view = folds.make_view(ds, test_rep, test_ids, bin_map, "main")
    base_fit = cache.get_or_fit(base, train_view)
    cand_fit = cache.get_or_fit(cand, train_view)
    ll_base, n = base_fit.logprob(test_view)
    ll_cand, _ = cand_fit.logprob(test_view)
    return [UnitGain(pair=tuple(pair), unit=u, fold=k, gain=ll_cand[u] - ll_base[u], reads=n[u])
            for u in test_ids]


def gain_rates(gain: np.ndarray, reads: np.ndarray) -> tuple[float, float]:
    """(g_rw, g_eu) of per-entry gains: sum gain / sum reads, and the mean of gain / reads
    (entries with no reads are left out)."""
    gain, reads = np.asarray(gain, dtype=np.float64), np.asarray(reads, dtype=np.float64)
    keep = reads > 0
    if not keep.any():
        return math.nan, math.nan
    gain, reads = gain[keep], reads[keep]
    return float(gain.sum() / reads.sum()), float(np.mean(gain / reads))


def aggregate(unit_gains: Sequence[UnitGain]) -> tuple[float, float]:
    """(g_rw, g_eu): sum gain / sum reads, and the mean over entries of gain / reads (entries
    with no reads are left out)."""
    return gain_rates(np.array([g.gain for g in unit_gains]),
                      np.array([g.reads for g in unit_gains]))


def pair_gain(ds: ReplicatedCounts, pair: tuple[str, str], assignment: FoldAssignment,
              base: Any, cand: Any, cache: FitCache, bin_map: BinMap,
              min_total: int) -> PairGain:
    gains = [g for k in range(assignment.n_folds)
             for g in fold_gains(ds, pair, k, assignment, base, cand, cache, bin_map, min_total)]
    g_rw, g_eu = aggregate(gains)
    return PairGain(train=pair[0], test=pair[1], cross=pair[0] != pair[1],
                    unit_gains=tuple(gains), g_rw=g_rw, g_eu=g_eu)


def bootstrap_ci(unit_gains: Sequence[UnitGain], n_boot: int,
                 seed: int) -> tuple[tuple[float, float], tuple[float, float]]:
    """95 % percentile intervals for (g_rw, g_eu), resampling units (all entries of a unit move
    together); degenerate at the point estimate if n_boot = 0."""
    gains = [g for g in unit_gains if g.reads > 0]
    g_rw, g_eu = aggregate(gains)
    if n_boot == 0 or not gains:
        return (g_rw, g_rw), (g_eu, g_eu)
    units = sorted({g.unit for g in gains})
    index = {u: i for i, u in enumerate(units)}
    owner = np.array([index[g.unit] for g in gains])
    n_u = len(units)
    gain_u = np.bincount(owner, weights=[g.gain for g in gains], minlength=n_u)
    reads_u = np.bincount(owner, weights=[g.reads for g in gains], minlength=n_u)
    ratio_u = np.bincount(owner, weights=[g.gain / g.reads for g in gains], minlength=n_u)
    entries_u = np.bincount(owner, minlength=n_u).astype(np.float64)
    draws = rng.derive(seed, "transfer_bootstrap").integers(0, n_u, size=(n_boot, n_u))
    weights = np.stack([np.bincount(d, minlength=n_u) for d in draws]).astype(np.float64)
    b_rw = (weights @ gain_u) / (weights @ reads_u)
    b_eu = (weights @ ratio_u) / (weights @ entries_u)
    return numerics.percentile_interval(b_rw), numerics.percentile_interval(b_eu)


def consistency(cross_pair_gains: Sequence[float]) -> str:
    """TRUE if every cross pair g_rw > 0; FALSE if some cross pair g_rw <= 0; NA if there is
    no cross pair or some g_rw is undefined (a pair scored no unit). This is the event power's
    detection rule counts (S = min over cross pairs); the interval is evidence, not a gate
    (docs/SPEC_CHANGES.md, SC-06)."""
    gains = list(cross_pair_gains)
    if not gains or any(math.isnan(g) for g in gains):
        return "NA"
    return "TRUE" if all(g > 0 for g in gains) else "FALSE"


def run(ds: ReplicatedCounts, h: str, base: Any, cand: Any, cache: FitCache,
        assignment: FoldAssignment, bin_map: BinMap, min_total: int, n_boot: int,
        seed: int) -> TransferResult:
    """TransferResult. Headline gains and intervals over cross pairs only; within-replicate
    pairs are kept as diagnostics. Raises NoCrossPair if there is no cross pair."""
    all_pairs = pairs(ds)
    if not any(a != b for a, b in all_pairs):
        raise NoCrossPair(f"{ds.n_independent} independent replicate(s): no cross pair")
    per_pair = [pair_gain(ds, p, assignment, base, cand, cache, bin_map, min_total)
                for p in all_pairs]
    cross = [pg for pg in per_pair if pg.cross]
    cross_gains = [g for pg in cross for g in pg.unit_gains]
    g_rw, g_eu = aggregate(cross_gains)
    ci_rw, ci_eu = bootstrap_ci(cross_gains, n_boot, seed)
    return TransferResult(hypothesis=h, per_pair=tuple(per_pair), g_rw=g_rw, g_eu=g_eu,
                          ci_rw=ci_rw, ci_eu=ci_eu,
                          transfer_consistent=consistency([pg.g_rw for pg in cross]),
                          n_units=len({g.unit for g in cross_gains}))

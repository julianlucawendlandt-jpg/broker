"""Layer 3: held-out gain G of a candidate over the baseline, per (train, test) replicate pair.

The only module where a fitted model meets held-out counts. Gains are candidate minus baseline,
in nats per read. Nulls and power call `run` / `pair_gain` instead of re-implementing them.

Which pairs make the headline depends on the evidence (AnalysisSpec.evidence, SC-47):
REPLICATES, the cross pairs (trained on one independent replicate, scored on another); GROUPS,
the within-replicate pairs, whose scored units belong to groups the fit never saw. Under
GROUPS one replicate is enough, a test unit needs counts in the scored replicate only, and the
interval resamples groups, since the groups carry the independence.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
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


def headline(pair: tuple[str, str], evidence: str = "REPLICATES") -> bool:
    """Whether a (train, test) pair counts for the headline: a cross pair under REPLICATES, a
    within-replicate pair under GROUPS."""
    return (pair[0] != pair[1]) == (evidence == "REPLICATES")


def headline_pairs(ds: ReplicatedCounts, evidence: str = "REPLICATES") -> list[tuple[str, str]]:
    """The pairs `headline` keeps, in `pairs` order."""
    return [p for p in pairs(ds) if headline(p, evidence)]


def fold_gains(ds: ReplicatedCounts, pair: tuple[str, str], k: int,
               assignment: FoldAssignment, base: Any, cand: Any, cache: FitCache,
               bin_map: BinMap, min_total: int,
               evidence: str = "REPLICATES") -> list[UnitGain]:
    """UnitGains of fold k: both models fitted (through the cache) on the training units of the
    train replicate, scored on the fold's test units in the test replicate (under GROUPS, a
    test unit needs min_total in the test replicate only)."""
    train_rep, test_rep = pair
    train_ids, test_ids = folds.split(ds, assignment, k, train_rep, min_total,
                                      test_replicate=test_rep if evidence == "GROUPS" else None)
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
              min_total: int, evidence: str = "REPLICATES") -> PairGain:
    gains = [g for k in range(assignment.n_folds)
             for g in fold_gains(ds, pair, k, assignment, base, cand, cache, bin_map, min_total,
                                 evidence)]
    g_rw, g_eu = aggregate(gains)
    return PairGain(train=pair[0], test=pair[1], cross=pair[0] != pair[1],
                    unit_gains=tuple(gains), g_rw=g_rw, g_eu=g_eu)


def bootstrap_ci(unit_gains: Sequence[UnitGain], n_boot: int, seed: int,
                 cluster_of: Mapping[str, str] | None = None
                 ) -> tuple[tuple[float, float], tuple[float, float]]:
    """95 % percentile intervals for (g_rw, g_eu), resampling units (all entries of a unit move
    together), or the clusters `cluster_of` maps units to (all entries of a cluster move
    together); degenerate at the point estimate if n_boot = 0."""
    gains = [g for g in unit_gains if g.reads > 0]
    g_rw, g_eu = aggregate(gains)
    if n_boot == 0 or not gains:
        return (g_rw, g_rw), (g_eu, g_eu)

    def key(unit: str) -> str:
        return unit if cluster_of is None else cluster_of[unit]

    units = sorted({key(g.unit) for g in gains})
    index = {u: i for i, u in enumerate(units)}
    owner = np.array([index[key(g.unit)] for g in gains])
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
    """TRUE if every headline pair g_rw > 0 (the cross pairs; under GROUPS the
    within-replicate pairs); FALSE if some g_rw <= 0; NA if there is no such pair or some g_rw
    is undefined (a pair scored no unit). This is the event power's detection rule counts
    (S = min over the headline pairs); the interval is evidence, not a gate
    (docs/SPEC_CHANGES.md, SC-06)."""
    gains = list(cross_pair_gains)
    if not gains or any(math.isnan(g) for g in gains):
        return "NA"
    return "TRUE" if all(g > 0 for g in gains) else "FALSE"


def run(ds: ReplicatedCounts, h: str, base: Any, cand: Any, cache: FitCache,
        assignment: FoldAssignment, bin_map: BinMap, min_total: int, n_boot: int,
        seed: int, evidence: str = "REPLICATES") -> TransferResult:
    """TransferResult. Headline gains and intervals over the headline pairs only, the other
    pairs kept as diagnostics. Raises NoCrossPair if REPLICATES finds no cross pair."""
    all_pairs = pairs(ds)
    if evidence == "REPLICATES" and not any(a != b for a, b in all_pairs):
        raise NoCrossPair(f"{ds.n_independent} independent replicate(s): no cross pair")
    per_pair = [pair_gain(ds, p, assignment, base, cand, cache, bin_map, min_total, evidence)
                for p in all_pairs]
    top = [pg for pg in per_pair if headline((pg.train, pg.test), evidence)]
    top_gains = [g for pg in top for g in pg.unit_gains]
    g_rw, g_eu = aggregate(top_gains)
    cluster_of = {u.id: u.group for u in ds.units} if evidence == "GROUPS" else None
    ci_rw, ci_eu = bootstrap_ci(top_gains, n_boot, seed, cluster_of)
    return TransferResult(hypothesis=h, per_pair=tuple(per_pair), g_rw=g_rw, g_eu=g_eu,
                          ci_rw=ci_rw, ci_eu=ci_eu,
                          transfer_consistent=consistency([pg.g_rw for pg in top]),
                          n_units=len({g.unit for g in top_gains}))

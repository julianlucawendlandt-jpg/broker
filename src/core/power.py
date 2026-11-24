"""Layer 4: detection probability of a planted effect, by simulation.

Plant the effect into the template, run the same transfer path the real data takes, and count
detections against a simulated null. A dataset is detected when its statistic S, the minimum
over the headline pairs of the pair g_rw, exceeds the null threshold.

Under evidence from held-out groups (SC-47, `estimate_groups`) the simulated data keep the
template's replicates and totals, the noise is drawn per group (beta from
`dispersion.between_groups`), and the headline pairs are the within-replicate pairs, as in
`transfer.run`.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
from scipy import stats

from . import folds, rng, simulate, transfer
from .models import FitCache
from .types import BinMap, Design, PowerResult, ReplicatedCounts

Z95 = float(stats.norm.ppf(0.975))


def simulate_transfer(template: ReplicatedCounts, base: Any, plants: Sequence[tuple[str, Any]],
                      beta: float, design: Design, keys: tuple, n_folds: int | None,
                      bin_map: BinMap, min_total: int, seed: int, baseline: Any,
                      candidate: Any, evidence: str = "REPLICATES") -> float:
    """S for one simulated dataset (seed derive(seed, *keys)): a fresh FitCache, folds rebuilt
    on the simulated data, S = min over the headline pairs of pair g_rw (-inf if a pair scores
    no unit)."""
    if evidence == "GROUPS":
        ds = simulate.simulate_groups(template, base, plants, beta, rng.derive_seed(seed, *keys))
    else:
        ds = simulate.simulate(template, base, plants, beta, design, rng.derive_seed(seed, *keys))
    cache = FitCache()
    assignment = folds.assign(folds.group_totals(ds), n_folds)
    gains = [transfer.pair_gain(ds, p, assignment, baseline, candidate, cache, bin_map,
                                min_total, evidence).g_rw
             for p in transfer.headline_pairs(ds, evidence)]
    if not gains or any(math.isnan(g) for g in gains):
        return -math.inf
    return float(min(gains))


def null_statistic(template: ReplicatedCounts, base: Any, beta: float, design: Design,
                   baseline: Any, candidate: Any, n_folds: int | None, bin_map: BinMap,
                   min_total: int, n_sim: int, seed: int,
                   evidence: str = "REPLICATES") -> list[float]:
    """[S] of n_sim datasets with no plant; dataset j uses derive(seed, "null", j)."""
    return [simulate_transfer(template, base, [], beta, design, ("null", j), n_folds, bin_map,
                              min_total, seed, baseline, candidate, evidence)
            for j in range(n_sim)]


def threshold(null_stats: Sequence[float], alpha: float) -> float:
    """The value at rank ceil((1 - alpha) n) of the ascending null statistics."""
    s = np.sort(np.asarray(null_stats, dtype=np.float64))
    rank = math.ceil(round((1.0 - alpha) * len(s), 9))
    return float(s[max(rank, 1) - 1])


def detected(S: float, thr: float) -> bool:
    return S > thr


def wilson(k: int, n: int) -> tuple[float, float]:
    """95 % Wilson score interval for k successes of n, clamped to [0, 1]."""
    if n == 0:
        return (0.0, 1.0)
    phat, z2 = k / n, Z95 ** 2
    centre = (phat + z2 / (2 * n)) / (1 + z2 / n)
    half = Z95 * math.sqrt(phat * (1 - phat) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return (max(0.0, centre - half), min(1.0, centre + half))


def _eta0(base: Any, template: ReplicatedCounts) -> Mapping[str, np.ndarray]:
    """The baseline profile, computed once and handed to every simulation."""
    return simulate.baseline_eta(base, template)


def estimate(template: ReplicatedCounts, base: Any, h: str, delta: float, beta: float,
             design: Design, baseline: Any, candidate: Any, n_folds: int | None,
             bin_map: BinMap, min_total: int, n_sim: int, alpha: float,
             seed: int, plants: Sequence[tuple[str, Any]] | None = None) -> PowerResult:
    """PowerResult {delta, design, beta, power = k / n_sim, ci, threshold, n_sim}.
    Alternative j uses derive(seed, "alt", j) with `plants` ((component, coefficients) pairs,
    for a bundle; docs/SPEC_CHANGES.md, SC-08), default [(h, delta)]. `delta` is reported as
    the effect size either way."""
    return _estimate(template, base, h, delta, beta, design, baseline, candidate, n_folds,
                     bin_map, min_total, n_sim, alpha, seed, plants, "REPLICATES")


def estimate_groups(template: ReplicatedCounts, base: Any, h: str, delta: float, beta: float,
                    baseline: Any, candidate: Any, n_folds: int | None, bin_map: BinMap,
                    min_total: int, n_sim: int, alpha: float, seed: int,
                    plants: Sequence[tuple[str, Any]] | None = None) -> PowerResult:
    """`estimate` under evidence from held-out groups (SC-47): the simulated datasets keep the
    template's replicates and totals with one profile draw per group (beta from
    `dispersion.between_groups`), S = min over the within-replicate pairs. The design reported
    is the template's (R = its independent replicates, m = 1)."""
    design = Design(R=max(template.n_independent, 1), m=1.0)
    return _estimate(template, base, h, delta, beta, design, baseline, candidate, n_folds,
                     bin_map, min_total, n_sim, alpha, seed, plants, "GROUPS")


def _estimate(template: ReplicatedCounts, base: Any, h: str, delta: float, beta: float,
              design: Design, baseline: Any, candidate: Any, n_folds: int | None,
              bin_map: BinMap, min_total: int, n_sim: int, alpha: float, seed: int,
              plants: Sequence[tuple[str, Any]] | None, evidence: str) -> PowerResult:
    eta0 = _eta0(base, template)
    null = null_statistic(template, eta0, beta, design, baseline, candidate, n_folds, bin_map,
                          min_total, n_sim, seed, evidence)
    return _power(template, eta0, plants if plants is not None else [(h, delta)], delta, beta,
                  design, baseline, candidate, n_folds, bin_map, min_total, n_sim, alpha, seed,
                  null, evidence)


def _power(template: ReplicatedCounts, eta0: Any, plants: Sequence[tuple[str, Any]],
           delta: float, beta: float, design: Design, baseline: Any, candidate: Any,
           n_folds: int | None, bin_map: BinMap, min_total: int, n_sim: int, alpha: float,
           seed: int, null: Sequence[float], evidence: str = "REPLICATES") -> PowerResult:
    thr = threshold(null, alpha)
    k = sum(detected(simulate_transfer(template, eta0, list(plants), beta, design, ("alt", j),
                                       n_folds, bin_map, min_total, seed, baseline, candidate,
                                       evidence),
                     thr)
            for j in range(n_sim))
    return PowerResult(delta=float(delta), design=design, beta=float(beta), power=k / n_sim,
                       ci=wilson(k, n_sim), threshold=thr, n_sim=int(n_sim))


def curve(template: ReplicatedCounts, base: Any, h: str, deltas: Sequence[float], beta: float,
          design: Design, baseline: Any, candidate: Any, n_folds: int | None, bin_map: BinMap,
          min_total: int, n_sim: int, alpha: float, seed: int) -> list[PowerResult]:
    """PowerResult per delta; the null statistics are computed once and shared."""
    eta0 = _eta0(base, template)
    null = null_statistic(template, eta0, beta, design, baseline, candidate, n_folds, bin_map,
                          min_total, n_sim, seed)
    return [_power(template, eta0, [(h, d)], d, beta, design, baseline, candidate, n_folds,
                   bin_map, min_total, n_sim, alpha, seed, null) for d in deltas]

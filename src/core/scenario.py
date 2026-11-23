"""Layer 3: the template a Scenario describes (experiment planning v1).

A scenario is a pooled screen: n_units variants, each read out over n_bins bins. The template
is a ReplicatedCounts whose units are the variants and whose positions are the bins, holding the
expected counts without the effect, identical in every replicate. Every planning answer is
computed on it by the existing forecast, and `core.simulate` draws data from it.

Randomness (D-5): the per-unit depths are fixed lognormal quantiles. Only three assignments use
the seed, each from its own stream, so changing one knob never moves another (SC-07):
which units carry the feature (derive(seed, "scenario", "flags")), which unit gets which depth
("depths") and which unit sits in which group ("groups").
"""
from __future__ import annotations

import math

import numpy as np
from scipy import stats

from . import binning, folds, models, rng
from .types import (Feature, ReplicatedCounts, Replicate, Scenario, Unit, flagged_count)

COVARIATE = "bin"     # CATEGORICAL(n_bins): the bin index at every position
HYPOTHESIS = "flag"   # CATEGORICAL(n_bins): the bin index for a flagged unit, -1 for the others


def largest_remainder(raw: np.ndarray, totals: np.ndarray) -> np.ndarray:
    """Per row of `raw` (rows x columns, each row summing to totals[row] up to rounding), the
    integers summing exactly to totals[row]: the floors, plus one for the largest fractional
    parts, ties to the lower column."""
    raw = np.asarray(raw, dtype=np.float64)
    base = np.floor(raw)
    extra = np.asarray(totals, dtype=np.int64) - base.sum(axis=1).astype(np.int64)
    order = np.argsort(-(raw - base), axis=1, kind="stable")
    rank = np.empty_like(order)
    np.put_along_axis(rank, order, np.arange(raw.shape[1])[None, :], axis=1)
    return base.astype(np.int64) + (rank < extra[:, None])


def unit_ids(s: Scenario) -> tuple[str, ...]:
    """"u" + the index zero-padded to one width, so sorted ids are in index order."""
    width = len(str(s.n_units - 1))
    return tuple(f"u{k:0{width}d}" for k in range(s.n_units))


def unit_depths(s: Scenario) -> np.ndarray:
    """Reads per unit and library (int64, unit order): R = floor(reads_per_library + 0.5) split
    by largest remainder in proportion to the lognormal quantiles exp(depth_spread z_k),
    z_k = Phi^-1((k + 1/2) / n_units), ties to the lower k; unit perm[k] gets the k-th, perm a
    permutation from the "depths" stream."""
    total = math.floor(s.reads_per_library + 0.5)
    w = np.exp(s.depth_spread * stats.norm.ppf((np.arange(s.n_units) + 0.5) / s.n_units))
    quantiles = largest_remainder((total * w / w.sum())[None, :], np.array([total]))[0]
    out = np.empty(s.n_units, dtype=np.int64)
    out[rng.derive(s.seed, "scenario", "depths").permutation(s.n_units)] = quantiles
    return out


def flagged(s: Scenario) -> np.ndarray:
    """Per unit, whether it carries the feature: the first flagged_count units of a
    permutation from the "flags" stream."""
    out = np.zeros(s.n_units, dtype=bool)
    perm = rng.derive(s.seed, "scenario", "flags").permutation(s.n_units)
    out[perm[:flagged_count(s.n_units, s.prevalence)]] = True
    return out


def groups(s: Scenario) -> tuple[str, ...]:
    """Per unit, its group: the unit at perm[j] (a permutation from the "groups" stream) is in
    group j mod n_folds, so there are exactly n_folds groups (D-4), of sizes that differ by at
    most 1."""
    width = len(str(s.n_folds - 1))
    out = np.empty(s.n_units, dtype=np.int64)
    out[rng.derive(s.seed, "scenario", "groups").permutation(s.n_units)] = (
        np.arange(s.n_units) % s.n_folds)
    return tuple(f"g{g:0{width}d}" for g in out)


def bin_shares(s: Scenario) -> np.ndarray:
    """The read share per bin without the feature: the baseline, or uniform."""
    if s.baseline is None:
        return np.full(s.n_bins, 1.0 / s.n_bins)
    return np.asarray(s.baseline, dtype=np.float64)


def build(s: Scenario) -> ReplicatedCounts:
    """The template: units of length n_bins (anchor 0) in `groups(s)`; replicates R1 ..
    R{n_replicates}, all INDEPENDENT, holding the same counts (each unit's depth split over
    the bins by largest remainder of depth x q); covariate COVARIATE; hypothesis HYPOTHESIS.
    The provenance names the scenario, so different scenarios never give equal templates."""
    depths = unit_depths(s)
    counts = tuple(largest_remainder(depths[:, None] * bin_shares(s)[None, :], depths))
    bins = np.arange(s.n_bins)
    replicates = [Replicate(f"R{i + 1}", "INDEPENDENT", None) for i in range(s.n_replicates)]
    return ReplicatedCounts(
        replicates=replicates,
        units=[Unit(id=uid, group=g, length=s.n_bins, anchor=0)
               for uid, g in zip(unit_ids(s), groups(s), strict=True)],
        channels=("main",),
        counts={(r.id, "main"): counts for r in replicates},
        covariates={COVARIATE: Feature(kind="CATEGORICAL", values=tuple(bins for _ in counts),
                                       levels=s.n_bins)},
        hypotheses={HYPOTHESIS: Feature(kind="CATEGORICAL",
                                        values=tuple(bins if f else np.full(s.n_bins, -1)
                                                     for f in flagged(s)),
                                        levels=s.n_bins)},
        provenance={"source": "core.scenario", "scenario": s.content_hash})


def baseline_fit(template: ReplicatedCounts, q: np.ndarray) -> models.GLMFit:
    """The baseline GLM((COVARIATE,), []) at coefficients log q - mean(log q), whose profile is
    q in every unit, without running a Newton step (SC-11). Its view is every unit, all
    independent replicates pooled, at bin width 1."""
    model = models.GLM((COVARIATE,), [], prior_sd=1.0)
    ids = tuple(sorted(u.id for u in template.units))
    dm = model.design(template, ids)
    log_q = np.log(np.asarray(q, dtype=np.float64))
    beta = log_q - log_q.mean()               # the categorical block, levels 0 .. P - 1 in order
    view = folds.make_view(template, tuple(template.independent), ids,
                           binning.bin_map(template.units, 1), "main")
    info = {"iterations": 0, "converged": True, "value": math.nan, "reason": None}
    return models.GLMFit(model, beta, info, view, dm.blocks)


def trend(n_bins: int, delta: float) -> np.ndarray:
    """The plant of effect delta (D-3): a linear trend over the bins, summing to 0, rising by
    delta from the first bin to the last."""
    return delta * (np.arange(n_bins) - (n_bins - 1) / 2) / (n_bins - 1)

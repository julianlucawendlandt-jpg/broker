"""The cross-replicate gain of a pair feature, in nats per read.

The rest of the study asks: does a grouping of *units* predict their profiles better than one
pooled profile? `objectives.group_gain` answers that by fitting one distribution over bins per
group of units. A pair feature cannot be put in that form, because the group a bin belongs to
depends on the unit: gene *g* is in a complex with knockout *k1* and not with *k2*.

So the model is multiplicative on the pooled profile instead of a replacement for it. Writing
`p_g` for the pooled share of gene `g`, `F[k, g]` for the pair feature's level and `N_k` for the
reads of perturbation `k`:

    baseline       q0_k(g)  =  p_g / sum_g' p_g'
    candidate      q1_k(g)  =  p_g * t[F[k, g]] / sum_g' p_g' * t[F[k, g']]

One factor `t` per level, shared across every perturbation. The candidate says nothing new about
which genes are abundant - that is `p_g`, and it is held fixed - only that reads move towards or
away from the levels the feature marks. A feature that marks nothing gets `t = 1` everywhere and
the two models coincide, so the gain is zero by construction rather than by luck.

`t` is the maximum-likelihood estimate, reached by the fixed-point iteration below, and it is
fitted on one replicate half and scored on the other, both ways round, exactly as
`cross_rep_gain` does. The pseudocount, the pooled baseline and the units of the answer - nats per
read - are the same as everywhere else in the study, so a pair feature's gain can be read on the
same scale as a unit-level one.

What it cannot do is prove direction. A positive gain says the feature separates the response; it
does not say the knockout caused the measured gene to move rather than the two simply moving
together.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

#: The same pseudocount the framework's own objective uses, for the pooled profile.
PSEUDOCOUNT = 0.5

#: A level a pair feature does not apply to. Those (unit, bin) cells are left out of both models
#: and out of the read count, so a feature defined on part of the matrix is scored only there.
EXCLUDED = -1

#: Fixed-point steps for the level factors. The map is a ratio of sums and converges in a few
#: steps for the two-to-five level features used here; 64 is a ceiling, not a working count.
MAX_STEPS = 64
TOLERANCE = 1e-12


@dataclass(frozen=True)
class PairGain:
    """What one pair feature earned."""

    gain_per_read: float
    n_reads_scored: int
    n_cells_scored: int
    n_levels: int
    factors: tuple[float, ...]          # the fitted level factors, averaged over the directions
    cross_replicate: bool

    def as_dict(self) -> dict[str, object]:
        return {"gain_per_read": self.gain_per_read, "n_reads_scored": self.n_reads_scored,
                "n_cells_scored": self.n_cells_scored, "n_levels": self.n_levels,
                "factors": [round(f, 6) for f in self.factors],
                "cross_replicate": self.cross_replicate}


def pooled_shares(counts: np.ndarray, pseudocount: float = PSEUDOCOUNT) -> np.ndarray:
    """The pooled profile over bins, from one replicate's counts."""
    totals = counts.sum(axis=0) + pseudocount
    return totals / totals.sum()


def level_factors(reads: np.ndarray, shares: np.ndarray, labels: np.ndarray, n_levels: int,
                  depth: np.ndarray) -> np.ndarray:
    """The maximum-likelihood level factors `t`, by fixed point.

    Setting the derivative of the multinomial log-likelihood to zero gives

        t_l  =  (reads at level l)  /  sum_k ( N_k * m_k(l) / Z_k )

    with `m_k(l)` the baseline mass of level `l` within perturbation `k` and `Z_k` the candidate's
    normaliser, which itself depends on `t`. Starting from `t = 1` - the baseline - and iterating
    converges upwards from the model being tested against, so a feature that explains nothing
    stays at the baseline instead of drifting off it.
    """
    mass = _level_mass(shares, labels, n_levels)              # (n_units, n_levels)
    observed = _level_reads(reads, labels, n_levels)          # (n_levels,)
    factors = np.ones(n_levels)
    for _ in range(MAX_STEPS):
        normaliser = mass @ factors                           # Z_k
        normaliser = np.where(normaliser > 0, normaliser, 1.0)
        expected = (depth / normaliser) @ mass                # (n_levels,)
        update = np.where(expected > 0, observed / np.where(expected > 0, expected, 1.0), 1.0)
        if np.max(np.abs(update - factors)) < TOLERANCE:
            factors = update
            break
        factors = update
    return np.where(np.isfinite(factors) & (factors > 0), factors, 1.0)


def pair_gain(counts: np.ndarray, labels: np.ndarray, *,
              pseudocount: float = PSEUDOCOUNT) -> PairGain:
    """The gain of one pair feature over the pooled baseline, averaged over both directions.

    `counts` is `(n_parts, n_units, n_bins)` of raw reads and `labels` is `(n_units, n_bins)` of
    level indices, `EXCLUDED` for a cell the feature does not speak about.
    """
    counts = np.asarray(counts, dtype=np.float64)
    labels = np.asarray(labels)
    if counts.ndim != 3:
        raise ValueError(f"counts must be (n_parts, n_units, n_bins); got {counts.shape}")
    if labels.shape != counts.shape[1:]:
        raise ValueError(f"labels must be {counts.shape[1:]}; got {labels.shape}")
    kept = labels != EXCLUDED
    if not kept.any():
        return PairGain(float("nan"), 0, 0, 0, (), counts.shape[0] > 1)
    n_levels = int(labels[kept].max()) + 1
    if n_levels < 2:
        return PairGain(0.0, 0, int(kept.sum()), n_levels, (1.0,), counts.shape[0] > 1)
    safe = np.where(kept, labels, 0)
    gain = 0.0
    reads = 0.0
    collected: list[np.ndarray] = []
    n_parts = counts.shape[0]
    for train in range(n_parts):
        shares = pooled_shares(counts[train] * kept, pseudocount) * kept
        depth = (counts[train] * kept).sum(axis=1)
        factors = level_factors(counts[train] * kept, shares, safe, n_levels, depth)
        collected.append(factors)
        base = _normalise(shares)
        model = _normalise(shares * factors[safe] * kept)
        for test in range(n_parts):
            if test == train:
                continue
            held = counts[test] * kept
            gain += float((held * (_log(model) - _log(base))).sum())
            reads += float(held.sum())
    return PairGain(gain_per_read=gain / reads if reads else float("nan"),
                    n_reads_scored=int(reads), n_cells_scored=int(kept.sum()),
                    n_levels=n_levels,
                    factors=tuple(np.mean(collected, axis=0).tolist()),
                    cross_replicate=n_parts > 1)


def _level_mass(shares: np.ndarray, labels: np.ndarray, n_levels: int) -> np.ndarray:
    out = np.zeros((shares.shape[0], n_levels))
    for level in range(n_levels):
        out[:, level] = (shares * (labels == level)).sum(axis=1)
    return out


def _level_reads(reads: np.ndarray, labels: np.ndarray, n_levels: int) -> np.ndarray:
    out = np.zeros(n_levels)
    for level in range(n_levels):
        out[level] = (reads * (labels == level)).sum()
    return out


def _normalise(weights: np.ndarray) -> np.ndarray:
    totals = weights.sum(axis=1, keepdims=True)
    return np.divide(weights, np.where(totals > 0, totals, 1.0))


def _log(probabilities: np.ndarray) -> np.ndarray:
    return np.log(np.where(probabilities > 0, probabilities, 1.0))


# --- the sparse path ---------------------------------------------------------------------
#
# The dense `pair_gain` above is the reference. It is also wasteful: the ratio of the two models
# at cell (k, g) is `t[F[k, g]] / Z_k`, which depends on the cell only through its level, so the
# whole gain can be assembled from two small tables - the reads of each (unit, level) and the
# baseline mass of each (unit, level). Nothing needs to touch the 145 x 18,080 matrix once those
# exist, and for a feature that marks a handful of cells per unit they cost O(marked cells).
#
# That is what makes an exhaustive sweep affordable: 15,000 gene-set hypotheses at the dense cost
# would be hours, and at this cost they are seconds. `test_the_sparse_path_matches_the_dense_one`
# holds the two to exact agreement.


@dataclass(frozen=True)
class Baseline:
    """Everything about the counts that does not depend on which feature is being scored.

    `excluded` names bins that are dropped from the scoring of every feature - in this study, each
    unit's own knocked-out gene. Dropping is not the same as putting them at level 0. The
    knockdown of the target is the largest effect in the data, so a feature that marks most genes
    would leave the target almost alone in level 0 and be rewarded for the on-target effect
    appearing in its complement. Excluded bins are in neither level and contribute no reads, so
    they cannot be scored from either side.
    """

    shares: np.ndarray          # (n_parts, n_bins) pooled profile per part
    unit_reads: np.ndarray      # (n_parts, n_units) reads of the kept bins
    kept_mass: np.ndarray       # (n_parts, n_units) baseline mass of the kept bins
    counts: np.ndarray          # (n_parts, n_units, n_bins)

    @property
    def n_parts(self) -> int:
        return int(self.counts.shape[0])

    @property
    def n_units(self) -> int:
        return int(self.counts.shape[1])

    @classmethod
    def of(cls, counts: np.ndarray, pseudocount: float = PSEUDOCOUNT,
           excluded: Sequence[np.ndarray] | None = None) -> Baseline:
        counts = np.asarray(counts, dtype=np.float64)
        if excluded is not None and len(excluded) != counts.shape[1]:
            raise ValueError(f"excluded must hold {counts.shape[1]} index arrays; "
                             f"got {len(excluded)}")
        # The pooled profile is taken from the counts with the excluded cells removed, matching
        # `pair_gain`. Leaving them in would let the on-target knockdown shape the very baseline
        # the knockdown is being measured against.
        masked = counts
        if excluded is not None:
            masked = counts.copy()
            for unit, rows in enumerate(excluded):
                if len(rows):
                    masked[:, unit, rows] = 0.0
        shares = np.stack([pooled_shares(part, pseudocount) for part in masked])
        reads = masked.sum(axis=2)
        mass = np.ones(reads.shape)
        if excluded is not None:
            for part in range(counts.shape[0]):
                for unit, rows in enumerate(excluded):
                    if len(rows):
                        mass[part, unit] -= shares[part][rows].sum()
        return cls(shares=shares, unit_reads=reads, kept_mass=np.maximum(mass, 1e-12),
                   counts=masked)


def directions_of(n_parts: int, held_out: str = "both") -> tuple[tuple[int, int], ...]:
    """The (fit, score) replicate pairs a feature should be judged on.

    `both` averages every ordered pair, which is right for a feature that has seen neither half:
    annotation, genome position, control-cell co-expression. A feature *derived* from one half
    has to be scored on the other only, or the half that produced it would be marking its own
    homework. `a_to_b` fits on part 0 and scores on part 1.
    """
    if held_out == "a_to_b":
        return ((0, 1),) if n_parts > 1 else ()
    return tuple((train, test) for train in range(n_parts) for test in range(n_parts)
                 if train != test)


def marked_gain(base: Baseline, marked: Sequence[np.ndarray],
                held_out: str = "both") -> PairGain:
    """The gain of a binary pair feature, given the bins it marks in each unit.

    `marked[k]` holds the bin indices the feature marks for unit `k`; everything else is level 0.
    The arithmetic is the same as `pair_gain`'s and the two agree exactly.
    """
    n_parts, n_units = base.n_parts, base.n_units
    if len(marked) != n_units:
        raise ValueError(f"marked must hold {n_units} index arrays; got {len(marked)}")
    mass = np.zeros((n_parts, n_units))
    reads = np.zeros((n_parts, n_units))
    for part in range(n_parts):
        for unit, rows in enumerate(marked):
            if len(rows):
                mass[part, unit] = base.shares[part][rows].sum()
                reads[part, unit] = base.counts[part, unit][rows].sum()
    if not reads.any() and not mass.any():
        return PairGain(0.0, 0, 0, 1, (1.0,), n_parts > 1)
    gain = 0.0
    scored = 0.0
    collected = []
    pairs = directions_of(n_parts, held_out)
    if not pairs:
        return PairGain(float("nan"), 0, 0, 2, (), n_parts > 1)
    for train in sorted({train for train, _ in pairs}):
        factors = _two_level_factors(mass[train], reads[train], base.unit_reads[train],
                                     base.kept_mass[train])
        collected.append(factors)
        normaliser = mass[train] * factors[1] + (base.kept_mass[train] - mass[train]) * factors[0]
        normaliser = np.where(normaliser > 0, normaliser, 1.0) / base.kept_mass[train]
        for fit, test in pairs:
            if fit != train:
                continue
            inside = reads[test]
            outside = base.unit_reads[test] - inside
            gain += float((inside * np.log(max(factors[1], 1e-300))
                           + outside * np.log(max(factors[0], 1e-300))
                           - base.unit_reads[test] * np.log(normaliser)).sum())
            scored += float(base.unit_reads[test].sum())
    n_cells = int(sum(len(rows) for rows in marked))
    return PairGain(gain_per_read=gain / scored if scored else float("nan"),
                    n_reads_scored=int(scored), n_cells_scored=n_cells, n_levels=2,
                    factors=tuple(np.mean(collected, axis=0).tolist()),
                    cross_replicate=n_parts > 1)


def _two_level_factors(mass: np.ndarray, inside: np.ndarray, totals: np.ndarray,
                       kept: np.ndarray) -> np.ndarray:
    """The fixed point of `level_factors` for a binary feature, on the aggregates alone."""
    observed = np.array([float((totals - inside).sum()), float(inside.sum())])
    stacked = np.stack([kept - mass, mass], axis=1)
    factors = np.ones(2)
    for _ in range(MAX_STEPS):
        normaliser = stacked @ factors
        normaliser = np.where(normaliser > 0, normaliser, 1.0)
        expected = (totals / normaliser) @ stacked
        update = np.where(expected > 0, observed / np.where(expected > 0, expected, 1.0), 1.0)
        if np.max(np.abs(update - factors)) < TOLERANCE:
            factors = update
            break
        factors = update
    return np.where(np.isfinite(factors) & (factors > 0), factors, 1.0)

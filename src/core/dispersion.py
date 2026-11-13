"""Layer 2: replicate dispersion beta (Dirichlet-multinomial concentration) from independent
replicates, by a moment estimator.

For one unit and two independent replicates with profiles x = y / n:
  S = sum_i (x1_i - x2_i)^2   and   Q = sum_i x1_i x2_i.
Under q ~ Dirichlet(beta p), y ~ Multinomial(n, q):
  E[S] = (1 - sum p^2) (phi(n1)/n1 + phi(n2)/n2),  phi(n) = (n + beta) / (1 + beta),
and E[Q] = sum p^2 exactly (the replicates are independent), so no plug-in profile is needed.
With a = 1 / (1 + beta), phi(n)/n = 1/n + a (n - 1)/n, so the summed moment equation
  sum S = sum (1 - Q) (phi(n1)/n1 + phi(n2)/n2)
is linear in a and beta-hat has a closed form. Its only bias is from the non-linear map
a -> beta, of order 1/U. See docs/SPEC_CHANGES.md (SC-05).
"""
from __future__ import annotations

import itertools
import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from . import numerics, rng
from .binning import bin_counts
from .folds import unit_totals
from .types import (BinMap, Dispersion, PseudoReplicate, ReplicatedCounts, TooFewReplicates)

BETA_LO = 1e-2      # beta-hat is clamped from below: a >= 1 (beta <= 0) is outside the model


@dataclass(frozen=True, eq=False)
class PairCounts:
    unit: str
    replicate_a: str
    replicate_b: str
    y1: np.ndarray
    y2: np.ndarray


@dataclass(frozen=True)
class PairStat:
    S: float
    Q: float
    n1: int
    n2: int


def collect_pairs(ds: ReplicatedCounts, bin_map: BinMap, min_total: int,
                  replicates: Sequence[str] | None = None,
                  channel: str = "main") -> list[PairCounts]:
    """Binned counts of every unordered pair of independent replicates, for every unit whose
    totals in both are >= min_total (and > 0)."""
    kinds = {r.id: r.kind for r in ds.replicates}
    reps = tuple(replicates) if replicates is not None else ds.independent
    pseudo = [r for r in reps if kinds.get(r) == "PSEUDO"]
    if pseudo:
        raise PseudoReplicate(f"pseudo replicates cannot be paired: {pseudo}")
    if len(reps) < 2:
        raise TooFewReplicates(f"{len(reps)} independent replicate(s); dispersion needs two")
    totals = {r: unit_totals(ds, r, channel) for r in reps}
    floor = max(min_total, 1)
    out = []
    for a, b in itertools.combinations(reps, 2):
        ya, yb = ds.counts[(a, channel)], ds.counts[(b, channel)]
        for k, u in enumerate(ds.units):
            if totals[a][u.id] >= floor and totals[b][u.id] >= floor:
                n = bin_map.n_bins(u.id)
                out.append(PairCounts(u.id, a, b, bin_counts(ya[k], bin_map.bin_of[u.id], n),
                                      bin_counts(yb[k], bin_map.bin_of[u.id], n)))
    return out


def pair_statistic(y1: np.ndarray, y2: np.ndarray) -> PairStat:
    """x = y / n; S = sum (x1 - x2)^2; Q = sum x1 x2."""
    y1, y2 = np.asarray(y1, dtype=np.float64), np.asarray(y2, dtype=np.float64)
    n1, n2 = y1.sum(), y2.sum()
    x1, x2 = y1 / n1, y2 / n2
    return PairStat(S=float(np.sum((x1 - x2) ** 2)), Q=float(np.sum(x1 * x2)),
                    n1=int(n1), n2=int(n2))


def _moments(pairs: Sequence[PairCounts]) -> np.ndarray:
    """Per pair (S, A, B) with E[S] = A + a B, a = 1/(1 + beta):
    A = (1 - Q)(1/n1 + 1/n2), B = (1 - Q)((n1 - 1)/n1 + (n2 - 1)/n2)."""
    out = np.empty((len(pairs), 3))
    for i, pc in enumerate(pairs):
        s = pair_statistic(pc.y1, pc.y2)
        rest = 1.0 - s.Q
        out[i] = (s.S, rest * (1 / s.n1 + 1 / s.n2),
                  rest * ((s.n1 - 1) / s.n1 + (s.n2 - 1) / s.n2))
    return out


def observed_ratio(pairs: Sequence[PairCounts]) -> float:
    """sum S / sum (1 - Q)(1/n1 + 1/n2): about 1 for multinomial data, larger when
    overdispersed (0 for identical replicates)."""
    m = _moments(pairs)
    return float(m[:, 0].sum() / m[:, 1].sum())


def model_ratio(beta: float, pairs: Sequence[PairCounts]) -> float:
    """The expected ratio at concentration beta: sum (1 - Q)(phi(n1)/n1 + phi(n2)/n2) /
    sum (1 - Q)(1/n1 + 1/n2); 1 at beta = inf, decreasing in beta."""
    m = _moments(pairs)
    a = 0.0 if math.isinf(beta) else 1.0 / (1.0 + beta)
    return float((m[:, 1].sum() + a * m[:, 2].sum()) / m[:, 1].sum())


def _solve(weights: np.ndarray, m: np.ndarray) -> np.ndarray:
    """beta-hat for each row of weights (pair multiplicities) on the moments m."""
    S, A, B = (weights @ m).T
    with np.errstate(divide="ignore", invalid="ignore"):
        a = (S - A) / B
        beta = np.where(a >= 1.0, BETA_LO, np.maximum(1.0 / a - 1.0, BETA_LO))
    return np.where((S <= A) | ~(B > 0), math.inf, beta)


def solve_beta(pairs: Sequence[PairCounts]) -> float:
    """beta-hat: inf if observed_ratio <= 1 (= model_ratio(inf)); otherwise the beta with
    observed_ratio = model_ratio(beta), in closed form, clamped below at 1e-2."""
    return float(_solve(np.ones((1, len(pairs))), _moments(pairs))[0])


def _unit_weights(pairs: Sequence[PairCounts], seed: int, n_boot: int) -> np.ndarray:
    """(n_boot, n_pairs) multiplicities from resampling units (a unit's pairs move together)."""
    units = sorted({p.unit for p in pairs})
    index = {u: i for i, u in enumerate(units)}
    pair_unit = np.array([index[p.unit] for p in pairs])
    draws = rng.derive(seed, "dispersion_bootstrap").integers(0, len(units),
                                                              size=(n_boot, len(units)))
    counts = np.stack([np.bincount(d, minlength=len(units)) for d in draws]) if n_boot else \
        np.zeros((0, len(units)))
    return counts[:, pair_unit].astype(np.float64)


def interval(pairs: Sequence[PairCounts], seed: int, n_boot: int) -> tuple[float, float]:
    """95 % percentile bootstrap interval of beta-hat over units (degenerate if n_boot = 0)."""
    if n_boot == 0:
        b = solve_beta(pairs)
        return (b, b)
    return numerics.percentile_interval(_solve(_unit_weights(pairs, seed, n_boot),
                                               _moments(pairs)))


def estimate(ds: ReplicatedCounts, bin_map: BinMap, min_total: int, n_boot: int,
             seed: int) -> Dispersion:
    """Dispersion {beta, ci, multinomial_compatible = (ci upper = inf), pairs_used}."""
    pairs = collect_pairs(ds, bin_map, min_total)
    if not pairs:
        raise TooFewReplicates("no unit reaches min_total in two independent replicates")
    lo, hi = interval(pairs, seed, n_boot)
    return Dispersion(beta=solve_beta(pairs), ci=(lo, hi),
                      multinomial_compatible=bool(math.isinf(hi)), pairs_used=len(pairs))

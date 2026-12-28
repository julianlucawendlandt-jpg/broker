"""Two-stage nulls, p-values, and Benjamini-Hochberg over a generated candidate set.

Fifty draws cannot resolve a p-value past about 1 in 51. That is tolerable for 1,675 hypotheses
and useless for tens of thousands, so every relation is screened at 50 draws and only what clears
the screen is confirmed at 1,000. **Only stage-two numbers are reportable.**

The screen is: the gain exceeds the 95th percentile of both nulls. Under a pure null each null
is cleared with probability about 0.05, so if the two were independent roughly 0.25 % of a
generated set would enter stage two; they are not independent, so the realised rate is reported
rather than assumed. (The brief's figure of "about 2 %" matches no criterion used here; the
criterion and its own null rate are stated instead, and `expected_by_chance` is computed from the
criterion actually applied.)

A relation must beat **both** nulls, so its reportable p-value is the larger of the two. Relations
that never reached stage two carry p = 1, which keeps the Benjamini-Hochberg denominator equal to
the whole generated set instead of quietly shrinking it to the survivors.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class NullDraws:
    """What permuting a relation earns, and how its real gain sits against that."""

    median: float
    p95: float
    maximum: float
    draws: int
    at_least: int          # draws reaching the observed gain

    @property
    def p_value(self) -> float:
        """(1 + draws at least as large) / (1 + B): never zero, which is what a finite null can
        honestly claim."""
        if self.draws <= 0:
            return 1.0
        return (1.0 + self.at_least) / (1.0 + self.draws)

    def ratio(self, gain: float) -> float:
        return gain / self.median if self.median > 0 else float("nan")

    @classmethod
    def of(cls, draws: Sequence[float], gain: float) -> NullDraws:
        values = np.asarray([v for v in draws if np.isfinite(v)], dtype=np.float64)
        if not len(values):
            return cls(float("nan"), float("nan"), float("nan"), 0, 0)
        return cls(median=float(np.median(values)), p95=float(np.quantile(values, 0.95)),
                   maximum=float(values.max()), draws=len(values),
                   at_least=int((values >= gain).sum()))

    @classmethod
    def empty(cls) -> NullDraws:
        return cls(float("nan"), float("nan"), float("nan"), 0, 0)


@dataclass(frozen=True)
class Verdict:
    """A relation's standing after both stages."""

    screened: bool
    confirmed: bool
    p_value: float
    q_value: float
    reason: str = ""


def clears(gain: float, pairing: NullDraws, genes: NullDraws) -> bool:
    """The screen: above the 95th percentile of both nulls."""
    if not np.isfinite(gain) or pairing.draws == 0 or genes.draws == 0:
        return False
    return gain > pairing.p95 and gain > genes.p95


def reportable(pairing: NullDraws, genes: NullDraws) -> float:
    """The p-value to report: the larger of the two, since both must be beaten."""
    return max(pairing.p_value, genes.p_value)


def benjamini_hochberg(p_values: Sequence[float], q: float = 0.05) -> np.ndarray:
    """Which hypotheses survive BH at `q`, over the whole set given.

    Standard step-up: sort, compare p_(i) against i*q/m, and reject everything up to the largest
    index that passes. `m` is the length of what is handed in, which must be the full generated
    set and not only the screened part.
    """
    values = np.asarray(p_values, dtype=np.float64)
    m = len(values)
    out = np.zeros(m, dtype=bool)
    if m == 0:
        return out
    order = np.argsort(values, kind="stable")
    ranked = values[order]
    thresholds = (np.arange(1, m + 1) * q) / m
    passing = np.flatnonzero(ranked <= thresholds)
    if len(passing):
        out[order[: int(passing[-1]) + 1]] = True
    return out


def q_values(p_values: Sequence[float]) -> np.ndarray:
    """BH-adjusted p-values, monotone from the largest down."""
    values = np.asarray(p_values, dtype=np.float64)
    m = len(values)
    if m == 0:
        return values
    order = np.argsort(values, kind="stable")
    ranked = values[order]
    adjusted = np.minimum.accumulate((ranked * m / np.arange(1, m + 1))[::-1])[::-1]
    out = np.empty(m)
    out[order] = np.minimum(adjusted, 1.0)
    return out


def expected_by_chance(n_generated: int, alpha: float) -> float:
    """How many of `n_generated` would pass at `alpha` if nothing were real."""
    return float(n_generated) * float(alpha)

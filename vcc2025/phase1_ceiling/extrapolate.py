"""The half-size correction: from a split-half measurement to the ceiling at full depth.

A split-half uses `n_p / 2` cells a side, but a real evaluation's truth uses all `n_p`. The raw
split-half score therefore *underestimates* the ceiling, and the correction is the point of the
subsample ladder: measure the metric as a function of per-side cell count, fit a saturating
curve, and evaluate it at `m = n_p`.

Two curves, because the three metrics do not have the same shape:

* **DES and PDS** rise towards a ceiling from zero and take the spec's `f(m) = a m / (m + c)`.
  Both are bounded, higher-is-better reliability-like quantities — the same two the official
  scorer lists in its own `SB_METRICS` — so the Spearman-Brown prediction `2r / (1 + r)` is a
  valid cross-check on the fit, and the two are reported side by side. They should agree; where
  they do not, the disagreement is the finding.
* **MAE** falls towards a floor and has no zero at `m = 0`, so it takes `f(m) = a + b / (m + c)`
  instead. It is not a reliability coefficient, so the curve is fitted but *no* reliability-style
  correction is applied to it, and no Spearman-Brown value is reported.

A poor fit invalidates the extrapolation for that perturbation. It is then flagged — the row
carries `fit_valid = false` with the reason, and the ceiling reported for it is the measured
half-size value, not the extrapolated one. Silently reporting an extrapolation off a curve that
does not describe the data is the failure this guard exists to prevent.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from vcclib.scorer import metric as metric_of
from vcclib.stats import CurveFit, fit_decaying, fit_saturating, spearman_brown

#: The metrics for which Spearman-Brown is a meaningful cross-check: bounded, higher-is-better
#: reliability-like quantities. This is the official scorer's own `SB_METRICS` restricted to the
#: three challenge metrics, so the cross-check and the scorer's own ceiling agree on scope.
RELIABILITY_METRICS = frozenset({"overlap_at_N", "discrimination_score_l1"})


@dataclass(frozen=True)
class Extrapolation:
    """One perturbation's ceiling for one metric, and everything needed to doubt it."""

    perturbation: str
    metric: str
    n_cells: int
    rungs: tuple[int, ...]
    measured: tuple[float, ...]
    half_value: float
    fit: CurveFit
    extrapolated: float
    spearman_brown: float
    n80: float

    def at_rung(self, wanted: int) -> tuple[int, float]:
        """The measured value at `wanted` cells per side, or at the nearest rung measured.

        Returns the rung actually used alongside the value, because the measurability test is
        only like-for-like if both sides came from the same number of cells, and a reader has
        to be able to check that rather than take it on trust.
        """
        if not self.rungs:
            return 0, math.nan
        index = int(np.argmin(np.abs(np.asarray(self.rungs) - int(wanted))))
        return int(self.rungs[index]), float(self.measured[index])

    @property
    def saturated(self) -> bool:
        """Whether the half-size value has already reached the metric's attainable bound."""
        return metric_of(self.metric).is_saturated(self.half_value)

    @property
    def ceiling(self) -> float:
        """The value to report, from whichever basis `basis` names.

        Clamped to the metric's attainable bound in every case. A saturating curve fitted to
        values near a bound will happily predict past it — the smoke run produced PDS ceilings
        of 1.03 — and a ceiling outside the metric's range is not a measurement of anything.
        """
        bound = metric_of(self.metric)
        if self.saturated:
            return bound.clamp(self.half_value)
        return bound.clamp(self.extrapolated if self.fit.valid else self.half_value)

    @property
    def basis(self) -> str:
        """Where the reported ceiling came from, so no reader has to infer it.

        `saturated` is a real and common outcome, not a failure: for most perturbations the
        split-half PDS is exactly 1.0, which says the measurement is already as good as the
        metric can express and there is nothing left to extrapolate into.
        """
        if self.saturated:
            return "saturated"
        return "extrapolated" if self.fit.valid else "half_size"

    def as_dict(self) -> dict[str, object]:
        return {"metric": self.metric, "n_cells": self.n_cells,
                "n_rungs": len(self.rungs), "top_rung": self.rungs[-1] if self.rungs else 0,
                "half_value": self.half_value, "ceiling": self.ceiling,
                "ceiling_basis": self.basis, "extrapolated": self.extrapolated,
                "spearman_brown": self.spearman_brown, "n80": self.n80,
                "saturated": self.saturated, **self.fit.as_dict()}


def fit_ladder(perturbation: str, metric_key: str, n_cells: int,
               by_rung: Mapping[int, float]) -> Extrapolation:
    """Fit one perturbation's ladder for one metric and evaluate it at `m = n_cells`.

    `by_rung` maps per-side cell count to the metric's value there — in practice the median
    over replicates, so a single unlucky split does not set the curve.
    """
    rungs = tuple(sorted(int(m) for m in by_rung))
    values = tuple(float(by_rung[m]) for m in rungs)
    half = values[-1] if values else math.nan
    rising = metric_of(metric_key).higher_is_better
    fit = (fit_saturating(rungs, values) if rising else fit_decaying(rungs, values))
    extrapolated = float(fit.predict(float(n_cells))) if fit.valid else math.nan
    reliability = (spearman_brown(half) if metric_key in RELIABILITY_METRICS else math.nan)
    return Extrapolation(perturbation=perturbation, metric=metric_key, n_cells=int(n_cells),
                         rungs=rungs, measured=values, half_value=half, fit=fit,
                         extrapolated=extrapolated, spearman_brown=reliability,
                         n80=fit.n80(rungs))


def agreement(extrapolations: Sequence[Extrapolation]) -> dict[str, float]:
    """How far the curve fit and the Spearman-Brown prediction disagree, per metric.

    The two are different estimators of the same thing for the reliability metrics, so their
    disagreement bounds how much of the ceiling is an artefact of the extrapolation. Reported
    as the median and the 90th percentile of the absolute difference, in metric units.
    """
    out: dict[str, float] = {}
    for key in sorted({e.metric for e in extrapolations} & RELIABILITY_METRICS):
        pairs = [(e.extrapolated, e.spearman_brown) for e in extrapolations
                 if e.metric == key and e.fit.valid]
        differences = np.array([abs(a - b) for a, b in pairs
                               if math.isfinite(a) and math.isfinite(b)], dtype=np.float64)
        if len(differences) == 0:
            out[f"{key}_median_abs_difference"] = math.nan
            out[f"{key}_p90_abs_difference"] = math.nan
            continue
        out[f"{key}_median_abs_difference"] = float(np.median(differences))
        out[f"{key}_p90_abs_difference"] = float(np.quantile(differences, 0.9))
        out[f"{key}_n_compared"] = float(len(differences))
    return out


def calibration_slope(predicted: Sequence[float], observed: Sequence[float]) -> dict[str, float]:
    """The slope of observed on predicted through the origin, and its spread.

    Gate G3 requires this slope to fall between 0.9 and 1.1: outside that range the half-size
    correction is not trustworthy and the ceilings must be reported at half size with the
    limitation stated. Through the origin because a ceiling of zero must predict a ceiling of
    zero; an intercept would let a systematic offset hide inside it.
    """
    x = np.asarray(predicted, dtype=np.float64)
    y = np.asarray(observed, dtype=np.float64)
    keep = np.isfinite(x) & np.isfinite(y)
    x, y = x[keep], y[keep]
    if len(x) < 2 or not np.any(x != 0):
        return {"slope": math.nan, "n": float(len(x)), "rmse": math.nan,
                "median_ratio": math.nan}
    slope = float(np.sum(x * y) / np.sum(x * x))
    ratios = y[x != 0] / x[x != 0]
    return {"slope": slope, "n": float(len(x)),
            "rmse": float(np.sqrt(np.mean((y - slope * x) ** 2))),
            "median_ratio": float(np.median(ratios))}

"""G3 — extrapolation calibration: is the half-size correction trustworthy?

For the perturbations with the largest cell counts, the ceiling is computed at full `m`
directly, and then compared against the value extrapolated from a ladder fitted on the small
rungs only. The gate reports predicted against observed with a calibration slope, and requires
that slope to fall between 0.9 and 1.1.

Outside that range the half-size correction is not trustworthy, and the ceilings must be
reported at half size with the limitation stated. That is a reporting decision, not a crash, so
this gate returns a verdict and the numbers behind it; `gates.run` writes both and sets the
exit status.

The two fits differ only in which rungs they see, so nothing else can explain a divergence: the
same replicates, the same splits, the same scorer calls.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from phase1_ceiling.extrapolate import calibration_slope, fit_ladder

#: The slope must lie inside this band for the correction to be reported as trustworthy.
SLOPE_BAND = (0.9, 1.1)

#: Rungs above this are withheld from the "small m only" fit whose prediction is tested.
DEFAULT_SMALL_M = 100


@dataclass(frozen=True)
class Comparison:
    """One perturbation and metric: what a small-rung fit predicted, and what was measured."""

    perturbation: str
    metric: str
    n_cells: int
    at_rung: int
    predicted: float
    observed: float

    def as_row(self) -> dict[str, object]:
        return {"target_gene": self.perturbation, "metric": self.metric,
                "n_cells": self.n_cells, "at_rung": self.at_rung,
                "predicted": self.predicted, "observed": self.observed,
                "ratio": (self.observed / self.predicted if self.predicted else math.nan)}


def compare(ladders: Mapping[tuple[str, str], Mapping[int, float]],
            cell_counts: Mapping[str, int], small_m: int = DEFAULT_SMALL_M,
            min_rungs: int = 3) -> list[Comparison]:
    """Fit each ladder on its rungs up to `small_m` and predict the top rung actually measured.

    A ladder needs at least `min_rungs` small rungs to be fitted and at least one rung above
    `small_m` to be tested against; the rest are skipped rather than compared on a fit that
    saw everything.
    """
    out: list[Comparison] = []
    for (name, metric), by_rung in sorted(ladders.items()):
        small = {m: v for m, v in by_rung.items() if m <= small_m}
        large = {m: v for m, v in by_rung.items() if m > small_m}
        if len(small) < min_rungs or not large:
            continue
        top = max(large)
        fit = fit_ladder(name, metric, cell_counts.get(name, top), small)
        if not fit.fit.valid:
            continue
        out.append(Comparison(perturbation=name, metric=metric,
                              n_cells=cell_counts.get(name, top), at_rung=top,
                              predicted=float(fit.fit.predict(float(top))),
                              observed=float(by_rung[top])))
    return out


def verdict(comparisons: Sequence[Comparison]) -> dict[str, object]:
    """The calibration slope per metric and whether each falls inside the band."""
    metrics: dict[str, object] = {}
    failing: list[str] = []
    for metric in sorted({c.metric for c in comparisons}):
        subset = [c for c in comparisons if c.metric == metric]
        statistics = calibration_slope([c.predicted for c in subset],
                                       [c.observed for c in subset])
        inside = (math.isfinite(statistics["slope"])
                  and SLOPE_BAND[0] <= statistics["slope"] <= SLOPE_BAND[1])
        if not inside:
            failing.append(metric)
        metrics[metric] = {**statistics, "passes": inside, "band": list(SLOPE_BAND)}
    return {"passes": bool(metrics) and not failing, "failing_metrics": failing,
            "metrics": metrics,
            "reason": ("" if not failing else
                       f"the calibration slope of {', '.join(failing)} falls outside "
                       f"{SLOPE_BAND}; report the ceilings at half size and state the "
                       "limitation")}

"""G2 — null calibration: does the measurability test reject at its nominal rate?

The same construction as G1, with zero injected effect: control cells only, partitioned into
synthetic perturbations, nothing planted. Phase 1 runs unchanged. The measurable rate must then
equal 0.05 within binomial error.

If it exceeds that, the split or the null is confounded, and the most likely cause is a
stratification variable left out of the split assignment — a variable that differs between the
two halves adds a real difference the metric picks up, and the test reads that difference as
signal. The gate therefore reports not just the rate but the Wilson interval around it, so a
run cannot pass by having too few synthetic perturbations to notice.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from core.power import wilson

#: The nominal rate. A gate passes when this lies inside the measured Wilson interval.
NOMINAL_RATE = 0.05


@dataclass(frozen=True)
class Calibration:
    """The measured rejection rate of one metric, against the nominal 0.05."""

    metric: str
    rejected: int
    total: int
    ci_lo: float
    ci_hi: float

    @property
    def rate(self) -> float:
        return self.rejected / self.total if self.total else float("nan")

    @property
    def passes(self) -> bool:
        """Whether the nominal rate lies inside the measured interval."""
        return self.ci_lo <= NOMINAL_RATE <= self.ci_hi

    def as_dict(self) -> dict[str, object]:
        return {"metric": self.metric, "rejected": self.rejected, "total": self.total,
                "rate": self.rate, "ci_lo": self.ci_lo, "ci_hi": self.ci_hi,
                "nominal": NOMINAL_RATE, "passes": self.passes,
                "verdict": ("the test rejects at its nominal rate" if self.passes else
                            "the test rejects too often: the split or the null is confounded, "
                            "most likely by a stratification variable omitted from the split")}


def calibration(rows: Sequence[Mapping[str, str]]) -> list[Calibration]:
    """The rejection rate per metric, from a Phase 1 summary run on planted-null data."""
    by_metric: dict[str, list[bool]] = {}
    for row in rows:
        by_metric.setdefault(row["metric"], []).append(row["measurable"] == "true")
    out = []
    for metric, flags in sorted(by_metric.items()):
        rejected, total = int(sum(flags)), len(flags)
        lo, hi = wilson(rejected, total)
        out.append(Calibration(metric=metric, rejected=rejected, total=total, ci_lo=lo,
                               ci_hi=hi))
    return out


def verdict(calibrations: Sequence[Calibration]) -> dict[str, object]:
    """The gate's overall verdict: every metric must calibrate."""
    failing = [c.metric for c in calibrations if not c.passes]
    return {"passes": not failing and bool(calibrations), "failing_metrics": failing,
            "metrics": [c.as_dict() for c in calibrations],
            "reason": ("" if not failing else
                       f"{', '.join(failing)} reject at a rate whose interval excludes "
                       f"{NOMINAL_RATE}")}

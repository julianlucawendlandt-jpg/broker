"""From raw arena rows to the per-perturbation ceiling, its null, and the measurability gate.

Three steps, in order:

1. **Aggregate.** Per (perturbation, metric, rung), the median over replicates with the 5th and
   95th percentiles. The median rather than the mean, because one unlucky split should not set
   a ceiling.
2. **Correct.** Fit the ladder and evaluate it at `m = n_p` (`extrapolate`).
3. **Test.** A perturbation is *measurable* when its observed median ceiling beats the 95th
   percentile of its own matched null, with Benjamini-Hochberg control at q = 0.05 across all
   perturbations. The null median is kept separately, because it is the floor Phase 3
   normalises against.

Everything here is oriented so that larger is better. MAE is the one challenge metric where a
smaller value is better, and rather than branching on it in five places, its values are
multiplied by the metric's sign once, here, and the one rule — "the observed value exceeds the
null's 95th percentile" — then holds for all three. Reported values are put back in the
metric's own units before they are written.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from core.nulls import p_value
from core.power import threshold, wilson

from vcclib.index import CellIndex
from vcclib.scorer import METRIC_KEYS
from vcclib.scorer import metric as metric_of
from vcclib.stats import benjamini_hochberg, percentile_interval

from .extrapolate import Extrapolation, fit_ladder

#: Columns of `ceiling_summary.tsv`: one row per (perturbation, metric).
SUMMARY_COLUMNS = (
    "target_gene", "metric", "n_cells", "n_guides", "n_batches", "median_total_umi",
    "knockdown_log2_fold_change", "n_replicates", "n_rungs", "top_rung", "half_value",
    "ceiling", "ceiling_basis", "saturated", "ceiling_ci_lo", "ceiling_ci_hi", "extrapolated",
    "spearman_brown", "fit_kind", "fit_asymptote", "fit_rmse", "fit_max_residual",
    "fit_points", "fit_valid", "fit_reason", "n80", "null_median", "null_p95", "null_draws",
    "p_value", "q_value", "tested_at_rung", "tested_value", "measurable",
    "guide_split_half_value", "guide_variance_component")

#: The false discovery rate the measurability gate is controlled at.
Q_THRESHOLD = 0.05


@dataclass(frozen=True)
class Aggregated:
    """One (perturbation, metric, rung): the median over replicates and its spread."""

    perturbation: str
    metric: str
    m: int
    median: float
    lo: float
    hi: float
    n_replicates: int


def aggregate(rows: Sequence[Mapping[str, str]]) -> list[Aggregated]:
    """Group raw arena rows by (perturbation, metric, rung) and summarise over replicates."""
    from vcclib.tables import parse_float

    buckets: dict[tuple[str, str, int], list[float]] = {}
    for row in rows:
        key = (row["target_gene"], row["metric"], int(row["m"]))
        buckets.setdefault(key, []).append(parse_float(row["value"]))
    out: list[Aggregated] = []
    for (name, metric, m), values in buckets.items():
        array = np.asarray(values, dtype=np.float64)
        finite = array[np.isfinite(array)]
        lo, hi = percentile_interval(finite, level=0.90) if len(finite) else (math.nan,
                                                                             math.nan)
        out.append(Aggregated(perturbation=name, metric=metric, m=m,
                              median=float(np.median(finite)) if len(finite) else math.nan,
                              lo=lo, hi=hi, n_replicates=len(finite)))
    return sorted(out, key=lambda a: (a.perturbation, a.metric, a.m))


def ladders(aggregated: Sequence[Aggregated]) -> dict[tuple[str, str], dict[int, float]]:
    """{(perturbation, metric): {rung: median value}} — the input to the curve fits."""
    out: dict[tuple[str, str], dict[int, float]] = {}
    for item in aggregated:
        if math.isfinite(item.median):
            out.setdefault((item.perturbation, item.metric), {})[item.m] = item.median
    return out


def null_summary(rows: Sequence[Mapping[str, str]]) -> dict[tuple[str, str], np.ndarray]:
    """{(perturbation, metric): the null draws}, oriented so larger is better."""
    from vcclib.tables import parse_float

    buckets: dict[tuple[str, str], list[float]] = {}
    for row in rows:
        key = (row["target_gene"], row["metric"])
        buckets.setdefault(key, []).append(parse_float(row["value"]))
    return {key: np.asarray(values, dtype=np.float64) for key, values in buckets.items()}


@dataclass(frozen=True)
class Verdict:
    """One perturbation's measurability for one metric."""

    perturbation: str
    metric: str
    observed: float
    null_median: float
    null_p95: float
    p_value: float
    n_draws: int
    tested_at_rung: int = 0

    def row(self, q_value: float) -> dict[str, object]:
        """The verdict's share of a summary row, back in the metric's own units."""
        sign = metric_of(self.metric).sign
        return {"null_median": sign * self.null_median, "null_p95": sign * self.null_p95,
                "null_draws": self.n_draws, "p_value": self.p_value, "q_value": q_value,
                "tested_at_rung": self.tested_at_rung,
                "tested_value": sign * self.observed,
                "measurable": bool(math.isfinite(q_value) and q_value < Q_THRESHOLD
                                   and self.observed > self.null_p95)}


def decide(ceilings: Mapping[tuple[str, str], Extrapolation],
           nulls: Mapping[tuple[str, str], np.ndarray],
           null_rung: int) -> dict[tuple[str, str], Verdict]:
    """Compare each perturbation's observed value with its own null, in oriented units.

    **The comparison is made at the rung the null was measured at, not at the extrapolated
    ceiling.** Both sides of a metric comparison have to come from the same number of cells: the
    null is one scorer call at `null_rung` cells per side, so a ceiling extrapolated to the
    perturbation's full cell count has an advantage the null never had, and the test would
    declare things measurable because they were measured on more cells. The extrapolated
    ceiling is still what `ceiling` reports — it is the measurement ceiling, and that is the
    question Phase 3 normalises against — but it is not what the measurability test compares.

    `tested_at_rung` and `tested_value` carry the matched pair into the summary, so a reader can
    see which two numbers the verdict rests on rather than having to assume.

    The p value is the framework's permutation p value, `(1 + #{null >= observed}) / (1 + n)`,
    computed on oriented values so that it means the same thing for MAE as for the other two.
    """
    out: dict[tuple[str, str], Verdict] = {}
    for key, extrapolation in ceilings.items():
        name, metric = key
        sign = metric_of(metric).sign
        draws = np.asarray(nulls.get(key, np.zeros(0)), dtype=np.float64)
        draws = sign * draws[np.isfinite(draws)]
        rung, value = extrapolation.at_rung(null_rung)
        observed = sign * value
        if len(draws) == 0 or not math.isfinite(observed):
            out[key] = Verdict(name, metric, observed, math.nan, math.nan, math.nan, 0, rung)
            continue
        out[key] = Verdict(perturbation=name, metric=metric, observed=observed,
                           null_median=float(np.median(draws)),
                           null_p95=float(threshold(draws, alpha=0.05)),
                           p_value=float(p_value(observed, draws)), n_draws=len(draws),
                           tested_at_rung=rung)
    return out


def adjust(verdicts: Mapping[tuple[str, str], Verdict]) -> dict[tuple[str, str], float]:
    """Benjamini-Hochberg q values, computed *within* each metric.

    Within rather than across: the three metrics are three different questions asked of the same
    perturbations, and pooling them would let a metric with many clear signals relax the
    threshold for one with few.
    """
    out: dict[tuple[str, str], float] = {}
    for metric in METRIC_KEYS:
        keys = sorted(k for k in verdicts if k[1] == metric)
        if not keys:
            continue
        q_values = benjamini_hochberg([verdicts[k].p_value for k in keys])
        out.update(dict(zip(keys, q_values, strict=True)))
    return out


def summary_rows(index: CellIndex, knockdown: Mapping[str, float],
                 aggregated: Sequence[Aggregated],
                 ceilings: Mapping[tuple[str, str], Extrapolation],
                 verdicts: Mapping[tuple[str, str], Verdict],
                 q_values: Mapping[tuple[str, str], float],
                 guide_halves: Mapping[tuple[str, str], float]) -> list[dict[str, object]]:
    """Assemble `ceiling_summary.tsv`.

    `guide_halves` holds the guide-split half value where one could be measured; the guide
    variance component is the gap between the cell-split and guide-split agreement, which
    estimates how much of a perturbation's noise is reagent heterogeneity rather than sampling.
    """
    replicates = {(a.perturbation, a.metric): a.n_replicates for a in aggregated}
    rows: list[dict[str, object]] = []
    for key in sorted(ceilings):
        name, metric = key
        extrapolation = ceilings[key]
        verdict = verdicts[key]
        top = extrapolation.rungs[-1] if extrapolation.rungs else 0
        spread = [a for a in aggregated
                  if a.perturbation == name and a.metric == metric and a.m == top]
        guide_value = guide_halves.get(key, math.nan)
        rows.append({
            "target_gene": name, "n_guides": index.guide_count(name),
            "n_batches": index.batch_count(name),
            "median_total_umi": index.median_depth(name),
            "knockdown_log2_fold_change": knockdown.get(name, math.nan),
            "n_replicates": replicates.get(key, 0),
            "ceiling_ci_lo": spread[0].lo if spread else math.nan,
            "ceiling_ci_hi": spread[0].hi if spread else math.nan,
            "guide_split_half_value": guide_value,
            "guide_variance_component": (extrapolation.half_value - guide_value
                                         if math.isfinite(guide_value) else math.nan),
            **extrapolation.as_dict(), **verdict.row(q_values.get(key, math.nan))})
    return rows


def gate(verdicts: Mapping[tuple[str, str], Verdict],
         q_values: Mapping[tuple[str, str], float]) -> dict[str, object]:
    """The Phase 1 gate: what share of perturbations is measurable, per metric, with a
    binomial interval from the framework's `core.power.wilson`.

    If that share is low, every downstream model comparison is being conducted over mostly
    unscoreable rows — and that is itself the headline result of the project, which is why the
    gate reports rather than raises.
    """
    out: dict[str, object] = {}
    for metric in METRIC_KEYS:
        keys = sorted(k for k in verdicts if k[1] == metric)
        if not keys:
            continue
        flags = [bool(verdicts[k].row(q_values.get(k, math.nan))["measurable"]) for k in keys]
        measurable, total = int(sum(flags)), len(flags)
        lo, hi = wilson(measurable, total)
        out[metric] = {"measurable": measurable, "total": total,
                       "fraction": measurable / total if total else math.nan,
                       "ci_lo": lo, "ci_hi": hi,
                       "not_measurable": sorted(k[0] for k, f in zip(keys, flags, strict=True)
                                                if not f)}
    return out


def build(index: CellIndex, knockdown: Mapping[str, float],
          raw: Sequence[Mapping[str, str]], null: Sequence[Mapping[str, str]],
          null_rung: int, guide_raw: Sequence[Mapping[str, str]] = ()) -> dict[str, object]:
    """The whole of step 1 to 3: raw rows in, summary rows and the gate out.

    `null_rung` is the cells per side the null was measured at; the measurability test compares
    the observed value at that same rung, so that both sides of the comparison saw equally
    many cells.
    """
    aggregated = aggregate(raw)
    counts = index.counts()
    ceilings = {key: fit_ladder(key[0], key[1], counts[key[0]], by_rung)
                for key, by_rung in ladders(aggregated).items()}
    nulls = null_summary(null)
    verdicts = decide(ceilings, nulls, null_rung)
    q_values = adjust(verdicts)
    guide_values = {(a.perturbation, a.metric): a.median
                    for a in aggregate(guide_raw)} if guide_raw else {}
    return {"rows": summary_rows(index, knockdown, aggregated, ceilings, verdicts, q_values,
                                 guide_values),
            "gate": gate(verdicts, q_values), "ceilings": ceilings,
            "aggregated": aggregated}

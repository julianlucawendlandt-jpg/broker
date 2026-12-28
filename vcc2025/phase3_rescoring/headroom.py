"""The headroom set: real signal that no model captures. The project's principal deliverable.

A perturbation enters the set when all three hold:

1. it is **measurable** at q < 0.05 — the signal is real, not a noise artefact;
2. its **ceiling is in the upper tertile** — there is a lot to find, not a little;
3. the **best attainment across every model** scored is below 0.5 — no model found it.

Each clause removes a different wrong answer. Without the first, the list is perturbations that
are unpredictable because there is nothing to predict. Without the second, it is perturbations
where the remaining headroom is too small to be worth anyone's compute. Without the third, it is
simply a list of hard perturbations, including ones somebody already solved.

What survives is the useful object: specific perturbations where the experiment demonstrably
contains a recoverable signal and the published state of the art does not recover it. That is a
target list, and it is the one thing in this analysis that tells somebody what to do next.

The set is only as strong as the model panel behind it. "No model captures it" means no model
*in this panel*, and the panel is listed with the set for exactly that reason.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

#: Columns of `headroom.tsv`.
HEADROOM_COLUMNS = ("metric", "target_gene", "ceiling", "null", "best_attainment",
                    "best_model", "q_value", "n_cells", "effect_l2", "knockdown_log2fc",
                    "ceiling_tertile", "n_models")

#: Best attainment below which no model is taken to have captured the perturbation.
ATTAINMENT_THRESHOLD = 0.5

#: The ceiling tertile a perturbation must be in — 2 is the upper third.
UPPER_TERTILE = 2

#: The measurability threshold, as Phase 1 sets it.
Q_THRESHOLD = 0.05


@dataclass(frozen=True)
class HeadroomSet:
    """The perturbations with real, large, uncaptured signal, and the panel behind them."""

    metric: str
    members: tuple[dict, ...]
    models: tuple[str, ...]
    n_considered: int
    n_measurable: int
    n_upper_tertile: int

    def as_dict(self) -> dict[str, object]:
        return {
            "metric": self.metric, "n_members": len(self.members),
            "models_in_panel": list(self.models), "n_models": len(self.models),
            "funnel": {"considered": self.n_considered,
                       "measurable_at_q": self.n_measurable,
                       "and_upper_tertile_ceiling": self.n_upper_tertile,
                       "and_best_attainment_below_threshold": len(self.members)},
            "thresholds": {"q": Q_THRESHOLD, "attainment": ATTAINMENT_THRESHOLD,
                           "ceiling_tertile": UPPER_TERTILE},
            "members": [m["target_gene"] for m in self.members],
            "caveat": ("'no model captures it' means no model in the panel listed above. The "
                       "set is exactly as strong as that panel: adding a model can only remove "
                       "members, never add them."),
        }


def tertiles(ceilings: Mapping[str, float], sign: int) -> dict[str, int]:
    """Each perturbation's tertile of ceiling, oriented so 2 is always the best measured."""
    names = [n for n in sorted(ceilings) if math.isfinite(ceilings[n])]
    if not names:
        return {}
    values = np.array([ceilings[n] for n in names]) * sign
    cuts = np.quantile(values, [1 / 3, 2 / 3])
    return {n: int(np.searchsorted(cuts, v, side="right"))
            for n, v in zip(names, values, strict=True)}


def build(metric: str, attainment_rows: Sequence[Mapping[str, object]],
          q_values: Mapping[str, float], ceilings: Mapping[str, float], sign: int,
          covariates: Mapping[str, Mapping[str, float]],
          attainment_threshold: float = ATTAINMENT_THRESHOLD) -> HeadroomSet:
    """Apply the three clauses and return the set, with the funnel that produced it."""
    best: dict[str, tuple[float, str]] = {}
    for row in attainment_rows:
        if str(row["metric"]) != metric:
            continue
        value = row["attainment"]
        if not isinstance(value, float) or not math.isfinite(value):
            continue
        name = str(row["target_gene"])
        current = best.get(name)
        if current is None or value > current[0]:
            best[name] = (float(value), str(row["model"]))
    models = tuple(sorted({str(r["model"]) for r in attainment_rows
                           if str(r["metric"]) == metric}))
    tertile = tertiles(ceilings, sign)
    considered = sorted(best)
    measurable = [n for n in considered if q_values.get(n, 1.0) < Q_THRESHOLD]
    upper = [n for n in measurable if tertile.get(n, -1) == UPPER_TERTILE]
    members = []
    for name in upper:
        value, model = best[name]
        if value >= attainment_threshold:
            continue
        extra = covariates.get(name, {})
        members.append({
            "metric": metric, "target_gene": name, "ceiling": ceilings.get(name, math.nan),
            "null": extra.get("null", math.nan), "best_attainment": value,
            "best_model": model, "q_value": q_values.get(name, math.nan),
            "n_cells": extra.get("n_cells", math.nan),
            "effect_l2": extra.get("effect_l2", math.nan),
            "knockdown_log2fc": extra.get("knockdown_log2_fold_change", math.nan),
            "ceiling_tertile": UPPER_TERTILE, "n_models": len(models)})
    members.sort(key=lambda m: (m["best_attainment"], m["target_gene"]))
    return HeadroomSet(metric=metric, members=tuple(members), models=models,
                       n_considered=len(considered), n_measurable=len(measurable),
                       n_upper_tertile=len(upper))

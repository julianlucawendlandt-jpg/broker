"""Attainment: a model's score as a fraction of what was measurable, not of what is possible.

A raw score answers "how close is this model to perfect?", which nobody can reach and which the
data's own noise forbids. Attainment answers the question the project exists to ask:

    a = (score - null) / (ceiling - null)

Both ends are per perturbation and come from Phase 1: the null is the mismatched-pair floor,
what a model gets for producing something plausible but unrelated, and the ceiling is what the
data's own replicate halves achieve. Zero means the model did no better than a plausible wrong
answer. One means it did as well as the data can distinguish.

**Values are stored unclipped, and that is deliberate.** An attainment above 1.0 says the model
beat the measurement ceiling, which cannot happen if the ceiling is right and the model never
saw the truth. It means one of: the ceiling is underestimated for that perturbation, the model
overfits that perturbation, or the pipeline leaked. All three are findings. Clipping to 1.0
would hide the evidence and present the artefact as a success, so the value is kept and
`anomalies()` lists every one of them for investigation. They are not to be reported as
attainment.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from vcclib.scorer import metric
from vcclib.stats import decile_bins

#: Columns of `attainment.tsv`.
ATTAINMENT_COLUMNS = ("model", "metric", "target_gene", "raw_score", "null", "ceiling",
                      "attainment", "measurable", "ceiling_decile", "n_cells", "effect_l2",
                      "anomalous", "note")

#: Columns of `attainment_by_decile.tsv`.
DECILE_COLUMNS = ("model", "metric", "ceiling_decile", "n_perturbations", "median_ceiling",
                  "median_attainment", "mean_attainment", "q05_attainment", "q95_attainment")

#: Columns of `nonmeasurable_share.tsv`.
SHARE_COLUMNS = ("model", "metric", "n_perturbations", "n_non_measurable",
                 "raw_score_total", "raw_from_non_measurable", "share_from_non_measurable")

#: Above this, a model has beaten the measurement ceiling — impossible if both are right.
ANOMALY_THRESHOLD = 1.0


@dataclass(frozen=True)
class Reference:
    """Phase 1's per-perturbation null and ceiling for one metric."""

    metric: str
    null: Mapping[str, float]
    ceiling: Mapping[str, float]
    measurable: Mapping[str, bool]
    n_cells: Mapping[str, float]
    effect: Mapping[str, float]

    def span(self, perturbation: str) -> float:
        return self.ceiling.get(perturbation, math.nan) - self.null.get(perturbation, math.nan)


def attainment(score: float, null: float, ceiling: float) -> float:
    """One attainment value, unclipped.

    Orientation is handled by subtracting the null from both ends: for MAE, where lower is
    better, `ceiling - null` is negative and so is `score - null`, and the ratio comes out
    positive and means the same thing. No metric is flipped by hand anywhere in this pipeline.
    """
    span = ceiling - null
    if not math.isfinite(span) or abs(span) < 1e-12:
        return math.nan
    return (score - null) / span


def rows(model: str, scores: Mapping[str, float], reference: Reference,
         deciles: Mapping[str, int]) -> list[dict]:
    """One row per perturbation for one model and metric."""
    out = []
    for name, score in sorted(scores.items()):
        null = reference.null.get(name, math.nan)
        ceiling = reference.ceiling.get(name, math.nan)
        value = attainment(score, null, ceiling)
        anomalous = math.isfinite(value) and value > ANOMALY_THRESHOLD
        out.append({
            "model": model, "metric": reference.metric, "target_gene": name,
            "raw_score": score, "null": null, "ceiling": ceiling, "attainment": value,
            "measurable": reference.measurable.get(name, False),
            "ceiling_decile": deciles.get(name, -1),
            "n_cells": reference.n_cells.get(name, math.nan),
            "effect_l2": reference.effect.get(name, math.nan),
            "anomalous": anomalous,
            "note": ("attainment above 1.0: the model beat the measurement ceiling, which "
                     "means the ceiling is underestimated here, the model overfits this "
                     "perturbation, or the pipeline leaked — investigate, do not report as "
                     "attainment" if anomalous else "")})
    return out


def ceiling_deciles(reference: Reference) -> dict[str, int]:
    """Each perturbation's decile of ceiling, with the orientation applied.

    Deciles are of the ceiling *as a measurement quality*, so for MAE the ordering is reversed:
    decile 9 is always "best measured", whatever the metric's direction.
    """
    names = [n for n in sorted(reference.ceiling) if math.isfinite(reference.ceiling[n])]
    if not names:
        return {}
    sign = metric(reference.metric).sign
    values = np.array([reference.ceiling[n] for n in names]) * sign
    return dict(zip(names, decile_bins(values, 10).tolist(), strict=True))


def by_decile(model: str, attainment_rows: Sequence[Mapping[str, object]],
              reference: Reference) -> list[dict]:
    """Attainment by ceiling decile: does a model do better where more is measurable?

    Restricted to measurable perturbations, because attainment where nothing is measurable is a
    ratio of two numbers that are both noise.
    """
    out = []
    groups: dict[int, list[Mapping[str, object]]] = {}
    for row in attainment_rows:
        if row["measurable"] and isinstance(row["attainment"], float) \
                and math.isfinite(row["attainment"]):
            groups.setdefault(int(row["ceiling_decile"]), []).append(row)
    for decile, members in sorted(groups.items()):
        values = np.array([float(m["attainment"]) for m in members])
        ceilings = np.array([float(m["ceiling"]) for m in members])
        out.append({"model": model, "metric": reference.metric, "ceiling_decile": decile,
                    "n_perturbations": len(members),
                    "median_ceiling": float(np.median(ceilings)),
                    "median_attainment": float(np.median(values)),
                    "mean_attainment": float(np.mean(values)),
                    "q05_attainment": float(np.percentile(values, 5)),
                    "q95_attainment": float(np.percentile(values, 95))})
    return out


def non_measurable_share(model: str, attainment_rows: Sequence[Mapping[str, object]],
                         reference: Reference) -> dict:
    """The share of a model's **raw** score that comes from non-measurable perturbations.

    Raw, not attainment, and that is the point: a leaderboard ranks on the raw score, so if a
    large share of it is contributed by perturbations where nothing is measurable, the ranking
    is substantially a ranking on noise. This is the number that says whether the leaderboard
    was measuring anything.

    For MAE the contribution is the error itself, so a large share from non-measurable
    perturbations means the same thing with the sign reversed; the share is computed on the
    absolute contribution for exactly that reason.
    """
    total = 0.0
    from_non = 0.0
    n_non = 0
    for row in attainment_rows:
        score = row["raw_score"]
        if not isinstance(score, float) or not math.isfinite(score):
            continue
        total += abs(score)
        if not row["measurable"]:
            from_non += abs(score)
            n_non += 1
    return {"model": model, "metric": reference.metric,
            "n_perturbations": len(attainment_rows), "n_non_measurable": n_non,
            "raw_score_total": total, "raw_from_non_measurable": from_non,
            "share_from_non_measurable": from_non / total if total > 0 else math.nan}


def anomalies(attainment_rows: Sequence[Mapping[str, object]]) -> list[dict]:
    """Every attainment above 1.0, for investigation rather than for reporting."""
    return [dict(row) for row in attainment_rows if row.get("anomalous")]


def against(attainment_rows: Sequence[Mapping[str, object]], variable: str,
            bins: int = 10) -> list[dict]:
    """Attainment against cell count or effect magnitude, binned.

    These are the two confounds that make a raw leaderboard hard to read: a model may look good
    only where there are many cells, or only where the effect is large. Binning attainment
    against each separates "this model predicts biology" from "this model does well where the
    measurement was easy".
    """
    usable = [r for r in attainment_rows
              if r["measurable"] and isinstance(r["attainment"], float)
              and math.isfinite(float(r["attainment"]))
              and math.isfinite(float(r[variable]))]
    if not usable:
        return []
    values = np.array([float(r[variable]) for r in usable])
    assignment = decile_bins(values, bins)
    out = []
    for b in sorted(set(assignment.tolist())):
        members = [r for r, a in zip(usable, assignment, strict=True) if a == b]
        scores = np.array([float(r["attainment"]) for r in members])
        covariate = np.array([float(r[variable]) for r in members])
        out.append({"model": str(members[0]["model"]), "metric": str(members[0]["metric"]),
                    "variable": variable, "bin": int(b), "n_perturbations": len(members),
                    "bin_median": float(np.median(covariate)),
                    "median_attainment": float(np.median(scores)),
                    "mean_attainment": float(np.mean(scores))})
    return out

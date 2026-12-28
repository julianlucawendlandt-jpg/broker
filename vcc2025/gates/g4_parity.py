"""G4 — scorer parity: does this pipeline's call to the official scorer give the official value?

The gate exists to catch normalisation and orientation mistakes that would otherwise silently
shift every number in the project: a pipeline that log-transforms before handing the data over,
or that flips a metric whose sign the scorer has already settled, produces a complete, plausible
set of results that cannot be compared to anything.

**What this gate can and cannot be checked against.** The spec asks for parity with a published
leaderboard score. Arc published the challenge's three metrics and the aggregation rule, but not
the per-metric leaderboard values of the entries, of the organisers' reference model, or of the
mean and linear baselines — the wrap-up gives only the qualitative statement that almost all
models did worse than baseline on MAE. There is therefore no published per-metric number to
reproduce to floating-point tolerance, and claiming otherwise would be the sort of mistake this
gate is meant to catch. What is checked instead, and what catches the same class of bug:

* **CLI parity.** The same prediction and truth files are scored twice — once through this
  pipeline's `CellEvalScorer`, once through the official `cell-eval run` command line — and the
  per-perturbation values must agree to floating-point tolerance. Any transformation this
  pipeline applies that a real submission would not have applied shows up here.
* **Aggregation parity.** The pipeline's reading of the metric registry is checked against the
  scorer's own `score_agg_metrics`, which is the function that turns per-metric means into the
  challenge's aggregate. An orientation error — treating MAE as higher-is-better, or flipping a
  discrimination score the scorer has already expressed as 1 - rank — changes that aggregate and
  is caught.

The limitation is recorded in the gate's own output, so no reader can mistake CLI parity for
leaderboard parity.
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vcclib.errors import ScorerFailed
from vcclib.scorer import (
    CONTROL_PERT,
    METRIC_KEYS,
    PERT_COL,
    PINNED_PACKAGE,
    PINNED_VERSION,
    PROFILE,
    ScoreTable,
    metric,
)

#: Agreement required of two routes to the same scorer, as a relative tolerance.
TOLERANCE = 1e-9

#: Third-party figures for an aggregate cell-mean baseline, used only as an order-of-magnitude
#: sanity range. They are indicative: the source does not say which split they refer to, and
#: they are NOT an official leaderboard value. A result outside this range is a prompt to look,
#: not a failure.
INDICATIVE_BASELINE = {"mae": 0.027, "overlap_at_N": 0.106, "discrimination_score_l1": 0.514}


@dataclass(frozen=True)
class Parity:
    """One metric's agreement between two routes to the official scorer."""

    metric: str
    n_compared: int
    max_absolute_difference: float
    max_relative_difference: float

    @property
    def passes(self) -> bool:
        return (self.n_compared > 0
                and self.max_relative_difference <= TOLERANCE)

    def as_dict(self) -> dict[str, object]:
        return {"metric": self.metric, "n_compared": self.n_compared,
                "max_absolute_difference": self.max_absolute_difference,
                "max_relative_difference": self.max_relative_difference,
                "tolerance": TOLERANCE, "passes": self.passes}


def run_cli(pred_path: str | Path, real_path: str | Path, python: str | Path,
            pert_col: str = PERT_COL, control_pert: str = CONTROL_PERT,
            num_threads: int = -1) -> dict[str, dict[str, float]]:
    """Score a pair through the official command line and read its `results.csv`.

    The command line is the scorer's own documented entry point, so agreeing with it is
    agreeing with the scorer rather than with this adapter's reading of it.
    """
    outdir = Path(tempfile.mkdtemp(prefix="cell-eval-cli-"))
    try:
        command = [str(python), "-m", "cell_eval", "run",
                   "-ap", str(pred_path), "-ar", str(real_path),
                   "--pert-col", pert_col, "--control-pert", control_pert,
                   "--profile", PROFILE, "--num-threads", str(num_threads),
                   "-o", str(outdir)]
        finished = subprocess.run(command, capture_output=True, text=True, timeout=14400)
        results = outdir / "results.csv"
        if not results.exists():
            raise ScorerFailed(" ".join(command),
                               f"no results.csv; exit {finished.returncode}\n"
                               f"{finished.stderr[-2000:]}")
        return _read_csv(results)
    finally:
        shutil.rmtree(outdir, ignore_errors=True)


def _read_csv(path: Path) -> dict[str, dict[str, float]]:
    """`results.csv` as {metric: {perturbation: value}}, whichever way round it is written."""
    import csv

    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    if not rows:
        raise ScorerFailed(str(path), "results.csv is empty")
    columns = set(rows[0])
    if "perturbation" in columns and columns & set(METRIC_KEYS):
        return {key: {row["perturbation"]: _float(row.get(key))
                      for row in rows if key in row}
                for key in METRIC_KEYS if key in columns}
    if {"perturbation", "metric", "value"} <= columns:
        out: dict[str, dict[str, float]] = {}
        for row in rows:
            out.setdefault(row["metric"], {})[row["perturbation"]] = _float(row["value"])
        return {k: v for k, v in out.items() if k in METRIC_KEYS}
    raise ScorerFailed(str(path), f"unrecognised results.csv columns: {sorted(columns)}")


def _float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return math.nan


def compare(table: ScoreTable,
            reference: Mapping[str, Mapping[str, float]]) -> list[Parity]:
    """Per metric, how far this pipeline's values are from the reference route's."""
    out: list[Parity] = []
    for key in METRIC_KEYS:
        theirs = reference.get(key, {})
        names = sorted(set(table.perturbations) & set(theirs))
        absolute, relative, counted = 0.0, 0.0, 0
        for name in names:
            mine, other = table.value(key, name), float(theirs[name])
            if not (math.isfinite(mine) and math.isfinite(other)):
                continue
            counted += 1
            difference = abs(mine - other)
            absolute = max(absolute, difference)
            scale = max(abs(mine), abs(other), 1e-12)
            relative = max(relative, difference / scale)
        out.append(Parity(metric=key, n_compared=counted, max_absolute_difference=absolute,
                          max_relative_difference=relative))
    return out


def aggregation_parity(results_user: Any, results_base: Any) -> dict[str, object]:
    """Check this pipeline's metric orientation against the scorer's own aggregation.

    `score_agg_metrics` scores a lower-is-better metric as `1 - user / base` and a
    higher-is-better one as `(user - base) / (1 - base)`. Recomputing both from the registry's
    `higher_is_better` flags and comparing is a direct test of the orientation this pipeline
    believes in: get MAE's direction wrong and the two disagree.
    """
    from cell_eval import score_agg_metrics

    scored = score_agg_metrics(results_user, results_base)
    theirs = dict(zip(scored["metric"].to_list(), scored["from_baseline"].to_list(),
                      strict=True))
    user_mean = _means(results_user)
    base_mean = _means(results_base)
    mine: dict[str, float] = {}
    for key in METRIC_KEYS:
        if key not in user_mean or key not in base_mean:
            continue
        user, base = user_mean[key], base_mean[key]
        mine[key] = (max(0.0, (user - base) / (1.0 - base)) if metric(key).higher_is_better
                     else max(0.0, 1.0 - user / base))
    differences = {key: abs(mine[key] - float(theirs.get(key, math.nan)))
                   for key in mine if key in theirs}
    worst = max(differences.values(), default=math.nan)
    return {"passes": bool(differences) and worst <= 1e-9,
            "max_difference": worst, "ours": mine,
            "theirs": {k: float(v) for k, v in theirs.items() if k in METRIC_KEYS},
            "reason": ("" if differences and worst <= 1e-9 else
                       "this pipeline's metric orientation does not reproduce the scorer's own "
                       "baseline-relative score")}


def describe_frame(table: ScoreTable) -> Any:
    """A `ScoreTable` in the aggregated form `score_agg_metrics` expects.

    The official aggregation takes what the evaluator's `get_agg_results` produces, which is
    `results.drop("perturbation").describe()`: a `statistic` column naming each summary row and
    one column per metric. Handing it a per-perturbation frame instead raises
    "Missing 'statistic' column", which is the scorer telling the caller it was given the wrong
    object rather than a bug in the caller's arithmetic — so this builds the right one.
    """
    import polars as pl

    perturbations = table.perturbations
    columns = {"perturbation": list(perturbations)}
    for key in table.metrics:
        columns[key] = [table.value(key, p) for p in perturbations]
    return pl.DataFrame(columns).drop("perturbation").describe()


def _means(results: Any) -> dict[str, float]:
    """The per-metric mean from an aggregated result frame, or a path to one.

    The mean is read from the row the frame labels `mean`, not computed over the frame's rows:
    an aggregated frame's rows are `count`, `null_count`, `mean`, `std` and the quartiles, and
    averaging those together would be averaging a mean with a standard deviation.
    """
    import polars as pl

    frame = pl.read_csv(results) if isinstance(results, str | Path) else results
    columns = [c for c in frame.columns if c in METRIC_KEYS]
    if "statistic" in frame.columns:
        row = frame.filter(pl.col("statistic") == "mean")
        if row.height == 0:
            raise ScorerFailed("cell-eval aggregation",
                               "the aggregated frame has no 'mean' statistic row")
        return {c: float(row[c][0]) for c in columns}
    return {c: float(frame[c].mean()) for c in columns}


def indicative_range(table: ScoreTable, tolerance_factor: float = 4.0) -> dict[str, object]:
    """Whether the mean of each metric is within a factor of published indicative figures.

    Not a pass condition: the published figures are third-party, their split is not stated, and
    the arena being scored here is not a model submission. It is a smoke test for a value that
    has gone wrong by an order of magnitude, which is the kind of error a tolerance check on two
    routes to the same scorer cannot see because both routes are wrong together.
    """
    out: dict[str, object] = {}
    for key, expected in sorted(INDICATIVE_BASELINE.items()):
        values = table.column(key)
        finite = [v for v in values.tolist() if math.isfinite(v)]
        observed = sum(finite) / len(finite) if finite else math.nan
        ratio = observed / expected if expected else math.nan
        out[key] = {"observed_mean": observed, "indicative": expected, "ratio": ratio,
                    "within_factor": bool(math.isfinite(ratio)
                                          and 1 / tolerance_factor <= ratio
                                          <= tolerance_factor)}
    return out


def verdict(parities: Sequence[Parity], aggregation: Mapping[str, object],
            indicative: Mapping[str, object]) -> dict[str, object]:
    """The gate's overall verdict, with the limitation stated in the output itself."""
    failing = [p.metric for p in parities if not p.passes]
    passes = bool(parities) and not failing and bool(aggregation.get("passes"))
    return {
        "passes": passes, "failing_metrics": failing,
        "cli_parity": [p.as_dict() for p in parities],
        "aggregation_parity": dict(aggregation),
        "indicative_range": dict(indicative),
        "scorer": f"{PINNED_PACKAGE}=={PINNED_VERSION}",
        "limitation":
            "Arc published the three challenge metrics and the aggregation rule but not the "
            "per-metric leaderboard values of any entry, of the reference model, or of the "
            "mean and linear baselines. This gate therefore checks parity between two routes "
            "to the same pinned scorer and parity of metric orientation with the scorer's own "
            "aggregation, which catches the normalisation and orientation errors G4 exists "
            "for. It is NOT parity with a published leaderboard score, and no result in this "
            "project should be described as if it were.",
        "reason": ("" if passes else
                   "the two routes to the official scorer disagree beyond tolerance, or the "
                   "metric orientation does not reproduce the scorer's aggregation")}


def write(path: str | Path, body: Mapping[str, object]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(body), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path

"""Run Phase 3: how much of the measurable signal do models actually capture?

    python -m phase3_rescoring.run --source out/phase0/sorted.h5ad --phase0 out/phase0 \
        --phase1 out/phase1 --out out/phase3 --sorted-source \
        [--submission name=path.h5ad ...]

Every model in the panel is scored **here**, through the same pinned scorer, on the same
perturbations, against the same truth. Nothing is quoted from a paper: a published number was
produced by a different scorer version on a different split with a different control set, and
those differences are invisible in a table and decisive in a conclusion.

The panel is the three in-house baselines, which are mandatory and always present, plus any
submission given with `--submission`. A published entry enters the panel only as a prediction
file scored here; where none is obtainable, the panel is the baselines and says so, because a
headroom set is exactly as strong as the panel behind it.

Outputs:

    attainment.tsv              per model, metric and perturbation, unclipped
    attainment_by_decile.tsv    attainment by ceiling decile
    attainment_vs.tsv           attainment against cell count and against effect magnitude
    nonmeasurable_share.tsv     the share of each model's raw score from non-measurable rows
    headroom.tsv                the headroom set
    anomalies.tsv               every attainment above 1.0, for investigation
    scores.tsv                  the raw scores behind all of it
    manifest.json
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

import numpy as np

from phase0_contract.artifacts import Profiles
from phase2_attribution import features, folds
from vcclib import arena, scorer
from vcclib.adata import open_h5ad, read_rows, var_names
from vcclib.errors import DataContractError, VccError
from vcclib.index import CellIndex
from vcclib.manifest import Manifest
from vcclib.progress import Say
from vcclib.seeds import SeedPath
from vcclib.sparsity import assert_sparse
from vcclib.tables import parse_float, read_table, write_table

from . import attainment, baselines, headroom

#: Columns of `scores.tsv`.
SCORE_COLUMNS = ("model", "metric", "target_gene", "score", "scorer", "scorer_version",
                 "scorer_official", "n_cells_per_perturbation", "seed_path")

#: Columns of `attainment_vs.tsv`.
VS_COLUMNS = ("model", "metric", "variable", "bin", "n_perturbations", "bin_median",
              "median_attainment", "mean_attainment")

#: Cells per perturbation on each side of a Phase 3 arena. The scorer densifies, so this is a
#: memory budget: 145 perturbations at 300 cells plus controls is about 46 000 cells per side,
#: which the measured cost model puts near 13 GiB.
DEFAULT_CELLS_PER_PERTURBATION = 300


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="phase3_rescoring", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--phase0", type=Path, required=True)
    parser.add_argument("--phase1", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sorted-source", action="store_true")
    parser.add_argument("--submission", action="append", default=[], metavar="NAME=PATH",
                        help="a prediction file to score alongside the baselines; repeatable")
    parser.add_argument("--cells-per-perturbation", type=int,
                        default=DEFAULT_CELLS_PER_PERTURBATION)
    parser.add_argument("--control-cells", type=int, default=2000)
    parser.add_argument("--num-threads", type=int, default=-1)
    parser.add_argument("--root-seed", type=int, default=20251218)
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    started = time.time()

    def say(text: str) -> None:
        if not args.quiet:
            print(text, flush=True)

    scorer.require_scorer()
    index = CellIndex.load(Path(args.phase0) / "cell_index.npz")
    profiles = Profiles.load(Path(args.phase0) / "profiles.npz")
    perturbation_rows = [r for r in read_table(Path(args.phase0) / "perturbations.tsv")
                         if r["target_gene"] != index.control_label]
    summary = read_table(Path(args.phase1) / "ceiling_summary.tsv")
    if not summary:
        raise DataContractError([f"{args.phase1}/ceiling_summary.tsv is empty; Phase 1 must "
                                 "run before Phase 3, because attainment is measured against "
                                 "its null and ceiling"])
    names = sorted({r["target_gene"] for r in summary} & {r["target_gene"]
                                                          for r in perturbation_rows})
    submissions = dict(_parse_submission(s) for s in args.submission)
    record = Manifest.start("phase3", args.root_seed, {
        "source": args.source, "phase0": args.phase0, "phase1": args.phase1,
        "cells_per_perturbation": args.cells_per_perturbation,
        "control_cells": args.control_cells, "submissions": {k: str(v) for k, v
                                                             in submissions.items()},
        "attainment_threshold": headroom.ATTAINMENT_THRESHOLD,
        "scorer_pin": f"{scorer.PINNED_PACKAGE}=={scorer.PINNED_VERSION}"})
    if not submissions:
        record.note("no submission files were supplied: the panel is the three in-house "
                    "baselines alone. 'No model captures it' in the headroom set therefore "
                    "means no baseline captures it, which is a weaker claim than the "
                    "specification intends; adding a published entry can only remove members "
                    "from the set.")

    say("1/5  building the baselines ...")
    design = features.perturbation_space(
        [r for r in perturbation_rows if r["target_gene"] in names])
    assignment = folds.read(Path(args.out).parent / "phase2" / "folds.json") \
        if (Path(args.out).parent / "phase2" / "folds.json").exists() else None
    if assignment is None:
        clusters = {n: n for n in names}
        assignment = folds.build(names, dict.fromkeys(names, 1.0), clusters,
                                 folds.DEFAULT_N_FOLDS)
        record.note("Phase 2's frozen folds were not found; Phase 3 built its own fold "
                    "assignment for the out-of-fold baselines. Run Phase 2 first so that both "
                    "phases use the same frozen folds.")
    predictions = [
        baselines.control_mean(profiles, index.control_label, names),
        baselines.perturbation_mean(profiles, names, dict(assignment.fold_of)),
        baselines.linear_additive(profiles, index.control_label, names,
                                  design.values, dict(assignment.fold_of)),
    ]
    for prediction in predictions:
        say(f"     {prediction.name}: {'; '.join(prediction.notes)}")

    say("2/5  scoring the panel through the official scorer ...")
    engine = scorer.CellEvalScorer(num_threads=args.num_threads, quiet=args.quiet)
    truth = _truth_side(args, index, names, say)
    score_rows: list[dict] = []
    with record.timed("scoring"):
        for prediction in predictions:
            path = SeedPath.root(args.root_seed).then(phase="phase3", model=prediction.name)
            with record.timed(f"score:{prediction.name}"):
                score_rows += _score_prediction(engine, prediction, truth, args,
                                                index, path, say)
        for name, file in sorted(submissions.items()):
            path = SeedPath.root(args.root_seed).then(phase="phase3", model=name)
            with record.timed(f"score:{name}"):
                score_rows += _score_submission(engine, name, file, truth, args,
                                                path, say)

    say("3/5  normalising to attainment ...")
    references = _references(summary, perturbation_rows)
    attainment_rows: list[dict] = []
    decile_rows: list[dict] = []
    vs_rows: list[dict] = []
    share_rows: list[dict] = []
    for metric, reference in sorted(references.items()):
        deciles = attainment.ceiling_deciles(reference)
        for model in sorted({r["model"] for r in score_rows}):
            scores = {str(r["target_gene"]): float(r["score"]) for r in score_rows
                      if r["model"] == model and r["metric"] == metric
                      and isinstance(r["score"], float)}
            if not scores:
                continue
            rows = attainment.rows(model, scores, reference, deciles)
            attainment_rows += rows
            decile_rows += attainment.by_decile(model, rows, reference)
            share_rows.append(attainment.non_measurable_share(model, rows, reference))
            for variable in ("n_cells", "effect_l2"):
                vs_rows += attainment.against(rows, variable)

    say("4/5  building the headroom set ...")
    q_values = {(r["metric"], r["target_gene"]): parse_float(r["q_value"]) for r in summary}
    covariates = {r["target_gene"]: {"n_cells": parse_float(r["n_cells"]),
                                     "effect_l2": parse_float(r["effect_l2"]),
                                     "knockdown_log2_fold_change":
                                         parse_float(r["knockdown_log2_fold_change"])}
                  for r in perturbation_rows}
    headroom_rows: list[dict] = []
    headroom_report: dict[str, object] = {}
    for metric, reference in sorted(references.items()):
        for name, extra in covariates.items():
            extra["null"] = reference.null.get(name, math.nan)
        built = headroom.build(
            metric, attainment_rows, {n: q_values.get((metric, n), 1.0) for n in names},
            reference.ceiling, scorer.metric(metric).sign, covariates)
        headroom_rows += [dict(m) for m in built.members]
        headroom_report[metric] = built.as_dict()
        say(f"     {scorer.metric(metric).short}: {len(built.members)} of "
            f"{built.n_considered} perturbations have real, large, uncaptured signal "
            f"({built.n_measurable} measurable, {built.n_upper_tertile} also upper-tertile)")

    say("5/5  writing ...")
    anomalous = attainment.anomalies(attainment_rows)
    written = [
        write_table(out / "scores.tsv", SCORE_COLUMNS, score_rows,
                    sort_by=("model", "metric", "target_gene")),
        write_table(out / "attainment.tsv", attainment.ATTAINMENT_COLUMNS, attainment_rows,
                    sort_by=("model", "metric", "target_gene")),
        write_table(out / "attainment_by_decile.tsv", attainment.DECILE_COLUMNS, decile_rows,
                    sort_by=("model", "metric", "ceiling_decile")),
        write_table(out / "attainment_vs.tsv", VS_COLUMNS, vs_rows,
                    sort_by=("model", "metric", "variable", "bin")),
        write_table(out / "nonmeasurable_share.tsv", attainment.SHARE_COLUMNS, share_rows,
                    sort_by=("model", "metric")),
        write_table(out / "headroom.tsv", headroom.HEADROOM_COLUMNS, headroom_rows,
                    sort_by=("metric", "best_attainment", "target_gene")),
        write_table(out / "anomalies.tsv", attainment.ATTAINMENT_COLUMNS, anomalous,
                    sort_by=("model", "metric", "target_gene")),
    ]
    (out / "headroom.json").write_text(
        json.dumps(headroom_report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if anomalous:
        record.note(f"{len(anomalous)} model-perturbation pairs have attainment above 1.0. "
                    "Each means the ceiling is underestimated there, the model overfits that "
                    "perturbation, or the pipeline leaked. They are listed in anomalies.tsv "
                    "and are kept unclipped; they must be investigated, not reported as "
                    "attainment.")
    for path in written:
        record.add_output(path.name, path)
    record.write(out / "manifest.json")
    say(f"done in {time.time() - started:.0f} s")
    return 0


def _parse_submission(text: str) -> tuple[str, Path]:
    if "=" not in text:
        raise DataContractError([f"--submission expects NAME=PATH, got {text!r}"])
    name, _, path = text.partition("=")
    return name.strip(), Path(path.strip())


def _truth_side(args: argparse.Namespace, index: CellIndex, names: Sequence[str],
                say: Say) -> arena.SubmissionSide:
    """The real cells of every perturbation, at matched counts, plus the controls.

    One truth side is built once and reused for every model in the panel: a model scored against
    a different truth sample than its competitors is not being compared with them.
    """
    path = SeedPath.root(args.root_seed).then(phase="phase3", part="truth")
    generator = path.generator()
    selection: list[np.ndarray] = []
    labels: list[np.ndarray] = []
    for name in [index.control_label, *names]:
        positions = index.positions(name)
        budget = (args.control_cells if name == index.control_label
                  else args.cells_per_perturbation)
        if budget and len(positions) > budget:
            positions = np.sort(generator.choice(positions, size=budget, replace=False))
        selection.append(positions)
        labels.append(np.full(len(positions), name, dtype=object))
    positions = np.concatenate(selection)
    with open_h5ad(args.source) as handle:
        genes = var_names(handle)
        counts = read_rows(handle, index.rows_for(positions, args.sorted_source))
    say(f"     truth side: {counts.shape[0]} cells over {len(names)} perturbations")
    return arena.SubmissionSide(counts=assert_sparse(counts, "phase3._truth_side"),
                                labels=np.concatenate(labels).astype(str),
                                genes=np.asarray(genes))


def _score_prediction(engine: scorer.Scorer, prediction: baselines.Prediction,
                      truth: arena.SubmissionSide, args: argparse.Namespace, index: CellIndex,
                      path: SeedPath, say: Say) -> list[dict]:
    """Realise a baseline as cells and score it against the truth side."""
    counts, labels, genes = baselines.realise(
        prediction, args.source, index, args.cells_per_perturbation, args.sorted_source,
        path.then(part="realise"))
    side = arena.SubmissionSide(counts=counts, labels=labels, genes=np.asarray(genes))
    table = arena.score_pair(engine, side, truth)
    say(f"     {prediction.name}: scored {counts.shape[0]} predicted cells")
    return _rows(prediction.name, table, args, path)


def _score_submission(engine: scorer.Scorer, name: str, file: Path,
                      truth: arena.SubmissionSide, args: argparse.Namespace, path: SeedPath,
                      say: Say) -> list[dict]:
    """Score a supplied prediction file against the same truth side as the baselines."""
    import anndata as ad

    adata = ad.read_h5ad(file)
    column = next((c for c in (scorer.PERT_COL, "perturbation", "target") if c in adata.obs),
                  None)
    if column is None:
        raise DataContractError([f"{file} has no perturbation column; it needs one of "
                                 f"{scorer.PERT_COL}, perturbation, target"])
    side = arena.SubmissionSide(
        counts=assert_sparse(adata.X, f"phase3._score_submission({name})"),
        labels=np.asarray(adata.obs[column]).astype(str),
        genes=np.asarray([str(g) for g in adata.var_names]))
    table = arena.score_pair(engine, side, truth)
    say(f"     {name}: scored {side.counts.shape[0]} submitted cells from {file}")
    return _rows(name, table, args, path)


def _rows(model: str, table: scorer.ScoreTable, args: argparse.Namespace,
          path: SeedPath) -> list[dict]:
    """One row per perturbation and metric, carrying the scorer's provenance."""
    provenance = table.provenance()
    return [{"model": model, "metric": metric, "target_gene": name, "score": value,
             "n_cells_per_perturbation": args.cells_per_perturbation,
             "seed_path": path.then(metric=metric).text, **provenance}
            for metric, by_perturbation in table.values.items()
            for name, value in sorted(by_perturbation.items())]


def _references(summary: Sequence[Mapping[str, str]],
                perturbation_rows: Sequence[Mapping[str, str]]) -> dict[str,
                                                                        attainment.Reference]:
    """Phase 1's null and ceiling per metric, as the denominators of attainment."""
    cells = {r["target_gene"]: parse_float(r["n_cells"]) for r in perturbation_rows}
    effect = {r["target_gene"]: parse_float(r["effect_l2"]) for r in perturbation_rows}
    out: dict[str, attainment.Reference] = {}
    for metric in {r["metric"] for r in summary}:
        rows = [r for r in summary if r["metric"] == metric]
        out[metric] = attainment.Reference(
            metric=metric,
            null={r["target_gene"]: parse_float(r["null_median"]) for r in rows},
            ceiling={r["target_gene"]: parse_float(r["ceiling"]) for r in rows},
            measurable={r["target_gene"]: r["measurable"] == "true" for r in rows},
            n_cells=cells, effect=effect)
    return out


if __name__ == "__main__":
    try:
        sys.exit(main())
    except VccError as error:
        print(f"error: {error}", file=sys.stderr)
        sys.exit(2)

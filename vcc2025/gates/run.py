"""Run the validation gates. All four must pass before any result leaves the project.

    python -m gates.run --source out/phase0/sorted.h5ad --phase0 out/phase0 \
        --phase1 out/phase1 --out out/gates --gates g1 g2 g3 g4

    G1  planted truth          the ceiling must track a known injected reliability
    G2  null calibration       with nothing injected, the measurable rate must be 0.05
    G3  extrapolation          the half-size correction's calibration slope must be 0.9-1.1
    G4  scorer parity          two routes to the official scorer must agree exactly

Each gate is cheap relative to the phase it protects, and each writes both its verdict and the
numbers behind it, so a failure says what to do about it rather than only that something is
wrong. The exit status is 0 only when every gate that ran passed; a gate that was not run is
reported as not run, never as passed.

G1 and G2 build a planted-truth dataset from control cells and run Phase 1 against it
*unchanged* — the same index builder, the same stratified split, the same arena, the same
scorer. G3 refits Phase 1's own ladders on their small rungs only. G4 scores one pair twice,
once through this pipeline and once through the official command line.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from phase1_ceiling import summary as phase1_summary
from vcclib import scorer
from vcclib.errors import VccError
from vcclib.index import CellIndex
from vcclib.manifest import Manifest
from vcclib.seeds import SeedPath
from vcclib.tables import parse_float, read_table

from . import g1_planted, g2_null, g3_extrapolation, g4_parity, synthetic

ALL_GATES = ("g1", "g2", "g3", "g4")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="gates", description=__doc__,
                                    formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--phase0", type=Path, required=True)
    parser.add_argument("--phase1", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--gates", nargs="+", choices=ALL_GATES, default=list(ALL_GATES))
    parser.add_argument("--sorted-source", action="store_true")
    parser.add_argument("--synthetic-perturbations", type=int, default=20)
    parser.add_argument("--replicates", type=int, default=5,
                        help="replicates of the Phase 1 run inside G1 and G2")
    parser.add_argument("--null-draws", type=int, default=50,
                        help="null draws of the Phase 1 run inside G1 and G2")
    parser.add_argument("--gate-ladder", type=int, nargs="+", default=[25, 50, 100],
                        help="the ladder G1 and G2 use; smaller than the real one, because the "
                             "synthetic perturbations are smaller")
    parser.add_argument("--control-cells", type=int, default=1000)
    parser.add_argument("--small-m", type=int, default=g3_extrapolation.DEFAULT_SMALL_M)
    parser.add_argument("--num-threads", type=int, default=-1)
    parser.add_argument("--root-seed", type=int, default=20251218)
    parser.add_argument("--python", type=Path, default=Path(sys.executable),
                        help="the interpreter G4 runs the official command line with")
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

    record = Manifest.start("gates", args.root_seed, {
        "source": args.source, "phase0": args.phase0, "phase1": args.phase1,
        "gates": args.gates, "synthetic_perturbations": args.synthetic_perturbations,
        "replicates": args.replicates, "null_draws": args.null_draws,
        "gate_ladder": args.gate_ladder, "control_cells": args.control_cells,
        "small_m": args.small_m,
        "scorer_pin": f"{scorer.PINNED_PACKAGE}=={scorer.PINNED_VERSION}"})
    index = CellIndex.load(Path(args.phase0) / "cell_index.npz")
    verdicts: dict[str, dict] = {name: {"ran": False, "passes": False,
                                        "reason": "not run"} for name in ALL_GATES}

    if "g1" in args.gates:
        say("G1  planted truth ...")
        with record.timed("g1"):
            verdicts["g1"] = _run_g1(args, index, out, say)
    if "g2" in args.gates:
        say("G2  null calibration ...")
        with record.timed("g2"):
            verdicts["g2"] = _run_g2(args, index, out, say)
    if "g3" in args.gates:
        say("G3  extrapolation calibration ...")
        with record.timed("g3"):
            verdicts["g3"] = _run_g3(args, index, out, say)
    if "g4" in args.gates:
        say("G4  scorer parity ...")
        with record.timed("g4"):
            verdicts["g4"] = _run_g4(args, index, out, say)

    ran = [name for name in ALL_GATES if verdicts[name].get("ran")]
    passed = [name for name in ran if verdicts[name].get("passes")]
    body = {"gates": verdicts, "ran": ran, "passed": passed,
            "all_passed": bool(ran) and len(passed) == len(ran),
            "not_run": [n for n in ALL_GATES if n not in ran]}
    (out / "gates.json").write_text(json.dumps(body, indent=2, sort_keys=True) + "\n",
                                    encoding="utf-8")
    record.add_output("gates.json", out / "gates.json")
    record.write(out / "manifest.json")

    say("\nverdicts:")
    for name in ALL_GATES:
        state = verdicts[name]
        mark = "PASS" if state.get("passes") else ("FAIL" if state.get("ran") else "not run")
        say(f"  {name.upper()}  {mark:8s} {state.get('reason', '')}")
    say(f"\ndone in {time.time() - started:.0f} s")
    return 0 if body["all_passed"] else 1


def _phase1_on(args: argparse.Namespace, dataset: synthetic.Synthetic,
               where: Path) -> list[dict[str, str]]:
    """Run Phase 0's index builder and the whole of Phase 1 on a synthetic dataset.

    Phase 1 is invoked as its own command line, so what the gate exercises is the program a user
    runs and not a re-wiring of its parts.
    """
    where.mkdir(parents=True, exist_ok=True)
    index = synthetic.index_for(dataset.path, "non-targeting")
    index.save(where / "cell_index.npz")
    (where / "data_report.json").write_text(
        json.dumps({"knockdown_log2_fold_change":
                    {p.name: float(p.log2_fold_change) for p in dataset.plants}}, indent=2),
        encoding="utf-8")
    command = [str(args.python), "-m", "phase1_ceiling.run",
               "--source", str(dataset.path), "--phase0", str(where),
               "--out", str(where / "phase1"), "--replicates", str(args.replicates),
               "--null-draws", str(args.null_draws), "--min-cells", "50",
               "--control-cells", str(args.control_cells),
               "--num-threads", str(args.num_threads), "--root-seed", str(args.root_seed),
               "--ladder", *[str(m) for m in args.gate_ladder], "--quiet"]
    finished = subprocess.run(command, capture_output=True, text=True, timeout=86400)
    table = where / "phase1" / "ceiling_summary.tsv"
    if not table.exists():
        raise VccError(f"Phase 1 produced no summary inside the gate; exit "
                       f"{finished.returncode}\n{finished.stderr[-3000:]}")
    return read_table(table)


def _run_g1(args: argparse.Namespace, index: CellIndex, out: Path, say: object) -> dict:
    """G1: inject a range of magnitudes and check the ceiling tracks them."""
    path = SeedPath.root(args.root_seed).then(phase="g1")
    dataset = synthetic.build(args.source, index, out / "g1" / "planted.h5ad", path,
                              n_perturbations=args.synthetic_perturbations,
                              sorted_source=args.sorted_source)
    rows = _phase1_on(args, dataset, out / "g1")
    magnitude_of = {p.name: p.log2_fold_change for p in dataset.plants}
    metrics: dict[str, object] = {}
    failing: list[str] = []
    detection: dict[str, object] = {}
    for metric in sorted({r["metric"] for r in rows}):
        by_magnitude: dict[float, list[float]] = {}
        n80: dict[float, list[float]] = {}
        for row in rows:
            if row["metric"] != metric or row["target_gene"] not in magnitude_of:
                continue
            magnitude = magnitude_of[row["target_gene"]]
            by_magnitude.setdefault(magnitude, []).append(parse_float(row["ceiling"]))
            n80.setdefault(magnitude, []).append(parse_float(row["n80"]))
        medians = {m: float(np.nanmedian(v)) for m, v in by_magnitude.items() if v}
        result = g1_planted.monotonicity(medians)
        metrics[metric] = result
        detection[metric] = {str(m): float(np.nanmedian(v)) for m, v in sorted(n80.items())
                             if v}
        if not result.get("monotone"):
            failing.append(metric)
    passes = bool(metrics) and not failing
    body = {"ran": True, "passes": passes, "failing_metrics": failing, "metrics": metrics,
            "median_n80_by_magnitude": detection, "synthetic": dataset.as_dict(),
            "reason": ("the ceiling rises with the injected effect for every metric" if passes
                       else f"the ceiling is not monotone in the injected effect for "
                            f"{', '.join(failing)}")}
    g4_parity.write(out / "g1.json", body)
    say(f"     {body['reason']}")
    return body


def _run_g2(args: argparse.Namespace, index: CellIndex, out: Path, say: object) -> dict:
    """G2: inject nothing and check the measurable rate is 0.05."""
    path = SeedPath.root(args.root_seed).then(phase="g2")
    dataset = synthetic.build(args.source, index, out / "g2" / "null.h5ad", path,
                              n_perturbations=args.synthetic_perturbations,
                              magnitudes=(0.0,), sorted_source=args.sorted_source)
    rows = _phase1_on(args, dataset, out / "g2")
    calibrations = g2_null.calibration(rows)
    body = {"ran": True, **g2_null.verdict(calibrations), "synthetic": dataset.as_dict()}
    g4_parity.write(out / "g2.json", body)
    for item in calibrations:
        say(f"     {item.metric:28s} {item.rejected}/{item.total} = {item.rate:.3f} "
            f"(CI {item.ci_lo:.3f}-{item.ci_hi:.3f}) "
            f"{'ok' if item.passes else 'CONFOUNDED'}")
    return body


def _run_g3(args: argparse.Namespace, index: CellIndex, out: Path, say: object) -> dict:
    """G3: refit Phase 1's ladders on the small rungs only and test the prediction."""
    raw = read_table(Path(args.phase1) / "ceiling_raw.tsv")
    aggregated = phase1_summary.aggregate(raw)
    comparisons = g3_extrapolation.compare(phase1_summary.ladders(aggregated),
                                           index.counts(), small_m=args.small_m)
    body = {"ran": True, **g3_extrapolation.verdict(comparisons),
            "n_comparisons": len(comparisons), "small_m": args.small_m,
            "comparisons": [c.as_row() for c in comparisons]}
    g4_parity.write(out / "g3.json", body)
    for metric, values in sorted(body.get("metrics", {}).items()):
        say(f"     {metric:28s} slope {values['slope']:.3f} over n={values['n']:.0f} "
            f"{'ok' if values['passes'] else 'OUT OF BAND'}")
    if not comparisons:
        say("     no ladder had both small rungs and a larger one: G3 cannot be evaluated")
    return body


def _run_g4(args: argparse.Namespace, index: CellIndex, out: Path, say: object) -> dict:
    """G4: score one pair through this pipeline and through the official command line."""
    from phase1_ceiling import ladder
    from vcclib import arena

    path = SeedPath.root(args.root_seed).then(phase="g4")
    plan = ladder.plan(index, min_cells=100, requested=(50,),
                       control_cells=args.control_cells)
    split = ladder.split_replicate(index, 0, plan.eligible, path.then(rep=0))
    a_selection, b_selection = split.selections(50, path.then(m=50), plan.control_cells)
    pred = arena.build_side(args.source, index, a_selection, args.sorted_source)
    real = arena.build_side(args.source, index, b_selection, args.sorted_source)
    directory = out / "g4"
    directory.mkdir(parents=True, exist_ok=True)
    pred_path, real_path = directory / "pred.h5ad", directory / "real.h5ad"
    pred.to_anndata().write_h5ad(pred_path, compression=None)
    real.to_anndata().write_h5ad(real_path, compression=None)
    table = scorer.CellEvalScorer(num_threads=args.num_threads).score(
        pred.to_anndata(), real.to_anndata(), call="g4/pipeline")
    reference = g4_parity.run_cli(pred_path, real_path, args.python,
                                 num_threads=args.num_threads)
    parities = g4_parity.compare(table, reference)
    aggregation = _aggregation(table, directory)
    body = {"ran": True, **g4_parity.verdict(parities, aggregation,
                                            g4_parity.indicative_range(table))}
    g4_parity.write(out / "g4.json", body)
    for item in parities:
        say(f"     {item.metric:28s} max relative difference "
            f"{item.max_relative_difference:.2e} over n={item.n_compared} "
            f"{'ok' if item.passes else 'DISAGREES'}")
    return body


def _aggregation(table: Any, directory: Path) -> Mapping[str, object]:
    """Check the metric orientation against the scorer's own baseline-relative aggregation."""
    import polars as pl

    names = list(table.perturbations)
    frame = pl.DataFrame({"perturbation": names,
                          **{key: table.column(key, names).tolist()
                             for key in scorer.METRIC_KEYS}})
    worse = frame.with_columns([
        (pl.col(key) * (0.5 if scorer.metric(key).higher_is_better else 2.0)).alias(key)
        for key in scorer.METRIC_KEYS])
    user = directory / "agg_user.csv"
    base = directory / "agg_base.csv"
    frame.write_csv(user)
    worse.write_csv(base)
    return g4_parity.aggregation_parity(frame, worse)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except VccError as error:
        print(f"error: {error}", file=sys.stderr)
        sys.exit(2)

"""Run Phase 1: the per-perturbation measurement ceiling, with its null and its gate.

    python -m phase1_ceiling.run --source train.h5ad --phase0 out/phase0 --out out/phase1 \
        --replicates 20 --null-draws 200

What it does, in order, and what each step writes:

1. plans the ladder against the data and the memory budget   -> manifest.json (ladder section)
2. scores every (replicate, rung) arena                      -> ceiling_raw.tsv
3. scores the guide-split replicates where possible          -> ceiling_guide.tsv
4. scores the matched mismatched-pair nulls                  -> ceiling_null.tsv
5. fits the ladders and tests measurability                  -> ceiling_summary.tsv
6. reports the gate                                          -> gate.json, manifest.json

Every arena call is a checkpoint of its own: an interrupted run resumes from the shards it has
rather than restarting, and a changed parameter invalidates them, which it must.

**Why the arena calls run one at a time.** The pinned scorer densifies its input to compute
pseudobulk, so one call's memory grows with cells x genes. Running eight calls at once would
need eight times the peak; running one call with eight threads costs the same wall time, since
the scorer's own differential expression parallelises over perturbations. `calibrate` measures
both numbers on the machine at hand.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from vcclib import scorer
from vcclib.checkpoint import Checkpoint
from vcclib.errors import VccError
from vcclib.index import CellIndex
from vcclib.manifest import Manifest
from vcclib.parallel import machine_cap_mb, set_memory_cap
from vcclib.progress import Say
from vcclib.seeds import SeedPath
from vcclib.tables import write_table

from . import ladder, nulls, summary

#: Replicates of the split-half measurement. The spec's default is 50; 20 is adequate for a
#: first pass and is the default here, because 50 is a day of scorer calls and 20 is a morning.
DEFAULT_REPLICATES = 20

#: Mismatched pairs per perturbation. One arena call yields one pair for every perturbation at
#: once, so this is also the number of null arena calls.
DEFAULT_NULL_DRAWS = 200


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="phase1_ceiling", description=__doc__,
                                    formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", type=Path, required=True,
                        help="the h5ad the arena reads (phase 0's sorted.h5ad, or the input)")
    parser.add_argument("--phase0", type=Path, required=True, help="phase 0's output directory")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sorted-source", action="store_true",
                        help="--source is phase 0's row-permuted copy, so a perturbation's "
                             "cells are one contiguous span")
    parser.add_argument("--replicates", type=int, default=DEFAULT_REPLICATES)
    parser.add_argument("--null-draws", type=int, default=DEFAULT_NULL_DRAWS)
    parser.add_argument("--ladder", type=int, nargs="+", default=list(ladder.DEFAULT_LADDER))
    parser.add_argument("--min-cells", type=int, default=100)
    parser.add_argument("--control-cells", type=int, default=2000,
                        help="control cells per side, 0 for the whole control half. The halves "
                             "are referenced against their own control half either way; a cap "
                             "trades a little control precision for a scorer call that fits")
    parser.add_argument("--max-cells-per-side", type=int, default=None,
                        help="the memory budget from `calibrate`; rungs above it are dropped "
                             "and the drop is recorded")
    parser.add_argument("--memory-cap-mb", type=float, default=0.0,
                        help="this process's own memory cap; 0 means 75%% of the machine, "
                             "which is right for a phase that runs its scorer calls serially. "
                             "The default worker budget is far smaller and would stop a call "
                             "this machine can comfortably run.")
    parser.add_argument("--null-rung", type=int, default=None,
                        help="the rung the null is drawn at (the top planned rung by default)")
    parser.add_argument("--guide-split", action="store_true",
                        help="also run the guide-split replicates, which estimate the reagent "
                             "heterogeneity component where a perturbation has >1 guide")
    parser.add_argument("--num-threads", type=int, default=-1)
    parser.add_argument("--root-seed", type=int, default=20251218)
    parser.add_argument("--skip-arena", action="store_true",
                        help="summarise the shards already written, scoring nothing new")
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    set_memory_cap(args.memory_cap_mb if args.memory_cap_mb > 0 else machine_cap_mb())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    started = time.time()

    def say(text: str) -> None:
        if not args.quiet:
            print(text, flush=True)

    index = CellIndex.load(Path(args.phase0) / "cell_index.npz")
    report = json.loads((Path(args.phase0) / "data_report.json").read_text(encoding="utf-8"))
    knockdown = {k: float(v) for k, v in report["knockdown_log2_fold_change"].items()}

    plan = ladder.plan(index, min_cells=args.min_cells, requested=args.ladder,
                       control_cells=args.control_cells,
                       max_cells_per_side=args.max_cells_per_side)
    match = nulls.matching(index, plan.eligible)
    null_rung = args.null_rung or (plan.rungs[-1] if plan.rungs else 0)

    parameters = {"source": args.source, "phase0": args.phase0, "sorted_source":
                  args.sorted_source, "replicates": args.replicates,
                  "null_draws": args.null_draws, "ladder": args.ladder,
                  "min_cells": args.min_cells, "control_cells": args.control_cells,
                  "max_cells_per_side": args.max_cells_per_side, "null_rung": null_rung,
                  "guide_split": args.guide_split, "num_threads": args.num_threads,
                  "scorer_pin": f"{scorer.PINNED_PACKAGE}=={scorer.PINNED_VERSION}"}
    record = Manifest.start("phase1", args.root_seed, parameters)
    record.parameters["ladder_plan"] = plan.as_dict()
    record.parameters["null_matching"] = match.as_dict()
    record.add_input("cell_index", Path(args.phase0) / "cell_index.npz")

    say(f"ladder: rungs {plan.rungs}, {len(plan.eligible)} eligible perturbations, "
        f"{plan.control_cells} control cells per side")
    for m, why in sorted(plan.dropped_rungs.items()):
        say(f"     rung {m} dropped: {why}")
        record.note(f"rung {m} dropped: {why}")
    if match.unmatched:
        record.note(f"{len(match.unmatched)} perturbations are alone in their matching stratum "
                    f"and have no null: {', '.join(match.unmatched)}")

    raw_store = Checkpoint(out / "shards" / "cells", ladder.RAW_COLUMNS, parameters)
    guide_store = Checkpoint(out / "shards" / "guides", ladder.RAW_COLUMNS, parameters)
    null_store = Checkpoint(out / "shards" / "null", nulls.NULL_COLUMNS, parameters)

    if not args.skip_arena:
        engine = scorer.CellEvalScorer(num_threads=args.num_threads)
        with record.timed("arena_cells"):
            _run_cells(engine, args, index, plan, raw_store, record, say, scheme="cells")
        if args.guide_split:
            with record.timed("arena_guides"):
                _run_cells(engine, args, index, plan, guide_store, record, say,
                           scheme="guides")
        with record.timed("arena_null"):
            _run_nulls(engine, args, index, match, plan, null_rung, null_store, say)

    say("summarising ...")
    with record.timed("summary"):
        raw = raw_store.merged()
        null = null_store.merged()
        guide = guide_store.merged() if args.guide_split else []
        if not raw:
            say("no arena rows: nothing to summarise")
            record.write(out / "manifest.json")
            return 1
        built = summary.build(index, knockdown, raw, null, null_rung, guide)

    written = [write_table(out / "ceiling_raw.tsv", ladder.RAW_COLUMNS, raw,
                           sort_by=("target_gene", "metric", "m", "replicate")),
               write_table(out / "ceiling_null.tsv", nulls.NULL_COLUMNS, null,
                           sort_by=("target_gene", "metric", "draw")),
               write_table(out / "ceiling_summary.tsv", summary.SUMMARY_COLUMNS,
                           built["rows"], sort_by=("target_gene", "metric"))]
    if guide:
        written.append(write_table(out / "ceiling_guide.tsv", ladder.RAW_COLUMNS, guide,
                                   sort_by=("target_gene", "metric", "replicate")))
    (out / "gate.json").write_text(json.dumps(built["gate"], indent=2, sort_keys=True) + "\n",
                                   encoding="utf-8")
    for path in [*written, out / "gate.json"]:
        record.add_output(path.name, path)
    record.write(out / "manifest.json")

    say("\ngate — share of perturbations whose ceiling beats its own null:")
    for metric, values in sorted(built["gate"].items()):
        say(f"  {metric:28s} {values['measurable']:3d}/{values['total']:3d} = "
            f"{values['fraction']:.3f}  (95 % CI {values['ci_lo']:.3f}-{values['ci_hi']:.3f})")
    say(f"\ndone in {time.time() - started:.0f} s")
    return 0


def _run_cells(engine: scorer.Scorer, args: argparse.Namespace, index: CellIndex,
               plan: ladder.LadderPlan, store: Checkpoint, record: Manifest,
               say: object, scheme: str) -> None:
    """Every (replicate, rung) arena of one split scheme, checkpointed per job."""
    root = SeedPath.root(args.root_seed).then(phase="phase1", scheme=scheme)
    jobs = [(r, m) for r in range(args.replicates) for m in plan.rungs]
    pending = [(r, m) for r, m in jobs if not store.has(_key(scheme, r, m))]
    say(f"{scheme}: {len(jobs)} arena calls, {len(jobs) - len(pending)} already done")
    for position, (replicate, m) in enumerate(pending, start=1):
        path = root.then(rep=replicate)
        split = ladder.split_replicate(index, replicate, plan.eligible, path, scheme=scheme)
        if not split.halves:
            record.note(f"{scheme} replicate {replicate}: no perturbation could be split")
            continue
        rung_path = path.then(m=m)
        tick = time.monotonic()
        table, cells = ladder.score_rung(engine, args.source, index, split, m,
                                        plan.control_cells, args.sorted_source, rung_path)
        store.put(_key(scheme, replicate, m),
                  ladder.raw_rows(table, replicate, m, scheme, cells, plan.control_cells,
                                  rung_path))
        say(f"     [{position}/{len(pending)}] {scheme} rep {replicate} m {m}: "
            f"{cells} cells/side, {len(table.perturbations)} perturbations, "
            f"{time.monotonic() - tick:.0f} s")


def _run_nulls(engine: scorer.Scorer, args: argparse.Namespace, index: CellIndex,
               match: nulls.Matching, plan: ladder.LadderPlan, rung: int, store: Checkpoint,
               say: Say) -> None:
    """Every mismatched-pair draw, checkpointed per draw."""
    root = SeedPath.root(args.root_seed).then(phase="phase1", scheme="null")
    pending = [d for d in range(args.null_draws) if not store.has(f"draw{d:04d}")]
    say(f"null: {args.null_draws} draws at rung {rung}, "
        f"{args.null_draws - len(pending)} already done")
    for position, draw in enumerate(pending, start=1):
        path = root.then(draw=draw, m=rung)
        tick = time.monotonic()
        table, pairing, cells = nulls.score_draw(engine, args.source, index, match, rung,
                                                 plan.control_cells, args.sorted_source, path)
        store.put(f"draw{draw:04d}",
                  nulls.null_rows(table, pairing, match, draw, rung, cells, path))
        say(f"     [{position}/{len(pending)}] null draw {draw}: {cells} cells/side, "
            f"{time.monotonic() - tick:.0f} s")


def _key(scheme: str, replicate: int, m: int) -> str:
    return f"{scheme}_rep{replicate:04d}_m{m:06d}"


if __name__ == "__main__":
    try:
        sys.exit(main())
    except VccError as error:
        print(f"error: {error}", file=sys.stderr)
        sys.exit(2)

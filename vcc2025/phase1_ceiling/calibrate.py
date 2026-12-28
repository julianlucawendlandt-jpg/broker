"""Measure what one arena call costs on this machine, and set the cells-per-side budget.

The pinned scorer densifies its input to compute pseudobulk, so the memory one call needs grows
with cells x genes rather than with non-zeros. At 18 080 genes that is about 145 kB per cell per
dense copy, and the scorer holds more than one. Guessing the budget from that arithmetic is not
good enough — what is held at once depends on the scorer's internals — so this module measures
it: it runs real arena calls of increasing size, records peak resident memory and wall time for
each, and recommends the largest cells-per-side that fits in the memory the run is allowed.

Each probe runs in a child process, so the peak is the child's and a probe that exceeds memory
fails alone. The output is `arena_cost.tsv` and a recommendation, both of which go into the
Phase 1 manifest: the ladder the run used is then a measured consequence of the machine rather
than an undocumented constant.
"""
from __future__ import annotations

import argparse
import multiprocessing
import resource
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from vcclib import scorer
from vcclib.index import CellIndex
from vcclib.manifest import Manifest
from vcclib.parallel import set_memory_cap
from vcclib.seeds import SeedPath
from vcclib.tables import write_table

from . import ladder

#: Columns of `arena_cost.tsv`.
COST_COLUMNS = ("m", "cells_per_side", "control_cells_per_side", "n_perturbations",
                "peak_rss_mb", "seconds", "mb_per_cell", "ok", "detail")

#: Share of total memory an arena call may occupy. The rest is for the parent, the page cache
#: the backed reads rely on, and the second side of the pair.
DEFAULT_MEMORY_SHARE = 0.75


@dataclass(frozen=True)
class Probe:
    """One measured arena call."""

    m: int
    cells_per_side: int
    control_cells: int
    n_perturbations: int
    peak_rss_mb: float
    seconds: float
    ok: bool
    detail: str

    @property
    def mb_per_cell(self) -> float:
        return self.peak_rss_mb / self.cells_per_side if self.cells_per_side else float("nan")

    def as_row(self) -> dict[str, object]:
        return {"m": self.m, "cells_per_side": self.cells_per_side,
                "control_cells_per_side": self.control_cells,
                "n_perturbations": self.n_perturbations, "peak_rss_mb": self.peak_rss_mb,
                "seconds": self.seconds, "mb_per_cell": self.mb_per_cell, "ok": self.ok,
                "detail": self.detail}


def _child(source: str, index_path: str, m: int, control_cells: int, sorted_source: bool,
           root_seed: int, num_threads: int, cap_mb: float,
           queue: multiprocessing.Queue) -> None:
    """One probe, in its own process: split, score, report peak RSS and seconds.

    The child's memory cap is the budget being probed, not the worker default. A cap below the
    budget would make the cap, rather than the scorer, decide the answer — and the first run of
    this module did exactly that, failing the largest rung at 3 GB while measuring a budget of
    24 GB.
    """
    planned = 0
    try:
        set_memory_cap(cap_mb)
        index = CellIndex.load(index_path)
        plan = ladder.plan(index, min_cells=m, requested=(m,), control_cells=control_cells)
        planned = int(plan.cells_per_side.get(m, 0))
        path = SeedPath.root(root_seed).then(phase="calibrate", rep=0)
        split = ladder.split_replicate(index, 0, plan.eligible, path)
        started = time.monotonic()
        engine = scorer.CellEvalScorer(num_threads=num_threads)
        table, cells = ladder.score_rung(engine, source, index, split, m, plan.control_cells,
                                        sorted_source, path.then(m=m))
        seconds = time.monotonic() - started
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
        queue.put({"ok": True, "cells": cells, "seconds": seconds, "peak": peak,
                   "n_perturbations": len(table.perturbations),
                   "control_cells": plan.control_cells, "detail": ""})
    except Exception as error:
        queue.put({"ok": False, "detail": f"{type(error).__name__}: {error}",
                   "planned": planned,
                   "peak": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0})


def probe(source: str | Path, index_path: str | Path, m: int, control_cells: int,
          sorted_source: bool, root_seed: int, cap_mb: float, num_threads: int = -1,
          timeout: float = 7200.0) -> Probe:
    """Run one arena call of rung `m` in a child process and measure it.

    A failed probe still reports the cells per side it *intended*, so the recommendation can
    use it as a ceiling. Discarding it would let the recommendation extrapolate straight past a
    size already known not to work.
    """
    context = multiprocessing.get_context("spawn")
    queue: multiprocessing.Queue = context.Queue()
    process = context.Process(target=_child, args=(str(source), str(index_path), m,
                                                   control_cells, sorted_source, root_seed,
                                                   num_threads, cap_mb, queue))
    started = time.monotonic()
    process.start()
    process.join(timeout)
    if process.is_alive():
        process.kill()
        process.join()
        return Probe(m, 0, control_cells, 0, float("nan"), time.monotonic() - started, False,
                     f"timed out after {timeout:.0f} s")
    result = queue.get() if not queue.empty() else {
        "ok": False, "detail": f"the child exited with code {process.exitcode} and reported "
                               "nothing (very likely the out-of-memory killer)", "peak": 0.0}
    if not result.get("ok"):
        return Probe(m, int(result.get("planned", 0)), control_cells, 0,
                     float(result.get("peak", 0.0)), time.monotonic() - started, False,
                     str(result.get("detail", "")))
    return Probe(m=m, cells_per_side=int(result["cells"]),
                 control_cells=int(result["control_cells"]),
                 n_perturbations=int(result["n_perturbations"]),
                 peak_rss_mb=float(result["peak"]), seconds=float(result["seconds"]), ok=True,
                 detail="")


def recommend(probes: Sequence[Probe], budget_mb: float) -> dict[str, object]:
    """The cells-per-side budget implied by the measured probes.

    Memory is fitted as an affine function of cells per side — a fixed cost for the scorer and
    its imports, plus a slope per cell — over the probes that succeeded. The recommendation is
    the cells per side at which the fit reaches `budget_mb`, floored at the largest size
    actually measured to have worked, so a recommendation is never larger than something that
    failed in practice.
    """
    good = [p for p in probes if p.ok and p.cells_per_side > 0]
    failed = [p for p in probes if not p.ok and p.cells_per_side > 0]
    if len(good) < 2:
        largest = max((p.cells_per_side for p in good), default=0)
        return {"max_cells_per_side": largest, "method": "largest measured call that worked",
                "fixed_mb": float("nan"), "mb_per_cell": float("nan"),
                "budget_mb": budget_mb}
    x = np.array([p.cells_per_side for p in good], dtype=np.float64)
    y = np.array([p.peak_rss_mb for p in good], dtype=np.float64)
    slope, intercept = np.polyfit(x, y, 1)
    implied = (budget_mb - intercept) / slope if slope > 0 else float("inf")
    ceiling = min([p.cells_per_side for p in failed], default=float("inf"))
    recommended = int(max(0.0, min(implied, ceiling - 1 if np.isfinite(ceiling) else implied)))
    return {"max_cells_per_side": recommended, "method": "affine fit of peak RSS in cells",
            "fixed_mb": float(intercept), "mb_per_cell": float(slope),
            "budget_mb": budget_mb, "largest_measured_ok": int(x.max()),
            "smallest_measured_failure": (int(ceiling) if np.isfinite(ceiling) else None)}


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="phase1_ceiling.calibrate", description=__doc__,
                                    formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", type=Path, required=True, help="the h5ad the arena reads")
    parser.add_argument("--index", type=Path, required=True, help="cell_index.npz from phase 0")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--levels", type=int, nargs="+", default=[25, 50, 100, 200, 400],
                        help="rungs to probe, ascending; probing stops after a failure")
    parser.add_argument("--control-cells", type=int, default=0,
                        help="control cells per side, 0 for the whole control half")
    parser.add_argument("--sorted-source", action="store_true",
                        help="the source is phase 0's row-permuted copy")
    parser.add_argument("--memory-share", type=float, default=DEFAULT_MEMORY_SHARE)
    parser.add_argument("--num-threads", type=int, default=-1,
                        help="threads the scorer may use in one call; -1 for every core. "
                             "Arena calls run one at a time because each densifies its input, "
                             "so one call with every core beats several with one each")
    parser.add_argument("--root-seed", type=int, default=20251218)
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    import psutil

    args = parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    total_mb = psutil.virtual_memory().total / 2 ** 20
    budget = total_mb * float(args.memory_share)
    record = Manifest.start("phase1_calibrate", args.root_seed, {
        "source": args.source, "index": args.index, "levels": args.levels,
        "control_cells": args.control_cells, "memory_share": args.memory_share,
        "num_threads": args.num_threads,
        "total_memory_mb": total_mb, "budget_mb": budget,
        "scorer_pin": f"{scorer.PINNED_PACKAGE}=={scorer.PINNED_VERSION}"})

    probes: list[Probe] = []
    for m in sorted(args.levels):
        if not args.quiet:
            print(f"probing rung m = {m} ...", flush=True)
        with record.timed(f"probe_m{m}"):
            result = probe(args.source, args.index, m, args.control_cells, args.sorted_source,
                           args.root_seed, cap_mb=budget, num_threads=args.num_threads)
        probes.append(result)
        if not args.quiet:
            print(f"     {result.cells_per_side} cells/side, peak "
                  f"{result.peak_rss_mb:.0f} MiB, {result.seconds:.0f} s, ok={result.ok} "
                  f"{result.detail}", flush=True)
        if not result.ok:
            record.note(f"probing stopped at m = {m}: {result.detail}")
            break

    advice = recommend(probes, budget)
    write_table(out / "arena_cost.tsv", COST_COLUMNS, [p.as_row() for p in probes],
                sort_by=("m",))
    record.parameters["recommendation"] = advice
    record.add_output("arena_cost.tsv", out / "arena_cost.tsv")
    record.write(out / "manifest_calibrate.json")
    if not args.quiet:
        print(f"\nbudget {budget:.0f} MiB of {total_mb:.0f} MiB total")
        print(f"recommendation: --max-cells-per-side {advice['max_cells_per_side']} "
              f"({advice['method']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())

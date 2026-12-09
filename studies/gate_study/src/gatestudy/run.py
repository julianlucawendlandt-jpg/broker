"""Command line (SPEC 7.9).

    python -m gatestudy.run --config configs/<stage>.yaml check   [--gate G-1 ...] [--write-golden]
    python -m gatestudy.run --config configs/<stage>.yaml train   [--workers N] [--cell T3/M2]
                                                                  [--loops D1,D2,D3,AA]
    python -m gatestudy.run --config configs/<stage>.yaml decide  [--unlocked]
    python -m gatestudy.run --config configs/<stage>.yaml analyse [--unlocked] [--main-config F]
    python -m gatestudy.run --config configs/main.yaml  lock

Thread counts are pinned to 1 before numpy is imported, so results do not depend on thread
scheduling; spawned workers inherit them.
"""
from __future__ import annotations

import os

for _var in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
    os.environ[_var] = "1"

import argparse
import json
import multiprocessing as mp
import sys
from collections import defaultdict
from pathlib import Path

from . import analysis, checks, endpoints, provenance, tsv
from .cache import Cache, MissingEntries
from .config import StudyConfig, load
from .provenance import STUDY_ROOT
from .tasks import realdata
from .train import Task, phase1, phase2

LOOPS = ("D1", "D2", "D3", "AA")


class Refused(RuntimeError):
    pass


def results_dir(cfg: StudyConfig, override: str | None, exploratory: bool = False) -> Path:
    if override:
        return Path(override)
    name = cfg.stage.lower() + ("-EXPLORATORY" if exploratory else "")
    return STUDY_ROOT / "results" / name


def guard(cfg: StudyConfig, command: str, unlocked: bool, results_root: Path) -> None:
    """Isolation rule 7, the preregistration lock, and the pilot's prerequisites."""
    if cfg.stage in ("PILOT", "MAIN"):
        clean = provenance.framework_src_clean()
        if clean is not True:
            raise Refused(f"{cfg.stage}: the framework's src/ must be clean (git status --porcelain"
                          f" -- src is not empty, or not a git checkout)")
    if cfg.stage == "PILOT" and command == "train":
        smoke = results_root / "smoke"
        passed = checks.passed_gates(smoke)
        lacking = [g for g in checks.PILOT_PREREQUISITES if not passed.get(g)]
        if lacking:
            raise Refused(f"PILOT: gates {lacking} have not passed on the smoke stage "
                          f"({smoke / 'checks.tsv'})")
    if cfg.stage == "MAIN":
        import sklearn
        if cfg.sklearn_version != sklearn.__version__:
            raise Refused(f"MAIN: scikit-learn {sklearn.__version__} is installed, the config "
                          f"pins {cfg.sklearn_version}")
        if command in ("decide", "analyse") and not unlocked:
            problems = provenance.check_lock(cfg)
            if problems:
                raise Refused("MAIN: the lock does not match (use --unlocked to run anyway; "
                              "outputs are then EXPLORATORY):\n  " + "\n  ".join(problems))


def cmd_train(cfg: StudyConfig, cache_dir: Path, workers: int, cell: str | None,
              loops: tuple) -> dict:
    tasks = list(cfg.tasks)
    # Fetch every real dataset once here: workers fetching (and downloading) the same files at
    # the same time race on the files and fail.
    for t in tasks:
        if cfg.tasks[t].source != "synthetic":
            realdata.load(t, cfg.data_home, cfg.download)
    units = [(t, r, f) for t, r, fams in endpoints.units_of(cfg, tasks, cell) for f in fams]
    jobs = [Task(str(cfg.path), str(cache_dir), t, r, (f,), loops) for t, r, f in units]
    res1 = _map(phase1, jobs, workers)
    fits = sum(r["fits"] for r in res1)
    if "D2" in loops:
        u_full: dict = defaultdict(list)
        for r in res1:
            for f, u in r["u_full"].items():
                u_full[f"{r['task']}/{f}"].append(u)
        delta = {c: endpoints.delta_star_of(cfg, c, us)[0] for c, us in u_full.items()}
        jobs2 = [Task(str(cfg.path), str(cache_dir), t, r, (f,), loops,
                      ((f, delta[f"{t}/{f}"]),)) for t, r, f in units]
        fits += sum(r["fits"] for r in _map(phase2, jobs2, workers))
    return {"units": len(units), "fits_run": fits, "tasks": tasks}


def _map(fn, jobs: list, workers: int) -> list:
    if workers <= 1:
        return [fn(j) for j in jobs]
    with mp.get_context("spawn").Pool(workers) as pool:
        return list(pool.imap(fn, jobs, chunksize=1))


TABLES = {
    "decisions": (endpoints.DECISION_COLUMNS, endpoints.KEY + ("decision_id", "arm")),
    "gains": (None, endpoints.KEY + ("component",)),
    "aa": (endpoints.AA_COLUMNS, endpoints.KEY + ("component", "shift_k", "arm", "incumbent")),
    "ablations": (endpoints.ABLATION_COLUMNS, endpoints.KEY + ("arm",)),
    "selections": (endpoints.SELECTION_COLUMNS, endpoints.KEY + ("arm",)),
    "configs": (endpoints.CONFIG_COLUMNS, endpoints.KEY + ("config_digest",)),
    "identifiability": (endpoints.IDENT_COLUMNS, endpoints.KEY + ("column",)),
    "fits": (endpoints.FIT_COLUMNS, endpoints.KEY + ("config_digest", "role", "seed_index")),
    "cells": (endpoints.CELL_COLUMNS, ("stage", "task", "family")),
}


def cmd_decide(cfg: StudyConfig, cache_dir: Path, out: Path) -> dict:
    tasks = list(cfg.tasks)
    tables = endpoints.replay_stage(cfg, Cache(cache_dir), tasks)
    for name, (cols, keys) in TABLES.items():
        if cols is None:
            cols = endpoints.GAIN_COLUMNS + endpoints.g_columns(cfg.n_decision)
        tsv.write(out / f"{name}.tsv", tables.get(name, []), cols, keys)
    return {"tasks": tasks, "rows": {k: len(v) for k, v in tables.items()}}


def _cells(out: Path) -> dict:
    return {f"{r['task']}/{r['family']}": r for r in tsv.read(out / "cells.tsv")}


def cmd_analyse(cfg: StudyConfig, cache_dir: Path, out: Path, main_cfg: StudyConfig | None
                ) -> dict:
    need = [n for n in TABLES if not (out / f"{n}.tsv").exists()]
    if need:
        raise Refused(f"run decide first: missing {', '.join(f'{n}.tsv' for n in need)}")
    t = {n: tsv.read(out / f"{n}.tsv") for n in TABLES}
    cells = _cells(out)
    hyp = analysis.hypotheses(cfg, t["decisions"], t["ablations"], t["selections"], cells)
    tsv.write(out / "hypotheses.tsv", hyp, analysis.HYP_COLUMNS, ("id",))
    val = analysis.validity(cfg, t["aa"], t["identifiability"], t["gains"], cells)
    tsv.write(out / "validity.tsv", val, analysis.VAL_COLUMNS,
              ("id", "task", "family", "arm", "k", "S"))
    sens = analysis.sensitivity(cfg, t["decisions"], t["gains"], t["ablations"],
                                t["selections"], cells)
    tsv.write(out / "sensitivity.tsv", sens, analysis.SENS_COLUMNS,
              ("id", "variant", "task", "family"))
    exp = {
        "X1": analysis.x1(cfg, t["decisions"], cells),
        "X2": analysis.x2(cfg, t["selections"]),
        "X3": analysis.x3_rows(cfg, x3_results(cfg, cache_dir)),
        "X4": analysis.x4(cfg, t["gains"], cells),
        "X5": analysis.x5(cfg, t["decisions"]),
        "X6": analysis.x6(cfg, t["ablations"], t["identifiability"]),
        "X7": analysis.x7(cfg, t["gains"], cells),
        "oc": analysis.oc_rows(cfg, t["decisions"], cells),
        "frontier": analysis.frontier(cfg, t["gains"], cells, t["decisions"]),
    }
    analysis.write_all(cfg, out, exp)
    info: dict = {"hypotheses": {r["id"]: {"estimate": r["estimate"], "p": r["p"]}
                                 for r in hyp}}
    if cfg.stage == "PILOT":
        summary = analysis.pilot_summary(cfg, main_cfg, t["decisions"], t["gains"], t["fits"],
                                         t["configs"], t["ablations"], cells)
        (out / "pilot_summary.json").write_text(
            json.dumps(summary, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
        info["pilot_summary"] = str(out / "pilot_summary.json")
    return info


def x3_results(cfg: StudyConfig, cache_dir: Path) -> list[tuple[str, str, int, float]]:
    """X3: evalcore.compare.evidence on the V1 A/A pairs of the classification tasks, with
    validation examples as cases, seed indices as runs and correctness as success."""
    import numpy as np

    from .framework import OVERALL, EvalData, EvalSpec, case_paired_evidence
    from .tasks.registry import build
    from .train import UnitStore, full_config
    from .types import CLASSIFICATION, SEED_OFFSET
    cache = Cache(cache_dir)
    out = []
    spec = EvalSpec()
    for t, r, fams in endpoints.units_of(cfg, list(cfg.tasks)):
        if cfg.tasks[t].kind != CLASSIFICATION:
            continue
        data = build(cfg, t, cfg.stage, r)
        for f in fams:
            store = UnitStore(cfg, cache, data, f)
            full = full_config(f)
            ys = [store.shard(full, s, "DECISION") for s in range(cfg.n_aa)]
            xs = [store.shard(full, SEED_OFFSET["AA"] + s, "AA") for s in range(cfg.n_aa)]
            if any(e["meta"]["status"] != "OK" for e in ys + xs):
                out.append((t, f, r, float("nan")))
                continue
            k = len(data.splits.shards[0])
            n = cfg.n_aa * k
            cases = tuple(f"s{s:02d}i{i:06d}" for s in range(cfg.n_aa) for i in range(k))
            case = np.concatenate([np.arange(n), np.arange(n)])
            success = np.concatenate([np.concatenate([e["correct"] for e in ys]),
                                      np.concatenate([e["correct"] for e in xs])])
            run = np.tile(np.repeat([str(s) for s in range(cfg.n_aa)], k), 2)
            data_x3 = EvalData(cases=cases, slices={}, case=case,
                               version=["Y"] * n + ["X"] * n, run=run, success=success,
                               stage=np.where(success, "", "WRONG"), versions=("Y", "X"))
            ev = case_paired_evidence(data_x3, "Y", "X", OVERALL, spec, cfg.alpha, spec.n_perm)
            out.append((t, f, r, float(ev["p"]) if ev["status"] == "EVALUATED"
                        else float("nan")))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="gatestudy.run")
    ap.add_argument("--config", required=True)
    ap.add_argument("--cache-dir", default=None)
    ap.add_argument("--results-dir", default=None)
    sub = ap.add_subparsers(dest="command", required=True)
    c = sub.add_parser("check")
    c.add_argument("--gate", nargs="*", default=None)
    c.add_argument("--write-golden", action="store_true")
    t = sub.add_parser("train")
    t.add_argument("--workers", type=int, default=None)
    t.add_argument("--cell", default=None)
    t.add_argument("--loops", default=",".join(LOOPS))
    d = sub.add_parser("decide")
    d.add_argument("--unlocked", action="store_true")
    a = sub.add_parser("analyse")
    a.add_argument("--unlocked", action="store_true")
    a.add_argument("--main-config", default=None)
    sub.add_parser("lock")
    args = ap.parse_args(argv)

    start = provenance.now()
    try:
        strict = args.command != "check"
        cfg = load(args.config, strict=strict)
        unlocked = bool(getattr(args, "unlocked", False))
        out = results_dir(cfg, args.results_dir, exploratory=unlocked and cfg.stage == "MAIN")
        cache_dir = Path(args.cache_dir) if args.cache_dir else STUDY_ROOT / "cache"
        guard(cfg, args.command, unlocked, out.parent)
        extra: dict = {"exploratory": unlocked and cfg.stage == "MAIN"}
        if args.command == "check":
            gates = tuple(args.gate) if args.gate else tuple(
                g for g in checks.ALL_GATES if g != "G-5" or cfg.stage == "PILOT")
            res, rows = checks.run(gates, cfg, out, args.write_golden)
            prev = {(r["gate"], r["check"]): r for r in (tsv.read(out / "checks.tsv")
                                                         if (out / "checks.tsv").exists() else [])
                    if r["gate"] not in gates}
            all_rows = list(prev.values()) + rows
            tsv.write(out / "checks.tsv", all_rows, checks.CHECK_COLUMNS, ("gate",))
            extra["gates"] = res
            for r in rows:
                print(f"{r['gate']}\t{tsv.fmt(r['passed'])}\t{r['check']}\t{r['value']}")
        elif args.command == "train":
            loops = tuple(x.strip() for x in args.loops.split(",") if x.strip())
            bad = [x for x in loops if x not in LOOPS]
            if bad:
                raise Refused(f"unknown loops {bad}; choose from {LOOPS}")
            extra.update(cmd_train(cfg, cache_dir, args.workers or cfg.workers, args.cell,
                                   loops))
        elif args.command == "decide":
            extra.update(cmd_decide(cfg, cache_dir, out))
        elif args.command == "analyse":
            main_cfg = load(args.main_config, strict=False) if args.main_config else None
            extra.update(cmd_analyse(cfg, cache_dir, out, main_cfg))
        elif args.command == "lock":
            if cfg.stage != "MAIN":
                raise Refused("lock: only configs/main.yaml (stage MAIN) is locked")
            extra["lock_file"] = str(provenance.write_lock(cfg))
        provenance.record(out, args.command, cfg, start, extra)
        if args.command == "check" and not all(extra["gates"].values()):
            return 1
    except (Refused, MissingEntries) as err:
        print(f"refused: {err}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

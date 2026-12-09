"""Acceptance gates G-1 to G-8 (SPEC 9.1) and the framework pins (SPEC 9.2).

Each gate returns (passed, detail rows). G-2 runs the smoke stage in fresh processes; G-5 and G-8
read a stage's results; the others are self-contained.
"""
from __future__ import annotations

import ast
import math
import os
import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from scipy import stats as sps

from . import gate, identify, stats, tsv
from .config import StudyConfig
from .framework import (
    OVERALL,
    TOL,
    EvalData,
    EvalSpec,
    case_paired_evidence,
    comparison_verdict,
    contrast_se,
    contrast_status,
    core_holm,
    derive,
    derive_seed,
    holm,
    spectrum,
    wilson,
)
from .provenance import PACKAGE_DIR, STUDY_ROOT
from .types import ABSENT, RECOVERABLE, UNDERPOWERED

GOLDEN = STUDY_ROOT / "tests" / "golden"
FORBIDDEN = ("data", "service", "storage", "sources", "model", "analysis")
FRAMEWORK = ("core", "evalcore")
# Recorded with the framework at set-up (core 0.1.0, evalcore 0.2.0), pins 5 and 6.
WILSON_5_100 = (0.02154367915436796, 0.11175046923191913)
DERIVE_SEED_PIN = (("pin", "a", 1), 1507440266945457201)
DERIVE_RANDOM_PIN = (("pin", "a", 1), 0.16343700123143934)
PIN_ROOT = 20261208
# Columns that legitimately differ between runs (G-2): wall-clock fit times.
VOLATILE = {"fits.tsv": ("seconds",)}


def row(gate_id: str, check: str, passed: bool | None, value: Any = "", threshold: Any = ""
        ) -> dict:
    return {"gate": gate_id, "check": check, "passed": passed, "value": value,
            "threshold": threshold}


# --- G-1 -----------------------------------------------------------------------------------------

def _private(name: str) -> bool:
    """A leading underscore marks a private name; dunders such as __version__ are public."""
    return name.startswith("_") and not (name.startswith("__") and name.endswith("__"))


def boundary_problems(package_dir: Path = PACKAGE_DIR) -> list[str]:
    """Isolation rule 2: only framework.py imports core or evalcore; no forbidden framework
    package; no private framework name; no `src.` imports."""
    out = []
    for p in sorted(package_dir.rglob("*.py")):
        rel = p.relative_to(package_dir).as_posix()
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        for node in ast.walk(tree):
            mods: list[tuple[str, list[str]]] = []
            if isinstance(node, ast.Import):
                mods = [(a.name, []) for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                mods = [(node.module, [a.name for a in node.names])]
            for mod, names in mods:
                top = mod.split(".")[0]
                if top == "src":
                    out.append(f"{rel}: `src.` import {mod}")
                if top in FORBIDDEN:
                    out.append(f"{rel}: imports forbidden framework package {mod}")
                if top in FRAMEWORK:
                    if rel != "framework.py":
                        out.append(f"{rel}: imports {mod}; only framework.py may")
                    if any(_private(part) for part in mod.split(".")[1:]) or any(
                            _private(n) for n in names):
                        out.append(f"{rel}: imports a private framework name from {mod}")
    return out


def g1() -> tuple[bool, list[dict]]:
    problems = boundary_problems()
    return not problems, [row("G-1", p, False) for p in problems] or [
        row("G-1", "boundary scan of src/gatestudy", True)]


# --- G-2 -----------------------------------------------------------------------------------------

def _run_stage(config: Path, cache: Path, results: Path, workers: int) -> None:
    env = {**os.environ}
    for cmd in (["train", "--workers", str(workers)], ["decide"], ["analyse"]):
        subprocess.run([sys.executable, "-m", "gatestudy.run", "--config", str(config),
                        "--cache-dir", str(cache), "--results-dir", str(results), *cmd],
                       check=True, env=env)


def _tables(results: Path) -> dict[str, list[str]]:
    out = {}
    for p in sorted(results.rglob("*.tsv")):
        rel = p.relative_to(results).as_posix()
        lines = p.read_text(encoding="utf-8").splitlines()
        drop = VOLATILE.get(rel, ())
        if drop and lines:
            head = lines[0].split("\t")
            keep = [i for i, c in enumerate(head) if c not in drop]
            lines = ["\t".join(f[i] for i in keep) for f in (ln.split("\t") for ln in lines)]
        out[rel] = lines
    return out


def g2(config: Path, write_golden: bool = False) -> tuple[bool, list[dict]]:
    """The smoke stage twice in fresh processes, with 1 and 4 workers: every TSV byte-identical
    across the runs (fit seconds masked) and equal to tests/golden/."""
    tmp = Path(tempfile.mkdtemp(prefix="gatestudy_g2_"))
    try:
        runs = {}
        for w in (1, 4):
            _run_stage(config, tmp / f"cache{w}", tmp / f"results{w}", w)
            runs[w] = _tables(tmp / f"results{w}")
        rows = []
        same = runs[1] == runs[4]
        diff = sorted(k for k in set(runs[1]) | set(runs[4]) if runs[1].get(k) != runs[4].get(k))
        rows.append(row("G-2", "workers 1 and 4 give identical tables", same,
                        ",".join(diff) or "all equal"))
        if write_golden:
            if GOLDEN.exists():
                shutil.rmtree(GOLDEN)
            shutil.copytree(tmp / "results1", GOLDEN,
                            ignore=shutil.ignore_patterns("provenance.json"))
            rows.append(row("G-2", "golden files written", None, str(GOLDEN)))
            return same, rows
        if not GOLDEN.exists():
            rows.append(row("G-2", "tests/golden/ exists", False, "missing: run check "
                            "--gate G-2 --write-golden on a reviewed smoke run"))
            return False, rows
        gold = _tables(GOLDEN)
        gdiff = sorted(k for k in set(gold) | set(runs[1]) if gold.get(k) != runs[1].get(k))
        rows.append(row("G-2", "tables equal tests/golden/", not gdiff,
                        ",".join(gdiff) or "all equal"))
        return same and not gdiff, rows
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --- G-3 and G-4 ---------------------------------------------------------------------------------

def _t_tests(g: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vectorised stats.t_test over rows (no zero-sd rows occur with continuous draws)."""
    S = g.shape[1]
    gbar = g.mean(axis=1)
    sd = g.std(axis=1, ddof=1)
    p = sps.t.sf(gbar * math.sqrt(S) / sd, S - 1)
    return gbar, sd, p


def _power_vec(delta: float, S: int, sd: np.ndarray, alpha: float) -> np.ndarray:
    crit = sps.t.ppf(1.0 - alpha, S - 1)
    return sps.nct.sf(crit, S - 1, delta * math.sqrt(S) / sd)


def sequential_vec(g: np.ndarray, delta_star: float, alpha: float, power_target: float,
                   looks: tuple, futility_power: float) -> np.ndarray:
    """VERDICT_SEQ labels for every row of g, vectorised (checked against gate.sequential)."""
    n = g.shape[0]
    label = np.full(n, UNDERPOWERED, dtype=object)
    open_ = np.ones(n, dtype=bool)
    a = alpha / len(looks)
    for S in looks:
        _, sd, p = _t_tests(g[:, :S])
        rec = open_ & (p <= a)
        label[rec] = RECOVERABLE
        open_ &= ~rec
        absent = open_ & (_power_vec(delta_star, S, sd, a) >= power_target)
        label[absent] = ABSENT
        open_ &= ~absent
        open_ &= ~(_power_vec(delta_star, looks[-1], sd, a) < futility_power)
    return label


def g3(cfg: StudyConfig, n_rep: int = 100_000) -> tuple[bool, list[dict]]:
    """Null control: g_s ~ N(0, 1); P(RECOVERABLE) Wilson upper bound <= alpha + 0.005 for
    VERDICT@S (S = 5, 10, 20) and VERDICT_SEQ. VERDICT_SEQ depends on delta_star / sigma, which
    the spec does not fix; it is checked at 0.25, 0.5 and 1. Heavy tails (t, 3 df) reported."""
    thr = cfg.alpha + 0.005
    rows, ok = [], True
    for dist in ("normal", "t3"):
        gen = derive(cfg.root_seed, "G-3", dist)
        g = (gen.standard_normal((n_rep, cfg.n_decision)) if dist == "normal"
             else gen.standard_t(3, (n_rep, cfg.n_decision)))
        checks: list[tuple[str, np.ndarray]] = []
        for S in (5, 10, 20):
            _, _, p = _t_tests(g[:, :S])
            checks.append((f"VERDICT@{S}", p <= cfg.alpha))
        for rel in (0.25, 0.5, 1.0):
            lab = sequential_vec(g, rel, cfg.alpha, cfg.power_target, cfg.looks,
                                 cfg.futility_power)
            checks.append((f"VERDICT_SEQ (delta_star = {rel} sigma)", lab == RECOVERABLE))
            if dist == "normal" and rel == 0.5:
                ok &= _cross_check(cfg, g[:1000], rel, lab[:1000], rows)
        for name, hit in checks:
            k = int(hit.sum())
            hi = wilson(k, n_rep)[1]
            passed = hi <= thr if dist == "normal" else None
            if passed is False:
                ok = False
            rows.append(row("G-3", f"{dist}: {name} P(RECOVERABLE)", passed,
                            f"{k / n_rep:.5f} (upper {hi:.5f})", thr))
    return ok, rows


def _cross_check(cfg: StudyConfig, g: np.ndarray, rel: float, lab: np.ndarray,
                 rows: list) -> bool:
    ref = np.array([gate.sequential(x, rel, cfg.alpha, cfg.power_target, cfg.looks,
                                    cfg.futility_power)[0].label for x in g], dtype=object)
    same = bool(np.all(ref == lab))
    rows.append(row("G-3", "vectorised VERDICT_SEQ equals gate.sequential on 1,000 draws", same))
    return same


def g4(cfg: StudyConfig, n_rep: int = 100_000) -> tuple[bool, list[dict]]:
    """Power formula: g_s ~ N(mu, 1), mu in {0.5, 1, 2}; |detection rate - power_t(true sigma)|
    <= 0.01 at S = 5, 10, 20."""
    rows, ok = [], True
    for mu in (0.5, 1.0, 2.0):
        g = derive(cfg.root_seed, "G-4", repr(mu)).standard_normal((n_rep, cfg.n_decision)) + mu
        for S in (5, 10, 20):
            _, _, p = _t_tests(g[:, :S])
            rate = float(np.mean(p <= cfg.alpha))
            pw = stats.power_t(mu, S, 1.0, cfg.alpha)
            passed = abs(rate - pw) <= 0.01
            ok &= passed
            rows.append(row("G-4", f"mu = {mu} sigma, S = {S}", passed,
                            f"simulated {rate:.4f}, power_t {pw:.4f}", 0.01))
    return ok, rows


# --- G-5 -----------------------------------------------------------------------------------------

def g5(results: Path) -> tuple[bool, list[dict]]:
    """Pilot projection of V5 (from analyse on PILOT, pilot_summary.json): each cell passes, or is
    marked exploratory at lock. The gate passes once every cell has a decision."""
    import json
    path = results / "pilot_summary.json"
    if not path.exists():
        return False, [row("G-5", "pilot_summary.json exists", False, str(path))]
    proj = json.loads(path.read_text(encoding="utf-8"))["v5_projection"]
    rows = [row("G-5", f"{cell}: projected V5", v["passes"],
                v["share_se_le_delta_star_over_4"], 0.95)
            for cell, v in sorted(proj.items())]
    undecided = [r for r in rows if r["passed"] is None]
    return not undecided, rows + [row("G-5", "cells failing the projection are exploratory at "
                                        "lock", None, ",".join(sorted(
                                            c for c, v in proj.items() if v["passes"] is False)))]


# --- G-6 -----------------------------------------------------------------------------------------

def identifiability_designs(root: int = PIN_ROOT, n: int = 5000) -> list[tuple[str, bool, str]]:
    """(case, passed, detail) for the fixed designs of G-6."""
    gen = derive(root, "G-6")
    a, b, c = gen.standard_normal((3, n))
    e = gen.standard_normal(n)
    out = []

    def run(cols: dict, onehot: frozenset = frozenset()) -> Any:
        names, X, comps = [], [], {}
        for comp, arrs in cols.items():
            idx = []
            for k, v in enumerate(arrs):
                names.append(f"{comp}.{k}")
                X.append(v)
                idx.append(len(names) - 1)
            comps[comp] = tuple(idx)
        return identify.analyse(np.column_stack(X), names, comps, onehot)

    r = run({"x1": [a], "x2": [a.copy()], "x3": [c]})
    out.append(("exact duplicate is NON_IDENTIFIABLE",
                r.component_status["x1"] == r.component_status["x2"] == "NON_IDENTIFIABLE"
                and r.group_of("x1") == ("x1", "x2") and r.component_status["x3"] == "IDENTIFIED",
                str(dict(r.component_status))))
    r = run({"x1": [a], "x2": [b], "x3": [a + b]})
    out.append(("x3 = x1 + x2 is NON_IDENTIFIABLE",
                all(r.component_status[k] == "NON_IDENTIFIABLE" for k in ("x1", "x2", "x3")),
                str(dict(r.component_status))))
    level = gen.integers(0, 4, n)
    dummies = [(level == k).astype(float) for k in range(4)]
    r = run({"g": dummies, "x": [c]}, frozenset({"g"}))
    out.append(("reference-coded one-hot group has no NON_IDENTIFIABLE",
                "NON_IDENTIFIABLE" not in r.component_status.values()
                and list(r.column_status.values()).count("REFERENCE") == 1,
                str(dict(r.component_status))))
    r = run({"z": [np.zeros(n)], "x": [c]})
    out.append(("a zero-variance column is dropped",
                r.column_status["z.0"] == identify.ZERO_VARIANCE
                and r.component_status["x"] == "IDENTIFIED", str(dict(r.column_status))))
    r = run({"x1": [a], "x2": [b], "x3": [c]})
    out.append(("independent columns are IDENTIFIED",
                all(v == "IDENTIFIED" for v in r.component_status.values()),
                str(dict(r.component_status))))
    rho = 0.999
    r = run({"x1": [a], "x2": [rho * a + math.sqrt(1 - rho * rho) * e]})
    out.append(("rho = 0.999 is WEAKLY_IDENTIFIED",
                r.component_status["x2"] == "WEAKLY_IDENTIFIED" and r.linked("x2"),
                str(dict(r.component_status))))
    return out


def g6() -> tuple[bool, list[dict]]:
    res = identifiability_designs()
    return all(p for _, p, _ in res), [row("G-6", name, p, d) for name, p, d in res]


# --- G-7 -----------------------------------------------------------------------------------------

def _pin1() -> tuple[bool, str]:
    spec = EvalSpec(alpha=0.05, power_target=0.8)
    cases = [({"p": 0.01, "power": 0.1}, RECOVERABLE), ({"p": 0.5, "power": 0.9}, ABSENT),
             ({"p": 0.5, "power": 0.5}, UNDERPOWERED), ({"p": 0.05, "power": 0.0}, RECOVERABLE)]
    got = [comparison_verdict({"status": "EVALUATED", "delta": 1.0, **ev}, None, spec).label
           for ev, _ in cases]
    reads_only = (comparison_verdict({"status": "EVALUATED", "delta": 1.0, "p": 0.5,
                                      "power": 0.85}, None,
                                     EvalSpec(alpha=0.05, power_target=0.8, delta_star=0.5,
                                              n_perm=7, min_cases=99)).label == ABSENT)
    adjusted = comparison_verdict({"status": "EVALUATED", "delta": 1.0, "p": 0.01,
                                   "power": 0.1}, 0.2, spec).label == UNDERPOWERED
    ok = got == [c for _, c in cases] and reads_only and adjusted
    return ok, f"labels {got}"


def _pin2() -> tuple[bool, str]:
    p = [0.01, 0.04, 0.03, 0.2]
    a = holm(p)
    b = core_holm({f"h{i}": v for i, v in enumerate(p)})
    same = all(math.isclose(a[i], b[f"h{i}"], rel_tol=0, abs_tol=1e-15) for i in range(len(p)))
    nan = holm([0.01, math.nan, 0.04])
    nan_ok = math.isnan(nan[1]) and math.isclose(nan[0], 0.02) and math.isclose(nan[2], 0.04)
    return same and nan_ok, f"holm {a}, with NaN {nan}"


def _pin3() -> tuple[bool, str]:
    ok = (contrast_status(math.inf, 10.0) == "NON_IDENTIFIABLE"
          and contrast_status(10.5, 10.0) == "WEAKLY_IDENTIFIED"
          and contrast_status(10.0, 10.0) == "IDENTIFIED")
    return ok, "inf, 10.5, 10.0 against 10.0"


def _pin4() -> tuple[bool, str]:
    J = np.array([[1.0, 0.0], [0.0, 1.0], [1.0, 1.0]])
    info = J @ J.T                      # 3 x 3, rank 2
    sp = spectrum(info, TOL)
    one = len(sp.null_directions) == 1
    se = contrast_se(info, sp.null_directions[0], TOL) if one else 0.0
    return one and math.isinf(se), f"{len(sp.null_directions)} null directions, se {se}"


def _pin5() -> tuple[bool, str]:
    w = wilson(5, 100)
    return w == WILSON_5_100, f"{w}"


def _pin6() -> tuple[bool, str]:
    s = derive_seed(PIN_ROOT, *DERIVE_SEED_PIN[0])
    x = float(derive(PIN_ROOT, *DERIVE_RANDOM_PIN[0]).random())
    return s == DERIVE_SEED_PIN[1] and x == DERIVE_RANDOM_PIN[1], f"{s}, {x}"


def _pin7() -> tuple[bool, str]:
    n = 30
    cases = tuple(f"c{i:02d}" for i in range(n))
    gen = derive(PIN_ROOT, "pin7")
    case = np.concatenate([np.arange(n), np.arange(n)])
    version = ["Y"] * n + ["X"] * n
    success = gen.random(2 * n) < 0.7
    data = EvalData(cases=cases, slices={}, case=case, version=version, run=["0"] * (2 * n),
                    success=success, stage=["" if s else "FAIL" for s in success],
                    versions=("Y", "X"))
    ev = case_paired_evidence(data, "Y", "X", OVERALL, EvalSpec(n_perm=200, n_sim=20), 0.05, 200)
    keys = {"status", "delta", "p", "power"}
    return keys <= set(ev), f"keys {sorted(ev)}"


PINS: dict[str, Callable[[], tuple[bool, str]]] = {
    "1 comparison rule order, reads alpha and power_target only": _pin1,
    "2 evalcore holm equals core holm; NaN stays NaN": _pin2,
    "3 contrast_status thresholds": _pin3,
    "4 spectrum: one null direction of a rank-2 3x3; contrast_se inf along it": _pin4,
    "5 wilson(5, 100) equals the recorded value": _pin5,
    "6 derive and derive_seed give the recorded values": _pin6,
    "7 case_paired_evidence returns status, delta, p, power": _pin7,
}


def g7() -> tuple[bool, list[dict]]:
    rows, ok = [], True
    for name, fn in PINS.items():
        passed, detail = fn()
        ok &= passed
        rows.append(row("G-7", name, passed, detail))
    return ok, rows


# --- G-8 -----------------------------------------------------------------------------------------

def g8(results: Path) -> tuple[bool, list[dict]]:
    """Fit health: FAILED fits <= 1 % per cell; unseen-class and ConvergenceWarning rates
    reported."""
    path = results / "fits.tsv"
    if not path.exists():
        return False, [row("G-8", "fits.tsv exists", False, str(path))]
    acc: dict = defaultdict(lambda: [0, 0, 0, 0])
    for r in tsv.read(path):
        a = acc[f"{r['task']}/{r['family']}"]
        a[0] += 1
        a[1] += r["status"] == "FAILED"
        a[2] += int(r["unseen_class"]) > 0
        a[3] += int(r["warnings"]) > 0
    rows, ok = [], True
    for cell, (n, failed, unseen, warned) in sorted(acc.items()):
        passed = failed / n <= 0.01
        ok &= passed
        rows.append(row("G-8", f"{cell}: FAILED share", passed, failed / n, 0.01))
        rows.append(row("G-8", f"{cell}: fits with an unseen class", None, unseen / n))
        rows.append(row("G-8", f"{cell}: fits with a ConvergenceWarning", None, warned / n))
    return ok, rows


CHECK_COLUMNS = ("gate", "check", "passed", "value", "threshold")
ALL_GATES = ("G-1", "G-2", "G-3", "G-4", "G-5", "G-6", "G-7", "G-8")
PILOT_PREREQUISITES = ("G-1", "G-2", "G-3", "G-4", "G-6", "G-7", "G-8")


def run(gates: tuple, cfg: StudyConfig, results: Path, write_golden: bool = False
        ) -> tuple[dict[str, bool], list[dict]]:
    out, rows = {}, []
    for g in gates:
        if g == "G-1":
            ok, r = g1()
        elif g == "G-2":
            ok, r = g2(cfg.path, write_golden)
        elif g == "G-3":
            ok, r = g3(cfg)
        elif g == "G-4":
            ok, r = g4(cfg)
        elif g == "G-5":
            ok, r = g5(results)
        elif g == "G-6":
            ok, r = g6()
        elif g == "G-7":
            ok, r = g7()
        elif g == "G-8":
            ok, r = g8(results)
        else:
            raise ValueError(f"unknown gate {g!r}")
        out[g] = bool(ok)
        rows += r
        rows.append(row(g, "GATE", bool(ok)))
    return out, rows


def passed_gates(results: Path) -> dict[str, bool]:
    path = results / "checks.tsv"
    if not path.exists():
        return {}
    return {r["gate"]: tsv.flag(r["passed"]) for r in tsv.read(path) if r["check"] == "GATE"}

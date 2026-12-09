"""The study's analyses (SPEC 3, 5.4-5.9): H1-H5, V1-V5, X1-X7, the sensitivity analyses of 5.7,
the tables behind the figures of 5.9, and the pilot summary of 8.1.

Inputs are the tables `decide` wrote; X3 alone reads the cache (per-example correctness). The
independent unit of inference is the block (task, replicate); per-family records are summed
within their block, and bootstrap intervals resample blocks within task strata.
"""
from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np

from . import oracle, stats, tsv
from .config import StudyConfig
from .endpoints import d1_cell, g_columns
from .framework import derive, holm
from .loops.single import Pair, error
from .loops.single import decisions as d1_decisions
from .rules import Arm, Context
from .tasks import synthetic
from .types import NOT_EVALUATED, RECOVERABLE, UNDERPOWERED, Config, Truth, UnitKey

AGG = "*"
HYP_COLUMNS = ("stage", "task", "family", "replicate", "id", "estimate", "ci_lo", "ci_hi", "p",
               "p_holm", "rejected")
VAL_COLUMNS = ("stage", "task", "family", "replicate", "id", "arm", "k", "S", "n", "rate",
               "ci_lo", "ci_hi", "forecast", "threshold", "passed", "note")


# --- block-level comparisons ------------------------------------------------------------------

def _blocks(rows: Iterable[Mapping[str, str]]) -> dict[tuple[str, int], list[Mapping[str, str]]]:
    out: dict[tuple[str, int], list] = defaultdict(list)
    for r in rows:
        out[(r["task"], int(r["replicate"]))].append(r)
    return out


def errors_by_block(rows: Sequence[Mapping[str, str]], arm: str,
                    keep: Callable[[Mapping[str, str]], bool] = lambda r: True,
                    cost_wrong_y: float = 1.0) -> dict[tuple[str, int], tuple[float, int]]:
    """(errors, decisions outside the zone) per block for one arm. cost_wrong_y weights a choice
    of Y with mu >= delta_star (a missed gain) against a retained null (X with mu <= 0)."""
    out: dict[tuple[str, int], list[float]] = defaultdict(lambda: [0.0, 0])
    for r in rows:
        if r["arm"] != arm or not keep(r):
            continue
        e = tsv.num(r["error"])
        acc = out[(r["task"], int(r["replicate"]))]   # the block exists even if all in the zone
        if math.isnan(e):
            continue
        acc[0] += (cost_wrong_y if r["region"] == "X" else 1.0) * e
        acc[1] += 1
    return {b: (v[0], int(v[1])) for b, v in out.items()}


def paired_test(d: Mapping, n: Mapping, root: int, test_id: str, n_flip: int, n_boot: int,
                alternative: str = "two-sided", margin: float = 0.0) -> dict[str, float]:
    """Estimate sum(d) / sum(n), the sign-flip p of the block differences d_u - margin n_u, and
    the stratified cluster-bootstrap interval of the estimate."""
    blocks = sorted(set(d) & set(n))
    if not blocks:
        return {"estimate": math.nan, "ci_lo": math.nan, "ci_hi": math.nan, "p": math.nan}
    dv = np.array([d[b] for b in blocks], dtype=np.float64)
    nv = np.array([n[b] for b in blocks], dtype=np.float64)
    total_n = nv.sum()
    est = float(dv.sum() / total_n) if total_n > 0 else math.nan
    p = stats.sign_flip(dv - margin * nv, n_flip, derive(root, "flip", test_id), alternative)
    vals = np.column_stack([dv, nv])
    ids = np.arange(len(blocks))
    strata = np.array([b[0] for b in blocks])

    def stat(v: np.ndarray) -> float:
        s = v[:, 1].sum()
        return float(v[:, 0].sum() / s) if s > 0 else math.nan

    lo, hi = stats.cluster_bootstrap(vals, ids, strata, stat, n_boot,
                                     derive(root, "boot", test_id))
    return {"estimate": est, "ci_lo": lo, "ci_hi": hi, "p": p}


def compare_arms(rows: Sequence[Mapping[str, str]], a: str, b: str, root: int, test_id: str,
                 cfg: StudyConfig, keep: Callable = lambda r: True, cost_wrong_y: float = 1.0,
                 alternative: str = "two-sided", margin: float = 0.0) -> dict[str, float]:
    ea = errors_by_block(rows, a, keep, cost_wrong_y)
    eb = errors_by_block(rows, b, keep, cost_wrong_y)
    for blk in set(ea) | set(eb):
        if ea.get(blk, (0, 0))[1] != eb.get(blk, (0, 0))[1]:
            raise AssertionError(f"{test_id}: arms {a} and {b} scored different decisions in "
                                 f"block {blk}")
    d = {blk: ea[blk][0] - eb[blk][0] for blk in ea if blk in eb}
    n = {blk: ea[blk][1] for blk in ea if blk in eb}
    return paired_test(d, n, root, test_id, int(cfg.analysis["n_flip"]),
                       int(cfg.analysis["n_boot"]), alternative, margin)


def hypotheses(cfg: StudyConfig, decisions: Sequence[Mapping[str, str]],
               ablations: Sequence[Mapping[str, str]], selections: Sequence[Mapping[str, str]],
               cells: Mapping[str, Mapping[str, str]]) -> list[dict]:
    root, A = cfg.root_seed, cfg.analysis
    s_max = cfg.n_decision
    d1 = [r for r in decisions if r["loop"] == "D1"]
    res: dict[str, dict] = {}
    res["H1"] = compare_arms(d1, "VERDICT_SEQ", "NAIVE@SBAR", root, "H1", cfg)
    res["H2"] = compare_arms(d1, "VERDICT_SEQ", "SIG@SBAR", root, "H2", cfg)
    h3a = compare_arms(d1, "VERDICT_SEQ", f"VERDICT@{s_max}", root, "H3a", cfg,
                       alternative="less", margin=float(A["ni_margin"]))
    # H3(b): c_u = seeds read by VERDICT_SEQ - cap x k_u, k_u all D1 decisions of the block.
    seq = [r for r in d1 if r["arm"] == "VERDICT_SEQ"]
    seeds: dict = defaultdict(float)
    count: dict = defaultdict(int)
    for r in seq:
        b = (r["task"], int(r["replicate"]))
        seeds[b] += float(r["seeds_read"])
        count[b] += 1
    cap = float(A["seed_cap_h3"])
    h3b = paired_test({b: seeds[b] for b in seeds}, {b: count[b] for b in count}, root, "H3b",
                      int(A["n_flip"]), int(A["n_boot"]), "less", margin=cap)
    res["H3a"], res["H3b"] = h3a, h3b
    res["H3"] = {"estimate": h3a["estimate"], "ci_lo": h3a["ci_lo"], "ci_hi": h3a["ci_hi"],
                 "p": max(h3a["p"], h3b["p"])}
    # H4: joint-drop error, VERDICT grouped minus VERDICT_NOID, summed over families per block.
    e3: dict = defaultdict(dict)
    for r in ablations:
        if r["joint_error"] in ("TRUE", "FALSE"):
            e3[(r["task"], int(r["replicate"]), r["family"])][r["arm"]] = tsv.flag(r["joint_error"])
    d4: dict = defaultdict(float)
    n4: dict = defaultdict(int)
    va, vb = f"VERDICT@{cfg.s0}", f"VERDICT_NOID@{cfg.s0}"
    for (task, rep, _), arms in e3.items():
        if va in arms and vb in arms:
            d4[(task, rep)] += float(arms[va]) - float(arms[vb])
            n4[(task, rep)] += 1
    res["H4"] = paired_test(d4, n4, root, "H4", int(A["n_flip"]), int(A["n_boot"]))
    # H5: regret / delta_star, VERDICT_SEQ minus NAIVE@SBAR, summed over the D3 families.
    reg: dict = defaultdict(dict)
    for r in selections:
        reg[(r["task"], int(r["replicate"]), r["family"])][r["arm"]] = tsv.num(r["regret"])
    d5: dict = defaultdict(float)
    n5: dict = defaultdict(int)
    for (task, rep, fam), arms in reg.items():
        ds = tsv.num(cells[f"{task}/{fam}"]["delta_star"])
        if "VERDICT_SEQ" in arms and "NAIVE@SBAR" in arms and math.isfinite(
                arms["VERDICT_SEQ"] - arms["NAIVE@SBAR"]):
            d5[(task, rep)] += (arms["VERDICT_SEQ"] - arms["NAIVE@SBAR"]) / ds
            n5[(task, rep)] += 1
    res["H5"] = paired_test(d5, n5, root, "H5", int(A["n_flip"]), int(A["n_boot"]))

    # Gatekeeping: H2-H5 with Holm only if H1 is rejected.
    alpha = cfg.alpha
    gate_open = math.isfinite(res["H1"]["p"]) and res["H1"]["p"] <= alpha
    family = ["H2", "H3", "H4", "H5"]
    adj = (dict(zip(family, holm([res[h]["p"] for h in family]), strict=True)) if gate_open
           else dict.fromkeys(family, math.nan))
    rows = []
    for h in ("H1", "H2", "H3", "H3a", "H3b", "H4", "H5"):
        r = res[h]
        if h == "H1":
            p_holm, rej = r["p"], gate_open
        elif h in family:
            p_holm = adj[h]
            rej = bool(gate_open and math.isfinite(p_holm) and p_holm <= alpha)
        else:
            p_holm, rej = math.nan, None       # components of H3, not tests of the family
        rows.append({"stage": cfg.stage, "task": AGG, "family": AGG, "replicate": AGG, "id": h,
                     **r, "p_holm": p_holm, "rejected": rej})
    return rows


# --- validity criteria ------------------------------------------------------------------------

def _block_interval(cfg: StudyConfig, sel: Sequence[Mapping[str, str]],
                    hit: Callable[[Mapping[str, str]], float], boot_id: str
                    ) -> tuple[int, float, float, float]:
    """(n, rate, ci_lo, ci_hi) of the mean of hit(r) over `sel`. The interval is the 95 %
    block-bootstrap interval: A/A pairs of one (task, replicate) share the data and the shards,
    so the block is the unit of resampling, within task strata (SPEC 3)."""
    n = len(sel)
    if not n:
        return 0, math.nan, math.nan, math.nan
    acc: dict[tuple[str, int], list[float]] = defaultdict(lambda: [0.0, 0.0])
    for r in sel:
        a = acc[(r["task"], int(r["replicate"]))]
        a[0] += hit(r)
        a[1] += 1.0
    blocks = sorted(acc)
    num = np.array([acc[b][0] for b in blocks])
    den = np.array([acc[b][1] for b in blocks])
    lo, hi = stats.ratio_bootstrap(num, den, np.array([b[0] for b in blocks]),
                                   int(cfg.analysis["n_boot"]),
                                   derive(cfg.root_seed, "boot", "validity", boot_id))
    return n, float(num.sum() / den.sum()), lo, hi


def _rate_row(cfg: StudyConfig, vid: str, arm: str, k: float, S: Any,
              sel: Sequence[Mapping[str, str]], want: str, threshold: float, task: str = AGG,
              family: str = AGG, note: str = "") -> dict:
    """V1 or V2: the rate of choice == want, judged by the upper end of its interval."""
    n, rate, lo, hi = _block_interval(cfg, sel, lambda r: float(r["choice"] == want),
                                      f"{vid}/{arm}/{task}/{family}")
    return {"stage": cfg.stage, "task": task, "family": family, "replicate": AGG, "id": vid,
            "arm": arm, "k": k, "S": S, "n": n, "rate": rate, "ci_lo": lo, "ci_hi": hi,
            "forecast": math.nan, "threshold": threshold,
            "passed": (hi <= threshold) if n else None, "note": note}


def validity(cfg: StudyConfig, aa_rows: Sequence[Mapping[str, str]],
             ident_rows: Sequence[Mapping[str, str]], gain_rows: Sequence[Mapping[str, str]],
             cells: Mapping[str, Mapping[str, str]]) -> list[dict]:
    """V1-V5. The A/A rows hold one pair per D1 configuration and unit (aa.py). V1 and V2 are
    judged pooled over the cells (M1 excluded) by the upper end of the block-bootstrap interval;
    per-cell rows are reported alongside. V3 is judged in every (cell, k, S) by the point
    estimate |forecast - observed| <= calib_tau, with the observed rate's interval reported."""
    A, out = cfg.analysis, []
    s0, s_max = cfg.s0, cfg.n_decision
    rows = [r for r in aa_rows if r["family"] != "M1" and r["label"] != NOT_EVALUATED]
    cells_used = sorted({(r["task"], r["family"]) for r in rows})

    v1_thr = cfg.alpha + float(A["validity_tol"])
    for arm in (f"SIG@{s0}", f"VERDICT@{s0}", f"VERDICT@{s_max}", "VERDICT_SEQ"):
        sel = [r for r in rows if r["arm"] == arm and float(r["shift_k"]) == 0.0
               and r["incumbent"] == "Y"]
        out.append(_rate_row(cfg, "V1", arm, 0.0, AGG, sel, "X", v1_thr))
        for t, f in cells_used:
            cs = [r for r in sel if r["task"] == t and r["family"] == f]
            out.append(_rate_row(cfg, "V1", arm, 0.0, AGG, cs, "X", v1_thr, t, f,
                                 "per cell, reported"))
    for arm, thr in ((f"VERDICT@{s0}", 1 - cfg.power_target + float(A["v2_tol"])),
                     ("VERDICT_SEQ", 1 - cfg.power_target + float(A["v2_tol"])),
                     (f"NI@{s0}", cfg.alpha + float(A["validity_tol"]))):
        sel = [r for r in rows if r["arm"] == arm and float(r["shift_k"]) == 1.0
               and r["incumbent"] == "X"]
        out.append(_rate_row(cfg, "V2", arm, 1.0, AGG, sel, "Y", thr))
        for t, f in cells_used:
            cs = [r for r in sel if r["task"] == t and r["family"] == f]
            out.append(_rate_row(cfg, "V2", arm, 1.0, AGG, cs, "Y", thr, t, f,
                                 "per cell, reported"))
    tau = float(A["calib_tau"])
    for t, f in cells_used:
        for k in (0.5, 1.0, 1.5, 2.0):
            for S in (5, 10, 20):
                arm = f"VERDICT@{S}"
                sel = [r for r in rows if r["task"] == t and r["family"] == f
                       and r["arm"] == arm and float(r["shift_k"]) == k
                       and r["incumbent"] == "Y"]
                n, obs, lo, hi = _block_interval(cfg, sel,
                                                 lambda r: float(r["label"] == RECOVERABLE),
                                                 f"V3/{t}/{f}/{k}/{S}")
                fc = float(np.mean([tsv.num(r["power_true"]) for r in sel])) if n else math.nan
                out.append({"stage": cfg.stage, "task": t, "family": f, "replicate": AGG,
                            "id": "V3", "arm": arm, "k": k, "S": S, "n": n, "rate": obs,
                            "ci_lo": lo, "ci_hi": hi, "forecast": fc, "threshold": tau,
                            "passed": (abs(fc - obs) <= tau) if n else None, "note": ""})
    # V4 on one family per block (identifiability does not depend on the family).
    first = {}
    for r in ident_rows:
        first.setdefault((r["task"], r["replicate"]), r["family"])
    idr = [r for r in ident_rows if first[(r["task"], r["replicate"])] == r["family"]]
    exact = [r for r in idr if r["tag"] == "COPY_EXACT"]
    out.append(_v4(cfg, "exact copy NON_IDENTIFIABLE",
                   sum(r["status"] == "NON_IDENTIFIABLE" for r in exact), len(exact), 1.0))
    c999 = [r for r in idr if r["tag"] == "COPY_0999"]
    out.append(_v4(cfg, "rho 0.999 copy not IDENTIFIED",
                   sum(r["status"] != "IDENTIFIED" for r in c999), len(c999), 0.95))
    nulls = [r for r in idr if r["tag"] == "NULL"]
    out.append(_v4(cfg, "independent nulls IDENTIFIED",
                   sum(r["status"] == "IDENTIFIED" for r in nulls), len(nulls), 1.0))
    # V5: oracle precision per cell.
    by_cell: dict = defaultdict(list)
    for r in gain_rows:
        if not tsv.flag(r["failed"]):
            by_cell[f"{r['task']}/{r['family']}"].append(tsv.num(r["se_mu"]))
    for cell, ses in sorted(by_cell.items()):
        ds = tsv.num(cells[cell]["delta_star"])
        hits = sum(1 for s in ses if math.isfinite(s) and s <= ds / 4)
        n = len(ses)
        t, f = cell.split("/")
        out.append({"stage": cfg.stage, "task": t, "family": f, "replicate": AGG, "id": "V5",
                    "arm": AGG, "k": math.nan, "S": AGG, "n": n,
                    "rate": hits / n if n else math.nan, "ci_lo": math.nan,
                    "ci_hi": math.nan, "forecast": math.nan, "threshold": 0.95,
                    "passed": (hits / n >= 0.95) if n else None,
                    "note": "SE(mu) <= delta_star / 4"})
    return out


def _v4(cfg: StudyConfig, what: str, hits: int, n: int, need: float) -> dict:
    return {"stage": cfg.stage, "task": AGG, "family": AGG, "replicate": AGG, "id": "V4",
            "arm": what, "k": math.nan, "S": AGG, "n": n,
            "rate": hits / n if n else math.nan, "ci_lo": math.nan, "ci_hi": math.nan,
            "forecast": math.nan, "threshold": need,
            "passed": (hits / n >= need) if n else None, "note": ""}


# --- replay of D1 from gains.tsv -----------------------------------------------------------------

def pairs_from_gains(cfg: StudyConfig, gain_rows: Sequence[Mapping[str, str]],
                     delta_star: float) -> list[Pair]:
    cols = g_columns(cfg.n_decision)
    out = []
    for r in gain_rows:
        mu, se = tsv.num(r["mu"]), tsv.num(r["se_mu"])
        t = Truth(mu=mu, se=se, region=oracle.region(mu, delta_star),
                  ambiguous=oracle.ambiguous(mu, se, delta_star, cfg.ambiguity_se),
                  se_seed=tsv.num(r["se_seed"]), se_audit=tsv.num(r["se_audit"]))
        unit = UnitKey(r["task"], r["family"], r["stage"], int(r["replicate"]))
        out.append(Pair(unit=unit, component=r["component"], tag=r["tag"],
                        g=np.array([tsv.num(r[c]) for c in cols]),
                        failed=tsv.flag(r["failed"]), truth=t))
    return out


def by_cell(rows: Sequence[Mapping[str, str]]) -> dict[str, list]:
    out: dict[str, list] = defaultdict(list)
    for r in rows:
        out[f"{r['task']}/{r['family']}"].append(r)
    return dict(sorted(out.items()))


def replay_d1(cfg: StudyConfig, gain_rows: Sequence[Mapping[str, str]],
              cells: Mapping[str, Mapping[str, str]], scale: float = 1.0,
              use_flip: bool = False) -> list[dict]:
    """decisions.tsv-style rows (as strings) of every D1 arm, recomputed from gains.tsv with
    delta_star scaled and optionally p_flip in place of p."""
    out = []
    for cell, rows in by_cell(gain_rows).items():
        ds = tsv.num(cells[cell]["delta_star"]) * scale
        dec, _ = d1_cell(cfg, pairs_from_gains(cfg, rows, ds), ds, use_flip=use_flip)
        out.extend({k: tsv.fmt(v) for k, v in r.items()} for r in dec)
    return out


# --- exploratory --------------------------------------------------------------------------------

BINS = (-math.inf, 0.0, 0.5, 1.0, 1.5, 2.0, math.inf)


def _bin(x: float) -> str:
    for lo, hi in pairwise(BINS):
        if lo < x <= hi:
            return f"({lo}, {hi}]"
    return "NaN"


def oc_rows(cfg: StudyConfig, decisions: Sequence[Mapping[str, str]],
            cells: Mapping[str, Mapping[str, str]], arms: Sequence[str] | None = None,
            kind: str | None = None, xid: str = "OC") -> list[dict]:
    """P(choose X) against mu / delta_star, per arm and bin of mu / delta_star."""
    acc: dict = defaultdict(lambda: [0, 0])
    for r in decisions:
        if r["loop"] != "D1" or r["label"] == NOT_EVALUATED:
            continue
        if arms is not None and r["arm"] not in arms:
            continue
        if kind is not None and r["kind"] != kind:
            continue
        ds = tsv.num(cells[f"{r['task']}/{r['family']}"]["delta_star"])
        b = _bin(tsv.num(r["mu"]) / ds)
        acc[(r["arm"], b)][0] += r["choice"] == "X"
        acc[(r["arm"], b)][1] += 1
    return [{"stage": cfg.stage, "task": AGG, "family": AGG, "replicate": AGG, "id": xid,
             "arm": arm, "measure": "P(choose X)", "bin": b, "n": n,
             "value": k / n if n else math.nan}
            for (arm, b), (k, n) in sorted(acc.items())]


EXP_COLUMNS = ("stage", "task", "family", "replicate", "id", "arm", "measure", "bin", "n",
               "value")


def _exp(cfg: StudyConfig, xid: str, arm: str, measure: str, value: float, n: int = 0,
         bin_: str = "", task: str = AGG, family: str = AGG) -> dict:
    return {"stage": cfg.stage, "task": task, "family": family, "replicate": AGG, "id": xid,
            "arm": arm, "measure": measure, "bin": bin_, "n": n, "value": value}


def x1(cfg: StudyConfig, decisions: Sequence[Mapping[str, str]],
       cells: Mapping[str, Mapping[str, str]]) -> list[dict]:
    arms = (f"VERDICT@{cfg.s0}", f"NI@{cfg.s0}")
    out = []
    for arm in arms:
        sel = [r for r in decisions if r["loop"] == "D1" and r["kind"] == "DROP"
               and r["arm"] == arm and r["label"] != NOT_EVALUATED]
        gx = [r for r in sel if r["region"] == "X"]
        gy = [r for r in sel if r["region"] == "Y"]
        out.append(_exp(cfg, "X1", arm, "wrong drop rate (Y chosen, mu >= delta_star)",
                        sum(r["choice"] == "Y" for r in gx) / len(gx) if gx else math.nan,
                        len(gx)))
        out.append(_exp(cfg, "X1", arm, "retained null rate (X chosen, mu <= 0)",
                        sum(r["choice"] == "X" for r in gy) / len(gy) if gy else math.nan,
                        len(gy)))
    out += [{**r, "id": "X1"} for r in oc_rows(cfg, decisions, cells, arms, "DROP")]
    return out


def x2(cfg: StudyConfig, selections: Sequence[Mapping[str, str]]) -> list[dict]:
    out = []
    for arm in sorted({r["arm"] for r in selections}):
        sel = [r for r in selections if r["arm"] == arm and math.isfinite(tsv.num(r["optimism"]))]
        if not sel:
            continue
        vals = np.array([tsv.num(r["optimism"]) for r in sel])
        blocks = np.array([f"{r['task']}|{r['replicate']}" for r in sel])
        strata = np.array([r["task"] for r in sel])
        lo, hi = stats.cluster_bootstrap(vals, blocks, strata, lambda v: float(v.mean()),
                                         int(cfg.analysis["n_boot"]),
                                         derive(cfg.root_seed, "boot", f"X2:{arm}"))
        out += [_exp(cfg, "X2", arm, "mean optimism", float(vals.mean()), len(vals)),
                _exp(cfg, "X2", arm, "ci_lo", lo, len(vals)),
                _exp(cfg, "X2", arm, "ci_hi", hi, len(vals))]
    return out


def x4(cfg: StudyConfig, gain_rows: Sequence[Mapping[str, str]],
       cells: Mapping[str, Mapping[str, str]]) -> list[dict]:
    out = []
    for scale in (0.5, 2.0):
        dec = replay_d1(cfg, gain_rows, cells, scale=scale)
        for hid, b in (("H1", "NAIVE@SBAR"), ("H2", "SIG@SBAR")):
            r = compare_arms(dec, "VERDICT_SEQ", b, cfg.root_seed, f"X4:{scale}:{hid}", cfg)
            out += [_exp(cfg, "X4", f"VERDICT_SEQ - {b}", f"{hid} estimate at {scale}x",
                         r["estimate"]),
                    _exp(cfg, "X4", f"VERDICT_SEQ - {b}", f"{hid} p at {scale}x", r["p"])]
        out += _arm_error_rates(cfg, dec, "X4", f"error rate at {scale}x")
    return out


def _arm_error_rates(cfg: StudyConfig, dec: Sequence[Mapping[str, str]], xid: str,
                     measure: str, cost_wrong_y: float = 1.0) -> list[dict]:
    out = []
    for arm in sorted({r["arm"] for r in dec if r["loop"] == "D1"}):
        e = errors_by_block(dec, arm, cost_wrong_y=cost_wrong_y)
        n = sum(v[1] for v in e.values())
        out.append(_exp(cfg, xid, arm, measure,
                        sum(v[0] for v in e.values()) / n if n else math.nan, n))
    return out


def x5(cfg: StudyConfig, decisions: Sequence[Mapping[str, str]]) -> list[dict]:
    d1 = [r for r in decisions if r["loop"] == "D1"]
    out = []
    for w in (2.0, 0.5):
        out += _arm_error_rates(cfg, d1, "X5", f"cost-weighted error, missed gain x{w}", w)
        r = compare_arms(d1, "VERDICT_SEQ", "NAIVE@SBAR", cfg.root_seed, f"X5:{w}", cfg,
                         cost_wrong_y=w)
        out += [_exp(cfg, "X5", "VERDICT_SEQ - NAIVE@SBAR", f"estimate, missed gain x{w}",
                     r["estimate"]),
                _exp(cfg, "X5", "VERDICT_SEQ - NAIVE@SBAR", f"p, missed gain x{w}", r["p"])]
    return out


def x6(cfg: StudyConfig, ablations: Sequence[Mapping[str, str]],
       ident_rows: Sequence[Mapping[str, str]]) -> list[dict]:
    """Per copy tag (rho 0.95, 0.999, exact): how often an arm dropped both the copy and its
    source, and how often the copy was linked to its source."""
    info: dict = {}
    for r in ident_rows:
        if r["tag"].startswith("COPY_"):
            info[(r["task"], r["family"], r["replicate"], r["component"])] = r
    out = []
    for tag in sorted({r["tag"] for r in info.values()}):
        units = [(k, r) for k, r in info.items() if r["tag"] == tag]
        linked = sum(r["source"] in r["group"].split("+") for _, r in units)
        out.append(_exp(cfg, "X6", AGG, f"{tag}: copy linked to its source",
                        linked / len(units) if units else math.nan, len(units)))
        for arm in (f"VERDICT@{cfg.s0}", f"VERDICT_NOID@{cfg.s0}"):
            both, n = 0, 0
            for (task, fam, rep, comp), r in units:
                ab = [a for a in ablations if a["task"] == task and a["family"] == fam
                      and a["replicate"] == rep and a["arm"] == arm]
                if not ab:
                    continue
                dropped = set(filter(None, ab[0]["dropped"].split(",")))
                both += comp in dropped and r["source"] in dropped
                n += 1
            out.append(_exp(cfg, "X6", arm, f"{tag}: copy and source both dropped",
                            both / n if n else math.nan, n))
    return out


def x7(cfg: StudyConfig, gain_rows: Sequence[Mapping[str, str]],
       cells: Mapping[str, Mapping[str, str]]) -> list[dict]:
    out = []
    for cell, rows in by_cell(gain_rows).items():
        ds = tsv.num(cells[cell]["delta_star"])
        pairs = [p for p in pairs_from_gains(cfg, rows, ds) if not p.failed]
        ctx = Context(ds, cfg.alpha, cfg.power_target, cfg.looks, cfg.futility_power)
        t, f = cell.split("/")
        for S in range(2, cfg.n_decision + 1):
            arm = Arm(f"VERDICT@{S}", "VERDICT", S, frozenset({"D1"}))
            labels = [arm.choose(d1_decisions(p.unit, Config(p.unit.family), p.component)[0],
                                 p.g, ctx).label for p in pairs]
            n = len(labels)
            out.append(_exp(cfg, "X7", arm.name, "UNDERPOWERED rate",
                            sum(lab == UNDERPOWERED for lab in labels) / n if n else math.nan,
                            n, task=t, family=f))
    return out


def frontier(cfg: StudyConfig, gain_rows: Sequence[Mapping[str, str]],
             cells: Mapping[str, Mapping[str, str]], decisions: Sequence[Mapping[str, str]]
             ) -> list[dict]:
    """Error-compute frontier (SPEC 5.9): fixed arms NAIVE, SIG and VERDICT at S = 2..20, pooled
    over cells, and VERDICT_SEQ as a point (its mean seeds, in the bin column, and its error
    rate)."""
    out = []
    for rule in ("NAIVE", "SIG", "VERDICT"):
        for S in range(2, cfg.n_decision + 1):
            arm = Arm(f"{rule}@{S}", rule, S, frozenset({"D1"}))
            err, n = 0.0, 0
            for cell, rows in by_cell(gain_rows).items():
                ds = tsv.num(cells[cell]["delta_star"])
                ctx = Context(ds, cfg.alpha, cfg.power_target, cfg.looks, cfg.futility_power)
                for p in pairs_from_gains(cfg, rows, ds):
                    if p.failed:
                        continue
                    for d in d1_decisions(p.unit, Config(p.unit.family), p.component):
                        e = error(arm.choose(d, p.g, ctx).choice, p.truth.region)
                        if not math.isnan(e):
                            err += e
                            n += 1
            out.append(_exp(cfg, "FRONTIER", arm.name, "error rate", err / n if n else math.nan,
                            n, bin_=str(S)))
    seq = [r for r in decisions if r["loop"] == "D1" and r["arm"] == "VERDICT_SEQ"
           and r["label"] != NOT_EVALUATED]
    errs = [tsv.num(r["error"]) for r in seq]
    errs = [e for e in errs if not math.isnan(e)]
    mean_s = float(np.mean([float(r["seeds_read"]) for r in seq])) if seq else math.nan
    out.append(_exp(cfg, "FRONTIER", "VERDICT_SEQ", "error rate",
                    float(np.mean(errs)) if errs else math.nan, len(errs),
                    bin_=repr(mean_s)))
    return out


# --- sensitivity (SPEC 5.7) ----------------------------------------------------------------------

def sensitivity(cfg: StudyConfig, decisions: Sequence[Mapping[str, str]],
                gain_rows: Sequence[Mapping[str, str]], ablations: Sequence[Mapping[str, str]],
                selections: Sequence[Mapping[str, str]],
                cells: Mapping[str, Mapping[str, str]]) -> list[dict]:
    d1 = [r for r in decisions if r["loop"] == "D1"]
    flip = replay_d1(cfg, gain_rows, cells, use_flip=True)
    variants = (("EXCL_AMBIGUOUS", d1, lambda r: r["ambiguous"] == "FALSE"),
                ("P_FLIP", flip, lambda r: True),
                ("ADD_ONLY", d1, lambda r: r["kind"] == "ADD"),
                ("DROP_ONLY", d1, lambda r: r["kind"] == "DROP"))
    out = []
    for name, rows, keep in variants:
        for hid, b in (("H1", "NAIVE@SBAR"), ("H2", "SIG@SBAR")):
            r = compare_arms(rows, "VERDICT_SEQ", b, cfg.root_seed, f"S:{name}:{hid}", cfg,
                             keep=keep)
            out.append({"stage": cfg.stage, "task": AGG, "family": AGG, "replicate": AGG,
                        "id": hid, "variant": name, **r})
    # Per-cell estimates of H1-H5 (descriptive).
    for cell in cells:
        t, f = cell.split("/")
        sub = [r for r in d1 if r["task"] == t and r["family"] == f]
        for hid, b in (("H1", "NAIVE@SBAR"), ("H2", "SIG@SBAR"),
                       ("H3", f"VERDICT@{cfg.n_decision}")):
            ea, eb = errors_by_block(sub, "VERDICT_SEQ"), errors_by_block(sub, b)
            n = sum(v[1] for v in ea.values())
            est = (sum(ea[k][0] - eb[k][0] for k in ea if k in eb) / n) if n else math.nan
            out.append({"stage": cfg.stage, "task": t, "family": f, "replicate": AGG,
                        "id": hid, "variant": "PER_CELL", "estimate": est, "ci_lo": math.nan,
                        "ci_hi": math.nan, "p": math.nan})
        ab = [r for r in ablations if r["task"] == t and r["family"] == f]
        e = defaultdict(dict)
        for r in ab:
            if r["joint_error"] in ("TRUE", "FALSE"):
                e[r["replicate"]][r["arm"]] = tsv.flag(r["joint_error"])
        va, vb = f"VERDICT@{cfg.s0}", f"VERDICT_NOID@{cfg.s0}"
        ds = [float(v[va]) - float(v[vb]) for v in e.values() if va in v and vb in v]
        out.append({"stage": cfg.stage, "task": t, "family": f, "replicate": AGG, "id": "H4",
                    "variant": "PER_CELL", "estimate": float(np.mean(ds)) if ds else math.nan,
                    "ci_lo": math.nan, "ci_hi": math.nan, "p": math.nan})
        sel = [r for r in selections if r["task"] == t and r["family"] == f]
        if sel:
            reg = defaultdict(dict)
            for r in sel:
                reg[r["replicate"]][r["arm"]] = tsv.num(r["regret"])
            dstar = tsv.num(cells[cell]["delta_star"])
            vals = [(v["VERDICT_SEQ"] - v["NAIVE@SBAR"]) / dstar for v in reg.values()
                    if "VERDICT_SEQ" in v and "NAIVE@SBAR" in v]
            out.append({"stage": cfg.stage, "task": t, "family": f, "replicate": AGG,
                        "id": "H5", "variant": "PER_CELL",
                        "estimate": float(np.nanmean(vals)) if vals else math.nan,
                        "ci_lo": math.nan, "ci_hi": math.nan, "p": math.nan})
    return out


SENS_COLUMNS = ("stage", "task", "family", "replicate", "id", "variant", "estimate", "ci_lo",
                "ci_hi", "p")


# --- pilot summary (SPEC 8.1 step 3) -------------------------------------------------------------

KAPPA_TOL = 0.25        # SPEC 8.1: the pilot's kappa is kept when median z08 effect / delta_star
KAPPA_ROUNDS = 3        # lies within 1 +- KAPPA_TOL; otherwise rerun, at most KAPPA_ROUNDS pilots


def kappa_estimate(cfg: StudyConfig, gain_rows: Sequence[Mapping[str, str]],
                   cells: Mapping[str, Mapping[str, str]], task: str) -> dict[str, Any]:
    """The convergence check and the next kappa (SPEC 8.1). The target is a median oracle effect
    of z08 (beta = kappa) under M2 equal to delta_star. `converged`: the median z08 effect at
    the pilot's kappa0 is within +-25 % of delta_star; lock kappa0. Otherwise `kappa` is the
    next pilot's kappa: the median oracle effects over units of z07-z10
    (beta = kappa0 x 0.5, 1, 1.5, 2) and z06 (beta = 1, the one strong feature with no copy and
    no interaction, a fixed anchor above the weak range) are interpolated linearly in
    (log beta, log effect) to the beta whose effect equals delta_star. Only the two points that
    bracket delta_star enter the estimate. Changing kappa also changes Var eta, so the estimate
    is approximate; the next pilot round checks it."""
    cell = f"{task}/M2"
    if cell not in cells or task not in cfg.kappa:
        return {"kappa": math.nan, "note": f"{cell} not in the pilot"}
    k0 = float(cfg.kappa[task])
    beta = dict(zip(synthetic.columns(), synthetic.betas(k0).tolist(), strict=True))
    use = ["z06", "z07", "z08", "z09", "z10"]
    med = {}
    for c in use:
        mus = [tsv.num(r["mu"]) for r in gain_rows if r["task"] == task and r["family"] == "M2"
               and r["component"] == c and not tsv.flag(r["failed"])]
        med[c] = float(np.median(mus)) if mus else math.nan
    ds = tsv.num(cells[cell]["delta_star"])
    ratio = med["z08"] / ds if ds > 0 else math.nan
    out: dict[str, Any] = {"kappa0": k0, "delta_star": ds,
                           "median_effect": {c: med[c] for c in use},
                           "z08_ratio": ratio,
                           "converged": bool(abs(ratio - 1.0) <= KAPPA_TOL),
                           "tolerance": KAPPA_TOL, "max_rounds": KAPPA_ROUNDS}
    if out["converged"]:
        out["kappa"] = k0
        out["note"] = "converged: lock kappa0"
        return out
    pts = sorted((beta[c], med[c]) for c in use if math.isfinite(med[c]) and med[c] > 0)
    for (b0, m0), (b1, m1) in pairwise(pts):
        if min(m0, m1) <= ds <= max(m0, m1) and m0 != m1:
            w = (math.log(ds) - math.log(m0)) / (math.log(m1) - math.log(m0))
            out["kappa"] = math.exp(math.log(b0) + w * (math.log(b1) - math.log(b0)))
            out["note"] = (f"not converged: rerun the pilot with this kappa (at most "
                           f"{KAPPA_ROUNDS} rounds)")
            return out
    out["kappa"] = math.nan
    out["note"] = ("not converged, and delta_star lies outside the pilot's range of effects: "
                   "rerun the pilot with another kappa")
    return out


def pilot_summary(cfg: StudyConfig, main: StudyConfig | None,
                  decisions: Sequence[Mapping[str, str]], gain_rows: Sequence[Mapping[str, str]],
                  fit_rows: Sequence[Mapping[str, str]], configs_rows: Sequence[Mapping[str, str]],
                  ablations: Sequence[Mapping[str, str]],
                  cells: Mapping[str, Mapping[str, str]]) -> dict[str, Any]:
    target = main or cfg
    out: dict[str, Any] = {"delta_star": {c: tsv.num(r["delta_star"]) for c, r in cells.items()}}
    out["kappa"] = {t: kappa_estimate(cfg, gain_rows, cells, t) for t in ("T1", "T2")
                    if t in cfg.tasks}
    # Spread of the per-seed gains, per cell.
    sd: dict[str, Any] = {}
    for cell, rows in by_cell(gain_rows).items():
        vals = [float(np.std([tsv.num(r[c]) for c in g_columns(cfg.n_decision)], ddof=1))
                for r in rows if not tsv.flag(r["failed"])]
        sd[cell] = {q: float(np.quantile(vals, q / 100)) for q in (10, 50, 90)} if vals else {}
    out["sigma_hat_quantiles"] = sd
    # Mean fit seconds per (task, family, role).
    secs: dict = defaultdict(list)
    for r in fit_rows:
        if r["status"] == "OK":
            secs[(r["task"], r["family"], r["role"])].append(float(r["seconds"]))
    out["mean_fit_seconds"] = {f"{t}/{f}/{ro}": float(np.mean(v))
                               for (t, f, ro), v in sorted(secs.items())}
    # V5 projection to the main stage's oracle seeds and audit size.
    proj = {}
    for cell, rows in by_cell(gain_rows).items():
        t = cell.split("/")[0]
        ds = tsv.num(cells[cell]["delta_star"])
        a_p = _audit_size(cfg, t)
        a_m = _audit_size(target, t) if t in target.tasks else a_p
        ses = []
        for r in rows:
            if tsv.flag(r["failed"]):
                continue
            s2 = (tsv.num(r["se_seed"]) ** 2 * cfg.n_oracle / target.n_oracle
                  + tsv.num(r["se_audit"]) ** 2 * a_p / a_m)
            ses.append(math.sqrt(s2))
        share = float(np.mean([s <= ds / 4 for s in ses])) if ses else math.nan
        proj[cell] = {"share_se_le_delta_star_over_4": share,
                      "passes": bool(share >= 0.95) if ses else None}
    out["v5_projection"] = proj
    # Study power (SPEC 5.8): SE of H1's estimate at R blocks per task.
    d1 = [r for r in decisions if r["loop"] == "D1"]
    ea = errors_by_block(d1, "VERDICT_SEQ")
    eb = errors_by_block(d1, "NAIVE@SBAR")
    d = [ea[b][0] - eb[b][0] for b in ea if b in eb]
    nbar = float(np.mean([ea[b][1] for b in ea])) if ea else math.nan
    n_tasks = len(target.tasks)
    sd_d = float(np.std(d, ddof=1)) if len(d) >= 2 else math.nan
    se_at = {R: sd_d / (nbar * math.sqrt(n_tasks * R)) if nbar else math.nan
             for R in range(target.replicates, int(target.analysis["max_replicates"]) + 1)}
    ok = [R for R, s in se_at.items() if s <= float(target.analysis["se_target"])]
    out["study_power"] = {"sd_block_difference": sd_d, "mean_decisions_per_block": nbar,
                          "projected_se_at_R": se_at.get(target.replicates),
                          "smallest_R_meeting_se_target": min(ok) if ok else None}
    # Compute projection (SPEC 8.4).
    out["compute_projection"] = _compute_projection(cfg, target, gain_rows, configs_rows,
                                                    ablations, secs)
    return out


def _audit_size(cfg: StudyConfig, task: str) -> int:
    t = cfg.tasks[task]
    if t.audit == "rest":
        return {"T4": 20640, "T3": 581012}[task] - t.train - t.shards * t.shard_size
    return int(t.audit)


def _compute_projection(cfg: StudyConfig, target: StudyConfig,
                        gain_rows: Sequence[Mapping[str, str]],
                        configs_rows: Sequence[Mapping[str, str]],
                        ablations: Sequence[Mapping[str, str]], secs: Mapping) -> dict[str, Any]:
    nd, no, na = target.n_decision, target.n_oracle, target.n_aa
    total_s = 0.0
    per_cell = {}
    for cell, rows in by_cell(gain_rows).items():
        t, f = cell.split("/")
        units = sorted({r["replicate"] for r in rows})
        p = len(rows) / max(len(units), 1)
        cfgs = [r for r in configs_rows if r["task"] == t and r["family"] == f]
        n_oracle_cfgs = len(cfgs) / max(len(units), 1)
        # configs with an oracle beyond full + p singles + D3 candidates: groups and finals
        k = cfg.d3_k if f in cfg.d3_families else 0
        extra = max(n_oracle_cfgs - 1 - p - k, 0.0)
        fits_d12 = (1 + p) * (nd + no) + na + extra * (nd + no)
        fits_d3 = target.d3_k * (nd + no) if f in target.d3_families else 0
        mean_s = float(np.mean([v for (tt, ff, _), vs in secs.items() if tt == t and ff == f
                                for v in vs])) if secs else math.nan
        hours = target.replicates * (fits_d12 + fits_d3) * mean_s / 3600.0
        per_cell[cell] = {"fits_per_unit": fits_d12 + fits_d3, "mean_fit_seconds": mean_s,
                          "cpu_hours": hours}
        total_s += hours
    return {"per_cell": per_cell, "cpu_hours_total": total_s,
            "note": "group and final configurations are counted with decision and oracle "
                    "seeds (an upper bound: finals need oracle seeds only)"}


def x3_rows(cfg: StudyConfig, results: Sequence[tuple[str, str, int, float]]) -> list[dict]:
    """X3 table from (task, family, replicate, p) of the A/A case-paired comparisons."""
    out = []
    groups: dict = defaultdict(list)
    for task, fam, _, p in results:
        groups[(task, fam)].append(p)
        groups[(AGG, fam)].append(p)
    for (task, fam), ps in sorted(groups.items()):
        finite = [p for p in ps if math.isfinite(p)]
        out.append(_exp(cfg, "X3", "evalcore.compare.evidence", "share of A/A pairs p <= alpha",
                        sum(p <= cfg.alpha for p in finite) / len(finite) if finite else math.nan,
                        len(finite), task=task, family=fam))
    return out


def write_all(cfg: StudyConfig, out_dir: Path, tables: Mapping[str, list[dict]]) -> None:
    exp = out_dir / "exploratory"
    for name, rows in tables.items():
        tsv.write(exp / f"{name}.tsv", rows, EXP_COLUMNS,
                  ("task", "family", "id", "arm", "measure", "bin"))


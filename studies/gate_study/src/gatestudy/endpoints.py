"""Endpoints E1-E7 (SPEC 4.6): replay the cache into decision records, one unit at a time.

Everything here reads the cache only. A missing entry raises cache.MissingEntries; `decide`
collects them over every unit and lists them all.
"""
from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import numpy as np

from . import aa, oracle
from .cache import MissingEntries
from .config import StudyConfig
from .loops import parallel, select, single
from .rules import Context, registry
from .tasks.registry import UnitData
from .train import UnitStore, full_config, plan
from .types import NOT_EVALUATED, Config, IdentResult, Outcome, Truth, UnitKey

KEY = ("stage", "task", "family", "replicate")

DECISION_COLUMNS = KEY + ("loop", "decision_id", "kind", "component", "incumbent", "arm",
                          "label", "modifiers", "choice", "seeds_read", "stop_reason", "gbar",
                          "sd", "p", "p_adjusted", "power", "ucb", "p_ni", "p_flip", "mu",
                          "se_mu", "region", "ambiguous", "error")
GAIN_COLUMNS = KEY + ("component", "tag", "failed", "mu", "se_mu", "se_seed", "se_audit")
AA_COLUMNS = KEY + ("component", "stream", "shift_k", "arm", "incumbent", "S", "label",
                    "choice", "p", "power", "power_true")
ABLATION_COLUMNS = KEY + ("arm", "dropped", "groups", "u_final", "u_full", "joint_error",
                          "n_dropped", "n_retained_null")
SELECTION_COLUMNS = KEY + ("arm", "selected_digest", "pairs_read", "reported_loss",
                           "u_selected", "u_best", "regret", "optimism")
CONFIG_COLUMNS = KEY + ("config_digest", "dropped", "params", "u", "se_seed", "se_audit",
                        "n_oracle", "n_failed")
IDENT_COLUMNS = KEY + ("column", "component", "tag", "status", "sqrt_vif", "group", "source")
FIT_COLUMNS = KEY + ("config_digest", "seed_index", "role", "status", "seconds", "warnings",
                     "unseen_class")
CELL_COLUMNS = ("stage", "task", "family", "delta_star", "delta_star_source", "sbar_d1",
                "sbar_d3", "n_units")


def key_of(u: UnitKey) -> dict:
    return {"stage": u.stage, "task": u.task, "family": u.family, "replicate": u.replicate}


def g_columns(n: int) -> tuple:
    return tuple(f"g{s:02d}" for s in range(n))


# --- delta_star -------------------------------------------------------------------------------

def delta_star_of(cfg: StudyConfig, cell: str, u_full: Sequence[float]) -> tuple[float, str]:
    """The configured delta_star (MAIN, or set by hand), else delta_star_rel x the median U(full)
    over the stage's units of the cell (SPEC 4.3)."""
    v = cfg.delta_star_for(cell)
    if v is not None:
        return v, "CONFIG"
    vals = [x for x in u_full if math.isfinite(x)]
    if not vals:
        raise ValueError(f"{cell}: no finite U(full) to derive delta_star from")
    return cfg.delta_star_rel * float(np.median(vals)), "STAGE_MEDIAN"


# --- per-unit replay --------------------------------------------------------------------------

def d1_pairs(store: UnitStore, delta_star: float, k_amb: float) -> list[single.Pair]:
    full = full_config(store.family)
    of = store.oracle(full)
    out = []
    for comp in store.unit.components:
        y = full.without({comp})
        g, failed = store.gains(full, y)
        t = oracle.truth(of, store.oracle(y), delta_star, k_amb)
        out.append(single.Pair(unit=store.key_unit, component=comp,
                               tag=store.unit.tags[comp], g=g, failed=failed, truth=t))
    return out


def d2_ablations(cfg: StudyConfig, store: UnitStore, ident: IdentResult,
                 delta_star: float) -> list[parallel.Ablation]:
    return parallel.run(full_config(store.family), list(store.unit.components), ident.groups,
                        store.gains, cfg.s0, delta_star, cfg.alpha, cfg.power_target)


def outcome_row(o: Outcome, truth: Truth | None, p_adjusted: float = math.nan) -> dict:
    d, ev = o.decision, o.evidence
    region = truth.region if truth is not None else "UNKNOWN"
    err = (single.error(o.choice, region) if o.label != NOT_EVALUATED else math.nan)
    return {**key_of(d.unit), "loop": d.loop, "decision_id": d.decision_id, "kind": d.kind,
            "component": d.component, "incumbent": d.incumbent, "arm": o.arm, "label": o.label,
            "modifiers": o.modifiers, "choice": o.choice, "seeds_read": o.seeds_read,
            "stop_reason": o.stop_reason,
            "gbar": ev.gbar if ev else math.nan, "sd": ev.sd if ev else math.nan,
            "p": ev.p if ev else math.nan, "p_adjusted": p_adjusted,
            "power": ev.power if ev else math.nan, "ucb": ev.ucb if ev else math.nan,
            "p_ni": ev.p_ni if ev else math.nan, "p_flip": ev.p_flip if ev else math.nan,
            "mu": truth.mu if truth else math.nan, "se_mu": truth.se if truth else math.nan,
            "region": region, "ambiguous": truth.ambiguous if truth else True, "error": err}


def gain_row(p: single.Pair) -> dict:
    row = {**key_of(p.unit), "component": p.component, "tag": p.tag, "failed": p.failed,
           "mu": p.truth.mu, "se_mu": p.truth.se, "se_seed": p.truth.se_seed,
           "se_audit": p.truth.se_audit}
    for name, v in zip(g_columns(len(p.g)), p.g.tolist(), strict=True):
        row[name] = v
    return row


def context(cfg: StudyConfig, delta_star: float, sbar: int | None = None,
            use_flip: bool = False) -> Context:
    return Context(delta_star=delta_star, alpha=cfg.alpha, power_target=cfg.power_target,
                   looks=cfg.looks, futility_power=cfg.futility_power, sbar=sbar,
                   use_flip=use_flip)


def d1_cell(cfg: StudyConfig, pairs: Sequence[single.Pair], delta_star: float,
            use_flip: bool = False) -> tuple[list[dict], int]:
    """decisions.tsv rows of one cell, and the cell's S-bar."""
    arms = [a for a in registry(cfg.s0, cfg.n_decision).values() if "D1" in a.loops]
    full_of = {p.unit: full_config(p.unit.family) for p in pairs}
    rows, sbar = single.run_cell(pairs, full_of, arms, context(cfg, delta_star,
                                                               use_flip=use_flip))
    return [outcome_row(o, p.truth) for p, o in rows], sbar


def ablation_rows(store: UnitStore, ablations: Sequence[parallel.Ablation],
                  delta_star: float) -> list[dict]:
    full = full_config(store.family)
    u_full = store.oracle(full).U
    names = parallel.arm_names(store.cfg.s0)
    nulls = {c for c, t in store.unit.tags.items() if t == "NULL"}
    out = []
    for a in ablations:
        final = full.without(a.dropped)
        u_final = store.oracle(final).U
        out.append({**key_of(store.key_unit), "arm": names[a.arm],
                    "dropped": ",".join(sorted(a.dropped)),
                    "groups": ";".join(f"{'+'.join(g)}={lab}" for g, lab in a.groups),
                    "u_final": u_final, "u_full": u_full,
                    "joint_error": (u_final - u_full >= delta_star
                                    if math.isfinite(u_final - u_full) else None),
                    "n_dropped": len(a.dropped),
                    "n_retained_null": len(nulls - set(a.dropped))})
    return out


@dataclass(frozen=True, eq=False)
class D3Unit:
    """Everything D3 reads of one unit, held in memory so the S-bar arm can run after the whole
    cell: the candidates in challenge order, the per-seed gains of every ordered pair, the
    oracle U and the per-seed mean validation loss of every candidate."""
    unit: UnitKey
    cands: tuple
    gains: dict                   # (x digest, y digest) -> (g, failed)
    U: dict                       # digest -> U
    val_loss: dict                # digest -> per decision seed mean shard loss (NaN if failed)


def d3_unit(cfg: StudyConfig, store: UnitStore) -> D3Unit:
    u = store.unit
    cands = tuple(select.candidates(cfg.root_seed, u.task, store.family, u.stage, u.replicate,
                                    cfg.d3_k))
    gains = {(x.digest, y.digest): store.gains(x, y) for x in cands for y in cands if x != y}
    val = {}
    for c in cands:
        vals = []
        for s in range(cfg.n_decision):
            e = store.shard(c, s, "DECISION")
            vals.append(float(np.mean(e["losses"])) if e["meta"]["status"] == "OK"
                        else math.nan)
        val[c.digest] = np.array(vals)
    return D3Unit(unit=store.key_unit, cands=cands, gains=gains,
                  U={c.digest: store.oracle(c).U for c in cands}, val_loss=val)


def d3_selections(cfg: StudyConfig, d3: D3Unit, delta_star: float, sbar: int | None,
                  budgets: tuple = ("FIXED", "SEQ")) -> list[select.Selection]:
    """The D3 arms whose budget kind is in `budgets` ("FIXED", "SEQ", "SBAR")."""
    def kind(a) -> str:
        return a.budget if a.budget in ("SEQ", "SBAR") else "FIXED"
    arms = [a for a in registry(cfg.s0, cfg.n_decision).values()
            if "D3" in a.loops and kind(a) in budgets]
    ctx = context(cfg, delta_star, sbar)
    return [select.run(d3.unit, d3.cands, a, ctx,
                       lambda x, y: d3.gains[(x.digest, y.digest)]) for a in arms]


def selection_row(d3: D3Unit, sel: select.Selection) -> dict:
    u_sel = d3.U[sel.selected.digest]
    n_read = sel.seeds_read.get(sel.selected.digest, 0)
    reported = (float(np.mean(d3.val_loss[sel.selected.digest][:n_read])) if n_read
                else math.nan)
    u_best = float(np.nanmin(list(d3.U.values())))
    return {**key_of(d3.unit), "arm": sel.arm, "selected_digest": sel.selected.digest,
            "pairs_read": sel.pairs_read, "reported_loss": reported, "u_selected": u_sel,
            "u_best": u_best, "regret": u_sel - u_best, "optimism": u_sel - reported}


def aa_rows(cfg: StudyConfig, store: UnitStore, delta_star: float) -> list[dict]:
    full = full_config(store.family)
    ctx = context(cfg, delta_star)
    out = []
    for comp, c in aa.configs(full, store.unit.components):
        for k in aa.SHIFTS:
            g, failed = aa.pairs(store.gains, c, full, k, delta_star)
            for o, forecast in aa.outcomes(store.key_unit, c, comp, g, failed, k, ctx, cfg.s0,
                                           cfg.n_decision):
                ev = o.evidence
                out.append({**key_of(store.key_unit), "component": comp,
                            "stream": aa.stream(c, full), "shift_k": k, "arm": o.arm,
                            "incumbent": o.decision.incumbent, "S": o.seeds_read,
                            "label": o.label, "choice": o.choice,
                            "p": ev.p if ev else math.nan,
                            "power": ev.power if ev else math.nan, "power_true": forecast})
    return out


def oracle_configs(cfg: StudyConfig, store: UnitStore, loops: Iterable[str],
                   finals: Iterable[Config] = ()) -> list[Config]:
    seen: dict[str, Config] = {}
    for c, role in plan(cfg, store.unit, store.family, loops):
        if role == "ORACLE":
            seen.setdefault(c.digest, c)
    for c in finals:
        seen.setdefault(c.digest, c)
    return list(seen.values())


def config_rows(store: UnitStore, configs: Iterable[Config]) -> list[dict]:
    out = []
    for c in configs:
        o = store.oracle(c)
        out.append({**key_of(store.key_unit), "config_digest": c.digest,
                    "dropped": ",".join(sorted(c.dropped)),
                    "params": ";".join(f"{k}={v}" for k, v in sorted(c.params.items())),
                    "u": o.U, "se_seed": o.se_seed, "se_audit": o.se_audit, "n_oracle": o.n_ok,
                    "n_failed": int((~o.ok).sum())})
    return out


def fit_rows(cfg: StudyConfig, store: UnitStore, loops: Iterable[str],
             finals: Iterable[Config] = ()) -> list[dict]:
    rows = []
    for c, role in plan(cfg, store.unit, store.family, loops):
        rows += store.fit_rows(c, role)
    planned = {(c.digest, r) for c, r in plan(cfg, store.unit, store.family, loops)}
    for c in finals:
        if (c.digest, "ORACLE") not in planned:
            rows += store.fit_rows(c, "ORACLE")
            planned.add((c.digest, "ORACLE"))
    return [{**key_of(store.key_unit), **r} for r in rows]


def ident_rows(unit: UnitData, key: UnitKey, ident: IdentResult) -> list[dict]:
    out = []
    for comp, cols in unit.components.items():
        grp = ident.group_of(comp)
        for j in cols:
            col = unit.columns[j]
            out.append({**key_of(key), "column": col, "component": comp,
                        "tag": unit.tags[comp], "status": ident.column_status[col],
                        "sqrt_vif": ident.sqrt_vif[col], "group": "+".join(grp),
                        "source": unit.sources.get(comp, "")})
    return out


def finals_of(store: UnitStore, ablations: Sequence[parallel.Ablation]) -> list[Config]:
    full = full_config(store.family)
    return [full.without(a.dropped) for a in ablations]



# --- the whole stage --------------------------------------------------------------------------

def units_of(cfg: StudyConfig, tasks: Sequence[str], cell: str | None = None
             ) -> list[tuple[str, int, list[str]]]:
    """(task, replicate, families) in task, replicate order; `cell` "T3/M2" restricts both."""
    out = []
    for t in tasks:
        fams = [f for f in cfg.families if cell is None or cell == f"{t}/{f}"]
        if fams:
            out.extend((t, r, fams) for r in range(cfg.replicates))
    return out


def u_full_by_cell(cfg: StudyConfig, cache, tasks: Sequence[str]) -> dict[str, list[float]]:
    """U(full) of every unit, by cell (pass 1: what delta_star needs)."""
    from .tasks.registry import build
    out: dict[str, list[float]] = defaultdict(list)
    missing = []
    for t, r, fams in units_of(cfg, tasks):
        data = build(cfg, t, cfg.stage, r)
        for f in fams:
            store = UnitStore(cfg, cache, data, f)
            try:
                out[f"{t}/{f}"].append(store.oracle(full_config(f)).U)
            except MissingEntries as err:
                missing += err.keys
    if missing:
        raise MissingEntries(missing)
    return dict(out)


def delta_stars(cfg: StudyConfig, cache, tasks: Sequence[str]) -> dict[str, tuple[float, str]]:
    need_stage = any(cfg.delta_star_for(f"{t}/{f}") is None for t in tasks for f in cfg.families)
    u = u_full_by_cell(cfg, cache, tasks) if need_stage else {}
    return {f"{t}/{f}": delta_star_of(cfg, f"{t}/{f}", u.get(f"{t}/{f}", []))
            for t in tasks for f in cfg.families}


def replay_stage(cfg: StudyConfig, cache, tasks: Sequence[str]) -> dict[str, list[dict]]:
    """Every table `decide` writes. Reads the cache only; raises MissingEntries listing every
    missing entry."""
    from .tasks.registry import build
    from .train import identity
    ds = delta_stars(cfg, cache, tasks)
    tables: dict[str, list[dict]] = defaultdict(list)
    pairs: dict[str, list[single.Pair]] = defaultdict(list)
    d3s: dict[str, list[D3Unit]] = defaultdict(list)
    missing = []
    for t, r, fams in units_of(cfg, tasks):
        data = build(cfg, t, cfg.stage, r)
        ident = identity(cfg, data)
        for f in fams:
            store = UnitStore(cfg, cache, data, f)
            delta = ds[f"{t}/{f}"][0]
            planned = [k for c, role in plan(cfg, data, f, ("D1", "D2", "D3", "AA"))
                       for k in store.missing(c, role)]
            if planned:
                missing += planned
                continue
            try:
                pairs[f"{t}/{f}"] += d1_pairs(store, delta, cfg.ambiguity_se)
                ablations = d2_ablations(cfg, store, ident, delta)
                finals = finals_of(store, ablations)
                tables["ablations"] += ablation_rows(store, ablations, delta)
                tables["aa"] += aa_rows(cfg, store, delta)
                loops = ["D1", "D2", "AA"]
                if f in cfg.d3_families:
                    d3s[f"{t}/{f}"].append(d3_unit(cfg, store))
                    loops.append("D3")
                tables["configs"] += config_rows(store, oracle_configs(cfg, store, loops,
                                                                       finals))
                tables["fits"] += fit_rows(cfg, store, loops, finals)
                tables["identifiability"] += ident_rows(data, store.key_unit, ident)
            except MissingEntries as err:
                missing += err.keys
    if missing:
        raise MissingEntries(missing)
    for t in tasks:
        for f in cfg.families:
            cell = f"{t}/{f}"
            delta, source = ds[cell]
            rows, s1 = d1_cell(cfg, pairs[cell], delta)
            tables["decisions"] += rows
            tables["gains"] += [gain_row(p) for p in pairs[cell]]
            s3 = None
            if d3s.get(cell):
                first = [(d3, s) for d3 in d3s[cell]
                         for s in d3_selections(cfg, d3, delta, None)]
                seq = [s.pairs_read for _, s in first if s.arm == "VERDICT_SEQ"]
                s3 = math.ceil(float(np.mean(seq)) / cfg.d3_k - 1e-12)
                second = [(d3, s) for d3 in d3s[cell]
                          for s in d3_selections(cfg, d3, delta, s3, budgets=("SBAR",))]
                tables["selections"] += [selection_row(d3, s) for d3, s in first + second]
            tables["cells"].append({"stage": cfg.stage, "task": t, "family": f,
                                    "delta_star": delta, "delta_star_source": source,
                                    "sbar_d1": s1, "sbar_d3": s3,
                                    "n_units": len({p.unit for p in pairs[cell]})})
    return dict(tables)

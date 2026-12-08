"""Layer 5: ResultSet -> fixed-schema tables; write and read them; the run record.

Every table is long format with a fixed column order, and every row starts with `dataset` and
`spec_id` (the QC tables start with `dataset`). Only outcomes with status RAN produce rows,
except in `tasks`, which lists every outcome. Rows follow the planner's node order, which lists
tasks in execution order and, within a task, hypotheses in the spec's order.

The plan tables (experiment planning v1) are keyed by `plan_id` instead: `plan_tables` turns a
PlanResult into them, and both the plan command line and the service read a plan from these
cells.
"""
from __future__ import annotations

import dataclasses
import json
import math
import os
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

import core
from core.types import AnalysisSpec, PlanResult, ResultSet

from . import __version__ as DATA_VERSION
from . import qc as qc_module
from .contracts import BuildResult, ContractViolation, Manifest, QCReport
from .plans import PlanRequest, plan_id
from .specs import spec_id

KEY = ("dataset", "spec_id")
SCHEMAS: dict[str, tuple[str, ...]] = {
    "tasks": ("task", "hypothesis", "status", "reason"),
    "verdicts": ("hypothesis", "label", "reason", "modifiers", "g_rw", "ci_rw_lo", "ci_rw_hi",
                 "p", "power", "power_source", "beta"),
    "transfer": ("hypothesis", "train", "test", "cross", "g_rw", "g_eu", "ci_rw_lo", "ci_rw_hi",
                 "n_units"),
    "nulls": ("hypothesis", "stratum", "g_obs", "null_mean", "null_sd", "n_perm", "p"),
    "dispersion": ("beta", "ci_lo", "ci_hi", "multinomial_compatible", "pairs_used"),
    "resolution": ("fraction", "w", "r", "ci_lo", "ci_hi", "effective_width"),
    "forecast": ("hypothesis", "status", "power", "s", "F", "n_eff_max"),
    "power": ("hypothesis", "delta", "R", "N", "m", "beta", "power", "ci_lo", "ci_hi",
              "threshold", "n_sim"),
    "identifiability": ("hypothesis", "status", "contrast_se", "contrast_status", "ranking"),
    "design": ("hypothesis", "status", "R", "m", "cost", "power"),
}
HEADERS: dict[str, tuple[str, ...]] = {
    **{name: KEY + cols for name, cols in SCHEMAS.items()},
    "qc_units": qc_module.UNITS_COLUMNS,
    "qc_reads": qc_module.READS_COLUMNS,
}
PLAN_SCHEMAS: dict[str, tuple[str, ...]] = {
    "plan_summary": ("plan_id", "plan", "effect", "effect_fold", "alpha", "power_target",
                     "power", "mde", "mde_fold", "saturated_power", "depth_can_reach_target",
                     "required_units", "n_units", "n_eff_max", "s_unit", "F", "N", "d", "K",
                     "choice_status", "choice_R", "choice_m", "choice_cost", "choice_power",
                     "confirmation_power", "confirmation_ci_lo", "confirmation_ci_hi", "n_sim"),
    "plan_designs": ("plan_id", "R", "m", "cost", "power", "reaches_target", "chosen"),
    "plan_assumptions": ("plan_id", "name", "value", "source"),
}
HEADERS.update(PLAN_SCHEMAS)


def fmt(value: Any) -> str:
    """The text of one cell: None -> ""; bool -> TRUE / FALSE; int -> decimal; float -> repr
    (shortest exact form; inf, -inf, nan); sequence -> items joined by ";" (sets sorted
    first); str unchanged (ContractViolation if it holds a tab or line break)."""
    if value is None:
        return ""
    if isinstance(value, bool | np.bool_):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int | np.integer):
        return str(int(value))
    if isinstance(value, float | np.floating):
        return repr(float(value))
    if isinstance(value, str):
        if any(c in value for c in "\t\n\r"):
            raise ContractViolation([f"text {value!r} holds a tab or line break"])
        return value
    if isinstance(value, frozenset | set):
        return ";".join(sorted(fmt(v) for v in value))
    if isinstance(value, list | tuple | np.ndarray):
        return ";".join(fmt(v) for v in value)
    raise ContractViolation([f"no table form for a {type(value).__name__}"])


def _ran(rs: ResultSet, task: str) -> list[tuple[str | None, Any]]:
    """(hypothesis, value) of every RAN outcome of a task, in node order."""
    return [(o.hypothesis, o.value) for o in rs.outcomes.values()
            if o.task == task and o.status == "RAN"]


def _rows(dataset_id: str, spec_id: str, rows: Sequence[Sequence]) -> list[tuple[str, ...]]:
    return [tuple(fmt(x) for x in (dataset_id, spec_id, *r)) for r in rows]


def task_rows(rs: ResultSet, dataset_id: str, spec_id: str) -> list[tuple[str, ...]]:
    return _rows(dataset_id, spec_id, [(o.task, o.hypothesis, o.status, o.reason)
                                       for o in rs.outcomes.values()])


def verdict_rows(rs: ResultSet, dataset_id: str, spec_id: str) -> list[tuple[str, ...]]:
    out = []
    for h, v in _ran(rs, "T10"):
        e = v.evidence
        ci = e.get("ci_rw") or (None, None)
        out.append((h, v.label, v.reason, frozenset(v.modifiers), e.get("g_rw"), ci[0], ci[1],
                    e.get("p"), e.get("power"), e.get("power_source"), e.get("beta")))
    return _rows(dataset_id, spec_id, out)


def transfer_rows(rs: ResultSet, dataset_id: str, spec_id: str) -> list[tuple[str, ...]]:
    out = []
    for h, t in _ran(rs, "T4"):
        for pg in t.per_pair:
            out.append((h, pg.train, pg.test, bool(pg.cross), pg.g_rw, pg.g_eu, None, None,
                        len({ug.unit for ug in pg.unit_gains})))
        out.append((h, "CROSS", "CROSS", True, t.g_rw, t.g_eu, t.ci_rw[0], t.ci_rw[1],
                    t.n_units))
    return _rows(dataset_id, spec_id, out)


def null_rows(rs: ResultSet, dataset_id: str, spec_id: str) -> list[tuple[str, ...]]:
    out = []
    for h, n in _ran(rs, "T5"):
        g = np.asarray(n.g_null, dtype=np.float64)
        mean = float(np.mean(g)) if len(g) else None
        sd = float(np.std(g, ddof=1)) if len(g) >= 2 else None
        out.append((h, n.stratum, n.g_obs, mean, sd, len(g), n.p))
    return _rows(dataset_id, spec_id, out)


def dispersion_rows(rs: ResultSet, dataset_id: str, spec_id: str) -> list[tuple[str, ...]]:
    return _rows(dataset_id, spec_id, [(d.beta, d.ci[0], d.ci[1], bool(d.multinomial_compatible),
                                        d.pairs_used) for _, d in _ran(rs, "T3")])


def resolution_rows(rs: ResultSet, dataset_id: str, spec_id: str) -> list[tuple[str, ...]]:
    out = []
    for _, r in _ran(rs, "T8"):
        for fraction, curve in r.curves.items():
            for w, rr, lo, hi in curve:
                out.append((fraction, w, rr, lo, hi, r.effective_width.get(fraction)))
    return _rows(dataset_id, spec_id, out)


def forecast_rows(rs: ResultSet, dataset_id: str, spec_id: str) -> list[tuple[str, ...]]:
    return _rows(dataset_id, spec_id, [(h, f.status, f.power, f.s, f.F, f.n_eff_max)
                                       for h, f in _ran(rs, "T6")])


def power_rows(rs: ResultSet, dataset_id: str, spec_id: str) -> list[tuple[str, ...]]:
    return _rows(dataset_id, spec_id, [
        (h, p.delta, p.design.R, p.design.N, p.design.m, p.beta, p.power, p.ci[0], p.ci[1],
         p.threshold, p.n_sim) for h, p in _ran(rs, "T7")])


def identifiability_rows(rs: ResultSet, dataset_id: str, spec_id: str) -> list[tuple[str, ...]]:
    return _rows(dataset_id, spec_id, [
        (h, i.status, i.contrast_se.get(h), i.contrast_status.get(h), tuple(i.ranking))
        for h, i in _ran(rs, "T9")])


def design_rows(rs: ResultSet, dataset_id: str, spec_id: str) -> list[tuple[str, ...]]:
    return _rows(dataset_id, spec_id, [(h, d.status, d.design.R, d.design.m, d.cost, d.power)
                                       for h, d in _ran(rs, "T11")])


BUILDERS = {"tasks": task_rows, "verdicts": verdict_rows, "transfer": transfer_rows,
            "nulls": null_rows, "dispersion": dispersion_rows, "resolution": resolution_rows,
            "forecast": forecast_rows, "power": power_rows,
            "identifiability": identifiability_rows, "design": design_rows}


def tables(rs: ResultSet, dataset_id: str, spec_id: str) -> dict[str, list[tuple[str, ...]]]:
    """{name: rows} for every schema except the QC tables."""
    return {name: build(rs, dataset_id, spec_id) for name, build in BUILDERS.items()}


def run_tables(results: Sequence[tuple[str, ResultSet]], dataset_id: str,
               qc_report: QCReport) -> dict[str, list[tuple[str, ...]]]:
    """Every table of one run, cells as text: the rows of every (spec_id, ResultSet) in that
    order, then the QC tables. This is what `pipeline.run` writes and the service serves."""
    out: dict[str, list[tuple[str, ...]]] = {name: [] for name in SCHEMAS}
    for sid, rs in results:
        for name, rows in tables(rs, dataset_id, sid).items():
            out[name] += rows
    for name, rows in qc_module.tables(qc_report, dataset_id).items():
        out[name] = [tuple(fmt(x) for x in r) for r in rows]
    return out


def _fold(x: float) -> float:
    """e^x; inf where it overflows (a log-ratio effect beyond about 709)."""
    return math.exp(x) if x < math.log(np.finfo(np.float64).max) else math.inf


def plan_tables(result: PlanResult, req: PlanRequest) -> dict[str, list[tuple[str, ...]]]:
    """Every table of one plan, cells as text (`fmt`): plan_summary (one row), plan_designs
    (one row per design of `result.designs.frontier`, in `design.enumerate_designs` order)
    and plan_assumptions (one row per assumption, with its source: the request's for a request
    field, "derived" otherwise; a baseline of None as the uniform shares used)."""
    pid, spec, choice, sim = plan_id(req), req.spec, result.designs, result.confirmation
    summary = (pid, req.id, spec.effect, _fold(spec.effect), spec.alpha, spec.power_target,
               result.power, result.mde, None if result.mde is None else _fold(result.mde),
               result.saturated_power, result.depth_can_reach_target, result.required_units,
               req.scenario.n_units, result.n_eff_max, result.s_unit, result.F, result.N,
               result.d, result.K, choice.status, choice.design.R, choice.design.m,
               choice.cost, choice.power,
               *((None,) * 3 if sim is None else (sim.power, *sim.ci)), spec.n_sim)
    designs = [(pid, d.R, d.m, cost, pw, pw >= spec.power_target, d == choice.design)
               for d, cost, pw in choice.frontier]

    def source(name: str) -> str:
        for key in (f"scenario.{name}", f"question.{name}"):
            if key in req.sources:
                return req.sources[key]
        return "derived"

    uniform = (1.0 / req.scenario.n_bins,) * req.scenario.n_bins
    assumptions = [(pid, name, uniform if name == "baseline" and value is None else value,
                    source(name)) for name, value in result.assumptions.items()]
    rows = {"plan_summary": [summary], "plan_designs": designs,
            "plan_assumptions": assumptions}
    return {name: [tuple(fmt(x) for x in r) for r in table] for name, table in rows.items()}


def tsv_text(name: str, rows: Sequence[Sequence]) -> str:
    """The TSV text of one table: header row, tab-separated cells, "\\n" line ends.
    ContractViolation for an unknown table or a row whose length differs from the header."""
    if name not in HEADERS:
        raise ContractViolation([f"no schema for table {name!r}"])
    header = HEADERS[name]
    lines = ["\t".join(header)]
    for r in rows:
        if len(r) != len(header):
            raise ContractViolation([f"{name}: row of {len(r)} cells, {len(header)} columns"])
        lines.append("\t".join(fmt(x) for x in r))
    return "\n".join(lines) + "\n"


def write(tables: Mapping[str, Sequence[Sequence]], out_dir: str) -> list[str]:
    """One `<name>.tsv` per table (`tsv_text`), UTF-8."""
    os.makedirs(out_dir, exist_ok=True)
    paths = []
    for name, rows in tables.items():
        text = tsv_text(name, rows)
        path = os.path.join(out_dir, f"{name}.tsv")
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        paths.append(path)
    return paths


def read(out_dir: str) -> dict[str, tuple[tuple[str, ...], list[tuple[str, ...]]]]:
    """{name: (header, rows)} of every `<name>.tsv` in out_dir, as strings."""
    out = {}
    for fname in sorted(os.listdir(out_dir)):
        if not fname.endswith(".tsv"):
            continue
        with open(os.path.join(out_dir, fname), encoding="utf-8", newline="") as fh:
            lines = fh.read().split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        rows = [tuple(line.split("\t")) for line in lines]
        out[fname[:-4]] = (rows[0], rows[1:])
    return out


def jsonable(value: Any) -> Any:
    """Plain JSON values: mappings with string keys, lists, finite floats; non-finite floats as
    their repr ("inf", "-inf", "nan")."""
    if isinstance(value, Mapping):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, frozenset | set):
        return sorted(jsonable(v) for v in value)
    if isinstance(value, list | tuple | np.ndarray):
        return [jsonable(v) for v in value]
    if isinstance(value, bool | np.bool_):
        return bool(value)
    if isinstance(value, int | np.integer):
        return int(value)
    if isinstance(value, float | np.floating):
        x = float(value)
        return x if math.isfinite(x) else repr(x)
    return value


def spec_record(spec: AnalysisSpec) -> dict[str, Any]:
    """Every field of a spec as JSON values (the form run.json uses)."""
    return {f.name: jsonable(getattr(spec, f.name)) for f in dataclasses.fields(spec)}


def run_record(manifest: Manifest, build: BuildResult, specs: Sequence[AnalysisSpec],
               results: Sequence[ResultSet], build_hit: bool | None = None) -> dict[str, Any]:
    """The run record: versions, adapter (name, version, definition_hash: None for a built-in
    adapter), manifest fingerprint, dataset content hash, whether the build came from the
    cache, the features (feature spec name, version, kind, definition_hash, params, learned
    sets and per learned set the units it masked or dropped), every spec by spec_id (its
    fields) and every ResultSet's provenance by spec_id."""
    features = dict(build.dataset.provenance.get("features") or {})
    features["exclusions"] = {k: dict(v) for k, v in build.exclusions.items()}
    return {
        "dataset_id": manifest.dataset_id,
        "data_version": DATA_VERSION,
        "core_version": core.__version__,
        "adapter": {"name": build.adapter[0], "version": build.adapter[1],
                    "definition_hash": build.dataset.provenance.get("adapter_definition_hash")},
        "manifest_fingerprint": manifest.fingerprint,
        "dataset_hash": build.dataset.content_hash,
        "build_hit": build_hit,
        "features": jsonable(features),
        "specs": {spec_id(s): spec_record(s) for s in specs},
        "results": {spec_id(s): jsonable(r.provenance)
                    for s, r in zip(specs, results, strict=True)},
    }


def write_run_record(out_dir: str, manifest: Manifest, build: BuildResult,
                     specs: Sequence[AnalysisSpec], results: Sequence[ResultSet],
                     build_hit: bool | None = None) -> str:
    """Write `run_record(...)` as `run.json` (sorted keys, indented); return its path."""
    record = run_record(manifest, build, specs, results, build_hit)
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "run.json")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(record, fh, indent=2, sort_keys=True)
        fh.write("\n")
    return path

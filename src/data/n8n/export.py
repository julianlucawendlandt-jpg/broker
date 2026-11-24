"""EvalReport -> four TSV tables, report.json (every number, with the build info) and
summary.md (the verdicts in words)."""
from __future__ import annotations

import csv
import json
import math
import os
from collections.abc import Mapping
from typing import Any

from evalcore.types import OVERALL, EvalReport

WORDS = {
    "RECOVERABLE": "confirmed",
    "ABSENT_AT_ADEQUATE_POWER": "ruled out",
    "UNDERPOWERED": "not enough evidence",
    "NON_IDENTIFIABLE": "cannot be separated from the baseline slices",
    "NOT_EVALUATED": "not evaluated",
}


def plain(x: Any) -> Any:
    """JSON-safe copy: mappings to dicts, tuples and sets to lists, NaN to None."""
    if isinstance(x, Mapping):
        return {str(k): plain(v) for k, v in x.items()}
    if isinstance(x, frozenset | set):
        return sorted(plain(v) for v in x)
    if isinstance(x, list | tuple):
        return [plain(v) for v in x]
    if isinstance(x, float) and math.isnan(x):
        return None
    if hasattr(x, "item") and not isinstance(x, str):
        return x.item()
    return x


def _num(x: Any, digits: int = 4) -> str:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return ""
    return f"{x:.{digits}g}" if isinstance(x, float) else str(x)


def _pair(x: Any) -> tuple[str, str]:
    return (_num(x[0]), _num(x[1])) if x is not None else ("", "")


def tables(report: EvalReport) -> dict[str, list[dict[str, str]]]:
    out: dict[str, list[dict[str, str]]] = {"summaries": [], "slice_rates": [], "findings": [],
                                            "comparisons": []}
    for s in report.summaries:
        lo, hi = _pair(s.ci)
        out["summaries"].append({
            "version": s.version, "n_cases": str(s.n_cases), "n_records": str(s.n_records),
            "n_runs": str(s.n_runs), "success_rate": _num(s.success_rate), "ci_low": lo,
            "ci_high": hi, "flaky_share": _num(s.flaky_share), "icc": _num(s.icc),
            "stages": json.dumps(plain(s.stages), sort_keys=True)})
    for r in report.rates:
        row = {"version": r.version, "slice": r.slice, "n_in": str(r.n_in),
               "n_out": str(r.n_out), "rate_in": _num(r.rate_in), "rate_out": _num(r.rate_out),
               "diff": _num(r.diff)}
        for name in ("ci_in", "ci_out", "ci_diff"):
            row[name + "_low"], row[name + "_high"] = _pair(getattr(r, name))
        out["slice_rates"].append(row)
    for f in report.findings:
        e = f.verdict.evidence
        lo, hi = _pair(e.get("ci"))
        out["findings"].append({
            "version": f.version, "slice": f.slice, "label": f.verdict.label,
            "reason": f.verdict.reason or "", "modifiers": ";".join(sorted(f.verdict.modifiers)),
            "n_in": _num(e.get("n_in")), "n_out": _num(e.get("n_out")),
            "rate_in": _num(e.get("rate_in")), "rate_out": _num(e.get("rate_out")),
            "g": _num(e.get("g")), "g_ci_low": lo, "g_ci_high": hi, "p": _num(e.get("p")),
            "p_adjusted": _num(e.get("p_adjusted")), "power": _num(e.get("power")),
            "mde": _num(e.get("mde")), "consistent": str(e.get("consistent", "")),
            "overlaps": json.dumps(plain(e.get("overlaps", {})), sort_keys=True)})
    for c in report.comparisons:
        e = c.verdict.evidence
        lo, hi = _pair(e.get("ci"))
        xlo, xhi = _pair(e.get("ci_excess"))
        out["comparisons"].append({
            "reference": c.reference, "candidate": c.candidate, "scope": c.scope,
            "label": c.verdict.label, "reason": c.verdict.reason or "",
            "modifiers": ";".join(sorted(c.verdict.modifiers)), "n_cases": _num(e.get("n_cases")),
            "rate_reference": _num(e.get("rate_reference")),
            "rate_candidate": _num(e.get("rate_candidate")), "delta": _num(e.get("delta")),
            "ci_low": lo, "ci_high": hi, "excess": _num(e.get("excess")), "excess_ci_low": xlo,
            "excess_ci_high": xhi, "p": _num(e.get("p")), "p_adjusted": _num(e.get("p_adjusted")),
            "power": _num(e.get("power")), "mde": _num(e.get("mde"))})
    return out


def _pct(x: Any) -> str:
    return "n/a" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{100 * x:.1f}%"


def _pts(x: Any) -> str:
    return "n/a" if x is None or (isinstance(x, float) and math.isnan(x)) else \
        f"{100 * x:+.1f} pts"


def _skipped(rows: list[tuple[str, str, str]]) -> list[str]:
    """One line per group of NOT_EVALUATED rows: "group: reason (names)"."""
    groups: dict[tuple[str, str], list[str]] = {}
    for group, name, reason in rows:
        groups.setdefault((group, reason), []).append(name)
    return [f"- {g}: {reason}: {', '.join(names)}" for (g, reason), names in groups.items()]


def _power(v: Any, e: Mapping[str, Any]) -> tuple[str, str]:
    """(power, smallest findable drop) as shown: blank for a confirmed result, where they are
    not evidence."""
    if v.label == "RECOVERABLE":
        return "", ""
    mde = e.get("mde")
    return _pct(e.get("power")), (_pts(mde)[1:] if mde else "larger than the rate")


def summary_md(report: EvalReport, info: Mapping[str, Any], delta_star: float) -> str:
    lines = ["# Evaluation report", ""]
    lines.append(f"Data {report.provenance['data'][:12]}, spec {report.provenance['spec'][:12]}, "
                 f"evalcore {report.provenance['evalcore_version']}. Power is the chance to "
                 f"find a drop of {_pts(delta_star)[1:]}; \"ruled out\" means such a drop would "
                 "have been found.")
    lines += ["", "## Versions", "",
              "| Version | Cases | Runs | Success | 95% CI | Flaky | Failures by stage |",
              "|---|---|---|---|---|---|---|"]
    for s in report.summaries:
        stages = ", ".join(f"{k} {v}" for k, v in s.stages.items()) or "none"
        lines.append(f"| {s.version} | {s.n_cases} | {s.n_runs} | {_pct(s.success_rate)} | "
                     f"{_pct(s.ci[0])} to {_pct(s.ci[1])} | {_pct(s.flaky_share)} | {stages} |")

    lines += ["", "## Which slices explain failures", "",
              ("| Version | Slice | Verdict | Success inside / outside | p (adj.) | Power | "
               "Smallest findable drop | Notes |"), "|---|---|---|---|---|---|---|---|"]
    skipped = []
    patterns = {k: v.get("label", "") for k, v in info.get("features", {}).items()}
    for f in report.findings:
        e, v = f.verdict.evidence, f.verdict
        name = f"{f.slice} {patterns[f.slice]}" if f.slice in patterns else f.slice
        if v.label == "NOT_EVALUATED":
            skipped.append((f.version, name, v.reason or ""))
            continue
        power, mde = _power(v, e)
        lines.append(
            f"| {f.version} | {name} | {WORDS[v.label]} | {_pct(e.get('rate_in'))} / "
            f"{_pct(e.get('rate_out'))} | {_num(e.get('p_adjusted'), 2) or 'n/a'} | "
            f"{power} | {mde} | {', '.join(sorted(v.modifiers))} |")
    if skipped:
        lines += ["", "Not evaluated:", *_skipped(skipped)]

    if report.comparisons:
        lines += ["", "## Version changes (paired over shared cases)", "",
                  ("| From | To | Scope | Verdict | Change | 95% CI | p (adj.) | Power | "
                   "Smallest findable drop | Notes |"), "|---|---|---|---|---|---|---|---|---|---|"]
        skipped = []
        for c in report.comparisons:
            e, v = c.verdict.evidence, c.verdict
            scope = "all cases" if c.scope == OVERALL else c.scope
            if v.label == "NOT_EVALUATED":
                skipped.append((f"{c.reference} -> {c.candidate}", scope, v.reason or ""))
                continue
            ci = e.get("ci")
            power, mde = _power(v, e)
            lines.append(
                f"| {c.reference} | {c.candidate} | {scope} | {WORDS[v.label]} | "
                f"{_pts(e.get('delta'))} | {_pts(ci[0]) if ci else 'n/a'} to "
                f"{_pts(ci[1]) if ci else 'n/a'} | {_num(e.get('p_adjusted'), 2) or 'n/a'} | "
                f"{power} | {mde} | {', '.join(sorted(v.modifiers))} |")
        if skipped:
            lines += ["", "Not evaluated:", *_skipped(skipped)]

    if "runs" in info:
        return "\n".join(lines + ["", *discovery_md(info)]) + "\n"
    dropped = info.get("dropped_cases", {}).get("missing_attribute", [])
    lines += ["", "## Data", "",
              (f"- {info.get('records')} case runs of {info.get('cases')} cases; "
               f"{len(dropped)} cases dropped for a missing slice attribute; "
               f"{info.get('skipped_executions', 0)} executions skipped.")]
    conflicts = info.get("attribute_conflicts", [])
    if conflicts:
        shown = ", ".join(conflicts[:10]) + (" ..." if len(conflicts) > 10 else "")
        lines.append(f"- **Warning:** {len(conflicts)} case ids carry different attributes in "
                     f"different runs ({shown}): the id was reused for another case, so "
                     "comparisons that include those runs are unsound. The latest attributes "
                     "are used.")
    for label, v in info.get("versions", {}).items():
        lines.append(f"- {label}: first run {v['first_run']}, {v['executions']} executions, "
                     f"n8n versions {', '.join(x[:8] for x in v['workflow_versions'])}")
    return "\n".join(lines) + "\n"


def discovery_md(info: Mapping[str, Any]) -> list[str]:
    """The discovery half of a `discover` report: the split, the strands, the patterns."""
    enc = info.get("encoding", {})
    lines = ["## Discovery", "",
             (f"- Version {info['version']}: {info['runs']['discovery']} runs of "
              f"{info['cases']['discovery']} cases for discovery, "
              f"{info['runs']['confirmation']} runs of {info['cases']['confirmation']} other "
              "cases for confirmation (the findings above use only these)."),
             (f"- {enc.get('fields')} fields -> {enc.get('strands')} strands "
              f"({enc.get('merged_duplicates')} duplicates merged, "
              f"{enc.get('dropped_constant')} constant and "
              f"{len(enc.get('dropped_case_input_copies', []))} case-input copies dropped)."),
             (f"- {info['candidates']} candidates from the modules; dropped: "
              f"{json.dumps(info.get('dropped', {}), sort_keys=True)}; outcome bins: "
              f"{', '.join(info.get('bins', []))}.")]
    if info.get("module_errors"):
        lines.append(f"- {len(info['module_errors'])} module calls failed (see report.json).")
    lines += ["", "| Feature | Pattern | Module | Runs with it (confirmation) |",
              "|---|---|---|---|"]
    for name, f in info.get("features", {}).items():
        note = f" ({f['dropped']})" if f.get("dropped") else ""
        lines.append(f"| {name} | {f['label']}{note} | {f['module']} | "
                     f"{_pct(f['share_of_confirmation_runs'])} |")
    if info.get("case_attributes_not_sliced"):
        lines += ["", "Case attributes not sliced: " + ", ".join(
            f"{k} ({v})" for k, v in sorted(info["case_attributes_not_sliced"].items()))]
    return lines


def write(report: EvalReport, info: Mapping[str, Any], out_dir: str,
          delta_star: float) -> list[str]:
    os.makedirs(out_dir, exist_ok=True)
    paths = []
    for name, rows in tables(report).items():
        path = os.path.join(out_dir, f"{name}.tsv")
        with open(path, "w", encoding="utf-8", newline="") as f:
            if rows:
                writer = csv.DictWriter(f, fieldnames=list(rows[0]), delimiter="\t",
                                        lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
        paths.append(path)
    doc = {"provenance": plain(report.provenance), "build": plain(info),
           "summaries": [plain(vars(s)) for s in report.summaries],
           "rates": [plain(vars(r)) for r in report.rates],
           "findings": [{"version": f.version, "slice": f.slice, **plain(vars(f.verdict))}
                        for f in report.findings],
           "comparisons": [{"reference": c.reference, "candidate": c.candidate,
                            "scope": c.scope, **plain(vars(c.verdict))}
                           for c in report.comparisons]}
    path = os.path.join(out_dir, "report.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=1, sort_keys=True, ensure_ascii=False)
        f.write("\n")
    paths.append(path)
    path = os.path.join(out_dir, "summary.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(summary_md(report, info, delta_star))
    paths.append(path)
    return paths

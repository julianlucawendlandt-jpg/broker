"""Layer 4: write a run's results as tables, provenance and a readable German report.

Three kinds of output, always together:

- `*.tsv`  one row per hypothesis, per task, per design -- what a front end or a spreadsheet
           reads.
- `*.json` the provenance: every downloaded file with its SHA-256, the dataset and spec hashes
           the core computed, the seeds. This is what makes a result checkable by someone else,
           which the competition grades under "Nachvollziehbarkeit".
- `*.txt`  the same findings in sentences, with the traffic light from `verdicts`.

Nothing here interprets results; it only renders what the core decided.
"""
from __future__ import annotations

import datetime as dt
import json
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from core.types import ResultSet

from . import verdicts
from .cache import Cache


def _text(value: Any) -> str:
    """One field of a TSV: no tab, no newline, numbers at full precision."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        return repr(value)
    return str(value).replace("\t", " ").replace("\n", " ")


def write_table(path: Path, header: Sequence[str], rows: Iterable[Sequence[Any]]) -> Path:
    """A tab-separated table with `header` as its first line."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["\t".join(header)]
    lines += ["\t".join(_text(v) for v in row) for row in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_json(path: Path, payload: Mapping[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False,
                               default=str) + "\n", encoding="utf-8")
    return path


def write_text(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body.rstrip() + "\n", encoding="utf-8")
    return path


def verdict_rows(result: ResultSet, hypotheses: Sequence[str]) -> list[list[Any]]:
    """One row per hypothesis: the verdict, its reason, its qualifiers and its numbers."""
    rows = []
    for name in hypotheses:
        outcome = result.outcomes.get(("T10", name))
        if outcome is None or outcome.status != "RAN":
            rows.append([name, "NOT_EVALUATED", "-", "nicht geprüft",
                         outcome.reason if outcome else "kein Ergebnis", "", "", "", "", ""])
            continue
        verdict = outcome.value
        step = verdicts.light(verdict)
        evidence = verdict.evidence
        rows.append([
            name, verdict.label, step.symbol, step.label,
            verdicts.reason_text(verdict.reason),
            ";".join(sorted(verdict.modifiers)),
            evidence.get("g_rw"), evidence.get("p"),
            evidence.get("p_adjusted"), evidence.get("power"),
        ])
    return rows


VERDICT_HEADER = ("hypothese", "verdict", "symbol", "ampel", "grund", "hinweise",
                  "vorhersagegewinn", "p", "p_holm", "trennschaerfe")


def task_rows(result: ResultSet) -> list[list[Any]]:
    """One row per planner node, in the order the planner ran them."""
    return [[task, hypothesis or "", outcome.status, outcome.reason or ""]
            for (task, hypothesis), outcome in result.outcomes.items()]


TASK_HEADER = ("task", "hypothese", "status", "grund")


#: The pre-check of `berlinlib.leverage`, as a table. `massgeblich` is the one of the three
#: numbers the chosen null actually depends on, so a reader does not have to know which.
LEVERAGE_HEADER = ("hypothese", "null", "beweglichkeit_in_schichten",
                   "beweglichkeit_in_einheiten", "beweglichkeit_zwischen_einheiten",
                   "massgeblich", "testbar")


def leverage_rows(leverages: Iterable[Any]) -> list[list[Any]]:
    """One row per hypothesis: can the null it is tested against move it at all?"""
    return [[x.hypothesis, x.null, x.within_strata, x.within_units, x.between_units,
             x.decisive, x.usable] for x in leverages]


def provenance(cache: Cache, *, use_case: str, result: ResultSet | None = None,
               sources: Mapping[str, str] | None = None,
               settings: Mapping[str, Any] | None = None,
               notes: Sequence[str] = ()) -> dict[str, Any]:
    """Everything a third party needs to re-run this: files with hashes, hashes the core
    computed, the settings and the caveats."""
    payload: dict[str, Any] = {
        "use_case": use_case,
        "written_at": dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat(),
        "sources": dict(sources or {}),
        "files": [f.as_dict() for f in cache.manifest()],
        "settings": dict(settings or {}),
        "notes": list(notes),
    }
    if result is not None:
        payload["core"] = dict(result.provenance)
    return payload


def report_text(title: str, result: ResultSet, hypotheses: Sequence[str], *,
                sections: Sequence[tuple[str, str]] = ()) -> str:
    """The readable report: a title, one block per hypothesis, then any extra sections."""
    lines = [title, "=" * len(title), ""]
    for name in hypotheses:
        outcome = result.outcomes.get(("T10", name))
        if outcome is not None and outcome.status == "RAN":
            lines.append(verdicts.describe(name, outcome.value))
        else:
            reason = verdicts.reason_text(outcome.reason) if outcome else "kein Ergebnis"
            lines.append(f"[-] {name}: nicht geprüft\n    Grund: {reason}")
        lines.append("")
    for heading, body in sections:
        lines += [heading, "-" * len(heading), body.rstrip(), ""]
    return "\n".join(lines)


def glossary_text(extra: Sequence[str] = ()) -> str:
    """The framework's vocabulary, for the methodology page.

    `extra` are the lines a use case adds to say what unit, position and stratum mean in it --
    the shared entries deliberately name no hours and no counting stations.
    """
    return "\n".join(f"- {text}" for text in (*verdicts.GLOSSARY.values(), *extra))

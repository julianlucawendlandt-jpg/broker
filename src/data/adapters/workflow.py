"""Layer 2: the workflow-runs adapter: repeated runs of a multi-step process (an automated
workflow, an agent) on a set of cases, each run ending in success or failure.

Input: one INDEPENDENT replicate whose files are run records, JSON Lines, one run per line:

    {"run": "8853/0", "case": "C-017", "version": "v2", "success": false,
     "stage": "validation",                                   optional: where a failure happened
     "attributes": {"language": "de", "pages": 4},            optional: what the case is
     "steps": [{"step": "Parse", "fields": {"valid": true}},  optional: what the run did,
               ...]}                                          in order

The adapter only loads (separation spec 6.5). Step patterns found on some of the cases are a
learned set (`data.stepdiscovery` writes one; scorer `workflow_strand`, exclusion DROP by
`meta:case`), named in the manifest's [features] learned_sets: `materialize` drops the runs of
the discovery cases (USED_FOR_DISCOVERY), so no pattern is tested on the runs it was found on.
The annotation `patterns` of earlier versions is refused; `python -m data.learned
import-patterns MANIFEST` converts it.

A unit is one run, its group the case (so a case's runs never straddle a fold; a case id whose
runs carry different attributes was reused for another case, and each attribute set is a group
of its own), and its two
positions success (0) and failure (1): the run's single count sits at one of them. The analysis
defaults fit this: evidence from held-out cases (GROUPS), a null that moves values between the
runs of a case or, for what never differs within a case, between cases (UNITS), and Holm's
correction over the hypotheses. The covariate `outcome` (the position) is the baseline, the
GLM's intercept.

The hypotheses (case.*, version, step.*) are the feature spec `workflow_runs.default`
(`data.features.presets.workflow`) and the learned sets. A unit's `meta` holds its case, version
and attributes, never its outcome (invariant I-2). Runs of versions not in `versions` (empty:
all) are dropped (OTHER_VERSION).
"""
from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .. import steps
from ..contracts import (
    Drop,
    LongCounts,
    Manifest,
    ManifestError,
    ReaderError,
    UnitRecord,
)
from . import base

SUCCESS, FAILURE = 0, 1
CASE, STEP, VERSION = "case.", "step.", "version"
PATTERNS = "patterns"                       # the annotation role of the patterns file
PATTERNS_FORMAT = "workflow-patterns/1"

PARAM_DEFAULTS: dict[str, Any] = {
    "versions": (),                 # the versions analysed; empty: all
}
# The adapter's analysis defaults (separation spec 7.2); the feature-owned ones are the preset's.
ANALYSIS_DEFAULTS: dict[str, Any] = {
    "n_folds": 5,
    "bin_widths": (1,),
    "min_total": 1,
    "evidence": "GROUPS",
    "null": "UNITS",
}


@dataclass(frozen=True)
class Run:
    id: str
    case: str
    version: str
    success: bool
    stage: str                      # "" for a success
    attributes: Mapping[str, Any]
    steps: tuple                    # ({"step": name, "fields": {...}}, ...)


@dataclass(frozen=True)
class WorkflowRaw:
    runs: Mapping[str, Run]                 # every run in the files, by id
    selected: tuple                         # ids of the runs of the analysed versions, sorted
    info: Mapping[str, Any] = field(default_factory=dict)


# --- Run records -------------------------------------------------------------------------------

def _text(value: Any) -> bool:
    return isinstance(value, str) and value != ""


def parse_run(line: str, path: str, number: int) -> Run:
    """One run record; ReaderError (file and line) naming what is wrong."""
    try:
        raw = json.loads(line)
    except json.JSONDecodeError as err:
        raise ReaderError(path, number, f"invalid JSON: {err.msg}") from None
    if not isinstance(raw, Mapping):
        raise ReaderError(path, number, "a run record must be a JSON object")
    problems = [f"{k}: a non-empty string is required" for k in ("run", "case", "version")
                if not _text(raw.get(k))]
    if not isinstance(raw.get("success"), bool):
        problems.append("success: true or false is required")
    stage = raw.get("stage", "")
    if not isinstance(stage, str):
        problems.append("stage: a string")
    attributes = raw.get("attributes", {})
    if not isinstance(attributes, Mapping):
        problems.append("attributes: an object")
    found = raw.get("steps", [])
    if not (isinstance(found, list) and all(
            isinstance(s, Mapping) and _text(s.get(steps.STEP))
            and isinstance(s.get("fields", {}), Mapping) for s in found)):
        problems.append('steps: a list of {"step": name, "fields": {...}}')
    unknown = set(raw) - {"run", "case", "version", "success", "stage", "attributes", "steps",
                          "started_at"}
    if unknown:
        problems.append(f"unknown keys {sorted(unknown)}")
    if problems:
        raise ReaderError(path, number, "; ".join(problems))
    return Run(id=raw["run"], case=raw["case"], version=raw["version"],
               success=raw["success"], stage="" if raw["success"] else (stage or "UNSPECIFIED"),
               attributes=dict(attributes),
               steps=tuple({"step": s["step"], "fields": dict(s.get("fields", {}))}
                           for s in found))


def load_runs(files: Iterable[tuple[str, str]]) -> dict[str, Run]:
    """Every run of these (path, name to report) files; ReaderError for a bad line or a run id
    that repeats with other content (a repeated identical record is the same run, counted again
    by `count_tables`)."""
    out: dict[str, Run] = {}
    for path, name in files:
        try:
            with open(path, encoding="utf-8") as fh:
                lines = fh.read().splitlines()
        except OSError as err:
            raise ReaderError(path, None, str(err)) from None
        for number, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            run = parse_run(line, name, number)
            if out.setdefault(run.id, run) != run:
                raise ReaderError(name, number, f"run {run.id!r} appears twice with "
                                  "different content")
    return out


def select(runs: Mapping[str, Run], versions: Sequence[str]) -> tuple[str, ...]:
    """The ids of the runs of `versions` (empty: all), sorted; ManifestError for a version
    without runs."""
    known = sorted({r.version for r in runs.values()})
    unknown = sorted(set(versions) - set(known))
    if unknown:
        raise ManifestError([f"versions: no runs of {unknown} (versions: {known})"])
    return tuple(sorted(u for u, r in runs.items() if not versions or r.version in versions))


# --- Patterns ----------------------------------------------------------------------------------

def in_discovery(case: str, share: float, seed: int) -> bool:
    """Whether a case belongs to the discovery share: a seeded hash of its id below `share`."""
    h = hashlib.sha256(f"{seed}|discovery-split|{case}".encode()).digest()
    return int.from_bytes(h[:8], "big") / 2 ** 64 < share


def encode(runs: Mapping[str, Run], selected: Sequence[str]) -> steps.Encoding:
    """The strands of the selected runs' steps (`data.steps.encode`)."""
    return steps.encode([runs[u].steps for u in selected],
                        [runs[u].attributes for u in selected])


def strand_record(code: steps.StrandCode) -> dict[str, Any]:
    """What the patterns file records of a strand: its level and legend."""
    return {"level": code.level, "legend": dict(code.legend)}


def read(manifest: Manifest, params: Mapping[str, Any]) -> WorkflowRaw:
    """The runs and the selection by version. ManifestError unless there is exactly one
    replicate, INDEPENDENT, or for the removed annotation `patterns`."""
    if PATTERNS in manifest.annotation:
        raise ManifestError([(f"the annotation {PATTERNS!r} was removed; convert it with: "
                              "python -m data.learned import-patterns MANIFEST")])
    if len(manifest.replicates) != 1 or manifest.replicates[0].kind != "INDEPENDENT":
        raise ManifestError(["the workflow-runs adapter takes one INDEPENDENT replicate (every "
                             "run is observed once)"])
    runs = load_runs((f.path, f.relpath) for f in manifest.replicates[0].files)
    if not runs:
        raise ManifestError(["the run files hold no runs"])
    versions = tuple(params["versions"])
    return WorkflowRaw(runs=runs, selected=select(runs, versions))


# --- Units and counts --------------------------------------------------------------------------

def _attributes_key(run: Run) -> str:
    return json.dumps(dict(run.attributes), sort_keys=True, default=str)


def groups(runs: Mapping[str, Run], ids: Iterable[str]) -> dict[str, str]:
    """The group of each run: its case, or, when the runs of a case carry different attributes
    (a case id reused for another case), "<case>~<hash of the attributes>", so that case
    attributes never vary within a group."""
    seen: dict[str, set] = {}
    for u in ids:
        seen.setdefault(runs[u].case, set()).add(_attributes_key(runs[u]))
    out = {}
    for u in ids:
        r = runs[u]
        out[u] = r.case if len(seen[r.case]) == 1 else (
            f"{r.case}~{hashlib.sha256(_attributes_key(r).encode()).hexdigest()[:8]}")
    return out


def units(raw: WorkflowRaw, params: Mapping[str, Any]) -> tuple[list[UnitRecord], list[Drop]]:
    """One record per run of the analysed versions (group `groups`, positions success and
    failure, meta {case, version, attributes}), sorted by id; drops OTHER_VERSION."""
    chosen = set(raw.selected)
    kept = [u for u in sorted(raw.runs) if u in chosen]
    group = groups(raw.runs, kept)
    records, drops = [], []
    for u in sorted(raw.runs):
        r = raw.runs[u]
        if u not in chosen:
            drops.append(Drop(u, "OTHER_VERSION"))
        else:
            records.append(UnitRecord(id=u, group=group[u], length=2, anchor=0,
                                      meta={"case": r.case, "version": r.version,
                                            "attributes": dict(r.attributes)}))
    return records, drops


def count_tables(manifest: Manifest) -> list[tuple[str, str, LongCounts]]:
    """Per run file: every run's single count, at success (0) or failure (1)."""
    rep = manifest.replicates[0]
    out = []
    for f in rep.files:
        ids, positions = [], []
        with open(f.path, encoding="utf-8") as fh:
            for number, line in enumerate(fh.read().splitlines(), start=1):
                if line.strip():
                    run = parse_run(line, f.relpath, number)
                    ids.append(run.id)
                    positions.append(SUCCESS if run.success else FAILURE)
        out.append((rep.id, f.channel, LongCounts(source=f.relpath, unit_ids=np.array(ids),
                                                  positions=np.array(positions),
                                                  counts=np.ones(len(ids)))))
    return out


# --- The adapter -------------------------------------------------------------------------------

class WorkflowAdapter:
    name = "workflow_runs"
    version = "1.0.0"
    param_defaults = PARAM_DEFAULTS
    analysis_defaults = ANALYSIS_DEFAULTS

    def read(self, manifest: Manifest, params: Mapping[str, Any]) -> WorkflowRaw:
        return read(manifest, params)

    def units(self, raw: WorkflowRaw, params: Mapping[str, Any]):
        return units(raw, params)

    def count_tables(self, manifest: Manifest):
        return count_tables(manifest)

    def mechanistic(self, raw: WorkflowRaw, records: Sequence[UnitRecord]) -> dict:
        return {}


ADAPTER = base.register(WorkflowAdapter())


# --- Conformance fixture -----------------------------------------------------------------------

def fixture_runs(n_cases: int = 40, repeats: int = 3, seed: int = 20261124) -> list[dict]:
    """Run records of a small workflow: a case has a language, a page count and a scanned
    flag; a run looks the document up, sometimes calls a tool, and fails more often on German
    cases and when the tool was called. The third run of a case is version v2."""
    gen = np.random.default_rng(seed)
    out = []
    for c in range(n_cases):
        language = ("en", "de", "fr")[c % 3]
        pages = int(gen.integers(1, 30))
        for r in range(repeats):
            tool = bool(gen.random() < 0.4)
            fail = bool(gen.random() < 0.2 + 0.3 * (language == "de") + 0.3 * tool)
            path = [{"step": "Input", "fields": {"pages": pages}},
                    {"step": "Lookup", "fields": {"found": bool(gen.random() < 0.8)}}]
            if tool:
                path.append({"step": "Tool", "fields": {"name": "calculate"}})
            path.append({"step": "Answer", "fields": {"text": "x" * int(gen.integers(5, 40))}})
            out.append({"run": f"c{c:02d}/{r}", "case": f"c{c:02d}",
                        "version": "v1" if r < 2 else "v2", "success": not fail,
                        "stage": "" if not fail else ("tool" if tool else "answer"),
                        "attributes": {"language": language, "pages": pages,
                                       "scanned": c % 4 == 0},
                        "steps": path})
    return out


def fixture_learned_set(runs: Mapping[str, Run], share: float = 0.3) -> Any:
    """A learned set for these runs (all versions): the step "Tool", consumed by the cases of a
    seeded `share` (exclusion DROP by case); written to the learned store."""
    from .. import learned
    selected = select(runs, ())
    enc = encode(runs, selected)
    code = enc.strands[steps.STEP]
    symbol = next(s for s, v in code.legend.items() if v == "Tool")
    artifact = {"kind": "kmer_set", "schema": 1, "k": 1, "kmers": [symbol], "mode": "presence"}
    cases = sorted({r.case for r in runs.values() if in_discovery(r.case, share, 0)})
    return learned.create(learned.document(
        adapter=ADAPTER.name, unit_contract=base.unit_contract(ADAPTER),
        source={"dataset_id": "workflow_conformance", "manifest_fingerprint": None},
        discovery={"run_id": None, "module": {"name": "fixture", "version": "1.0.0"},
                   "params": {}, "scheme": {"type": "case_split", "share": share, "seed": 0},
                   "outcome_blind": False},
        scorer={"kind": "workflow_strand", "versions": [],
                "strands": {steps.STEP: strand_record(code)}},
        exclusion="DROP", key="meta:case", n=len(cases),
        consumed_sha256=learned.consumed_sha256("meta:case", cases),
        features=[{"name": "step.step: [Tool]", "strand": steps.STEP, "artifact": artifact,
                   "label": "step: [Tool]", "status": "STRONG"}]), cases)


def conformance_fixture(folder: str) -> str:
    """Write a small valid dataset into `folder` (the runs of `fixture_runs`, and the learned
    set `fixture_learned_set` in the learned store, named in [features]); return the manifest
    path."""
    os.makedirs(folder, exist_ok=True)
    runs_path = os.path.join(folder, "runs.jsonl")
    with open(runs_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("".join(json.dumps(r, sort_keys=True) + "\n" for r in fixture_runs()))
    found = fixture_learned_set(load_runs([(runs_path, "runs.jsonl")]))
    path = os.path.join(folder, "manifest.toml")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join([
            "[dataset]", 'id = "workflow_conformance"', 'adapter = "workflow_runs"', "",
            "[features]", f'learned_sets = ["{found.id}"]', "",
            "[[replicates]]", 'id = "runs"', 'kind = "INDEPENDENT"',
            'files = [{ path = "runs.jsonl" }]']) + "\n")
    return path

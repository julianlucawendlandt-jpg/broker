"""Layer 2: the workflow-runs adapter: repeated runs of a multi-step process (an automated
workflow, an agent) on a set of cases, each run ending in success or failure.

Input: one INDEPENDENT replicate whose files are run records, JSON Lines, one run per line:

    {"run": "8853/0", "case": "C-017", "version": "v2", "success": false,
     "stage": "validation",                                   optional: where a failure happened
     "attributes": {"language": "de", "pages": 4},            optional: what the case is
     "steps": [{"step": "Parse", "fields": {"valid": true}},  optional: what the run did,
               ...]}                                          in order

and optionally the annotation `patterns`: step patterns found on some of the cases
(`data.stepdiscovery` writes the file). The runs of those cases are dropped
(USED_FOR_DISCOVERY), so no pattern is tested on the runs it was found on.

A unit is one run, its group the case (so a case's runs never straddle a fold; a case id whose
runs carry different attributes was reused for another case, and each attribute set is a group
of its own), and its two
positions success (0) and failure (1): the run's single count sits at one of them. The analysis
defaults fit this: evidence from held-out cases (GROUPS), a null that moves values between the
runs of a case or, for what never differs within a case, between cases (UNITS), and Holm's
correction over the hypotheses. The covariate `outcome` (the position) is the baseline, the
GLM's intercept.

Hypotheses (BINARY or CATEGORICAL on the failure position, so a coefficient is a change in the
log-odds of failure):

    case.<attribute>          a case attribute: a boolean; a category (with two values,
                              "case.<attribute>=<rarer value>"; with up to max_levels, one
                              level per value but the most frequent); a number split at its
                              median, "case.<attribute>><median>"
    version                   which version ran, when the analysed runs hold more than one
    step.<pattern>            runs that show a step pattern of the patterns file

Patterns are scored on the strands `data.steps.encode` makes of the analysed runs' steps; the
file records each strand it uses, and a strand encoded differently here (other runs, other
versions) is a ManifestError. Runs of versions not in `versions` (empty: all) are dropped
(OTHER_VERSION).
"""
from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from core import rng

from .. import featurekit as fk
from .. import steps
from ..contracts import (
    Drop,
    FeatureSet,
    HypothesisDef,
    LongCounts,
    Manifest,
    ManifestError,
    ReaderError,
    UnitRecord,
)
from . import base
from .utils.learned import score_artifact, validate_artifact

SUCCESS, FAILURE = 0, 1
CASE, STEP, VERSION = "case.", "step.", "version"
PATTERNS = "patterns"                       # the annotation role of the patterns file
PATTERNS_FORMAT = "workflow-patterns/1"

PARAM_DEFAULTS: dict[str, Any] = {
    "versions": (),                 # the versions analysed; empty: all
    "max_levels": 12,               # a categorical attribute with more values is left out
}
ANALYSIS_DEFAULTS: dict[str, Any] = {
    "baseline_covariates": ("outcome",),
    "strata": None,
    "n_folds": 5,
    "bin_widths": (1,),
    "min_total": 1,
    "evidence": "GROUPS",
    "null": "UNITS",
    "multiplicity": "HOLM",
    "delta_star": 0.5,              # log-odds of failure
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
    discovery: frozenset                    # ids of the selected runs of the discovery cases
    patterns: Mapping[str, Mapping[str, bool]]   # hypothesis name -> {run id: shows it}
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


def patterns_document(versions: Sequence[str], discovery_cases: Iterable[str],
                      enc: steps.Encoding, patterns: Sequence[Mapping[str, Any]],
                      info: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The patterns file: each pattern {"name": "step....", "strand", "artifact", ...}, the
    strands they use as encoded, the discovery cases and the versions whose runs were
    encoded."""
    used = sorted({p["strand"] for p in patterns})
    return {"format": PATTERNS_FORMAT, "versions": sorted(versions),
            "discovery_cases": sorted(discovery_cases),
            "strands": {s: strand_record(enc.strands[s]) for s in used},
            "patterns": [dict(p) for p in patterns], "info": dict(info or {})}


def read_patterns(path: str, versions: Sequence[str], enc: steps.Encoding,
                  selected: Sequence[str]) -> tuple[dict[str, dict[str, bool]], list[str]]:
    """({hypothesis name: {run id: shows it}} over the selected runs, the discovery cases);
    ManifestError if the file is invalid or was written for other runs."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError) as err:
        raise ManifestError([f"patterns file {path}: {err}"]) from None
    if not isinstance(data, Mapping) or data.get("format") != PATTERNS_FORMAT:
        raise ManifestError([f"patterns file {path}: not a {PATTERNS_FORMAT} file"])
    problems = []
    if sorted(data.get("versions", [])) != sorted(versions):
        problems.append(f"the patterns were found on the runs of versions "
                        f"{data.get('versions') or 'all'}, the analysis takes "
                        f"{list(versions) or 'all'}")
    out: dict[str, dict[str, bool]] = {}
    for k, p in enumerate(data.get("patterns", [])):
        name, strand = p.get("name"), p.get("strand")
        code = enc.strands.get(strand)
        if not (isinstance(name, str) and name.startswith(STEP)) or name in out:
            problems.append(f"pattern {k}: the name must be unique and start with {STEP!r}")
        elif code is None or strand_record(code) != data.get("strands", {}).get(strand):
            problems.append(f"pattern {name!r}: strand {strand!r} is encoded differently "
                            "here (the patterns were found on other runs)")
        elif validate_artifact(dict(p.get("artifact", {})), code.alphabet):
            problems.append(f"pattern {name!r}: invalid artifact")
        else:
            x = score_artifact(p["artifact"], code.sequences, code.alphabet)
            out[name] = {u: bool(v) for u, v in zip(selected, np.nan_to_num(x, nan=0.0) > 0,
                                                     strict=True)}
    if problems:
        raise ManifestError(problems)
    return out, sorted(str(c) for c in data.get("discovery_cases", []))


def read(manifest: Manifest, params: Mapping[str, Any]) -> WorkflowRaw:
    """The runs, the selection by version and, with a patterns file, the discovery runs and
    which runs show each pattern. ManifestError unless there is exactly one replicate,
    INDEPENDENT."""
    if params["max_levels"] < 2:
        raise ManifestError([f"param max_levels = {params['max_levels']} is below 2"])
    if len(manifest.replicates) != 1 or manifest.replicates[0].kind != "INDEPENDENT":
        raise ManifestError(["the workflow-runs adapter takes one INDEPENDENT replicate (every "
                             "run is observed once)"])
    runs = load_runs((f.path, f.relpath) for f in manifest.replicates[0].files)
    if not runs:
        raise ManifestError(["the run files hold no runs"])
    versions = tuple(params["versions"])
    selected = select(runs, versions)
    decl = manifest.annotation.get(PATTERNS)
    if decl is None:
        return WorkflowRaw(runs=runs, selected=selected, discovery=frozenset(), patterns={})
    patterns, cases = read_patterns(decl.path, versions, encode(runs, selected), selected)
    held = set(cases)
    disc = frozenset(u for u in selected if runs[u].case in held)
    if len(disc) == len(selected):
        raise ManifestError(["every analysed run belongs to a discovery case"])
    return WorkflowRaw(runs=runs, selected=selected, discovery=disc, patterns=patterns,
                       info={"patterns": len(patterns), "discovery_runs": len(disc)})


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
    """One record per run of the analysed versions not used for discovery (group `groups`,
    positions success and failure), sorted by id; drops OTHER_VERSION and USED_FOR_DISCOVERY."""
    chosen = set(raw.selected)
    kept = [u for u in sorted(raw.runs) if u in chosen and u not in raw.discovery]
    group = groups(raw.runs, kept)
    records, drops = [], []
    for u in sorted(raw.runs):
        r = raw.runs[u]
        if u not in chosen:
            drops.append(Drop(u, "OTHER_VERSION"))
        elif u in raw.discovery:
            drops.append(Drop(u, "USED_FOR_DISCOVERY"))
        else:
            records.append(UnitRecord(id=u, group=group[u], length=2, anchor=0,
                                      meta={"case": r.case, "version": r.version,
                                            "stage": r.stage}))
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


# --- Features ----------------------------------------------------------------------------------

def _on_failure(flags: Sequence[bool], ids: Sequence[str]) -> Any:
    return fk.binary([np.array([0, int(f)]) for f in flags], ids)


def _levels(values: Sequence[str], ids: Sequence[str]) -> Any:
    """CATEGORICAL on the failure position, one level per value but the most frequent (the
    reference, coded -1); the success position is -1."""
    counts = Counter(values)
    reference = min(counts, key=lambda v: (-counts[v], v))
    levels = sorted(v for v in counts if v != reference)
    code = {v: k for k, v in enumerate(levels)}
    return fk.categorical([np.array([-1, code.get(v, -1)]) for v in values], len(levels), ids)


def attribute_features(name: str, values: Sequence[Any], ids: Sequence[str],
                       max_levels: int) -> tuple[dict[str, Any], str | None]:
    """({hypothesis name: Feature}, why the attribute gave none)."""
    if any(v is None for v in values):
        return {}, "missing for some runs"
    keys = [steps.value_key(v) for v in values]
    distinct = sorted(set(keys))
    if len(distinct) < 2:
        return {}, "constant"
    if all(isinstance(v, bool) for v in values):
        return {CASE + name: _on_failure(values, ids)}, None
    if all(isinstance(v, int | float) and not isinstance(v, bool) for v in values) \
            and len(distinct) > 2:
        x = np.asarray(values, dtype=np.float64)
        median = float(np.median(x))
        cut = x > median
        if cut.all() or not cut.any():
            return {}, "no split at the median"
        return {f"{CASE}{name}>{median:g}": _on_failure(cut.tolist(), ids)}, None
    if len(distinct) == 2:
        counts = Counter(keys)
        rarer = min(distinct, key=lambda d: (counts[d], d))
        return {f"{CASE}{name}={rarer}": _on_failure([k == rarer for k in keys], ids)}, None
    if len(distinct) > max_levels:
        return {}, f"{len(distinct)} values (at most {max_levels})"
    return {CASE + name: _levels(keys, ids)}, None


def features(raw: WorkflowRaw, records: Sequence[UnitRecord],
             params: Mapping[str, Any]) -> FeatureSet:
    """Covariate outcome; hypotheses case.*, version and step.* (module docstring); no strata.
    A hypothesis constant over the records is left out."""
    ids = [r.id for r in records]
    runs = [raw.runs[u] for u in ids]
    hypotheses: dict[str, Any] = {}
    for name in sorted({k for r in runs for k in r.attributes}):
        found, _ = attribute_features(name, [r.attributes.get(name) for r in runs], ids,
                                      int(params["max_levels"]))
        hypotheses.update(found)
    versions = [r.version for r in runs]
    if len(set(versions)) == 2:
        counts = Counter(versions)
        rarer = min(counts, key=lambda v: (counts[v], v))
        hypotheses[VERSION] = _on_failure([v == rarer for v in versions], ids)
    elif len(set(versions)) > 2:
        hypotheses[VERSION] = _levels(versions, ids)
    for name, shows in raw.patterns.items():
        flags = [shows[u] for u in ids]
        if any(flags) and not all(flags):
            hypotheses[name] = _on_failure(flags, ids)
    covariates = {"outcome": fk.categorical([np.array([0, 1])] * len(ids), 2, ids)}
    return FeatureSet(covariates=covariates, hypotheses=hypotheses, strata={})


# --- Catalog -----------------------------------------------------------------------------------

def _describe(name: str) -> str:
    if name == VERSION:
        return "which version of the workflow ran"
    if name.startswith(CASE):
        return f"the case attribute {name[len(CASE):]}"
    return f"runs that show the step pattern {name[len(STEP):]}"


def _plant(name: str):
    """(ds, delta) -> {name: coefficients}: a change of delta in the log-odds of failure for a
    binary hypothesis; for a categorical one, a centred random pattern whose log-odds change
    has population sd delta."""
    def plant(ds: Any, delta: float) -> dict[str, np.ndarray]:
        f = ds.feature(name)
        if f.kind == "BINARY":
            return {name: np.array([float(delta)])}
        return {name: fk.pattern(f, float(delta), rng.derive(0, "plant", name))}
    return plant


def _names(available: Any) -> Iterator[str]:
    try:
        found = sorted(available)
    except TypeError:               # a container that only answers `in` (every name)
        return iter(())
    return (n for n in found if n == VERSION or n.startswith((CASE, STEP)))


def catalog(params: Mapping[str, Any], available: Any) -> list[HypothesisDef]:
    """One entry per available hypothesis (they depend on the runs, so a container that only
    answers `in` lists none)."""
    return [HypothesisDef(name=n, components=(n,), plant=_plant(n), description=_describe(n))
            for n in _names(available)]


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

    def features(self, raw: WorkflowRaw, records: Sequence[UnitRecord],
                 params: Mapping[str, Any]) -> FeatureSet:
        return features(raw, records, params)

    def catalog(self, params: Mapping[str, Any], available: Any) -> list[HypothesisDef]:
        return catalog(params, available)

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


def fixture_patterns(runs: Mapping[str, Run], share: float = 0.3) -> dict[str, Any]:
    """A patterns file for these runs (all versions): the step "Tool", the discovery cases a
    seeded `share` of the cases."""
    selected = select(runs, ())
    enc = encode(runs, selected)
    code = enc.strands[steps.STEP]
    symbol = next(s for s, v in code.legend.items() if v == "Tool")
    artifact = {"kind": "kmer_set", "schema": 1, "k": 1, "kmers": [symbol], "mode": "presence"}
    cases = sorted({r.case for r in runs.values() if in_discovery(r.case, share, 0)})
    return patterns_document((), cases, enc, [{"name": "step.step: [Tool]",
                                               "strand": steps.STEP, "artifact": artifact}])


def conformance_fixture(folder: str) -> str:
    """Write a small valid dataset into `folder` (the runs of `fixture_runs` and a patterns
    file, `fixture_patterns`); return the manifest path."""
    os.makedirs(folder, exist_ok=True)
    runs_path = os.path.join(folder, "runs.jsonl")
    with open(runs_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("".join(json.dumps(r, sort_keys=True) + "\n" for r in fixture_runs()))
    document = fixture_patterns(load_runs([(runs_path, "runs.jsonl")]))
    with open(os.path.join(folder, "patterns.json"), "w", encoding="utf-8",
              newline="\n") as fh:
        json.dump(document, fh, indent=1, sort_keys=True)
    path = os.path.join(folder, "manifest.toml")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join([
            "[dataset]", 'id = "workflow_conformance"', 'adapter = "workflow_runs"', "",
            "[annotation]", 'patterns = "patterns.json"', "",
            "[[replicates]]", 'id = "runs"', 'kind = "INDEPENDENT"',
            'files = [{ path = "runs.jsonl" }]']) + "\n")
    return path

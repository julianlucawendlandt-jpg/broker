"""Layer 2: learned sets (separation spec 6): the immutable output of one discovery run, its
scorer and the ledger of the units the run consumed.

A learned set is a folder `<LEARNED_HOME>/<id>/` holding `learned_set.json` (canonical JSON)
and the consumed set: `consumed.u64` (sorted 64-bit unit ids, `adapters.utils.unitset`) when the
consumption key is "unit", or `consumed.json` (a sorted list of distinct strings) when it is
"meta:<field>". The id is "ls_" + 16 hex characters of the sha256 of both files' bytes, so a set
is content-addressed: creating the same set twice gives one id.

`materialize` applies a selection's learned sets (stages 3 to 5 and 8 of spec 5.4): every
artifact is scored on every loaded unit; units consumed by a set that is not outcome-blind are
masked (MASK: NaN in the set's features) or dropped before fitting (DROP). This is invariant
I-1, enforced here and nowhere else.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from . import steps
from .adapters.utils.discovered import canonical_json
from .adapters.utils.learned import ALPHABET, score_artifact, validate_artifact
from .adapters.utils.unitset import UnitSet, unit_ids64
from .contracts import (
    ContractViolation,
    DataError,
    HypothesisDef,
    IncompatibleFeatures,
    UnitRecord,
)

FORMAT = "learned-set/1"
SET_FILE = "learned_set.json"
UNITS_FILE = "consumed.u64"
VALUES_FILE = "consumed.json"
ID = re.compile(r"ls_[0-9a-f]{16}\Z")
# A lower-case letter, then up to 119 printable characters: today's `disc_` names and workflow
# step-pattern names, which hold the steps' own names ("step.step: [Tool]").
FEATURE_NAME = re.compile(r"[a-z][^\x00-\x1f\x7f]{0,119}\Z")
EXCLUSIONS = ("MASK", "DROP")
SCORER_KINDS = ("sequence", "workflow_strand")
USED_FOR_DISCOVERY = "USED_FOR_DISCOVERY"
DEFAULT_HOME = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "learned_store")


class LearnedSetNotFound(DataError):
    def __init__(self, id: str):
        self.id = id
        super().__init__(f"no learned set {id!r}")

    def __reduce__(self) -> tuple:
        return type(self), (self.id,)


class LearnedSetInvalid(DataError):
    """A learned set breaks the rules of spec 6.1; `.problems` lists every one."""

    def __init__(self, problems: Sequence[str]):
        self.problems = tuple(str(p) for p in problems)
        super().__init__("; ".join(self.problems))

    def __reduce__(self) -> tuple:
        return type(self), (self.problems,)


_served: list[str | None] = [None]


def use_home(path: str | None) -> None:
    """Serve learned sets from `path` (None: LEARNED_HOME, else the default); the service sets
    it from its config, and worker processes from their payload."""
    _served[0] = path


def home(path: str | None = None) -> str:
    """The learned store: `path`, else the one `use_home` set, else LEARNED_HOME, else
    learned_store/ at the repository root."""
    return path or _served[0] or os.environ.get("LEARNED_HOME") or DEFAULT_HOME


# --- The set --------------------------------------------------------------------------------------

@dataclass(frozen=True)
class LearnedSet:
    id: str
    data: Mapping[str, Any]         # learned_set.json
    consumed: Any                   # UnitSet (key "unit") or frozenset of str ("meta:<f>")

    @property
    def adapter(self) -> Mapping[str, Any]:
        return self.data["adapter"]

    @property
    def scorer(self) -> Mapping[str, Any]:
        return self.data["scorer"]

    @property
    def exclusion(self) -> str:
        return self.data["exclusion"]

    @property
    def outcome_blind(self) -> bool:
        return bool(self.data["discovery"]["outcome_blind"])

    @property
    def key(self) -> str:
        return self.data["consumption"]["key"]

    @property
    def features(self) -> list[Mapping[str, Any]]:
        return list(self.data["features"])

    @property
    def names(self) -> list[str]:
        return [f["name"] for f in self.data["features"]]

    def consumed_mask(self, records: Sequence[UnitRecord]) -> np.ndarray:
        """Per record: whether the discovery run consumed it (all False if outcome-blind)."""
        if self.outcome_blind or not records:
            return np.zeros(len(records), dtype=bool)
        if self.key == "unit":
            return self.consumed.contains(unit_ids64([r.id for r in records]))
        field = self.key[len("meta:"):]
        return np.array([field in r.meta and str(r.meta[field]) in self.consumed
                         for r in records], dtype=bool)

    def info(self) -> dict[str, Any]:
        """Everything in learned_set.json but the artifacts, plus n_features and the id."""
        out = {k: v for k, v in self.data.items() if k != "features"}
        out.update(id=self.id, n_features=len(self.data["features"]),
                   features=[{k: v for k, v in f.items() if k != "artifact"}
                             for f in self.data["features"]])
        return out


def _consumed_bytes(key: str, consumed: Any) -> tuple[str, bytes]:
    if key == "unit":
        units = consumed if isinstance(consumed, UnitSet) else UnitSet(
            np.asarray(list(consumed), dtype=np.uint64))
        return UNITS_FILE, units.to_bytes()
    values = sorted({str(v) for v in consumed})
    return VALUES_FILE, canonical_json(values)


def _parse_consumed(key: str, data: bytes) -> Any:
    if key == "unit":
        return UnitSet.from_bytes(data)
    values = json.loads(data.decode("utf-8"))
    if not (isinstance(values, list) and all(isinstance(v, str) for v in values)
            and values == sorted(set(values))):
        raise ValueError("consumed.json must be a sorted list of distinct strings")
    return frozenset(values)


def set_id(set_bytes: bytes, consumed_bytes: bytes) -> str:
    return "ls_" + hashlib.sha256(set_bytes + consumed_bytes).hexdigest()[:16]


def check(data: Any) -> list[str]:
    """Every way learned_set.json content breaks spec 6.1 (empty if none)."""
    if not isinstance(data, Mapping):
        return ["learned_set.json must be an object"]
    required = ("format", "adapter", "source", "discovery", "scorer", "exclusion",
                "consumption", "features")
    out = [f"{k}: missing" for k in required if k not in data]
    out += [f"{k}: unknown key" for k in data if k not in required]
    if out:
        return out
    if data["format"] != FORMAT:
        out.append(f"format must be {FORMAT!r}")
    adapter = data["adapter"]
    if not (isinstance(adapter, Mapping) and isinstance(adapter.get("name"), str)
            and isinstance(adapter.get("unit_contract"), str)):
        out.append("adapter must be {name, unit_contract}")
    discovery = data["discovery"]
    if not (isinstance(discovery, Mapping) and isinstance(discovery.get("outcome_blind"), bool)):
        out.append("discovery.outcome_blind must be true or false")
    elif (discovery.get("scheme") or {}).get("type") == "insample":
        out.append("a run with the scheme insample cannot become a learned set")
    scorer = data["scorer"]
    kind = scorer.get("kind") if isinstance(scorer, Mapping) else None
    if kind not in SCORER_KINDS:
        out.append(f"scorer.kind {kind!r} not in {list(SCORER_KINDS)}")
    if data["exclusion"] not in EXCLUSIONS:
        out.append(f"exclusion {data['exclusion']!r} not in {list(EXCLUSIONS)}")
    elif data["exclusion"] == "MASK" and kind != "sequence":
        out.append("exclusion MASK needs the scorer sequence (only continuous features can "
                   "be missing); use DROP")
    consumption = data["consumption"]
    key = consumption.get("key") if isinstance(consumption, Mapping) else None
    if not (key == "unit" or (isinstance(key, str) and re.fullmatch(r"meta:[A-Za-z_]\w*", key))):
        out.append(f"consumption.key {key!r} must be 'unit' or 'meta:<field>'")
    features = data["features"]
    if not (isinstance(features, list) and features):
        return [*out, "features must be a non-empty list"]
    names = [f.get("name") if isinstance(f, Mapping) else None for f in features]
    for k, (f, name) in enumerate(zip(features, names, strict=True)):
        if not (isinstance(name, str) and FEATURE_NAME.match(name)):
            out.append(f"features[{k}].name {name!r} does not match {FEATURE_NAME.pattern[:-2]}")
        if names.count(name) > 1:
            out.append(f"features[{k}].name {name!r} repeats")
        if isinstance(f, Mapping) and kind in SCORER_KINDS:
            out += [f"features[{k}].{p}" for p in artifact_problems(scorer, f)]
    return out


def artifact_problems(scorer: Mapping[str, Any], feature: Mapping[str, Any]) -> list[str]:
    artifact = feature.get("artifact")
    if not isinstance(artifact, Mapping):
        return ["artifact: must be an object"]
    if scorer["kind"] == "sequence":
        return validate_artifact(dict(artifact), scorer.get("alphabet", ALPHABET), "artifact")
    strand = (scorer.get("strands") or {}).get(feature.get("strand"))
    if strand is None:
        return [f"strand {feature.get('strand')!r} is not recorded in scorer.strands"]
    legend = strand.get("legend", {})        # the alphabet as steps.StrandCode orders it
    alphabet = "".join(sorted(legend, key=lambda s: (s != steps.NA, steps.SYMBOLS.find(s))))
    return validate_artifact(dict(artifact), alphabet, "artifact")


def _write_folder(root: str, id: str, files: Mapping[str, bytes]) -> None:
    """Write the files into a temporary folder of `root`, then rename it to `<root>/<id>`; a
    folder that appeared meanwhile is the same content (content addressed)."""
    os.makedirs(root, exist_ok=True)
    tmp = tempfile.mkdtemp(dir=root, prefix=".tmp-")
    try:
        for name, payload in files.items():
            with open(os.path.join(tmp, name), "wb") as fh:
                fh.write(payload)
        try:
            os.rename(tmp, os.path.join(root, id))
        except OSError:
            if not os.path.isfile(os.path.join(root, id, SET_FILE)):
                raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def create(data: Mapping[str, Any], consumed: Any, root: str | None = None) -> LearnedSet:
    """Write a learned set (LearnedSetInvalid if it breaks spec 6.1); the existing set if one
    with the same content exists."""
    data = json.loads(canonical_json(dict(data)).decode("utf-8"))
    problems = check(data)
    if problems:
        raise LearnedSetInvalid(problems)
    file, payload = _consumed_bytes(data["consumption"]["key"], consumed)
    set_bytes = canonical_json(data)
    id = set_id(set_bytes, payload)
    folder = os.path.join(home(root), id)
    if not os.path.isfile(os.path.join(folder, SET_FILE)):
        _write_folder(home(root), id, {SET_FILE: set_bytes, file: payload})
    return load(id, root)


def load(id: str, root: str | None = None) -> LearnedSet:
    """The learned set `id`; LearnedSetNotFound if absent, LearnedSetInvalid if its files do
    not match its id or break spec 6.1."""
    if not (isinstance(id, str) and ID.match(id)):
        raise LearnedSetNotFound(str(id))
    folder = os.path.join(home(root), id)
    try:
        with open(os.path.join(folder, SET_FILE), "rb") as fh:
            set_bytes = fh.read()
    except OSError:
        raise LearnedSetNotFound(id) from None
    try:
        data = json.loads(set_bytes.decode("utf-8"))
    except ValueError as err:
        raise LearnedSetInvalid([f"{id}: {SET_FILE} is not JSON: {err}"]) from None
    problems = check(data)
    if problems:
        raise LearnedSetInvalid([f"{id}: {p}" for p in problems])
    key = data["consumption"]["key"]
    file = UNITS_FILE if key == "unit" else VALUES_FILE
    try:
        with open(os.path.join(folder, file), "rb") as fh:
            payload = fh.read()
        consumed = _parse_consumed(key, payload)
    except (OSError, ValueError) as err:
        raise LearnedSetInvalid([f"{id}: {file}: {err}"]) from None
    if set_id(set_bytes, payload) != id:
        raise LearnedSetInvalid([f"{id}: the files do not match the id (modified)"])
    if len(consumed) != data["consumption"].get("n", len(consumed)):
        raise LearnedSetInvalid([f"{id}: consumption.n does not match the consumed set"])
    return LearnedSet(id=id, data=data, consumed=consumed)


def list_sets(adapter: str | None = None, root: str | None = None) -> list[LearnedSet]:
    """Every readable learned set (of `adapter` if given), by id."""
    folder = home(root)
    out = []
    with contextlib.suppress(FileNotFoundError):
        for name in sorted(os.listdir(folder)):
            if ID.match(name):
                with contextlib.suppress(DataError):
                    found = load(name, root)
                    if adapter is None or found.adapter["name"] == adapter:
                        out.append(found)
    return out


def document(*, adapter: str, unit_contract: str, source: Mapping[str, Any],
             discovery: Mapping[str, Any], scorer: Mapping[str, Any], exclusion: str,
             key: str, n: int, consumed_sha256: str,
             features: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """learned_set.json content."""
    return {"format": FORMAT, "adapter": {"name": adapter, "unit_contract": unit_contract},
            "source": dict(source), "discovery": dict(discovery), "scorer": dict(scorer),
            "exclusion": exclusion,
            "consumption": {"key": key, "n": int(n), "sha256": consumed_sha256},
            "features": [dict(f) for f in features]}


def consumed_sha256(key: str, consumed: Any) -> str:
    return hashlib.sha256(_consumed_bytes(key, consumed)[1]).hexdigest()


# --- Scorers (spec 6.2) ---------------------------------------------------------------------------

def _standardized(values: np.ndarray) -> np.ndarray:
    """z-scores over the units with a value (population sd, 1 when it is 0); NaN stays NaN."""
    v = np.asarray(values, dtype=np.float64)
    present = v[~np.isnan(v)]
    if len(present):
        sd = present.std()
        v = (v - present.mean()) / (sd if sd > 0 else 1.0)
    return v


class SequenceScorer:
    """Artifacts scored on a text unit field; encoded as SpecAdapter encoded a learned feature:
    standardised over the final units with a value, crossed with the position, NaN kept."""
    kind = "sequence"

    def score(self, ls: LearnedSet, loaded: Any) -> dict[str, np.ndarray]:
        field = ls.scorer["field"]
        records = loaded.records
        missing = [r.id for r in records if not isinstance(r.meta.get(field), str)]
        if missing:
            raise ContractViolation([f"learned set {ls.id}: unit {u} has no {field}"
                                     for u in missing[:20]])
        seqs = [r.meta[field] for r in records]
        alphabet = ls.scorer.get("alphabet", ALPHABET)
        return {f["name"]: score_artifact(dict(f["artifact"]), seqs, alphabet)
                for f in ls.features}

    def encode(self, ls: LearnedSet, name: str, values: np.ndarray,
               records: Sequence[UnitRecord]) -> Any:
        from . import featurekit as fk
        lengths = {int(r.length) for r in records}
        if len(lengths) > 1:
            raise ContractViolation([(f"learned feature {name}: crossing with the position needs "
                                     f"units of one length, found {sorted(lengths)}")])
        P = lengths.pop() if lengths else 0
        return fk.by_fraction(_standardized(values), P, [r.id for r in records],
                              standardise=False, missing=True)

    def catalog_entry(self, ls: LearnedSet, feature: Mapping[str, Any]) -> HypothesisDef:
        from . import featurekit as fk
        name = feature["name"]
        return HypothesisDef(name=name.upper(), components=(name,),
                             plant=fk.trend_plant(name.upper(), (name,)),
                             description=f"{feature['label']} (discovered, {feature['status']})")


class WorkflowStrandScorer:
    """Step patterns on the strands `adapters.workflow.encode` makes of the loaded runs' steps;
    a run shows a pattern or not, encoded BINARY on the failure position."""
    kind = "workflow_strand"

    def score(self, ls: LearnedSet, loaded: Any) -> dict[str, np.ndarray]:
        from .adapters import workflow
        raw = loaded.raw
        versions = sorted(ls.scorer.get("versions", []))
        if versions != sorted(loaded.params.get("versions", ())):
            raise IncompatibleFeatures([
                (f"learned set {ls.id}: the patterns were found on the runs of versions "
                f"{versions or 'all'}, the analysis takes "
                f"{list(loaded.params.get('versions', ())) or 'all'}")])
        # Encoded over every run of the analysed versions, as discovery encoded them, so the
        # strand records compare; then read off for the loaded units.
        selected = list(raw.selected)
        enc = workflow.encode(raw.runs, selected)
        at = {u: k for k, u in enumerate(selected)}
        rows = np.array([at[r.id] for r in loaded.records], dtype=np.int64)
        recorded = ls.scorer.get("strands", {})
        out = {}
        problems = []
        for f in ls.features:
            code = enc.strands.get(f["strand"])
            if code is None or workflow.strand_record(code) != recorded.get(f["strand"]):
                problems.append(f"learned set {ls.id}: pattern {f['name']!r}: strand "
                                f"{f['strand']!r} is encoded differently here (the patterns "
                                "were found on other runs)")
                continue
            x = score_artifact(dict(f["artifact"]), code.sequences, code.alphabet)
            out[f["name"]] = (np.nan_to_num(x, nan=0.0) > 0).astype(np.float64)[rows]
        if problems:
            raise IncompatibleFeatures(problems)
        return out

    def encode(self, ls: LearnedSet, name: str, values: np.ndarray,
               records: Sequence[UnitRecord]) -> Any:
        from .features.presets import workflow as preset
        flags = [bool(v) for v in values]
        if all(flags) or not any(flags):
            return None                     # constant over the final runs: left out
        return preset._on_failure(flags, [r.id for r in records])

    def catalog_entry(self, ls: LearnedSet, feature: Mapping[str, Any]) -> HypothesisDef:
        from .features.presets import workflow as preset
        name = feature["name"]
        return HypothesisDef(name=name, components=(name,), plant=preset._plant(name),
                             description=preset._describe(name))


SCORERS = {"sequence": SequenceScorer(), "workflow_strand": WorkflowStrandScorer()}


def scorer_of(ls: LearnedSet) -> Any:
    return SCORERS[ls.scorer["kind"]]


# --- import-patterns (spec 6.5, migration) -------------------------------------------------------

def import_patterns(manifest_path: str, root: str | None = None) -> LearnedSet:
    """The learned set of a workflow_runs manifest's patterns file (annotation `patterns`,
    format workflow-patterns/1): the same patterns, strands and versions, the discovery cases
    consumed (DROP by meta:case). LearnedSetInvalid if the file cannot be converted."""
    from . import manifest as manifests
    from .adapters import base, workflow
    m = manifests.load(manifest_path)
    if m.adapter != workflow.ADAPTER.name:
        raise LearnedSetInvalid([(f"{manifest_path}: adapter {m.adapter!r}, not "
                                 f"{workflow.ADAPTER.name}")])
    decl = m.annotation.get(workflow.PATTERNS)
    if decl is None:
        raise LearnedSetInvalid([f"{manifest_path}: no annotation {workflow.PATTERNS!r}"])
    try:
        with open(decl.path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError) as err:
        raise LearnedSetInvalid([f"{decl.path}: {err}"]) from None
    if not isinstance(doc, Mapping) or doc.get("format") != workflow.PATTERNS_FORMAT:
        raise LearnedSetInvalid([f"{decl.path}: not a {workflow.PATTERNS_FORMAT} file"])
    cases = sorted(str(c) for c in doc.get("discovery_cases", []))
    key = "meta:case"
    features = [{**p, "label": str(p.get("name", ""))[len(workflow.STEP):],
                 "status": "IMPORTED"} for p in doc.get("patterns", [])]
    return create(document(
        adapter=workflow.ADAPTER.name, unit_contract=base.unit_contract(workflow.ADAPTER),
        source={"dataset_id": m.dataset_id, "manifest_fingerprint": m.fingerprint},
        discovery={"run_id": None, "module": {"name": "stepdiscovery", "version": "0"},
                   "params": {}, "scheme": {"type": "case_split"}, "outcome_blind": False,
                   "imported_from": decl.relpath, "info": dict(doc.get("info", {}))},
        scorer={"kind": "workflow_strand", "versions": sorted(doc.get("versions", [])),
                "strands": dict(doc.get("strands", {}))},
        exclusion="DROP", key=key, n=len(cases),
        consumed_sha256=consumed_sha256(key, cases), features=features), cases, root)


def main(argv: Sequence[str] | None = None) -> int:
    import argparse
    import sys
    parser = argparse.ArgumentParser(prog="python -m data.learned",
                                     description="Learned sets.")
    sub = parser.add_subparsers(dest="command", required=True)
    imp = sub.add_parser("import-patterns", help="convert a workflow patterns file (the "
                         "manifest's annotation `patterns`) into a learned set")
    imp.add_argument("manifest")
    sub.add_parser("list", help="list the learned sets")
    args = parser.parse_args(argv)
    try:
        if args.command == "list":
            for ls in list_sets():
                print(ls.id, ls.adapter["name"], len(ls.features), ls.exclusion, ls.key)
            return 0
        found = import_patterns(args.manifest)
    except DataError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    print(found.id)
    print("replace the annotation `patterns` in the manifest with:", file=sys.stderr)
    print(f'[features]\nlearned_sets = ["{found.id}"]', file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

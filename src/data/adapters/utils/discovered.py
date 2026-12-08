"""Applied discovery in a definition (discovery spec sections 6 and 8.1): the data-contract
hash, the entries and block `apply_run` writes, and the fast checks V-10 .. V-16.

A definition with applied discovery holds `learned/<feature>.json` per applied candidate, the
run's `learned/_runs/<run>/units.u64` (its training-unit set) and `run.json` (how the run went),
and in adapter.yaml the owned entries (with `origin`) and the `discovery:` block. The owned
entries and the block are rendered from the learned files, `run.json` and `discovery.applied`;
V-14 compares what adapter.yaml holds with that rendering, so any hand edit of an owned part is
a problem rather than a silent change.

Each problem reads "<CODE>: <path>: <message>", the path being the YAML entry or the file.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

from . import spec as s
from .definition import RUN_FILE, RUNS_DIR, UNITS_FILE, StoredDefinition
from .errors import SpecError
from .learned import ALPHABET, MAX_FILE_BYTES, LearnedFeature, parse_learned
from .unitset import UnitSet

LEARNED_FILE_INVALID = "LEARNED_FILE_INVALID"
LEARNED_REF_INVALID = "LEARNED_REF_INVALID"
LEARNED_RUN_INCONSISTENT = "LEARNED_RUN_INCONSISTENT"
STALE_DISCOVERY = "STALE_DISCOVERY"
DISCOVERED_ENTRY_MODIFIED = "DISCOVERED_ENTRY_MODIFIED"
OUTCOME_BLIND_INVALID = "OUTCOME_BLIND_INVALID"
INSAMPLE_FORBIDDEN = "INSAMPLE_FORBIDDEN"
UNITS_FILE_MISMATCH = "UNITS_FILE_MISMATCH"

#: run.json keys the block and the checks read (discovery on drafts, before DS-24, wrote more).
RUN_KEYS = ("run_id", "module", "params", "scheme", "sequence_field", "data",
            "data_contract_hash", "consumption", "units_sha256", "candidates")
APPLIED_KEYS = ("keys", "include_weak", "at")


def canonical_json(obj: Any) -> bytes:
    """UTF-8 JSON with sorted keys and no spaces: the bytes run ids, hashes and run files are
    made of."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def data_contract_hash(spec: s.AdapterSpec, logic: Mapping[str, str]) -> str:
    """sha256 of what decides the discovery data: the inputs, units, channels, drop reasons and
    params declarations, and the logic files when a Starlark drop rule runs in the units
    stage."""
    contract = {"inputs": s.to_data(spec.inputs), "units": s.to_data(spec.units),
                "channels": list(spec.channels or ()),
                "drop_reasons": list(spec.drop_reasons or ()),
                "params": s.to_data(spec.params or {})}
    if any(isinstance(r, s.DropHook) for r in spec.units.drop_rules or ()):
        contract["logic"] = dict(sorted(logic.items()))
    return hashlib.sha256(canonical_json(contract)).hexdigest()


# --- What apply_run writes ---------------------------------------------------------------------

def feature_file(feature: str) -> str:
    return f"learned/{feature}.json"


def run_dir(run_id: str) -> str:
    return f"{RUNS_DIR}/{run_id}"


def entry_doc(lf: LearnedFeature) -> str:
    return f"{lf.label} (discovered, {lf.status})"


def _origin(lf: LearnedFeature) -> s.Origin:
    return s.Origin(run=lf.run_id, key=lf.canonical_key, status=lf.status)


def render_feature(lf: LearnedFeature, of: str) -> s.FeatureDecl:
    """The owned feature entry of a learned feature scored on the unit field `of`."""
    return s.FeatureDecl(name=lf.feature, role="hypothesis",
                         source=s.Learned(file=feature_file(lf.feature), of=of),
                         encode=s.Continuous(standardize=True), doc=entry_doc(lf),
                         cross_with_position=True, origin=_origin(lf))


def render_catalog(lf: LearnedFeature) -> s.CatalogDecl:
    """The owned catalog entry testing a learned feature alone."""
    return s.CatalogDecl(name=lf.feature.upper(), components=(lf.feature,),
                         description=entry_doc(lf), plant=s.TrendPlant(), origin=_origin(lf))


def render_block(run: Mapping[str, Any], applied: Mapping[str, Any]) -> dict[str, Any]:
    """The `discovery:` block of a run (its run.json data) applied with `applied`."""
    return {"run": run["run_id"],
            "module": {"name": run["module"]["name"], "version": run["module"]["version"]},
            "params": run["params"], "scheme": run["scheme"],
            "sequence_field": run["sequence_field"], "data": run["data"],
            "data_contract_hash": run["data_contract_hash"], "consumption": run["consumption"],
            "units_file": f"{run_dir(run['run_id'])}/{UNITS_FILE}",
            "units_sha256": run["units_sha256"], "applied": dict(applied)}


# --- Checks V-10 .. V-16 -----------------------------------------------------------------------

def _json(data: bytes) -> Any:
    """The JSON value of a file's bytes; ValueError if it is not UTF-8 JSON."""
    return json.loads(data.decode("utf-8"))


def _number(v: Any) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool)


def run_problems(run: Any, run_id: str, path: str) -> list[str]:
    """How a run.json's data breaks the shape the block and the checks rely on."""
    if not isinstance(run, dict):
        return [f"{path}: must be a JSON object"]
    missing = [k for k in RUN_KEYS if k not in run]
    if missing:
        return [f"{path}: missing {', '.join(missing)}"]
    module, scheme, consumption = run["module"], run["scheme"], run["consumption"]
    candidates = run["candidates"]
    problems = []
    if run["run_id"] != run_id:
        problems.append(f"{path}.run_id: {run['run_id']!r} is not the run {run_id}")
    if not (isinstance(module, dict) and isinstance(module.get("name"), str)
            and isinstance(module.get("version"), str)
            and isinstance(module.get("uses_profiles"), bool)):
        problems.append(f"{path}.module: needs name, version and uses_profiles")
    if not (isinstance(scheme, dict) and isinstance(scheme.get("type"), str)
            and _number(scheme.get("cap"))):
        problems.append(f"{path}.scheme: needs type and cap")
    if not (isinstance(consumption, dict) and _number(consumption.get("fraction"))
            and isinstance(consumption.get("n_units"), int)):
        problems.append(f"{path}.consumption: needs fraction and n_units")
    if not (isinstance(candidates, list) and all(
            isinstance(c, dict) and isinstance(c.get("key"), str)
            and c.get("status") in s.ORIGIN_STATUSES for c in candidates)):
        problems.append(f"{path}.candidates: each needs a key and a status")
    if not all(isinstance(run[k], str) for k in ("sequence_field", "data_contract_hash",
                                                 "units_sha256")):
        problems.append(f"{path}: sequence_field, data_contract_hash and units_sha256 are text")
    return problems


def _applied_problems(applied: Any) -> list[str]:
    if not (isinstance(applied, dict) and set(applied) == set(APPLIED_KEYS)):
        return [f"discovery.applied: needs exactly {', '.join(APPLIED_KEYS)}"]
    keys = applied["keys"]
    if not (isinstance(keys, list) and keys and all(isinstance(k, str) for k in keys)
            and len(set(keys)) == len(keys)):
        return ["discovery.applied.keys: a non-empty list of distinct candidate keys"]
    if not (isinstance(applied["include_weak"], bool) and isinstance(applied["at"], str)):
        return ["discovery.applied: include_weak is true or false and at a timestamp"]
    return []


def definition_problems(definition: StoredDefinition, spec: s.AdapterSpec) -> list[str]:
    """V-10 .. V-16 of a definition whose adapter.yaml passed V-01 .. V-05 (empty if none, and
    always for a definition without discovery)."""
    out: list[str] = []

    def bad(code: str, problem: str) -> None:
        out.append(f"{code}: {problem}")

    learned = definition.learned
    owned = {f.name: (k, f) for k, f in enumerate(spec.features)
             if f.origin is not None or isinstance(f.source, s.Learned)}
    owned_catalog = {c.name: (k, c) for k, c in enumerate(spec.catalog) if c.origin is not None}
    if spec.discovery is None and not learned and not owned and not owned_catalog:
        return out

    # V-10: the learned feature files.
    files: dict[str, LearnedFeature] = {}
    for rel, data in sorted(learned.items()):
        if rel.startswith(RUNS_DIR + "/"):
            continue
        if len(data) > MAX_FILE_BYTES:
            bad(LEARNED_FILE_INVALID, f"{rel}: larger than {MAX_FILE_BYTES} bytes")
            continue
        try:
            value = _json(data)
        except ValueError:
            bad(LEARNED_FILE_INVALID, f"{rel}: not UTF-8 JSON")
            continue
        lf, problems = parse_learned(value, ALPHABET, rel)
        for p in problems:
            bad(LEARNED_FILE_INVALID, p)
        if lf is not None:
            files[rel] = lf

    if spec.discovery is None:
        bad(LEARNED_REF_INVALID, "discovery: learned files and discovered entries need the "
            "discovery block of their run")
        return out
    block = s.to_data(spec.discovery)
    run_id = block.get("run")
    if not (isinstance(run_id, str) and s.RUN_ID.match(run_id)):
        bad(LEARNED_RUN_INCONSISTENT, f"discovery.run: {run_id!r} is not a run id")
        return out
    for rel in sorted(learned):
        if rel.startswith(RUNS_DIR + "/") and rel.split("/")[2] != run_id:
            bad(LEARNED_RUN_INCONSISTENT, f"{rel}: only the files of the applied run "
                f"{run_id} belong in the definition")

    # V-15 (scheme): insample never appears in a definition.
    scheme = block.get("scheme")
    if isinstance(scheme, dict) and scheme.get("type") == "insample":
        bad(INSAMPLE_FORBIDDEN, "discovery.scheme.type: insample is for calibration only")

    # V-11: references between the owned features, the files and the run.
    referenced = set()
    for name, (k, f) in owned.items():
        if not isinstance(f.source, s.Learned):
            continue                                    # V-14 reports it
        referenced.add(f.source.file)
        lf = files.get(f.source.file)
        if f.source.file not in learned:
            bad(LEARNED_REF_INVALID, f"features[{k}].source.learned.file: no file "
                f"{f.source.file}")
        elif lf is not None and (lf.feature, lf.run_id) != (name, run_id):
            bad(LEARNED_REF_INVALID, f"{f.source.file}: holds feature {lf.feature} of run "
                f"{lf.run_id}, not {name} of run {run_id}")
    for rel in sorted(set(learned) - referenced):
        if not rel.startswith(RUNS_DIR + "/"):
            bad(LEARNED_REF_INVALID, f"{rel}: no learned feature refers to it")

    run_rel = f"{run_dir(run_id)}/{RUN_FILE}"
    if run_rel not in learned:
        bad(LEARNED_RUN_INCONSISTENT, f"{run_rel}: missing")
        return out
    try:
        run = _json(learned[run_rel])
    except ValueError:
        bad(LEARNED_RUN_INCONSISTENT, f"{run_rel}: not UTF-8 JSON")
        return out
    problems = run_problems(run, run_id, run_rel)
    if problems:
        out += [f"{LEARNED_RUN_INCONSISTENT}: {p}" for p in problems]
        return out
    if run["scheme"]["type"] == "insample":
        bad(INSAMPLE_FORBIDDEN, f"{run_rel}: an insample run cannot be applied")

    # V-16: the training-unit set.
    units_rel = f"{run_dir(run_id)}/{UNITS_FILE}"
    units = None
    if block.get("units_file") != units_rel or units_rel not in learned:
        bad(UNITS_FILE_MISMATCH, f"discovery.units_file: must be the existing {units_rel}")
    elif hashlib.sha256(learned[units_rel]).hexdigest() != block.get("units_sha256"):
        bad(UNITS_FILE_MISMATCH, f"{units_rel}: its sha256 is not discovery.units_sha256")
    else:
        try:
            units = UnitSet.from_bytes(learned[units_rel])
        except ValueError as err:
            bad(UNITS_FILE_MISMATCH, f"{units_rel}: {err}")

    # V-12: the run's consumption and the statuses.
    consumption = block.get("consumption")
    if isinstance(consumption, dict) and isinstance(scheme, dict):
        fraction, cap = consumption.get("fraction"), scheme.get("cap")
        if _number(fraction) and _number(cap) and fraction > cap:
            bad(LEARNED_RUN_INCONSISTENT, f"discovery.consumption.fraction: {fraction} is "
                f"above scheme.cap {cap}")
        if units is not None and consumption.get("n_units") != len(units):
            bad(LEARNED_RUN_INCONSISTENT, f"discovery.consumption.n_units: "
                f"{consumption.get('n_units')!r}, but {units_rel} holds {len(units)} units")
    status = {c["key"]: c["status"] for c in run["candidates"]}
    for rel, lf in files.items():
        if lf.run_id == run_id and status.get(lf.canonical_key) != lf.status:
            bad(LEARNED_RUN_INCONSISTENT, f"{rel}.status: {lf.status}, but {run_rel} records "
                f"{status.get(lf.canonical_key)!r} for {lf.canonical_key}")
    for where, entries in (("features", owned), ("catalog", owned_catalog)):
        for k, entry in entries.values():
            if entry.origin is not None and entry.origin.key in status and (
                    entry.origin.status != status[entry.origin.key]):
                bad(LEARNED_RUN_INCONSISTENT, f"{where}[{k}].origin.status: "
                    f"{entry.origin.status}, but {run_rel} records {status[entry.origin.key]}")

    # V-13: freshness.
    if block.get("data_contract_hash") != data_contract_hash(spec, definition.logic):
        bad(STALE_DISCOVERY, "discovery.data_contract_hash: the inputs, units, channels, drop "
            "reasons or params changed since the run; run discovery again or clear it")

    # V-15: outcome-blind only for a blind run of a module that never sees profiles.
    honest = run["module"]["uses_profiles"] is False and run["scheme"]["type"] == "blind"
    for rel, lf in files.items():
        if lf.outcome_blind and not honest:
            bad(OUTCOME_BLIND_INVALID, f"{rel}.outcome_blind: only a blind run of a module "
                "that never sees profiles is outcome-blind")

    # V-14: the owned entries and the block are what apply_run writes.
    applied = block.get("applied")
    problems = _applied_problems(applied)
    if problems:
        out += [f"{DISCOVERED_ENTRY_MODIFIED}: {p}" for p in problems]
        return out
    by_key = {lf.canonical_key: lf for lf in files.values() if lf.run_id == run_id}
    want_features, want_catalog = {}, {}
    for key in applied["keys"]:
        lf = by_key.get(key)
        if lf is None:
            bad(LEARNED_REF_INVALID, f"discovery.applied.keys: no learned file holds {key!r}")
            continue
        want_features[lf.feature] = render_feature(lf, run["sequence_field"])
        want_catalog[lf.feature.upper()] = render_catalog(lf)
    for where, have, want in (("features", owned, want_features),
                              ("catalog", owned_catalog, want_catalog)):
        for name in sorted(set(have) | set(want)):
            if name not in have:
                bad(DISCOVERED_ENTRY_MODIFIED, f"{where}: the discovered entry {name} is "
                    "missing")
            elif have[name][1] != want.get(name):
                bad(DISCOVERED_ENTRY_MODIFIED, f"{where}[{have[name][0]}]: the discovered "
                    f"entry {name} was edited or is not part of the applied run")
    if block != render_block(run, applied):
        bad(DISCOVERED_ENTRY_MODIFIED, "discovery: the block was edited; it must be as "
            "applying the run wrote it")
    return out


def check_definition(definition: StoredDefinition, *, reserved: Sequence[str] = ()
                     ) -> s.AdapterSpec:
    """The spec of a definition checked by V-01 .. V-05 and V-10 .. V-16; SpecError if any
    fails."""
    spec = s.check(definition.spec_text, logic_files=set(definition.logic), reserved=reserved)
    problems = definition_problems(definition, spec)
    if problems:
        raise SpecError(problems)
    return spec


def applied_feature(definition: StoredDefinition, file: str) -> tuple[LearnedFeature, UnitSet]:
    """(the learned feature in `file`, its run's training-unit set) of a definition that passed
    `definition_problems`."""
    lf, problems = parse_learned(_json(definition.learned[file]), ALPHABET, file)
    if lf is None:
        raise SpecError([f"{LEARNED_FILE_INVALID}: {p}" for p in problems])
    return lf, UnitSet.from_bytes(definition.learned[f"{run_dir(lf.run_id)}/{UNITS_FILE}"])

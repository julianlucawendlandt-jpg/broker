"""Layer 4: `python -m data.adapters.convert_v2 NAME VERSION` (separation spec 8.3).

Converts a published `spec_version: 1` stored adapter into two new drafts and, when it has
applied discovery, one learned set; it never edits a published definition (I-7):

1. an adapter draft, version `<major + 1>.0.0`, spec_version 2: the v1 adapter.yaml without
   `features`, `catalog` and `discovery`, `analysis_defaults` cut to the adapter's keys,
   `default_features` naming the feature spec of step 2, the fixture, and the logic files
   when a Starlark drop rule needs them;
2. a feature spec draft `<name>_default` 1.0.0: the v1 features but the learned ones, the
   catalog but the entries discovery wrote, the feature-owned analysis defaults, the logic
   files, and fixture.json naming the adapter draft's version;
3. params: a param moves to the feature spec only if no inputs, units or drop rule references
   it and the adapter has no Starlark drop rule (which could read any param); every other param
   stays with the adapter;
4. the learned set of the applied discovery: scorer `sequence` on the run's sequence field,
   exclusion MASK, the run's units consumed, the learned features' artifacts; its unit
   contract is the converted adapter's. Unit ids do not change, so the consumed set holds.

Materializing the fixture with v1, and with v2 plus the feature spec plus the learned set,
gives equal features, strata, catalog, QC and spec ids (T-19); only provenance differs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import yaml

from .. import learned
from ..contracts import DataError
from ..features import build as fbuild
from ..features import load as fload
from . import base
from .build.drafts import Draft, DraftRepository
from .build.publish import write_draft
from .load.adapter import SpecAdapter
from .utils import spec as s
from .utils.definition import (
    FEATURESPEC_FILE,
    FIXTURE_DIR,
    FIXTURE_FILE,
    FIXTURE_MANIFEST,
    LOGIC_DIR,
    SPEC_FILE,
    StoredDefinition,
    read_definition,
)
from .utils.discovered import check_definition, run_dir
from .utils.errors import SpecError
from .utils.learned import ALPHABET, parse_learned

DEFAULT_SUFFIX = "_default"
FEATURE_SPEC_VERSION = "1.0.0"


@dataclass(frozen=True)
class Converted:
    adapter: Draft                  # the spec_version 2 adapter draft
    features: Draft                 # the feature spec draft
    learned_set: learned.LearnedSet | None


def next_major(version: str) -> str:
    return f"{int(version.split('.')[0]) + 1}.0.0"


def _param_refs(value: Any) -> set[str]:
    """The params `{param: name}` references name anywhere in plain YAML data."""
    if isinstance(value, Mapping):
        if set(value) == {"param"} and isinstance(value["param"], str):
            return {value["param"]}
        return {n for v in value.values() for n in _param_refs(v)}
    if isinstance(value, list | tuple):
        return {n for v in value for n in _param_refs(v)}
    return set()


def split_params(spec: s.AdapterSpec) -> tuple[list[str], list[str]]:
    """(loader params, feature params) of a v1 adapter by rule 3."""
    names = list(spec.param_decls)
    hook = any(isinstance(r, s.DropHook) for r in spec.units.drop_rules or ())
    if hook:
        return names, []
    used = _param_refs(s.to_data(spec.inputs)) | _param_refs(s.to_data(spec.units))
    return [n for n in names if n in used], [n for n in names if n not in used]


def _dump(data: Mapping[str, Any], header: str) -> bytes:
    text = yaml.safe_dump(dict(data), sort_keys=False, allow_unicode=True,
                          default_flow_style=False, width=100)
    return (header + text).encode("utf-8")


def _owned(item: Any, catalog: bool = False) -> bool:
    """Whether a raw features or catalog item was written by discovery."""
    if not isinstance(item, Mapping):
        return False
    source = item.get("source")
    return "origin" in item or (not catalog and isinstance(source, Mapping)
                                and "learned" in source)


def without_params(text: str, names: Sequence[str]) -> str:
    """A manifest's text without the `[params]` keys `names` (one `key = value` line each),
    every other line kept. SpecError if a key spans lines or stays."""
    out, table = [], None
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("["):
            table = stripped
        key = stripped.split("=", 1)[0].strip()
        if table == "[params]" and "=" in stripped and key in names:
            continue
        out.append(line)
    found = "".join(out)
    left = set(tomllib.loads(found).get("params", {})) & set(names)
    if left:
        raise SpecError([(f"fixture manifest: cannot remove the feature params {sorted(left)} "
                         "from [params]; write each on one line")])
    return found


def adapter_files(definition: StoredDefinition, spec: s.AdapterSpec, data: Mapping[str, Any],
                  loader: Sequence[str], version: str, feature_spec: str
                  ) -> list[tuple[str, bytes]]:
    """The files of the spec_version 2 adapter draft (step 1); its fixture manifest without the
    feature params (they belong to the feature spec, whose validation uses the defaults)."""
    keys = s.adapter_default_keys()
    out: dict[str, Any] = {}
    for key, value in data.items():
        if key in s.MOVED_TO_FEATURE_SPECS:
            continue
        if key == "spec_version":
            value = 2
        elif key == "version":
            value = version
        elif key == "params":
            value = {k: v for k, v in value.items() if k in loader}
            if not value:
                continue
        elif key == "analysis_defaults":
            value = {k: v for k, v in value.items() if k in keys}
            if not value:
                continue
        elif key == "logic" and not _needs_logic(spec):
            continue
        out[key] = value
    out["default_features"] = {"name": feature_spec, "version": FEATURE_SPEC_VERSION}
    files = [(SPEC_FILE, _dump(out, f"# Converted from {spec.name} {spec.version} "
                                    "(python -m data.adapters.convert_v2).\n"))]
    if _needs_logic(spec):
        files += [(f"{LOGIC_DIR}/{n}", t.encode("utf-8")) for n, t in definition.logic.items()]
    for dirpath, _, filenames in os.walk(definition.fixture):
        for f in filenames:
            path = os.path.join(dirpath, f)
            rel = os.path.relpath(path, definition.root).replace(os.sep, "/")
            with open(path, "rb") as fh:
                content = fh.read()
            if rel == f"{FIXTURE_DIR}/{FIXTURE_MANIFEST}":
                features = [n for n in spec.param_decls if n not in loader]
                content = without_params(content.decode("utf-8"), features).encode("utf-8")
            files.append((rel, content))
    return files


def _needs_logic(spec: s.AdapterSpec) -> bool:
    return any(isinstance(r, s.DropHook) for r in spec.units.drop_rules or ())


def feature_files(definition: StoredDefinition, spec: s.AdapterSpec, data: Mapping[str, Any],
                  features: Sequence[str], name: str, contract: str, adapter_version: str
                  ) -> list[tuple[str, bytes]]:
    """The files of the feature spec draft (step 2)."""
    keys = s.adapter_default_keys()
    out: dict[str, Any] = {"spec_version": 1, "name": name, "version": FEATURE_SPEC_VERSION,
                           "description": f"The features of {spec.name} {spec.version}: "
                                          f"{data['description']}",
                           "adapter": {"name": spec.name, "unit_contract": contract}}
    params = {k: v for k, v in (data.get("params") or {}).items() if k in features}
    if params:
        out["params"] = params
    analysis = {k: v for k, v in (data.get("analysis_defaults") or {}).items()
                if k not in keys}
    if analysis:
        out["analysis_defaults"] = analysis
    out["features"] = [x for x in data["features"] if not _owned(x)]
    out["catalog"] = [x for x in data["catalog"] if not _owned(x, catalog=True)]
    if spec.logic_files and any(True for _ in _feature_hooks(spec)):
        out["logic"] = list(spec.logic_files)
    files = [(FEATURESPEC_FILE, _dump(out, f"# Converted from {spec.name} {spec.version} "
                                           "(python -m data.adapters.convert_v2).\n")),
             (FIXTURE_FILE, fbuild.fixture_text(adapter_version).encode("utf-8"))]
    if "logic" in out:
        files += [(f"{LOGIC_DIR}/{n}", t.encode("utf-8")) for n, t in definition.logic.items()]
    return files


def _feature_hooks(spec: s.AdapterSpec) -> Any:
    return (h for h in spec.hooks() if not h[0].startswith("units."))


def learned_set_of(definition: StoredDefinition, spec: s.AdapterSpec, contract: str,
                   root: str | None = None) -> learned.LearnedSet | None:
    """The learned set of a v1 adapter's applied discovery (step 4); None without one."""
    decls = [f for f in spec.features if isinstance(f.source, s.Learned)]
    block = spec.discovery
    if block is None or not decls:
        return None
    run_id = block["run"]
    units = definition.learned[f"{run_dir(run_id)}/units.u64"]
    run = json.loads(definition.learned[f"{run_dir(run_id)}/run.json"].decode("utf-8"))
    features = []
    for d in decls:
        lf, problems = parse_learned(json.loads(definition.learned[d.source.file]
                                                .decode("utf-8")), ALPHABET, d.source.file)
        if lf is None:
            raise SpecError(problems)
        features.append({"name": d.name, "canonical_key": lf.canonical_key, "label": lf.label,
                         "status": lf.status, "strength": lf.strength,
                         "artifact": dict(lf.artifact)})
    from .utils.unitset import UnitSet
    consumed = UnitSet.from_bytes(units)
    data = run.get("data", {})
    return learned.create(learned.document(
        adapter=spec.name, unit_contract=contract,
        source={"dataset_id": None, "data_sha256": data.get("sha256"),
                "converted_from": f"{spec.name} {spec.version}"},
        discovery={"run_id": run_id, "module": dict(run["module"]), "params": run["params"],
                   "scheme": run["scheme"], "outcome_blind": bool(run["outcome_blind"]),
                   "selection": dict(s.to_data(block).get("applied", {}))},
        scorer={"kind": "sequence", "field": block["sequence_field"], "alphabet": ALPHABET},
        exclusion="MASK", key="unit", n=len(consumed),
        consumed_sha256=hashlib.sha256(units).hexdigest(), features=features),
        consumed, root)


def convert(name: str, version: str, *, adapter_drafts: DraftRepository,
            feature_drafts: fbuild.FeatureSpecDrafts, learned_root: str | None = None
            ) -> Converted:
    """Convert the published v1 adapter (name, version): the two drafts and the learned set
    (None without applied discovery). SpecError for an adapter that is not spec_version 1, a
    feature spec name that would be too long; AdapterExists or FeatureSpecExists if a target
    version is published."""
    definition = base.repository().open(name, version)
    spec = check_definition(definition, reserved=base.builtins())
    if spec.spec_version != 1:
        raise SpecError([(f"{name} {version} is spec_version {spec.spec_version}; only "
                          "spec_version 1 adapters are converted")])
    feature_name = name + DEFAULT_SUFFIX
    if not s.NAME.match(feature_name):
        raise SpecError([f"the feature spec name {feature_name!r} is too long"])
    new_version = next_major(version)
    adapter_drafts._check_free(name, new_version, base.repository())
    feature_drafts._check_free(feature_name, FEATURE_SPEC_VERSION, fload.repository())
    data = s.load_yaml(definition.spec_text)
    loader, features = split_params(spec)
    adapter_draft = write_draft(adapter_drafts, adapter_files(
        definition, spec, data, loader, new_version, feature_name), name, new_version)
    converted = SpecAdapter.from_definition(read_definition(adapter_drafts.path(
        adapter_draft.id)))
    contract = base.unit_contract(converted)
    feature_draft = write_draft(feature_drafts, feature_files(
        definition, spec, data, features, feature_name, contract, new_version),
        feature_name, FEATURE_SPEC_VERSION, adapter=[name, new_version])
    return Converted(adapter=adapter_draft, features=feature_draft,
                     learned_set=learned_set_of(definition, spec, contract, learned_root))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m data.adapters.convert_v2",
        description="Convert a published spec_version 1 adapter into a spec_version 2 adapter "
                    "draft, a feature spec draft and (with applied discovery) a learned set.")
    parser.add_argument("name")
    parser.add_argument("version")
    args = parser.parse_args(argv)
    adapter_home = base.repository().home
    try:
        found = convert(args.name, args.version,
                        adapter_drafts=DraftRepository(adapter_home, reserved=base.builtins()),
                        feature_drafts=fbuild.FeatureSpecDrafts(fload.home()))
    except DataError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    print(f"adapter draft {found.adapter.id}: {found.adapter.name} {found.adapter.version}")
    print(f"feature spec draft {found.features.id}: {found.features.name} "
          f"{found.features.version}")
    if found.learned_set is not None:
        print(f"learned set {found.learned_set.id}")
    print("validate and publish the adapter draft first, then the feature spec draft",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

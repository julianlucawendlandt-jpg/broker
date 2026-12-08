"""Layer 3: a loaded dataset + a feature selection -> the one validated ReplicatedCounts.

`build` is the only place in the data package that constructs a ReplicatedCounts (invariant
I-6), so the contract check cannot be skipped. It is the one place that combines a loader's
output, a feature spec and learned sets (separation spec 2.2). Its stages, in order (5.4):

     1 resolve the feature spec; it must fit the adapter (I-8)
     2 resolve the feature params (5.2) and check them
     3 load the learned sets; each must fit the adapter (I-8)
     4 score every learned artifact on every loaded unit
     5 drop the units consumed by DROP sets (I-1); reads move to dropped_unit
     6 fit the feature spec on the remaining units (I-4)
     7 the catalog of the spec, given every feature that exists
     8 the learned features: masked (MASK sets, I-1), encoded and with their catalog entries
     9 construct the ReplicatedCounts and check the contract
    10 the QC report

The learned features are encoded (8) before the spec's catalog is asked (7), so that a catalog
that offers entries for the learned names it is given (the workflow preset does) sees exactly
the learned features that exist; their own entries are added only where the spec gave none.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from core.types import Replicate, ReplicatedCounts, Unit, content_hash

from . import __version__ as DATA_VERSION
from . import assemble, counts, learned, qc
from .adapters import base as adapters
from .adapters.utils.unitset import unit_ids64
from .contracts import (
    BuildResult,
    ContractViolation,
    DataError,
    Drop,
    FeatureSelection,
    FeatureSet,
    HypothesisDef,
    IncompatibleFeatures,
    LoadedDataset,
    Manifest,
    ManifestError,
    QCReport,
)
from .features import base as fbase

PROVENANCE_KEYS = frozenset({"source", "adapter_version", "data_version", "dataset_id",
                             "manifest_fingerprint", "files", "params", "features"})
STORED_KEYS = frozenset({"adapter_kind", "adapter_definition_hash"})     # stored adapters only
ROLES = frozenset({"covariate", "hypothesis"})


# --- Provenance and the contract ------------------------------------------------------------------

def provenance(manifest: Manifest, adapter: Any, params: Mapping[str, Any],
               features: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """{source, adapter_version, data_version, dataset_id, manifest_fingerprint, files: relpath
    -> digest, params: resolved loader params, features: {name, version, kind,
    definition_hash, params, learned_sets}}, plus adapter_kind = "stored" and
    adapter_definition_hash for a stored adapter."""
    out = {"source": "data." + adapter.name, "adapter_version": str(adapter.version),
           "data_version": DATA_VERSION, "dataset_id": manifest.dataset_id,
           "manifest_fingerprint": manifest.fingerprint, "files": dict(manifest.digests),
           "params": dict(params)}
    if features is not None:
        out["features"] = dict(features)
    if getattr(adapter, "kind", None) == "stored":
        out.update(adapter_kind="stored", adapter_definition_hash=adapter.definition_hash)
    return out


def features_record(spec: Any, params: Mapping[str, Any],
                    learned_sets: Sequence[str]) -> dict[str, Any]:
    """provenance["features"]: the feature spec's identity, resolved params and learned sets."""
    return {"name": spec.name, "version": str(spec.version), "kind": fbase.kind(spec),
            "definition_hash": fbase.definition_hash(spec), "params": dict(params),
            "learned_sets": list(learned_sets)}


def check_contract(ds: ReplicatedCounts, catalog: Sequence[HypothesisDef],
                   analysis_defaults: Mapping[str, Any]) -> list[str]:
    """Every contract violation the core cannot see (empty if none)."""
    problems = []
    names = set(ds.covariates) | set(ds.hypotheses)
    for h in catalog:
        problems += [f"catalog {h.name!r}: component {c!r} is not a hypothesis feature"
                     for c in h.components if c not in ds.hypotheses]
        problems += [f"catalog {h.name!r}: extra baseline {c!r} is not a feature"
                     for c in h.extra_baseline if c not in names]
        if h.stratum is not None and h.stratum not in ds.strata:
            problems.append(f"catalog {h.name!r}: stratum {h.stratum!r} is not in strata")
    problems += [f"default baseline covariate {c!r} is not a feature"
                 for c in analysis_defaults.get("baseline_covariates", ()) if c not in names]
    stratum = analysis_defaults.get("strata")
    if stratum is not None and stratum not in ds.strata:
        problems.append(f"default stratum {stratum!r} is not in strata")
    ids = [u.id for u in ds.units]
    if ids != sorted(ids):
        problems.append("unit ids are not sorted")
    keys = set(ds.provenance)
    expected = PROVENANCE_KEYS | (STORED_KEYS if ds.provenance.get("adapter_kind") == "stored"
                                  else frozenset())
    if keys != expected:
        problems.append(f"provenance keys {sorted(keys)}, expected {sorted(expected)}")
    return problems


# --- The selection --------------------------------------------------------------------------------

def effective(manifest: Manifest, selection: FeatureSelection | None) -> FeatureSelection:
    """The manifest's [features] with `selection` over it field by field: spec and version when
    not None, learned_sets when not empty; params merge key by key (5.3)."""
    table = dict(manifest.features)
    sel = selection or FeatureSelection()
    return FeatureSelection(
        spec=sel.spec if sel.spec is not None else table.get("spec"),
        version=sel.version if sel.version is not None else table.get("version"),
        params={**dict(table.get("params", {})), **dict(sel.params)},
        learned_sets=tuple(sel.learned_sets) or tuple(table.get("learned_sets", ())))


def compatibility(adapter: Any, spec: Any) -> list[str]:
    """Why a feature spec may not be used with an adapter's datasets (I-8; empty if it may)."""
    out = []
    if spec.adapter != adapter.name:
        out.append(f"feature spec {spec.name} {spec.version} applies to adapter "
                   f"{spec.adapter!r}, the dataset's adapter is {adapter.name!r}")
    declared = getattr(spec, "unit_contract", None)
    if declared is not None and declared != adapters.unit_contract(adapter):
        out.append(f"feature spec {spec.name} {spec.version} was made for another unit "
                   f"contract of {adapter.name} ({declared}, the adapter's is "
                   f"{adapters.unit_contract(adapter)})")
    return out


def resolve(loaded: LoadedDataset, selection: FeatureSelection | None) -> Any:
    """Stage 1: the selected feature spec (else the adapter's default) at the selected version
    (else the latest); IncompatibleFeatures unless it fits the adapter (I-8)."""
    return spec_of(loaded.manifest, loaded.adapter, selection)


def spec_of(manifest: Manifest, adapter: Any, selection: FeatureSelection | None) -> Any:
    """`resolve` from the manifest and adapter alone (no load needed)."""
    sel = effective(manifest, selection)
    if sel.spec is None:
        spec = fbase.default_for(adapter)
        if sel.version is not None and sel.version != str(spec.version):
            spec = fbase.get(spec.name, sel.version)
    else:
        spec = fbase.get(sel.spec, sel.version)
    problems = compatibility(adapter, spec)
    if problems:
        raise IncompatibleFeatures(problems)
    return spec


def legacy_params(manifest: Manifest, adapter: Any) -> list[str]:
    """The keys of [params] that are not loader params: feature params written where loader
    params go (accepted with the warning FEATURE_PARAM_IN_PARAMS, 5.2)."""
    return [k for k in manifest.params if k not in adapter.param_defaults]


def feature_params(spec: Any, manifest: Manifest, selection: FeatureSelection | None,
                   adapter: Any) -> dict[str, Any]:
    """Stage 2: the feature spec's defaults, then [params] keys that are not loader params,
    then [features.params], then the selection's params, each layer type-checked like
    `assemble.resolve_params`; ManifestError naming the layer of an unknown or mistyped key."""
    defaults = dict(spec.param_defaults)
    layers = (("[params]", {k: manifest.params[k] for k in legacy_params(manifest, adapter)}),
              ("[features.params]", dict(manifest.features.get("params", {}))),
              ("the feature selection", dict((selection or FeatureSelection()).params)))
    out = dict(defaults)
    problems = []
    for where, layer in layers:
        try:
            resolved = assemble.resolve_params(defaults, layer)
        except ManifestError as err:
            problems += [f"{where}: {p}" for p in err.problems]
            continue
        out.update({k: resolved[k] for k in layer})
    if problems:
        raise ManifestError(problems)
    return out


def defaults(adapter: Any, spec: Any) -> dict[str, Any]:
    """The analysis defaults of a build: the adapter's, then the feature spec's (7.2)."""
    return {**dict(adapter.analysis_defaults), **dict(spec.analysis_defaults)}


def feature_spec(adapter: Any, features: Sequence[str] = ()) -> Any:
    """The feature spec a build recorded as (name, version); the adapter's default if none."""
    if features:
        return fbase.get(features[0], features[1])
    return fbase.default_for(adapter)


def build_defaults(result: BuildResult) -> dict[str, Any]:
    """The analysis defaults of a built dataset: its adapter's, then its feature spec's."""
    adapter = adapters.get(*result.adapter)
    return defaults(adapter, feature_spec(adapter, result.features))


# --- Learned sets ---------------------------------------------------------------------------------

def learned_sets(adapter: Any, ids: Sequence[str]) -> list[learned.LearnedSet]:
    """Stage 3: each learned set, checked against the adapter (I-8)."""
    out, problems = [], []
    contract = adapters.unit_contract(adapter)
    for id in dict.fromkeys(ids):
        ls = learned.load(id)
        if ls.adapter["name"] != adapter.name:
            problems.append(f"learned set {id} applies to adapter {ls.adapter['name']!r}, the "
                            f"dataset's adapter is {adapter.name!r}")
        elif ls.adapter["unit_contract"] != contract:
            problems.append(f"learned set {id} was made for another unit contract of "
                            f"{adapter.name} ({ls.adapter['unit_contract']}, the adapter's is "
                            f"{contract})")
        out.append(ls)
    if problems:
        raise IncompatibleFeatures(problems)
    return out


def _move_reads(loaded: LoadedDataset, gone: set) -> dict:
    """The accounts with the assigned reads of the units in `gone` moved to dropped_unit."""
    drops = [Drop(u, learned.USED_FOR_DISCOVERY) for u in sorted(gone)]
    return {key: assemble._move_dropped(acc, loaded.arrays[key], drops)
            for key, acc in loaded.accounts.items()}


def learned_catalog(sets: Sequence[learned.LearnedSet], kept: Mapping[str, Any],
                    catalog: Sequence[HypothesisDef]) -> list[HypothesisDef]:
    """The catalog entries of the learned features that exist, unless the spec's catalog
    already has an entry of that name."""
    taken = {h.name for h in catalog}
    out = []
    for ls in sets:
        scorer = learned.scorer_of(ls)
        for f in ls.features:
            if f["name"] in kept:
                entry = scorer.catalog_entry(ls, f)
                if entry.name not in taken:
                    taken.add(entry.name)
                    out.append(entry)
    return out


def _roles(fs: FeatureSet, spec: Any, learned_names: Sequence[str]) -> dict[str, frozenset]:
    """Allowed roles (7.3): the spec's, else covariate for a covariate and both for a
    hypothesis; both for a learned feature."""
    declared = {**dict(getattr(spec, "roles", {}) or {}), **dict(getattr(fs, "roles", {}) or {})}
    out = {n: frozenset({"covariate"}) for n in fs.covariates}
    out.update({n: ROLES for n in fs.hypotheses})
    out.update({n: frozenset(v) for n, v in declared.items() if n in out})
    out.update({n: ROLES for n in learned_names})
    return out


def roles_of(ds: Any, spec: Any, learned_names: Sequence[str] = ()) -> dict[str, frozenset]:
    """The allowed roles of a built dataset's features (re-derived for a cached build)."""
    declared = dict(getattr(spec, "roles", {}) or {})
    out = {n: frozenset({"covariate"}) for n in ds.covariates}
    out.update({n: ROLES for n in ds.hypotheses})
    out.update({n: frozenset(v) for n, v in declared.items() if n in out})
    out.update({n: ROLES for n in learned_names if n in out})
    return out


# --- build ----------------------------------------------------------------------------------------

def build(loaded: LoadedDataset, selection: FeatureSelection | None) -> BuildResult:
    """The dataset of a loaded dataset with the selected features (the manifest's [features]
    under `selection`, else the adapter's default feature spec). The core's InvalidDataset
    passes through unchanged; ContractViolation if check_contract finds anything."""
    adapter, loader_params, raw = loaded.adapter, loaded.params, loaded.raw
    sel = effective(loaded.manifest, selection)
    spec = resolve(loaded, selection)                                               # 1
    params = feature_params(spec, loaded.manifest, selection, adapter)              # 2
    problems = fbase.check_params(spec, params)
    if problems:
        raise ManifestError([f"feature param {p}" if not p.startswith("param") else p
                             for p in problems])
    sets = learned_sets(adapter, sel.learned_sets)                                 # 3
    records = list(loaded.records)
    scored = [learned.scorer_of(ls).score(ls, loaded) for ls in sets]               # 4
    consumed = [ls.consumed_mask(records) for ls in sets]
    exclusions: dict[str, dict[str, int]] = {}
    gone: set[str] = set()                                                          # 5
    for ls, mask in zip(sets, consumed, strict=True):
        if ls.exclusion == "DROP":
            new = {r.id for r, c in zip(records, mask, strict=True) if c} - gone
            exclusions[ls.id] = {"masked": 0, "dropped": len(new)}
            gone |= new
        else:
            exclusions[ls.id] = {"masked": 0, "dropped": 0}
    keep = np.array([r.id not in gone for r in records], dtype=bool)
    final = [r for r, k in zip(records, keep, strict=True) if k]
    if gone and not final:
        raise DataError("every unit was used for discovery")
    arrays = loaded.arrays
    accounts = loaded.accounts
    drops = list(loaded.drops)
    if gone:
        arrays = {key: {u: a for u, a in per.items() if u not in gone}
                  for key, per in loaded.arrays.items()}
        accounts = _move_reads(loaded, gone)
        drops += [Drop(u, learned.USED_FOR_DISCOVERY) for u in sorted(gone)]
    fs = spec.features(raw, final, loader_params, params)                          # 6
    learned_features: dict[str, Any] = {}                                          # 8
    names = set(fs.names)
    for ls, values, mask in zip(sets, scored, consumed, strict=True):
        scorer = learned.scorer_of(ls)
        masked_units = mask[keep] if ls.exclusion == "MASK" else np.zeros(len(final), bool)
        if ls.exclusion == "MASK":
            exclusions[ls.id]["masked"] = int(masked_units.sum())
        for f in ls.features:
            name = f["name"]
            clash = ("the feature spec " + spec.name if name in names
                     else "another learned set" if name in learned_features else None)
            if clash is not None:
                raise DataError(f"learned feature {name!r} of {ls.id} has the name of a "
                                f"feature of {clash}")
            v = np.asarray(values[name], dtype=np.float64)[keep].copy()
            v[masked_units] = np.nan
            feature = scorer.encode(ls, name, v, final)
            if feature is not None:
                learned_features[name] = feature
    available = names | set(learned_features)
    catalog = list(spec.catalog(loader_params, params, frozenset(available)))       # 7
    catalog += learned_catalog(sets, learned_features, catalog)
    ds = ReplicatedCounts(                                                          # 9
        replicates=[Replicate(id=r.id, kind=r.kind, parent=r.parent)
                    for r in loaded.manifest.replicates],
        units=[Unit(id=r.id, group=r.group, length=int(r.length), anchor=int(r.anchor))
               for r in final],
        channels=loaded.channels,
        counts={key: counts.stack(per, final) for key, per in arrays.items()},
        covariates=dict(fs.covariates), strata=dict(fs.strata),
        hypotheses={**dict(fs.hypotheses), **learned_features},
        mechanistic=dict(adapter.mechanistic(raw, final)),
        provenance=provenance(loaded.manifest, adapter, loader_params,
                              features_record(spec, params, [ls.id for ls in sets])))
    problems = check_contract(ds, catalog, defaults(adapter, spec))
    if problems:
        raise ContractViolation(problems)
    report = qc.report(loaded.n_annotated, drops, accounts, ds)                     # 10
    return BuildResult(dataset=ds, qc=report, catalog=tuple(catalog),
                       adapter=(adapter.name, str(adapter.version)),
                       features=(spec.name, str(spec.version)),
                       roles=_roles(fs, spec, list(learned_features)),
                       exclusions=exclusions)


# --- Re-deriving what is code, not data (cache, worker processes) ---------------------------------

def rebuild_catalog(ds: Any) -> tuple[list[HypothesisDef], tuple, dict]:
    """(catalog, (feature spec name, version), roles) of a dataset built elsewhere, from its
    provenance: plants are code, not data."""
    adapter = adapters.get(ds.provenance["source"].removeprefix("data."),
                           ds.provenance["adapter_version"])
    rec = ds.provenance.get("features")
    if rec is None:                     # built before the separation: the default spec
        spec, params, ids = fbase.default_for(adapter), {}, ()
    else:
        spec = fbase.get(rec["name"], rec["version"])
        params, ids = dict(rec["params"]), tuple(rec["learned_sets"])
    sets = [learned.load(i) for i in ids]
    learned_names = {f["name"] for ls in sets for f in ls.features}
    available = set(ds.covariates) | set(ds.hypotheses) | set(ds.strata)
    catalog = list(spec.catalog(dict(ds.provenance["params"]), params, frozenset(available)))
    kept = {n: None for n in learned_names if n in ds.hypotheses}
    catalog += learned_catalog(sets, kept, catalog)
    return catalog, (spec.name, str(spec.version)), roles_of(ds, spec, sorted(learned_names))


def exclusions_of(ds: Any, report: QCReport) -> dict[str, dict[str, int]]:
    """{learned set id: {masked, dropped}} of a dataset built elsewhere, when the build did not
    travel with it: a DROP set keyed by unit claims the USED_FOR_DISCOVERY drops it consumed, a
    DROP set keyed by a meta field the rest (in selection order, as `build` attributes them);
    a MASK set's masked units are those whose values of its first kept feature are all NaN."""
    rec = ds.provenance.get("features") or {}
    gone = sorted(d.unit_id for d in report.drops if d.reason == learned.USED_FOR_DISCOVERY)
    out: dict[str, dict[str, int]] = {}
    for id in rec.get("learned_sets", ()):
        ls = learned.load(id)
        if ls.exclusion == "DROP":
            if ls.key == "unit" and gone and not ls.outcome_blind:
                hit = ls.consumed.contains(unit_ids64(gone))
                mine = [u for u, h in zip(gone, hit, strict=True) if h]
            else:
                mine = [] if ls.outcome_blind else list(gone)
            out[id] = {"masked": 0, "dropped": len(mine)}
            gone = [u for u in gone if u not in set(mine)]
            continue
        masked = 0
        for f in ls.features:
            feat = ds.hypotheses.get(f["name"])
            if feat is not None:
                masked = sum(bool(np.all(np.isnan(np.asarray(v, dtype=float))))
                             for v in feat.values)
                break
        out[id] = {"masked": int(masked), "dropped": 0}
    return out


def selection_key(manifest: Manifest, adapter: Any,
                  selection: FeatureSelection | None = None) -> tuple:
    """What a build's cache key adds for its features (5.5): the spec's name, version and
    definition hash, the hash of the resolved feature params and the learned set ids. Known
    before loading, so a cache hit skips the load."""
    sel = effective(manifest, selection)
    spec = spec_of(manifest, adapter, selection)
    params = feature_params(spec, manifest, selection, adapter)
    return (spec.name, str(spec.version), fbase.definition_hash(spec) or "",
            content_hash(params), tuple(sel.learned_sets))

"""Layer 3: run an adapter's stages and build the one validated ReplicatedCounts.

`build` is the only place a ReplicatedCounts is constructed, so the contract check cannot be
skipped. Units without reads are dropped before features are computed, so standardisation and
quantile edges see exactly the units that reach the core.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from core.types import ReplicatedCounts, Replicate, Unit

from . import __version__ as DATA_VERSION
from . import counts, qc
from .adapters import base
from .contracts import (BuildResult, ContractViolation, Drop, HypothesisDef, Manifest,
                        ManifestError, ReadAccount, UnitRecord)

PROVENANCE_KEYS = frozenset({"source", "adapter_version", "data_version", "dataset_id",
                             "manifest_fingerprint", "files", "params"})
STORED_KEYS = frozenset({"adapter_kind", "adapter_definition_hash"})     # stored adapters only


def _same_type(default: Any, value: Any) -> bool:
    """Whether `value` may replace `default`: same type, int accepted for float, list or tuple
    for a tuple; bool is never an int."""
    if isinstance(default, bool) or isinstance(value, bool):
        return isinstance(default, bool) and isinstance(value, bool)
    if isinstance(default, float):
        return isinstance(value, int | float)
    if isinstance(default, tuple | list):
        return isinstance(value, tuple | list)
    return isinstance(value, type(default))


def resolve_params(defaults: Mapping[str, Any], overrides: Mapping[str, Any]) -> dict[str, Any]:
    """defaults updated by overrides; ManifestError naming every unknown key and every value
    whose type differs from its default's."""
    problems = []
    for key, value in overrides.items():
        if key not in defaults:
            problems.append(f"unknown parameter {key!r} (known: {', '.join(sorted(defaults))})")
        elif not _same_type(defaults[key], value):
            problems.append(f"parameter {key!r} = {value!r} is a {type(value).__name__}, the "
                            f"default {defaults[key]!r} a {type(defaults[key]).__name__}")
    if problems:
        raise ManifestError(problems)
    out = dict(defaults)
    for key, value in overrides.items():
        if isinstance(defaults[key], float):
            value = float(value)
        elif isinstance(defaults[key], tuple | list):
            value = tuple(value)
        out[key] = value
    return out


def drop_empty(records: Sequence[UnitRecord], arrays: Mapping[tuple, Mapping[str, np.ndarray]],
               independent: Sequence[str]) -> tuple[list[UnitRecord], dict, list[Drop]]:
    """(records, arrays, drops): a unit is dropped (NO_READS) when its total over every
    independent replicate and channel is 0; reads only in PSEUDO replicates do not keep it.

    `arrays` maps (replicate, channel) to {unit_id: array}; `independent` names the
    INDEPENDENT replicates (docs/DATA_SPEC_CHANGES.md, DS-03)."""
    indep = set(independent)
    kept, drops = [], []
    for r in records:
        total = sum(int(np.asarray(per[r.id]).sum()) for (rep, _), per in arrays.items()
                    if rep in indep and r.id in per)
        (kept if total > 0 else drops).append(r)
    gone = {r.id for r in drops}
    out = {key: {u: a for u, a in per.items() if u not in gone} for key, per in arrays.items()}
    return kept, out, [Drop(r.id, "NO_READS") for r in drops]


def _move_dropped(account: ReadAccount, per_unit: Mapping[str, np.ndarray],
                  dropped: Sequence[Drop]) -> ReadAccount:
    """The account with the assigned reads of units dropped by drop_empty (reads in PSEUDO
    replicates) moved to dropped_unit."""
    moved = sum(int(np.asarray(per_unit[d.unit_id]).sum()) for d in dropped
                if d.unit_id in per_unit)
    return ReadAccount(total=account.total, assigned=account.assigned - moved,
                       out_of_window=account.out_of_window, unknown_unit=account.unknown_unit,
                       dropped_unit=account.dropped_unit + moved)


def provenance(manifest: Manifest, adapter: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """{source, adapter_version, data_version, dataset_id, manifest_fingerprint, files: relpath
    -> digest, params: resolved}, plus adapter_kind = "stored" and adapter_definition_hash for
    a stored adapter."""
    out = {"source": "data." + adapter.name, "adapter_version": str(adapter.version),
           "data_version": DATA_VERSION, "dataset_id": manifest.dataset_id,
           "manifest_fingerprint": manifest.fingerprint, "files": dict(manifest.digests),
           "params": dict(params)}
    if getattr(adapter, "kind", None) == "stored":
        out.update(adapter_kind="stored", adapter_definition_hash=adapter.definition_hash)
    return out


def check_contract(ds: ReplicatedCounts, catalog: Sequence[HypothesisDef],
                   analysis_defaults: Mapping[str, Any]) -> list[str]:
    """Every contract violation the core cannot see (empty if none)."""
    problems = []
    features = set(ds.covariates) | set(ds.hypotheses)
    for h in catalog:
        problems += [f"catalog {h.name!r}: component {c!r} is not a hypothesis feature"
                     for c in h.components if c not in ds.hypotheses]
        problems += [f"catalog {h.name!r}: extra baseline {c!r} is not a feature"
                     for c in h.extra_baseline if c not in features]
        if h.stratum is not None and h.stratum not in ds.strata:
            problems.append(f"catalog {h.name!r}: stratum {h.stratum!r} is not in strata")
    problems += [f"default baseline covariate {c!r} is not a feature"
                 for c in analysis_defaults.get("baseline_covariates", ()) if c not in features]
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


def _channels(manifest: Manifest) -> tuple[str, ...]:
    """"main" first, then the other declared channels in order of first appearance."""
    seen = ["main"]
    for rep in manifest.replicates:
        for f in rep.files:
            if f.channel not in seen:
                seen.append(f.channel)
    return tuple(seen)


@dataclass(frozen=True)
class DataStages:
    """What the read, units and count_tables stages give, units without reads dropped."""
    adapter: Any
    params: Mapping[str, Any]
    raw: Any
    records: list                   # UnitRecord, kept units
    drops: list                     # Drop
    n_annotated: int
    channels: tuple
    arrays: Mapping                 # (replicate, channel) -> {unit id: counts}
    accounts: Mapping               # (replicate, channel) -> ReadAccount


def data_stages(manifest: Manifest) -> DataStages:
    """Run the adapter's read, units and count_tables stages and drop the units without reads
    (`drop_empty`); the features are not computed."""
    adapter = base.for_manifest(manifest)
    params = resolve_params(adapter.param_defaults, manifest.params)
    raw = adapter.read(manifest, params)
    records, drops = adapter.units(raw, params)
    records, drops = list(records), list(drops)
    n_annotated = len(records) + len(drops)
    dropped_ids = {d.unit_id for d in drops}

    longs: dict[tuple, list] = {}
    for rep, channel, lc in adapter.count_tables(manifest):
        longs.setdefault((rep, channel), []).append(lc)
    channels = _channels(manifest)
    arrays, accounts = {}, {}
    for rep in manifest.replicates:
        for ch in channels:
            arrays[(rep.id, ch)], accounts[(rep.id, ch)] = counts.densify(
                longs.get((rep.id, ch), []), records, dropped_ids)

    independent = [r.id for r in manifest.replicates if r.kind == "INDEPENDENT"]
    full = arrays
    records, arrays, empty = drop_empty(records, arrays, independent)
    accounts = {key: _move_dropped(acc, full[key], empty) for key, acc in accounts.items()}
    return DataStages(adapter=adapter, params=params, raw=raw, records=records,
                      drops=drops + empty, n_annotated=n_annotated, channels=channels,
                      arrays=arrays, accounts=accounts)


def build(manifest: Manifest) -> BuildResult:
    """Run the adapter's stages in order and build the dataset. The core's InvalidDataset
    passes through unchanged; ContractViolation if check_contract finds anything."""
    st = data_stages(manifest)
    adapter, params, raw, records = st.adapter, st.params, st.raw, st.records
    channels, arrays = st.channels, st.arrays
    fs = adapter.features(raw, records, params)
    catalog = list(adapter.catalog(params, fs.names))
    ds = ReplicatedCounts(
        replicates=[Replicate(id=r.id, kind=r.kind, parent=r.parent)
                    for r in manifest.replicates],
        units=[Unit(id=r.id, group=r.group, length=int(r.length), anchor=int(r.anchor))
               for r in records],
        channels=channels,
        counts={key: counts.stack(per, records) for key, per in arrays.items()},
        covariates=dict(fs.covariates), strata=dict(fs.strata),
        hypotheses=dict(fs.hypotheses), mechanistic=dict(adapter.mechanistic(raw, records)),
        provenance=provenance(manifest, adapter, params))
    problems = check_contract(ds, catalog, adapter.analysis_defaults)
    if problems:
        raise ContractViolation(problems)
    report = qc.report(st.n_annotated, st.drops, st.accounts, ds)
    return BuildResult(dataset=ds, qc=report, catalog=tuple(catalog),
                       adapter=(adapter.name, str(adapter.version)))

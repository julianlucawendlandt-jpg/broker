"""Layer 3: load a dataset: run an adapter's read, units and count_tables stages.

`load` gives a LoadedDataset, before any feature exists (separation spec 2.2). Units without
reads are dropped here, so feature statistics fitted later see only units that can reach the
core. `build` loads and materializes with the default features (`data.materialize`).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from . import counts
from .adapters import base
from .contracts import (
    BuildResult,
    Drop,
    LoadedDataset,
    Manifest,
    ManifestError,
    ReadAccount,
    UnitRecord,
)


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


def _channels(manifest: Manifest) -> tuple[str, ...]:
    """"main" first, then the other declared channels in order of first appearance."""
    seen = ["main"]
    for rep in manifest.replicates:
        for f in rep.files:
            if f.channel not in seen:
                seen.append(f.channel)
    return tuple(seen)


def loader_params(adapter: Any, manifest: Manifest) -> dict[str, Any]:
    """The adapter's params resolved from the manifest's [params]: only the keys the adapter
    declares; the others are feature params (`materialize.feature_params`)."""
    return resolve_params(adapter.param_defaults,
                          {k: v for k, v in manifest.params.items()
                           if k in adapter.param_defaults})


def load(manifest: Manifest) -> LoadedDataset:
    """Run the adapter's read, units and count_tables stages and drop the units without reads
    (`drop_empty`). No feature is computed (separation spec 2.2)."""
    adapter = base.for_manifest(manifest)
    params = loader_params(adapter, manifest)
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
    return LoadedDataset(manifest=manifest, adapter=adapter, params=params, raw=raw,
                         records=tuple(records), drops=tuple(drops + empty),
                         n_annotated=n_annotated, channels=channels, arrays=arrays,
                         accounts=accounts)



def build(manifest: Manifest, selection: Any = None) -> BuildResult:
    """Load the dataset and materialize it with the selected features (a FeatureSelection over
    the manifest's [features] table; None: the table, else the adapter's default feature spec).
    `materialize.build` is the only place a ReplicatedCounts is constructed (I-6)."""
    from . import materialize
    return materialize.build(load(manifest), selection)


def __getattr__(name: str) -> Any:
    """`provenance`, `check_contract` and their key sets moved to `materialize`."""
    if name in ("provenance", "check_contract", "PROVENANCE_KEYS", "STORED_KEYS"):
        from . import materialize
        return getattr(materialize, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

"""`SpecAdapter`: the six stages of the Adapter protocol from a stored definition (section 5).

`assemble.build` calls it exactly like a Python adapter. The YAML gives the structure (inputs,
units, features, catalog); Starlark hooks give per-unit logic. Hooks run through a `HookCaller`:
by default in this process (`local_hooks`, which imports the Starlark runtime only when a hook
is first called); the service passes one that runs them in a worker process (AB-10).

Every hook result is checked against its contract (section 4.2); a violation is
StarlarkError(kind=CONTRACT) naming the function and the unit.
"""
from __future__ import annotations

import collections
import os
import shutil
import threading
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from core import rng
from core.types import FrozenMap, content_hash

from ... import featurekit as fk
from ...contracts import (
    ContractViolation,
    Drop,
    FeatureSet,
    HypothesisDef,
    LongCounts,
    Manifest,
    ManifestError,
    ReaderError,
    UnitRecord,
)
from ..base import ADAPTER_DEFAULT_KEYS
from ..utils import spec as s
from ..utils import tables
from ..utils.definition import FIXTURE_MANIFEST, StoredDefinition
from ..utils.discovered import applied_feature, check_definition
from ..utils.errors import SpecError, StarlarkError
from ..utils.learned import SEQ_TOO_SHORT, USED_FOR_DISCOVERY, LearnedFeature, score_feature
from ..utils.unitset import UnitSet, unit_ids64


def _standardized(values: Sequence[float]) -> np.ndarray:
    """z-scores over the units with a value (population sd, 1 when it is 0); NaN stays NaN."""
    v = np.asarray(values, dtype=np.float64)
    present = v[~np.isnan(v)]
    if len(present):
        sd = present.std()
        v = (v - present.mean()) / (sd if sd > 0 else 1.0)
    return v


# (definition, resolved params, function, arguments, unit ids or None, arity) -> results
HookCaller = Callable[[StoredDefinition, Mapping[str, Any], str, Sequence[Any],
                       Sequence[str] | None, int], list]
LOGIC_CACHE_SIZE = 8


# --- Hooks -------------------------------------------------------------------------------------

def hook_problems(spec: Any, signatures: Mapping[str, Any]) -> list[str]:
    """V-07: every hook names an exported top-level function that takes its arguments."""
    problems = []
    for path, fn, n in spec.hooks():
        if fn not in signatures:
            problems.append(f"{path}: {fn!r} is not an exported top-level function of the logic")
        elif not signatures[fn].accepts(n):
            problems.append(f"{path}: {fn!r} cannot be called with {n} argument"
                            f"{'s' if n > 1 else ''}")
    return problems


def logic_sources(definition: StoredDefinition, spec: Any) -> list[tuple[str, str]]:
    """(file name, text) of the logic files, in the order adapter.yaml lists them."""
    missing = [name for name in spec.logic_files if name not in definition.logic]
    if missing:
        raise SpecError([f"logic/{name} does not exist" for name in missing])
    return [(name, definition.logic[name]) for name in spec.logic_files]


_LOGIC: collections.OrderedDict[tuple, Any] = collections.OrderedDict()
_LOGIC_LOCK = threading.Lock()


def spec_of(definition: StoredDefinition) -> Any:
    """The parsed spec of a definition (V-01, V-02): an AdapterSpec, or the FeatureSpecDecl
    of a feature spec's featurespec.yaml."""
    if definition.is_featurespec:
        return s.parse_featurespec(s.load_yaml(definition.spec_text), references=False)
    return s.check(definition.spec_text)


def load_module(definition: StoredDefinition, params: Mapping[str, Any]) -> Any:
    """The LogicModule of a definition for these params (cached), its hooks checked (V-07,
    SpecError)."""
    from ..utils import starlark_rt  # only processes that run logic import Starlark
    spec = spec_of(definition)
    key = (definition.root, definition.definition_hash, content_hash(dict(params)))
    with _LOGIC_LOCK:
        if key in _LOGIC:
            _LOGIC.move_to_end(key)
            return _LOGIC[key]
    module = starlark_rt.load_logic(logic_sources(definition, spec), params)
    problems = hook_problems(spec, module.signatures)
    if problems:
        raise SpecError(problems)
    with _LOGIC_LOCK:
        _LOGIC[key] = module
        while len(_LOGIC) > LOGIC_CACHE_SIZE:
            _LOGIC.popitem(last=False)
    return module


def local_hooks(definition: StoredDefinition, params: Mapping[str, Any], fn: str,
                args: Sequence[Any], ids: Sequence[str] | None, arity: int) -> list:
    """Run a hook in this process."""
    return load_module(definition, params).call_batch(fn, args, ids, arity)


def _contract(fn: str, unit: str | None, message: str) -> StarlarkError:
    return StarlarkError("CONTRACT", message, function=fn, unit_id=unit)


# --- Reading -----------------------------------------------------------------------------------

@dataclass(frozen=True)
class SpecRaw:
    units: Mapping              # unit id -> fields {unit_field: key, annotation fields...}
    totals: Mapping             # replicate -> {unit id: reads over its files}
    independent: tuple          # the INDEPENDENT replicate ids, manifest order
    n_positions: int


@dataclass(frozen=True)
class _File:
    """One count file: the units it lists and its non-zero cells."""
    replicate: str
    channel: str
    relpath: str
    listed: tuple               # unit ids, file order
    unit_ids: np.ndarray        # per cell
    positions: np.ndarray
    counts: np.ndarray


def _resolve(value: Any, params: Mapping[str, Any], path: str, minimum: int) -> int:
    """An int field, or the value of the param it references; ManifestError below minimum."""
    v = params[value.param] if isinstance(value, s.ParamRef) else value
    if v < minimum:
        source = f"param {value.param} = {v}" if isinstance(value, s.ParamRef) else str(v)
        raise ManifestError([f"{path}: {source} is below {minimum}"])
    return int(v)


def _plain(value: Any) -> Any:
    """Frozen spec data as adapter defaults hold it: mappings as dicts, lists as tuples."""
    if isinstance(value, Mapping):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, tuple | list):
        return tuple(_plain(v) for v in value)
    return value


class FeatureEngine:
    """Features and catalog from FeatureDecl and CatalogDecl entries (section 4): values per
    unit from the declared sources and hooks, checked against their contracts, encoded and
    placed by role, and the catalog's plants. Shared by `SpecAdapter` (spec_version 1, whose
    features live in adapter.yaml) and `features.load.StoredFeatureSpec`. Needs `spec`
    (with `features`, `catalog`, `feature(name)`), `definition` and `_hooks`."""

    def _call(self, params: Mapping[str, Any], fn: str, args: Sequence[Any],
              ids: Sequence[str] | None = None, arity: int = 1) -> list:
        return self._hooks(self.definition, dict(params), fn, list(args),
                           None if ids is None else list(ids), arity)

    # --- features ------------------------------------------------------------------------------

    @staticmethod
    def _unit_dict(uid: str, fields: Mapping[str, Any], record: UnitRecord | None = None) -> dict:
        """The `unit` argument of a hook: id, group, length and anchor (once known) and every
        unit field."""
        out = {"id": uid}
        if record is not None:
            out.update(group=record.group, length=record.length, anchor=record.anchor)
        out.update(fields)
        return out

    def _check_value(self, f: s.FeatureDecl, value: Any, levels: int | None, fn: str,
                     uid: str, length: int) -> Any:
        """One unit's hook value checked against the feature's contract (section 4.2)."""
        def element(v: Any) -> Any:
            enc = f.encode
            if isinstance(enc, s.Flag):
                if not isinstance(v, bool):
                    raise _contract(fn, uid, f"a flag feature returns a bool, not {v!r}")
                return v
            if isinstance(enc, s.Continuous):
                if isinstance(v, bool) or not isinstance(v, int | float) or not np.isfinite(v):
                    raise _contract(fn, uid, f"a continuous feature returns a finite float, "
                                    f"not {v!r}")
                return float(v)
            codes = v if isinstance(enc, s.MultiCategorical) else [v]
            if isinstance(enc, s.MultiCategorical) and not (isinstance(v, list) and v):
                raise _contract(fn, uid, f"a multi_categorical feature returns a non-empty list "
                                f"of int, not {v!r}")
            for c in codes:
                if isinstance(c, bool) or not isinstance(c, int) or not -1 <= c < levels:
                    raise _contract(fn, uid, f"value {c!r} is not an int in -1 .. {levels - 1}")
            return v

        if f.crossed:
            return element(value)
        if not (isinstance(value, list) and len(value) == length):
            raise _contract(fn, uid, f"a feature that is not crossed returns a list of one value "
                            f"per position ({length}), not {value!r}")
        return [element(v) for v in value]

    def _encode(self, f: s.FeatureDecl, values: list, levels: int | None, ids: list[str],
                lengths: list[int], fn: str) -> Any:
        """The core Feature (or stratum arrays) of the values of all units."""
        enc = f.encode
        if f.crossed:
            P = lengths[0] if lengths else 0
            if any(n != P for n in lengths):
                raise ContractViolation([f"feature {f.name}: crossing with the position needs "
                                         f"units of one length, found {sorted(set(lengths))}"])
            if isinstance(f.source, s.Learned):         # NaN stays NaN (CR-1)
                return fk.by_fraction(_standardized(values), P, ids, standardise=False,
                                      missing=True)
            if isinstance(enc, s.Continuous):
                return fk.by_fraction(values, P, ids, standardise=enc.standardize)
            if isinstance(enc, s.Flag):
                codes = [np.array([0 if v else -1]) for v in values]
                return fk.crossed(codes, 1, P, ids)
            codes = [np.asarray(v if isinstance(v, list | np.ndarray) else [v], dtype=np.int64)
                     for v in values]
            widths = {len(c) for c in codes}
            if len(widths) > 1:
                raise _contract(fn, None, f"feature {f.name}: units return lists of different "
                                f"lengths {sorted(widths)}")
            return fk.crossed(codes, levels, P, ids)
        if isinstance(enc, s.Flag):
            return fk.binary([np.asarray(v, dtype=np.int64) for v in values], ids)
        if isinstance(enc, s.Continuous):
            arrays = [np.asarray(v, dtype=np.float64) for v in values]
            if enc.standardize:
                arrays = fk.standardize(arrays)[0]
            return fk.continuous(arrays, ids)
        if isinstance(enc, s.MultiCategorical):
            widths = {len(x) for v in values for x in v}
            if len(widths) > 1:
                raise _contract(fn, None, f"feature {f.name}: positions hold lists of different "
                                f"lengths {sorted(widths)}")
            m = widths.pop() if widths else 1
            return fk.multi_categorical([np.asarray(v, dtype=np.int64).reshape(len(v), m)
                                         for v in values], levels, ids)
        arrays = [np.asarray(v, dtype=np.int64) for v in values]
        if f.role == "stratum":
            return arrays
        return fk.categorical(arrays, levels, ids)

    def _values(self, records: Sequence[UnitRecord], params: Mapping[str, Any],
                only: Collection[str] | None = None) -> Iterator[tuple[s.FeatureDecl, list,
                                                                      int | None, str]]:
        """(feature, checked values per record, levels before crossing, the function to name
        in errors) of every feature whose `when` holds, in YAML order; only those in `only`
        when given (which must hold the source of every permute among them)."""
        ids = [r.id for r in records]
        lengths = [int(r.length) for r in records]
        units = [self._unit_dict(r.id, r.meta, r) for r in records]
        unit_level: dict[str, list] = {}
        for k, f in enumerate(self.spec.features):
            if (f.when is not None and not f.when.holds(params)) or (
                    only is not None and f.name not in only):
                continue
            path, src, fn = f"features[{k}]", f.source, f.name
            levels = getattr(f.encode, "levels", None)
            if levels is not None:
                levels = _resolve(levels, params, f"{path}.encode.levels", 1)
            if isinstance(src, s.PositionIndex):
                values = [np.arange(n) for n in lengths]
                levels = max(lengths, default=1)
            elif isinstance(src, s.Window):
                width = _resolve(src.last if src.last is not None else src.first, params,
                                 f"{path}.source.window", 1)
                missing = [u["id"] for u in units if not isinstance(u.get(src.of), str)]
                if missing:
                    raise ContractViolation([f"feature {f.name}: unit {u} has no {src.of}"
                                             for u in missing])
                values = [fk.window_codes(u[src.of], width, last=src.last is not None).tolist()
                          for u in units]
                levels = 4 * width
            elif isinstance(src, s.Learned):
                values = self._learned_values(f.name, src, units, ids)
            elif isinstance(src, s.Permute):        # encoded as its source (V-04)
                order = rng.derive(0, *src.seed).permutation(len(units))
                values = [unit_level[src.of][j] for j in order]
            else:
                fn = src.function
                found = self._call(params, fn, units, ids)
                values = [self._check_value(f, v, levels, fn, uid, n)
                          for v, uid, n in zip(found, ids, lengths, strict=True)]
            if f.unit_level:
                unit_level[f.name] = values
            yield f, values, levels, fn

    def features(self, raw: SpecRaw, records: Sequence[UnitRecord],
                 params: Mapping[str, Any]) -> FeatureSet:
        """Every feature whose `when` holds, in YAML order: values per kept unit, checked,
        encoded and placed by role. Features never see counts: hooks get the unit fields."""
        ids = [r.id for r in records]
        lengths = [int(r.length) for r in records]
        out: dict[str, dict[str, Any]] = {"covariate": {}, "hypothesis": {}, "stratum": {}}
        for f, values, levels, fn in self._values(records, params):
            out[f.role][f.name] = self._encode(f, values, levels, ids, lengths, fn)
        return FeatureSet(covariates=out["covariate"], hypotheses=out["hypothesis"],
                          strata=out["stratum"])

    def feature_values(self, records: Sequence[UnitRecord], params: Mapping[str, Any],
                       name: str) -> list | None:
        """The checked values of one feature per record, before encoding (a hook's values as
        it returned them); None if its `when` does not hold for these params."""
        needed, f = {name}, self.spec.feature(name)
        while isinstance(f.source, s.Permute):
            f = self.spec.feature(f.source.of)
            needed.add(f.name)
        return next((values for f, values, _, _ in self._values(records, params, needed)
                     if f.name == name), None)

    # --- catalog and mechanistic ---------------------------------------------------------------

    def _hook_plant(self, name: str, components: Sequence[str], fn: str,
                    params: Mapping[str, Any]) -> Callable[[Any, float], dict]:
        """The plant of a Starlark plant hook p(info): exactly n_columns finite floats per
        component, scaled to sd delta (featurekit.scale_effect)."""
        crossed = {f.name: f.crossed for f in self.spec.features}
        frozen = FrozenMap(dict(params))

        def plant(ds: Any, delta: float) -> dict[str, np.ndarray]:
            P = ds.units[0].length if ds.units else 1
            infos = []
            for c in components:
                n = ds.feature(c).n_columns
                infos.append({"hypothesis": name, "component": c, "n_columns": n,
                              "n_positions": P, "n_codes": n // P if crossed[c] else n})
            found = self._call(frozen, fn, infos)
            out = {}
            for c, info, v in zip(components, infos, found, strict=True):
                if not (isinstance(v, list) and len(v) == info["n_columns"] and all(
                        not isinstance(x, bool) and isinstance(x, int | float)
                        and np.isfinite(x) for x in v)):
                    raise _contract(fn, None, f"plant of {name} for {c!r} must be "
                                    f"{info['n_columns']} finite floats")
                out[c] = fk.scale_effect(ds.feature(c), np.asarray(v, dtype=np.float64), delta)
            return out
        return plant

    def catalog(self, params: Mapping[str, Any], available: Any) -> list[HypothesisDef]:
        """The catalog entries whose components, extra baseline and stratum are all `in`
        available (any container), in YAML order."""
        out = []
        for c in self.spec.catalog:
            extra = c.extra_baseline or ()
            needed = [*c.components, *extra, *([c.stratum] if c.stratum else [])]
            if not all(n in available for n in needed):
                continue
            plant = (fk.trend_plant(c.name, c.components) if isinstance(c.plant, s.TrendPlant)
                     else self._hook_plant(c.name, c.components, c.plant.function, params))
            out.append(HypothesisDef(name=c.name, components=c.components, stratum=c.stratum,
                                     extra_baseline=extra, plant=plant,
                                     description=c.description))
        return out


class SpecAdapter(FeatureEngine):
    """An Adapter whose behaviour comes from a stored definition."""
    kind = "stored"

    def __init__(self, definition: StoredDefinition, spec: s.AdapterSpec,
                 hooks: HookCaller | None = None):
        self.definition, self.spec = definition, spec
        self.name, self.version = spec.name, spec.version
        self.definition_hash = definition.definition_hash
        self.param_defaults = {name: d.python_default for name, d in spec.param_decls.items()}
        # adapter-owned keys only (7.2); EmbeddedFeatureSpec takes the others
        self.all_analysis_defaults = _plain(spec.analysis_defaults or {})
        self.analysis_defaults = {k: v for k, v in self.all_analysis_defaults.items()
                                  if k in ADAPTER_DEFAULT_KEYS}
        self._hooks = hooks or local_hooks
        self._learned: dict[str, tuple[LearnedFeature, UnitSet]] = {}

    @classmethod
    def from_definition(cls, definition: StoredDefinition, *, reserved: Sequence[str] = (),
                        hooks: HookCaller | None = None) -> SpecAdapter:
        """The adapter of a definition: its spec parsed and checked (V-01 to V-05, and V-10 to
        V-16 of applied discovery). The logic is loaded when a hook is first called."""
        return cls(definition, check_definition(definition, reserved=reserved), hooks)

    def conformance_fixture(self, folder: str) -> str:
        """Copy the definition's fixture/ into `folder` (as the built-in adapter modules'
        `conformance_fixture`); return the path of its manifest."""
        shutil.copytree(self.definition.fixture, folder)
        return os.path.join(folder, FIXTURE_MANIFEST)

    # --- read ----------------------------------------------------------------------------------

    def check_params(self, manifest: Manifest, params: Mapping[str, Any]) -> list[str]:
        """Every problem of the resolved params and of the manifest's channels and annotation
        roles (empty if none)."""
        problems = [f"param {name}: {p}"
                    for name, decl in self.spec.param_decls.items()
                    for p in s.param_value_problems(decl, params[name])]
        pmap = self.spec.inputs.counts.position_map
        if pmap is not None and not problems:
            problems += tables.check_position_map(params[pmap.param], len(manifest.replicates),
                                                  pmap.param)
        channels = self.spec.channel_names
        problems += [f"replicate {r.id!r}: channel {f.channel!r} is not one of the adapter's "
                     f"channels {list(channels)}"
                     for r in manifest.replicates for f in r.files if f.channel not in channels]
        roles = [a.role for a in self.spec.inputs.annotations or ()]
        problems += [f"missing [annotation] {role}" for role in roles
                     if role not in manifest.annotation]
        problems += [f"[annotation] {role} is not an annotation of this adapter"
                     for role in manifest.annotation if role not in roles]
        return problems

    def _annotations(self, manifest: Manifest) -> dict[str, dict[str, str]]:
        """{field: {unit key: text}} of every annotation table."""
        out: dict[str, dict[str, str]] = {}
        normalize = self.spec.inputs.counts.normalize_unit
        for a in self.spec.inputs.annotations or ():
            rows = tables.read_annotation(manifest.annotation[a.role].path,
                                          key_column=a.key_column, fields=a.fields,
                                          delimiter=s.FORMATS[a.format], normalize=normalize)
            for f in a.fields:
                out[f] = {key: row[f] for key, row in rows.items()}
        return out

    def _unit_id(self, fields: Mapping[str, Any], path: str) -> str:
        rule = self.spec.units.id
        name = rule.of if isinstance(rule, s.HashId) else rule.field
        value = fields[name]
        if not (isinstance(value, str) and value):
            raise ReaderError(path, None, f"unit {fields[self.spec.inputs.counts.unit_field]!r}"
                              f" has no {name}")
        return format(fk.hash64(rule.purpose, value), "016x") if isinstance(
            rule, s.HashId) else value

    def _files(self, manifest: Manifest,
               params: Mapping[str, Any]) -> tuple[list[_File], dict[str, dict], int]:
        """(every count file read and aligned, unit id -> fields, number of positions)."""
        decl = self.spec.inputs.counts
        annotations = self._annotations(manifest)
        sep = s.FORMATS[decl.format]
        pmap = decl.position_map
        fmap = params[pmap.param] if pmap is not None else ()
        files: list[_File] = []
        units: dict[str, dict] = {}
        widths: dict[str, int] = {}
        for k, rep in enumerate(manifest.replicates):
            for f in rep.files:
                if decl.layout == "wide":
                    labels, keys, values = tables.read_wide(
                        f.path, unit_column=decl.unit_column, positions=decl.position_columns,
                        delimiter=sep, normalize=decl.normalize_unit)
                    positions = tables.file_positions(fmap, k, len(labels), f.path,
                                                      pmap.param if pmap else "position_map")
                    aligned = tables.align(values, positions)
                    widths[f.relpath] = aligned.shape[1]
                    rows, cols = np.nonzero(aligned)
                    listed_keys = keys
                    cell_keys = np.asarray(keys, dtype=object)[rows] if len(rows) else []
                    cell_positions, cell_counts = cols, aligned[rows, cols]
                else:
                    cell_keys, cell_positions, cell_counts = tables.read_long(
                        f.path, unit_column=decl.unit_column,
                        position_column=decl.position_column, count_column=decl.count_column,
                        delimiter=sep, normalize=decl.normalize_unit)
                    listed_keys = list(dict.fromkeys(cell_keys))
                    if len(cell_positions):
                        widths[f.relpath] = int(cell_positions.max()) + 1
                    keep = cell_counts > 0
                    cell_keys = np.asarray(cell_keys, dtype=object)[keep]
                    cell_positions, cell_counts = cell_positions[keep], cell_counts[keep]
                id_of = {}
                for key in listed_keys:
                    fields = {decl.unit_field: key,
                              **{name: col.get(key) for name, col in annotations.items()}}
                    uid = self._unit_id(fields, f.path)
                    known = units.setdefault(uid, fields)
                    if known[decl.unit_field] != key:
                        raise ReaderError(f.path, None, f"units {known[decl.unit_field]!r} and "
                                          f"{key!r} share the id {uid}")
                    id_of[key] = uid
                files.append(_File(
                    replicate=rep.id, channel=f.channel, relpath=f.relpath,
                    listed=tuple(id_of[key] for key in listed_keys),
                    unit_ids=np.asarray([id_of[key] for key in cell_keys], dtype=str),
                    positions=np.asarray(cell_positions, dtype=np.int64),
                    counts=np.asarray(cell_counts, dtype=np.int64)))
        if decl.layout == "wide":
            tables.check_widths(widths, pmap.param if pmap else None)
        return files, units, max(widths.values(), default=0)

    def read(self, manifest: Manifest, params: Mapping[str, Any]) -> SpecRaw:
        """SpecRaw {units, totals, independent, n_positions} from the count files and the
        annotation tables (`count_tables` reads the count files again)."""
        problems = self.check_params(manifest, params)
        if problems:
            raise ManifestError(problems)
        files, units, n_positions = self._files(manifest, params)
        totals: dict[str, dict[str, int]] = {rep.id: {} for rep in manifest.replicates}
        for f in files:
            per = totals[f.replicate]
            for uid in f.listed:
                per.setdefault(uid, 0)
            for uid, n in zip(f.unit_ids.tolist(), f.counts.tolist(), strict=True):
                per[uid] += int(n)
        return SpecRaw(units=units, totals=totals,
                       independent=tuple(r.id for r in manifest.replicates
                                         if r.kind == "INDEPENDENT"),
                       n_positions=n_positions)

    def count_tables(self, manifest: Manifest) -> list[tuple[str, str, LongCounts]]:
        """One (replicate, channel, LongCounts) per declared file, without zero cells. The
        params are the manifest's over the defaults (`assemble.build` has validated them)."""
        files, _, _ = self._files(manifest, {**self.param_defaults, **manifest.params})
        return [(f.replicate, f.channel, LongCounts(source=f.relpath, unit_ids=f.unit_ids,
                                                    positions=f.positions, counts=f.counts))
                for f in files]

    # --- units ---------------------------------------------------------------------------------

    def _unit_value(self, rule: Any, fields: Mapping[str, Any], uid: str, what: str,
                    params: Mapping[str, Any], raw: SpecRaw) -> Any:
        """The group, length or anchor of a unit by its rule; ContractViolation for a field
        that is missing or not a valid value."""
        if isinstance(rule, s.FieldRef):
            value = fields.get(rule.field)
            if what == "group":
                ok = isinstance(value, str) and value != ""
            else:
                ok = isinstance(value, str) and value.strip().isdigit() and (
                    int(value) >= (1 if what == "length" else 0))
            if not ok:
                raise ContractViolation([f"unit {uid}: {what} field {rule.field!r} = "
                                         f"{value!r} is not valid"])
            return value if what == "group" else int(value)
        if isinstance(rule, s.HashBuckets):
            n = _resolve(rule.n, params, "units.group.hash_buckets.n", 1)
            return fk.hash_bucket(rule.purpose, fields[rule.of], n)
        if rule == s.N_POSITIONS:
            return raw.n_positions
        return _resolve(rule, params, "units.anchor", 0)

    def units(self, raw: SpecRaw, params: Mapping[str, Any]) -> tuple[list[UnitRecord],
                                                                      list[Drop]]:
        """Records sorted by id and the drops; the drop rules run in order on the units no
        earlier rule dropped, subsample last."""
        reasons = set(self.spec.declared_reasons)
        remaining = sorted(raw.units)
        drops: list[Drop] = []

        def reads(uid: str) -> dict[str, int | None]:
            return {r: raw.totals[r].get(uid) for r in raw.independent}

        for k, rule in enumerate(self.spec.units.drop_rules or ()):
            if isinstance(rule, s.MissingReplicate):
                dropped = [u for u in remaining if None in reads(u).values()]
                reason_of = dict.fromkeys(dropped, rule.reason)
            elif isinstance(rule, s.MinReads):
                n = _resolve(rule.n, params, f"units.drop_rules[{k}].min_reads.n", 0)
                dropped = [u for u in remaining
                           if min((v or 0 for v in reads(u).values()), default=0) < n]
                reason_of = dict.fromkeys(dropped, rule.reason)
            elif isinstance(rule, s.DropHook):
                found = self._call(params, rule.function,
                                   [(self._unit_dict(u, raw.units[u]), reads(u))
                                    for u in remaining], remaining, arity=2)
                reason_of = {}
                for u, r in zip(remaining, found, strict=True):
                    if r is not None and r not in reasons:
                        raise _contract(rule.function, u, f"returned {r!r}, not None or a "
                                        f"reason in drop_reasons {sorted(reasons)}")
                    if r is not None:
                        reason_of[u] = r
            else:
                limit = _resolve(rule.max, params, f"units.drop_rules[{k}].subsample.max", 0)
                reason_of = {}
                if 0 < limit < len(remaining):
                    order = sorted(remaining, key=lambda u: (
                        fk.hash64(rule.purpose, raw.units[u][rule.of]), u))
                    reason_of = dict.fromkeys(order[limit:], rule.reason)
            drops += [Drop(u, reason_of[u]) for u in remaining if u in reason_of]
            remaining = [u for u in remaining if u not in reason_of]
        decl = self.spec.units
        records = [UnitRecord(
            id=u, group=self._unit_value(decl.group, raw.units[u], u, "group", params, raw),
            length=self._unit_value(decl.length, raw.units[u], u, "length", params, raw),
            anchor=self._unit_value(decl.anchor, raw.units[u], u, "anchor", params, raw),
            meta=raw.units[u]) for u in remaining]
        bad = [f"unit {r.id}: anchor {r.anchor} outside [0, {r.length})" for r in records
               if not 0 <= r.anchor < r.length]
        if bad:
            raise ContractViolation(bad)
        return records, drops

    def learned(self, file: str) -> tuple[LearnedFeature, UnitSet]:
        """(a learned feature of the definition, its run's training-unit set), read once."""
        if file not in self._learned:
            self._learned[file] = applied_feature(self.definition, file)
        return self._learned[file]

    def _learned_values(self, name: str, src: s.Learned, units: Sequence[Mapping[str, Any]],
                        ids: Sequence[str]) -> list[float]:
        """A learned feature's value per unit, NaN where the exclusion rule or a short window
        leaves none (discovery spec 5.3)."""
        missing = [u["id"] for u in units if not isinstance(u.get(src.of), str)]
        if missing:
            raise ContractViolation([f"feature {name}: unit {u} has no {src.of}"
                                     for u in missing])
        feature, training = self.learned(src.file)
        values, _ = score_feature(feature, [u[src.of] for u in units], unit_ids64(ids),
                                  training)
        return values.tolist()

    def learned_dropped(self, unit_ids: Sequence[str], missing: Mapping[str, np.ndarray]
                        ) -> dict[str, dict[str, int]]:
        """Per learned feature in `missing` (its core Feature's missing mask over the units
        `unit_ids`): the units without a value per reason (BA-4)."""
        ids = unit_ids64(unit_ids)
        out = {}
        for f in self.spec.features:
            if isinstance(f.source, s.Learned) and f.name in missing:
                feature, training = self.learned(f.source.file)
                held = (np.zeros(len(ids), dtype=bool) if feature.outcome_blind
                        else training.contains(ids))
                gone = np.asarray(missing[f.name], dtype=bool)
                out[f.name] = {USED_FOR_DISCOVERY: int(held.sum()),
                               SEQ_TOO_SHORT: int((gone & ~held).sum())}
        return out

    def discovery_overlap(self, unit_ids: Sequence[str]) -> dict[str, Any] | None:
        """{run, n_overlap, fraction, independent} of the units against the applied run's
        training-unit set (BA-4); None without applied discovery."""
        files = [f.source.file for f in self.spec.features if isinstance(f.source, s.Learned)]
        if self.spec.discovery is None or not files:
            return None
        feature, training = self.learned(files[0])
        n = int(training.contains(unit_ids64(unit_ids)).sum())
        return {"run": feature.run_id, "n_overlap": n,
                "fraction": n / len(unit_ids) if len(unit_ids) else 0.0,
                "independent": n == 0}

    def mechanistic(self, raw: SpecRaw, records: Sequence[UnitRecord]) -> dict:
        return {}

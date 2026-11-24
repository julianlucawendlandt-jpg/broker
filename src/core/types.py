"""Layer 0: the immutable data types every core module exchanges, and the core exceptions.

Conventions:
- Enumerated values are upper-case strings exactly as the spec writes them ("INDEPENDENT",
  "RAN", "TRUE", "RECOVERABLE", ...).
- Every container is read-only: mappings are `FrozenMap`, sequences are tuples and arrays have
  their write flag cleared.
- Types that hold arrays compare by value (`values_equal`), NaN equal to NaN, so results can be
  compared with `==` (P-03, PL-05).
"""
from __future__ import annotations

import base64
import dataclasses
import hashlib
import json
import math
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any

import numpy as np

# --- Exceptions --------------------------------------------------------------------------------


class CoreError(Exception):
    """Base class of every exception raised by the core."""


class InvalidDataset(CoreError, ValueError):
    """A ReplicatedCounts failed validation; `.violations` lists every problem found."""

    def __init__(self, violations: Sequence[str]):
        self.violations = tuple(violations)
        super().__init__("invalid dataset: " + "; ".join(self.violations))


class InvalidSpec(CoreError, ValueError):
    """The AnalysisSpec cannot be run on the dataset (for example it names a missing feature)."""


class InvalidPlan(CoreError, ValueError):
    """A Scenario, PlanSpec or plan request failed validation; `.violations` lists every
    problem, each as "<field>: <problem>"."""

    def __init__(self, violations: Sequence[str]):
        self.violations = tuple(violations)
        super().__init__("invalid plan: " + "; ".join(self.violations))

    def __reduce__(self) -> tuple:
        return type(self), (self.violations,)


class MissingFeature(CoreError, KeyError):
    """A model needs a covariate or hypothesis the dataset does not have."""

    def __str__(self) -> str:      # KeyError would quote the message
        return str(self.args[0]) if self.args else ""


class PseudoReplicate(CoreError, ValueError):
    """A pseudo replicate was requested where only independent replicates are allowed."""


class TooFewReplicates(CoreError, ValueError):
    """Fewer than two independent replicates where a pair is needed."""


class NoCrossPair(CoreError, ValueError):
    """No (train, test) pair of distinct independent replicates exists."""


class FitDidNotConverge(CoreError, RuntimeError):
    """newton_solve stopped without converging (non-finite objective, failed line search,
    max_iter); the task that fitted is FAILED."""


# --- Read-only containers and value equality ---------------------------------------------------


class FrozenMap(Mapping):
    """An immutable mapping. Assignment raises TypeError; copies and pickles as itself."""

    __slots__ = ("_d",)

    def __init__(self, data: Mapping | Iterator | None = None):
        object.__setattr__(self, "_d", dict(data or {}))

    def __getitem__(self, key: Any) -> Any:
        return self._d[key]

    def __iter__(self) -> Iterator:
        return iter(self._d)

    def __len__(self) -> int:
        return len(self._d)

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("FrozenMap is read-only")

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Mapping) and values_equal(self, other)

    __hash__ = None  # type: ignore[assignment]

    def __reduce__(self) -> tuple:
        return (FrozenMap, (self._d,))

    def __repr__(self) -> str:
        return f"FrozenMap({self._d!r})"


def readonly(a: Any, dtype: Any = None) -> np.ndarray:
    """A read-only copy of `a` as an ndarray."""
    out = np.array(a, dtype=dtype, copy=True)
    out.setflags(write=False)
    return out


def values_equal(a: Any, b: Any) -> bool:
    """Structural equality: arrays by content, NaN equal to NaN, mappings by key, dataclasses by
    field. Used by every type that holds arrays."""
    if a is b:
        return True
    if isinstance(a, np.ndarray) or isinstance(b, np.ndarray):
        a, b = np.asarray(a), np.asarray(b)
        if a.shape != b.shape:
            return False
        if a.dtype.kind in "fc" or b.dtype.kind in "fc":
            return bool(np.array_equal(a, b, equal_nan=True))
        if a.dtype.kind == "O" or b.dtype.kind == "O":
            return all(values_equal(x, y) for x, y in zip(a.ravel(), b.ravel(), strict=True))
        return bool(np.array_equal(a, b))
    if isinstance(a, float | np.floating) and isinstance(b, float | np.floating):
        return bool(a == b or (math.isnan(a) and math.isnan(b)))
    if isinstance(a, Mapping) and isinstance(b, Mapping):
        return set(a) == set(b) and all(values_equal(a[k], b[k]) for k in a)
    if isinstance(a, list | tuple) and isinstance(b, list | tuple):
        return len(a) == len(b) and all(values_equal(x, y) for x, y in zip(a, b, strict=True))
    if dataclasses.is_dataclass(a) and not isinstance(a, type):
        if type(a) is not type(b):
            return False
        return all(values_equal(getattr(a, f.name), getattr(b, f.name))
                   for f in dataclasses.fields(a) if f.compare)
    result = a == b
    return bool(result) if isinstance(result, bool | np.bool_) else False


class Record:
    """Mixin for frozen dataclasses holding arrays: equality by value (`values_equal`).

    Not hashable (they are not used as keys).
    """

    def __eq__(self, other: object) -> bool:
        return type(self) is type(other) and all(
            values_equal(getattr(self, f.name), getattr(other, f.name))
            for f in dataclasses.fields(self) if f.compare)  # type: ignore[arg-type]

    __hash__ = None  # type: ignore[assignment]


def _freeze(obj: Any) -> Any:
    """Mappings to FrozenMap and lists to tuples, recursively; other values unchanged."""
    if isinstance(obj, Mapping):
        return FrozenMap({k: _freeze(v) for k, v in obj.items()})
    if isinstance(obj, list | tuple):
        return tuple(_freeze(v) for v in obj)
    return obj


# --- Canonical encoding (serialisation and content hashes) ------------------------------------

_REGISTRY: dict[str, type] = {}


def _register(cls: type) -> type:
    _REGISTRY[cls.__name__] = cls
    return cls


class _Encoder:
    """Canonical JSON-compatible form: mappings sorted by key, arrays as dtype/shape/bytes.

    Objects with no canonical form (functions, models) are described by their qualified name;
    such an encoding hashes but cannot be loaded (`lossless` becomes False).
    """

    def __init__(self) -> None:
        self.lossless = True

    def encode(self, obj: Any) -> Any:
        if obj is None or isinstance(obj, bool | str):
            return obj
        if isinstance(obj, int | np.integer):
            return int(obj)
        if isinstance(obj, float | np.floating):
            x = float(obj)
            return x if math.isfinite(x) else {"__float__": repr(x)}
        if isinstance(obj, np.ndarray):
            a = np.ascontiguousarray(obj)
            if a.dtype.kind == "O":
                return {"__list__": [self.encode(v) for v in a.tolist()]}
            a = a.astype(a.dtype.newbyteorder("<"))
            return {"__nd__": [a.dtype.str, list(a.shape),
                               base64.b64encode(a.tobytes()).decode("ascii")]}
        if isinstance(obj, Mapping):
            items = [(self.encode(k), self.encode(v)) for k, v in obj.items()]
            items.sort(key=lambda kv: json.dumps(kv[0], sort_keys=True, allow_nan=True))
            return {"__map__": [[k, v] for k, v in items]}
        if isinstance(obj, tuple):
            return {"__tuple__": [self.encode(v) for v in obj]}
        if isinstance(obj, list):
            return [self.encode(v) for v in obj]
        if dataclasses.is_dataclass(obj) and type(obj).__name__ in _REGISTRY:
            return {"__dc__": type(obj).__name__,
                    "fields": {f.name: self.encode(getattr(obj, f.name))
                               for f in dataclasses.fields(obj) if f.init}}
        self.lossless = False
        kind = type(obj)
        return {"__obj__": f"{kind.__module__}.{kind.__qualname__}",
                "name": getattr(obj, "__qualname__", getattr(obj, "name", None))}


def _decode(obj: Any) -> Any:
    if isinstance(obj, list):
        return [_decode(v) for v in obj]
    if not isinstance(obj, dict):
        return obj
    if "__float__" in obj:
        return float(obj["__float__"])
    if "__nd__" in obj:
        dtype, shape, data = obj["__nd__"]
        a = np.frombuffer(base64.b64decode(data), dtype=np.dtype(dtype)).reshape(shape)
        return readonly(a)
    if "__list__" in obj:
        return np.array([_decode(v) for v in obj["__list__"]], dtype=object)
    if "__map__" in obj:
        return {_decode(k): _decode(v) for k, v in obj["__map__"]}
    if "__tuple__" in obj:
        return tuple(_decode(v) for v in obj["__tuple__"])
    if "__dc__" in obj:
        cls = _REGISTRY[obj["__dc__"]]
        return cls(**{k: _decode(v) for k, v in obj["fields"].items()})
    if "__obj__" in obj:
        raise ValueError(f"cannot load an object encoded only by name: {obj['__obj__']}")
    raise ValueError(f"unknown encoding {sorted(obj)}")


def canonical_bytes(obj: Any) -> tuple[bytes, bool]:
    """(canonical UTF-8 bytes of `obj`, whether they can be loaded back)."""
    enc = _Encoder()
    text = json.dumps(enc.encode(obj), sort_keys=True, separators=(",", ":"), allow_nan=True,
                      ensure_ascii=False)
    return text.encode("utf-8"), enc.lossless


def content_hash(obj: Any) -> str:
    """BLAKE2b (128 bit, hex) of the canonical encoding; independent of mapping order."""
    return hashlib.blake2b(canonical_bytes(obj)[0], digest_size=16).hexdigest()


# --- Inputs ------------------------------------------------------------------------------------

REPLICATE_KINDS = ("INDEPENDENT", "PSEUDO")
FEATURE_KINDS = ("BINARY", "CATEGORICAL", "CONTINUOUS", "MULTI_CATEGORICAL")


@_register
@dataclass(frozen=True)
class Replicate:
    id: str
    kind: str = "INDEPENDENT"
    parent: str | None = None


@_register
@dataclass(frozen=True)
class Unit:
    id: str
    group: str
    length: int
    anchor: int = 0


@_register
@dataclass(frozen=True, eq=False)
class Feature(Record):
    """A per-position feature: one array per unit (in the dataset's unit order).

    BINARY: values 0/1, one column. CATEGORICAL(levels): integer level per position, -1 for
    missing, one column per level. CONTINUOUS(k): shape L x k (or L for k = 1), k columns.
    MULTI_CATEGORICAL(levels): shape L x m, each entry a level or -1 for none; one column per
    level, holding the number of times the level occurs in the row (a multi-hot row, stored as
    indices so that no L x levels array is ever built; docs/SPEC_CHANGES.md, SC-07).
    """
    kind: str
    values: tuple
    levels: int | None = None
    k: int | None = None

    def __post_init__(self) -> None:
        if self.kind not in FEATURE_KINDS:
            raise ValueError(f"feature kind {self.kind!r} not in {FEATURE_KINDS}")
        dtype = np.float64 if self.kind == "CONTINUOUS" else None
        values = []
        for v in self.values:
            a = np.asarray(v, dtype=dtype)
            if self.kind != "CONTINUOUS" and a.dtype.kind == "f" and np.all(a == np.round(a)):
                a = a.astype(np.int64)
            values.append(readonly(a))
        object.__setattr__(self, "values", tuple(values))
        if self.kind in ("CATEGORICAL", "MULTI_CATEGORICAL") and self.levels is None:
            raise ValueError(f"a {self.kind} feature needs `levels`")
        if self.kind == "CONTINUOUS" and self.k is None:
            k = values[0].shape[1] if values and values[0].ndim == 2 else 1
            object.__setattr__(self, "k", int(k))

    @property
    def n_columns(self) -> int:
        if self.kind == "BINARY":
            return 1
        if self.kind in ("CATEGORICAL", "MULTI_CATEGORICAL"):
            return int(self.levels)                                     # type: ignore[arg-type]
        return int(self.k)                                              # type: ignore[arg-type]

    @cached_property
    def digest(self) -> str:
        return content_hash(self)

    @cached_property
    def missing(self) -> np.ndarray:
        """Per unit: whether it has no value, a CONTINUOUS feature NaN at every position. The
        planner excludes such units from every task that uses the feature (CR-1)."""
        if self.kind != "CONTINUOUS":
            return np.zeros(len(self.values), dtype=bool)
        return np.array([bool(np.isnan(v).all()) for v in self.values], dtype=bool)


def _check_feature(name: str, f: Feature, lengths: Sequence[int]) -> list[str]:
    if len(f.values) != len(lengths):
        return [f"{name}: {len(f.values)} value arrays for {len(lengths)} units"]
    bad = [k for k, (v, n) in enumerate(zip(f.values, lengths, strict=True))
           if v.shape[0:1] != (n,)]
    if bad:
        return [f"{name}: unit {k} has values of the wrong length" for k in bad]
    if not f.values:
        return []
    if f.kind == "MULTI_CATEGORICAL":
        if any(np.asarray(x).ndim != 2 or np.asarray(x).shape[1] < 1 for x in f.values):
            return [f"{name}: MULTI_CATEGORICAL values must be L x m (m >= 1) per unit"]
        if len({np.asarray(x).shape[1] for x in f.values}) > 1:
            return [f"{name}: MULTI_CATEGORICAL rows differ in width between units"]
    v = np.concatenate([np.asarray(x).reshape(len(x), -1) for x in f.values])
    if f.kind == "BINARY" and not np.all((v == 0) | (v == 1)):
        return [f"{name}: binary values other than 0 and 1"]
    if f.kind in ("CATEGORICAL", "MULTI_CATEGORICAL") and (
            v.dtype.kind not in "iu" or v.min(initial=0) < -1 or v.max(initial=-1) >= f.levels):
        return [f"{name}: levels outside -1..{f.levels - 1}"]
    if f.kind == "CONTINUOUS":
        partial = [k for k, x in enumerate(f.values)
                   if not (np.isfinite(x).all() or np.isnan(x).all())]
        if partial:
            return [f"{name}: unit {partial[0]} has non-finite values; a unit without a value "
                    "is NaN at every position"]
    return []


def _as_counts(raw: Any) -> tuple[np.ndarray | None, str | None]:
    """(non-negative int64 array, None) or (None, the problem)."""
    a = np.asarray(raw)
    if a.dtype.kind in "iu":
        pass
    elif a.dtype.kind in "fb" and a.size and np.all(np.isfinite(a)) and np.all(a == np.round(a)):
        pass
    elif a.dtype.kind == "f" and a.size == 0:
        pass
    else:
        return None, "non-integer count"
    a = a.astype(np.int64)
    if a.ndim != 1:
        return None, "count array is not one-dimensional"
    if (a < 0).any():
        return None, "negative count"
    return readonly(a), None


#TODO: refactor this mess
@_register
@dataclass(frozen=True, eq=False)
class ReplicatedCounts(Record):
    """Replicated per-position counts of a set of units, with features and provenance.

    Validated on construction; raises InvalidDataset listing every violation.
    """
    replicates: tuple
    units: tuple
    counts: Mapping
    channels: tuple = ("main",) # TODO: necessary?
    covariates: Mapping = field(default_factory=dict)
    strata: Mapping = field(default_factory=dict) # TODO: necessary?
    hypotheses: Mapping = field(default_factory=dict)
    mechanistic: Mapping = field(default_factory=dict) # TODO: necessary?
    provenance: Mapping = field(default_factory=dict) # TODO: necessary?

    def __post_init__(self) -> None:
        violations: list[str] = []
        set_ = lambda name, value: object.__setattr__(self, name, value)  # noqa: E731
        reps, units = tuple(self.replicates), tuple(self.units)
        set_("replicates", reps)
        set_("units", units)
        set_("channels", tuple(self.channels))

        ids = [r.id for r in reps]
        if len(set(ids)) != len(ids): # TODO: why do we need a distinction between replicate and PSEUDO here
            violations.append("replicate ids are not unique")
        independent = {r.id for r in reps if r.kind == "INDEPENDENT"}
        for r in reps:
            if r.kind not in REPLICATE_KINDS:
                violations.append(f"replicate {r.id}: kind {r.kind!r} not in {REPLICATE_KINDS}")
            elif r.kind == "PSEUDO" and r.parent is None:
                violations.append(f"replicate {r.id}: PSEUDO replicate without a parent")
            elif r.kind == "PSEUDO" and r.parent not in independent:
                violations.append(f"replicate {r.id}: parent {r.parent!r} is not an independent "
                                  "replicate")
        unit_ids = [u.id for u in units]
        if len(set(unit_ids)) != len(unit_ids):
            violations.append("unit ids are not unique")
        for u in units:
            if not (isinstance(u.length, int | np.integer) and u.length >= 1):
                violations.append(f"unit {u.id}: length {u.length} < 1")
            elif not 0 <= u.anchor < u.length:
                violations.append(f"unit {u.id}: anchor {u.anchor} outside [0, {u.length})")
        lengths = [int(u.length) for u in units]

        counts = {}
        for key, per_unit in self.counts.items():
            rep, channel = key
            if rep not in ids:
                violations.append(f"counts {key}: unknown replicate {rep!r}")
            if channel not in self.channels:
                violations.append(f"counts {key}: unknown channel {channel!r}")
            per_unit = list(per_unit)
            if len(per_unit) != len(units):
                violations.append(f"counts {key}: {len(per_unit)} arrays for {len(units)} units")
                continue
            arrays = []
            for u, raw in zip(units, per_unit, strict=True):
                a, problem = _as_counts(raw)
                if problem is None and a is not None and len(a) != u.length:
                    problem = f"count array of length {len(a)}, unit length {u.length}"
                if problem is not None:
                    violations.append(f"counts {key}, unit {u.id}: {problem}")
                arrays.append(a)
            counts[(rep, channel)] = tuple(arrays)
        for r in ids:
            for ch in self.channels:
                if (r, ch) not in counts and not any(v.startswith(f"counts ({r!r}, {ch!r})")
                                                     for v in violations):
                    violations.append(f"counts ({r!r}, {ch!r}) missing")

        for kind_name, mapping in (("covariate", self.covariates),
                                   ("hypothesis", self.hypotheses)):
            for name, f in mapping.items():
                violations += _check_feature(f"{kind_name} {name}", f, lengths)
        strata = {}
        for name, per_unit in self.strata.items():
            per_unit = [readonly(np.asarray(v)) for v in per_unit]
            if len(per_unit) != len(units) or any(
                    v.shape != (n,) or v.dtype.kind not in "iu"
                    for v, n in zip(per_unit, lengths, strict=False)):
                violations.append(f"stratum {name}: needs one integer array of length L per unit")
            strata[name] = tuple(per_unit)

        if violations:
            raise InvalidDataset(violations)
        set_("counts", FrozenMap(counts))
        set_("strata", FrozenMap(strata))
        for name in ("covariates", "hypotheses"):
            set_(name, FrozenMap(getattr(self, name)))
        set_("mechanistic", FrozenMap(self.mechanistic))
        set_("provenance", _freeze(dict(self.provenance)))

    # derived properties
    @property
    def independent(self) -> tuple[str, ...]:
        """Ids of the independent replicates, in dataset order."""
        return tuple(r.id for r in self.replicates if r.kind == "INDEPENDENT")

    @property
    def n_independent(self) -> int:
        return len(self.independent)

    @property
    def has_strata(self) -> bool:
        return len(self.strata) > 0

    @property
    def has_hypotheses(self) -> bool:
        return len(self.hypotheses) > 0

    @cached_property
    def unit_index(self) -> FrozenMap:
        """unit id -> position in `units`."""
        return FrozenMap({u.id: k for k, u in enumerate(self.units)})

    @cached_property
    def _totals(self) -> dict:
        return {key: np.array([int(y.sum()) for y in arrays], dtype=np.int64)
                for key, arrays in self.counts.items()}

    def totals(self, replicate: str, channel: str = "main") -> np.ndarray:
        """Total count of every unit (dataset order) in one replicate and channel."""
        return self._totals[(replicate, channel)]

    @cached_property
    def row_offsets(self) -> np.ndarray:
        """Start of every unit in the concatenation of all units' positions."""
        return np.concatenate([[0], np.cumsum([u.length for u in self.units])]).astype(np.int64)

    @cached_property
    def _flat(self) -> dict:
        return {key: np.concatenate(arrays) if arrays else np.zeros(0, np.int64)
                for key, arrays in self.counts.items()}

    def flat_counts(self, replicate: str, channel: str = "main") -> np.ndarray:
        """All units' counts of one replicate and channel, concatenated in dataset order."""
        return self._flat[(replicate, channel)]

    def feature(self, name: str) -> Feature:
        """A hypothesis or covariate by name; raises MissingFeature."""
        if name in self.hypotheses:
            return self.hypotheses[name]
        if name in self.covariates:
            return self.covariates[name]
        raise MissingFeature(f"feature {name!r} is not in the dataset")

    def with_counts(self, counts: Mapping, **changes: Any) -> ReplicatedCounts:
        """A copy with new counts (and any other field changed)."""
        return dataclasses.replace(self, counts=counts, **changes)

    # serialisation
    def _fields(self) -> dict:
        return {f.name: getattr(self, f.name) for f in dataclasses.fields(self)}

    def to_bytes(self) -> bytes:
        data, lossless = canonical_bytes(self._fields())
        if not lossless:
            raise TypeError("the dataset holds objects with no serial form (mechanistic models)")
        return data

    @classmethod
    def from_bytes(cls, data: bytes) -> ReplicatedCounts:
        return cls(**_decode(json.loads(data.decode("utf-8"))))

    @cached_property
    def content_hash(self) -> str:
        return content_hash(self._fields())


@_register
@dataclass(frozen=True)
class Design:
    """An experiment: R libraries at a fixed depth N per unit, or at m times the template's depth.

    Exactly one of N and m is given.
    """
    R: int
    N: int | None = None
    m: float | None = None

    def __post_init__(self) -> None:
        if (self.N is None) == (self.m is None):
            raise ValueError("a Design needs exactly one of N (fixed depth) and m (multiplier)")
        if self.R < 1:
            raise ValueError("a Design needs R >= 1")


@_register
@dataclass(frozen=True, eq=False)
class AnalysisSpec(Record):
    hypotheses: tuple = ()
    baseline_covariates: tuple = ()
    strata: str | None = None
    delta_star: float = 0.5
    alpha: float = 0.05
    power_target: float = 0.8
    n_folds: int | None = None
    bin_widths: tuple = (1,)
    depth_fractions: tuple = (1.0, 0.5, 0.25, 0.1)
    agreement_threshold: float = 0.5
    min_total: int = 1
    prior_sd: float = 1.0
    se_max: float = 1.0
    n_perm: int = 99
    n_boot: int = 200
    n_sim: int = 100
    design_space: Mapping = field(default_factory=lambda: {
        "replicates": (2, 3, 4), "depth_multipliers": (1, 2, 4), "channels": ()})
    prices: Mapping = field(default_factory=lambda: {
        "per_library": 0.0, "per_million_reads": 0.0, "per_channel": {}})
    metric: str = "loglik"
    seed: int = 0
    bundles: Mapping = field(default_factory=dict)   # hypothesis -> component features (SC-08)
    plants: Mapping = field(default_factory=dict)    # hypothesis -> {component: coefficients}
    # Evidence, null and multiplicity (docs/SPEC_CHANGES.md, SC-47). The defaults are the
    # original behaviour; a field at its default is left out of the content hash.
    evidence: str = "REPLICATES"     # REPLICATES: held out across replicates; GROUPS: held-out
    #                                  groups within each replicate (one replicate is enough)
    null: str = "POSITIONS"          # POSITIONS: shuffle within units; UNITS: between units
    multiplicity: str = "NONE"       # NONE or HOLM (over the spec's hypotheses)

    def __post_init__(self) -> None:
        for name in ("hypotheses", "baseline_covariates", "bin_widths", "depth_fractions"):
            object.__setattr__(self, name, tuple(getattr(self, name)))
        object.__setattr__(self, "design_space", _freeze(dict(self.design_space)))
        object.__setattr__(self, "prices", _freeze(dict(self.prices)))
        problems = []
        bundles = {str(h): tuple(str(c) for c in comps) for h, comps in dict(self.bundles).items()}
        for h, comps in bundles.items():
            if not comps or len(set(comps)) != len(comps):
                problems.append(f"bundle {h!r} needs distinct components, got {comps}")
        plants = {}
        for h, plant in dict(self.plants).items():
            comps = bundles.get(h, (h,))
            outside = sorted(c for c in plant if c not in comps)
            if outside:
                problems.append(f"plant of {h!r} names {outside}, not components of {comps}")
            plants[h] = {c: tuple(float(x) for x in np.atleast_1d(np.asarray(v, dtype=float)))
                         for c, v in plant.items()}
        object.__setattr__(self, "bundles", _freeze(bundles))
        object.__setattr__(self, "plants", _freeze(plants))
        if not 0 < self.alpha < 1:
            problems.append(f"alpha {self.alpha} not in (0, 1)")
        if not self.bin_widths or min(self.bin_widths) < 1:
            problems.append("bin_widths must be non-empty and >= 1")
        fr = self.depth_fractions
        if not fr or fr[0] != 1.0 or any(b > a for a, b in zip(fr, fr[1:], strict=False)):
            problems.append("depth_fractions must start at 1 and not increase")
        for name, allowed in (("evidence", EVIDENCE_KINDS), ("null", NULL_KINDS),
                              ("multiplicity", MULTIPLICITY_KINDS)):
            if getattr(self, name) not in allowed:
                problems.append(f"{name} {getattr(self, name)!r} not in {allowed}")
        if self.null == "UNITS" and self.strata is not None:
            problems.append("strata restrict the POSITIONS null only; the UNITS null takes none")
        if problems:
            raise InvalidSpec("; ".join(problems))

    def components(self, h: str) -> tuple[str, ...]:
        """The features tested together as hypothesis h: bundles[h], or (h,) for a single
        feature."""
        return tuple(self.bundles.get(h, (h,)))

    @cached_property
    def content_hash(self) -> str:
        """Hash of every field, except an SC-47 field at its default, so the hash of a spec
        that does not use them is the one it had before they existed."""
        return content_hash({f.name: getattr(self, f.name) for f in dataclasses.fields(self)
                             if not (f.name in _SC47_DEFAULTS
                                     and getattr(self, f.name) == _SC47_DEFAULTS[f.name])})


EVIDENCE_KINDS = ("REPLICATES", "GROUPS")
NULL_KINDS = ("POSITIONS", "UNITS")
MULTIPLICITY_KINDS = ("NONE", "HOLM")
_SC47_DEFAULTS = {"evidence": "REPLICATES", "null": "POSITIONS", "multiplicity": "NONE"}


# --- Planning inputs (experiment planning v1) --------------------------------------------------

MAX_PLAN_ROWS = 5_000_000          # n_units x n_bins of one scenario
MAX_SEED = 2 ** 63 - 1


def flagged_count(n_units: int, prevalence: float) -> int:
    """floor(prevalence * n_units + 0.5): half rounds up, never Python's round-half-even."""
    return math.floor(prevalence * n_units + 0.5)


def _is_int(v: Any) -> bool:
    return isinstance(v, int | np.integer) and not isinstance(v, bool | np.bool_)


def _is_number(v: Any) -> bool:
    return (isinstance(v, int | float | np.integer | np.floating)
            and not isinstance(v, bool | np.bool_))


def _finite(v: Any) -> bool:
    return _is_number(v) and math.isfinite(v)


def _numbers(v: Any) -> bool:
    """A non-empty sequence of numbers."""
    return (isinstance(v, list | tuple | np.ndarray) and len(v) > 0
            and all(_is_number(x) for x in v))


class _Problems(list):
    """The violations of one record, each "<field>: must be <rule>, got <value>"."""

    def check(self, name: str, value: Any, ok: bool, rule: str) -> bool:
        if not ok:
            self.append(f"{name}: must be {rule}, got {value!r}")
        return ok


@_register
@dataclass(frozen=True, eq=False)
class Scenario(Record):
    """The shape of the data an experiment will produce: n_units variants, each read out over
    n_bins bins, in n_replicates independent libraries. Validated on construction (every
    problem, then one InvalidPlan); numbers are stored as floats and the baseline normalised
    to sum 1."""
    n_units: int                   # variants, >= 2 * n_folds
    n_bins: int                    # bins each unit is read out over, 2 .. 64
    n_replicates: int              # independent libraries in the reference design, >= 2
    reads_per_library: float       # reads per library over all units, finite, > 0
    depth_spread: float            # sd of log per-unit depth, 0 .. 3 (0: every unit equal)
    beta: float                    # replicate concentration, > 0; inf = multinomial
    prevalence: float              # share of units with the feature
    baseline: tuple | None = None  # read share per bin without the feature; None = uniform
    n_folds: int = 5               # groups = folds (D-4), 2 .. 50
    seed: int = 0

    def __post_init__(self) -> None:
        p = _Problems()
        folds_ok = p.check("n_folds", self.n_folds, _is_int(self.n_folds)
                           and 2 <= self.n_folds <= 50, "an integer in 2 .. 50")
        least = 2 * self.n_folds if folds_ok else 4
        units_ok = p.check("n_units", self.n_units, _is_int(self.n_units)
                           and self.n_units >= least, f"an integer >= {least} (2 x n_folds)")
        bins_ok = p.check("n_bins", self.n_bins, _is_int(self.n_bins)
                          and 2 <= self.n_bins <= 64, "an integer in 2 .. 64")
        if units_ok and bins_ok and self.n_units * self.n_bins > MAX_PLAN_ROWS:
            p.append(f"size: n_units x n_bins = {self.n_units} x {self.n_bins} = "
                     f"{self.n_units * self.n_bins} rows, more than MAX_PLAN_ROWS = "
                     f"{MAX_PLAN_ROWS}")
        p.check("n_replicates", self.n_replicates, _is_int(self.n_replicates)
                and self.n_replicates >= 2, "an integer >= 2")
        p.check("reads_per_library", self.reads_per_library, _finite(self.reads_per_library)
                and self.reads_per_library > 0, "a finite number > 0")
        p.check("depth_spread", self.depth_spread, _finite(self.depth_spread)
                and 0 <= self.depth_spread <= 3, "a number in 0 .. 3")
        p.check("beta", self.beta, _is_number(self.beta) and self.beta > 0,
                "a number > 0 (inf: multinomial)")
        if (p.check("prevalence", self.prevalence, _is_number(self.prevalence)
                    and 0 < self.prevalence < 1, "a number in (0, 1)") and units_ok):
            n, k = self.n_units, flagged_count(self.n_units, self.prevalence)
            p.check("prevalence", self.prevalence, 1 <= k <= n - 1,
                    f"a share flagging 1 .. {n - 1} of {n} units (it flags {k})")
        if self.baseline is not None:
            size = f"{self.n_bins} " if bins_ok else ""
            p.check("baseline", self.baseline, _numbers(self.baseline)
                    and (not bins_ok or len(self.baseline) == self.n_bins)
                    and all(_finite(v) and v > 0 for v in self.baseline),
                    f"None or {size}finite numbers > 0")
        p.check("seed", self.seed, _is_int(self.seed) and 0 <= self.seed <= MAX_SEED,
                "an integer in 0 .. 2**63 - 1")
        if p:
            raise InvalidPlan(p)
        for name in ("reads_per_library", "depth_spread", "beta", "prevalence"):
            object.__setattr__(self, name, float(getattr(self, name)))
        if self.baseline is not None:
            total = math.fsum(float(v) for v in self.baseline)
            object.__setattr__(self, "baseline", tuple(float(v / total) for v in self.baseline))

    @cached_property
    def content_hash(self) -> str:
        return content_hash({f.name: getattr(self, f.name) for f in dataclasses.fields(self)})


_DESIGN_SPACE_KEYS = ("replicates", "depth_multipliers")
_PRICE_KEYS = ("per_library", "per_million_reads")


@_register
@dataclass(frozen=True, eq=False)
class PlanSpec(Record):
    """The planning question: an effect (delta, D-3), the error rates, the design grid and the
    prices. Validated on construction (every problem, then one InvalidPlan); numbers are stored
    as floats and replicate counts as ints, so equal specs hash equal."""
    effect: float                  # delta, finite, > 0
    alpha: float = 0.05            # 0 < alpha < 0.5
    power_target: float = 0.8      # alpha < power_target < 1
    design_space: Mapping = field(default_factory=lambda: {
        "replicates": (2, 3, 4), "depth_multipliers": (0.5, 1.0, 2.0, 4.0)})
    prices: Mapping = field(default_factory=lambda: {
        "per_library": 0.0, "per_million_reads": 0.0})
    n_sim: int = 0                 # simulation check of the reference design; 0 = off
    seed: int = 0

    def __post_init__(self) -> None:
        p = _Problems()
        p.check("effect", self.effect, _finite(self.effect) and self.effect > 0,
                "a finite number > 0")
        alpha_ok = p.check("alpha", self.alpha, _is_number(self.alpha)
                           and 0 < self.alpha < 0.5, "a number in (0, 0.5)")
        low = self.alpha if alpha_ok else 0
        p.check("power_target", self.power_target, _is_number(self.power_target)
                and low < self.power_target < 1, f"a number in ({low!r}, 1)")
        space, prices = self.design_space, self.prices
        if p.check("design_space", space, isinstance(space, Mapping)
                   and sorted(space) == sorted(_DESIGN_SPACE_KEYS),
                   "a table of exactly " + ", ".join(_DESIGN_SPACE_KEYS)):
            reps, mults = space["replicates"], space["depth_multipliers"]
            p.check("design_space.replicates", reps, _numbers(reps)
                    and all(_is_int(r) and r >= 2 for r in reps), "integers >= 2")
            p.check("design_space.depth_multipliers", mults, _numbers(mults)
                    and all(_finite(x) and x > 0 for x in mults), "finite numbers > 0")
        if p.check("prices", prices, isinstance(prices, Mapping)
                   and sorted(prices) == sorted(_PRICE_KEYS),
                   "a table of exactly " + ", ".join(_PRICE_KEYS)):
            for key in _PRICE_KEYS:
                p.check(f"prices.{key}", prices[key], _finite(prices[key]) and prices[key] >= 0,
                        "a finite number >= 0")
        p.check("n_sim", self.n_sim, _is_int(self.n_sim) and self.n_sim >= 0, "an integer >= 0")
        p.check("seed", self.seed, _is_int(self.seed) and 0 <= self.seed <= MAX_SEED,
                "an integer in 0 .. 2**63 - 1")
        if p:
            raise InvalidPlan(p)
        for name in ("effect", "alpha", "power_target"):
            object.__setattr__(self, name, float(getattr(self, name)))
        object.__setattr__(self, "design_space", _freeze({
            "replicates": tuple(int(r) for r in space["replicates"]),
            "depth_multipliers": tuple(float(x) for x in space["depth_multipliers"])}))
        object.__setattr__(self, "prices", _freeze({k: float(prices[k]) for k in _PRICE_KEYS}))

    @cached_property
    def content_hash(self) -> str:
        return content_hash({f.name: getattr(self, f.name) for f in dataclasses.fields(self)})


# --- Intermediate and output types -------------------------------------------------------------


@dataclass(frozen=True, eq=False)
class BinMap(Record):
    """Per unit: bin index of every position and the number of positions in every bin."""
    w: int
    bin_of: Mapping
    widths: Mapping

    def n_bins(self, unit_id: str) -> int:
        return len(self.widths[unit_id])


@dataclass(frozen=True, eq=False)
class FoldAssignment(Record):
    fold_of: Mapping      # group -> fold index
    n_folds: int


@dataclass(frozen=True, eq=False)
class View:
    """The counts of some units in one replicate (or several pooled), binned by a BinMap."""
    dataset: ReplicatedCounts
    replicate: str | tuple
    unit_ids: tuple
    bin_map: BinMap
    channel: str = "main"

    @property
    def replicates(self) -> tuple[str, ...]:
        return self.replicate if isinstance(self.replicate, tuple) else (self.replicate,)

    def counts(self, unit_id: str) -> np.ndarray:
        """Position counts of a unit, summed over the view's replicates."""
        k = self.dataset.unit_index[unit_id]
        out = self.dataset.counts[(self.replicates[0], self.channel)][k]
        for r in self.replicates[1:]:
            out = out + self.dataset.counts[(r, self.channel)][k]
        return out

    def row_counts(self, rows: np.ndarray) -> np.ndarray:
        """Counts at dataset rows (indices into the concatenated positions), summed over the
        view's replicates."""
        out = self.dataset.flat_counts(self.replicates[0], self.channel)[rows]
        for r in self.replicates[1:]:
            out = out + self.dataset.flat_counts(r, self.channel)[rows]
        return out

    @property
    def key(self) -> tuple:
        return (id(self.dataset), self.replicate, self.unit_ids, self.bin_map.w, self.channel)


@dataclass(frozen=True, eq=False)
class Dispersion(Record):
    beta: float
    ci: tuple
    multinomial_compatible: bool
    pairs_used: int


@dataclass(frozen=True, eq=False)
class UnitGain(Record):
    pair: tuple
    unit: str
    fold: int
    gain: float
    reads: int


@dataclass(frozen=True, eq=False)
class PairGain(Record):
    train: str
    test: str
    cross: bool
    unit_gains: tuple
    g_rw: float
    g_eu: float


@dataclass(frozen=True, eq=False)
class TransferResult(Record):
    hypothesis: str
    per_pair: tuple
    g_rw: float
    g_eu: float
    ci_rw: tuple
    ci_eu: tuple
    transfer_consistent: str
    n_units: int


@dataclass(frozen=True, eq=False)
class NullResult(Record):
    g_obs: float
    g_null: tuple
    p: float
    stratum: str | None

    @property
    def scheme(self) -> str:
        """What was shuffled: POSITIONS, within units (SC-47)."""
        return "POSITIONS"


@_register
@dataclass(frozen=True, eq=False)
class UnitsNullResult(NullResult):
    """The UNITS null's result (SC-47). `scheme`: UNITS_WITHIN_GROUPS (between the units of each
    group) or GROUPS (whole groups, when the hypothesis is constant within every group);
    informative_groups: groups whose units differ in the hypothesis. A separate type, so the
    POSITIONS null's results keep their encoding and digests."""
    scheme: str = "UNITS_WITHIN_GROUPS"
    informative_groups: int = 0


@dataclass(frozen=True, eq=False)
class Forecast(Record):
    power: float | None
    s: float | None
    F: float | None
    n_eff_max: float
    status: str


@dataclass(frozen=True, eq=False)
class PowerResult(Record):
    delta: float
    design: Design
    beta: float
    power: float
    ci: tuple
    threshold: float
    n_sim: int


@dataclass(frozen=True, eq=False)
class ResolutionResult(Record):
    curves: Mapping            # depth fraction -> ((w, r, ci_lo, ci_hi), ...)
    effective_width: Mapping   # depth fraction -> w or None


@dataclass(frozen=True, eq=False)
class IdentifiabilityResult(Record):
    status: str
    eigenvalues: tuple
    null_directions: tuple
    se: tuple
    contrast_se: Mapping
    ranking: tuple
    contrast_status: Mapping = field(default_factory=lambda: FrozenMap({}))   # SC-03


@dataclass(frozen=True, eq=False)
class Verdict(Record):
    label: str
    reason: str | None
    modifiers: frozenset
    evidence: Mapping


@dataclass(frozen=True, eq=False)
class DesignChoice(Record):
    status: str
    design: Design
    cost: float
    power: float
    frontier: tuple            # ((Design, cost, power), ...)


@dataclass(frozen=True, eq=False)
class TaskOutcome(Record):
    task: str
    hypothesis: str | None
    status: str                # RAN, SKIPPED or FAILED
    value: Any = None
    reason: str | None = None


@dataclass(frozen=True, eq=False)
class ResultSet(Record):
    provenance: Mapping        # dataset hash, spec hash, core version
    outcomes: Mapping          # (task, hypothesis or None) -> TaskOutcome

    def value(self, task: str, hypothesis: str | None = None) -> Any:
        return self.outcomes[(task, hypothesis)].value


@dataclass(frozen=True, eq=False)
class PlanResult(Record):
    """The answer of `core.prospective` (planning spec 3.1). Powers are forecasts; the replicate
    count does not enter them (D-7), only the cost."""
    provenance: Mapping            # template, scenario (or None), spec hashes; core_version
    reference: Design              # Design(R=n_replicates, m=1.0)
    power: float                   # at the reference design and spec.effect
    s_unit: float                  # signal per read at delta = 1
    d: int                         # columns of the tested feature
    K: int                         # folds
    F: float                       # forecast's F at the reference design
    N: float                       # reads per library at the reference design
    n_eff_max: float               # 1 + beta
    mde: float | None              # smallest delta reaching the target; None above MDE_MAX
    saturated_power: float         # power at the reference as depth -> infinity
    depth_can_reach_target: bool   # saturated_power >= power_target
    required_units: int | None     # variants needed at the reference per-unit depth
    designs: DesignChoice          # core.design.choose over spec.design_space
    confirmation: PowerResult | None   # core.power.estimate at the reference, if n_sim > 0
    assumptions: Mapping           # numbers and booleans only (PR-14)

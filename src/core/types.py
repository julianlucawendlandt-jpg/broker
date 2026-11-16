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
        if problems:
            raise InvalidSpec("; ".join(problems))

    def components(self, h: str) -> tuple[str, ...]:
        """The features tested together as hypothesis h: bundles[h], or (h,) for a single
        feature."""
        return tuple(self.bundles.get(h, (h,)))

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

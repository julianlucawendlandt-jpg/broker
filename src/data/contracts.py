"""Layer 0: the data module's types and exceptions.

Immutable: frozen dataclasses with value equality (`core.types.Record`), mappings stored as
`FrozenMap`, sequences as tuples. Enumerated values are upper-case strings.

Every exception pickles with its fields, so it crosses a process boundary unchanged
(docs/ADAPTER_BUILDER_SPEC_CHANGES.md, AB-06).
"""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from core.types import FrozenMap, Record, readonly

REPLICATE_KINDS = ("INDEPENDENT", "PSEUDO")
# The reasons of the built-in adapters and the framework (NO_READS). A stored adapter declares
# its own; any upper-case code is a valid reason (AB-07).
DROP_REASONS = ("NO_SEQUENCE", "BAD_START", "SHORT_LEADER", "SEQ_TOO_SHORT", "EXCLUDED_GROUP",
                "NO_STRUCTURE", "NO_READS", "MISSING_REPLICATE", "LOW_READS", "SUBSAMPLED",
                "USED_FOR_DISCOVERY")
REASON = re.compile(r"[A-Z][A-Z0-9_]*\Z")                              # a drop reason
VERSION = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)\Z")    # an adapter version
ACCOUNT_FIELDS = ("total", "assigned", "out_of_window", "unknown_unit", "dropped_unit")


# --- Exceptions --------------------------------------------------------------------------------

class DataError(Exception):
    """Base of every data-module error."""


class _Problems(DataError):
    def __init__(self, problems: Sequence[str]):
        self.problems = tuple(str(p) for p in problems)
        super().__init__("; ".join(self.problems))

    def __reduce__(self) -> tuple:
        return type(self), (self.problems,)


class ManifestError(_Problems):
    """The manifest (or the parameters it sets) is invalid; `.problems` lists every problem."""


class ContractViolation(_Problems):
    """A build broke the input contract; `.problems` lists every violation."""


class ReaderError(DataError):
    """A file could not be read; names the file and the 1-based line."""

    def __init__(self, path: Any, line: int | None, problem: str):
        self.path, self.line, self.problem = str(path), line, problem
        where = self.path if line is None else f"{self.path}, line {line}"
        super().__init__(f"{where}: {problem}")

    def __reduce__(self) -> tuple:
        return type(self), (self.path, self.line, self.problem)


class UnknownAdapter(DataError):
    def __init__(self, name: str, known: Sequence[str]):
        self.name, self.known = name, tuple(known)
        super().__init__(f"unknown adapter {name!r}; known adapters: {', '.join(self.known)}")

    def __reduce__(self) -> tuple:
        return type(self), (self.name, self.known)


class UnknownFeatureSpec(DataError):
    def __init__(self, name: str, known: Sequence[str]):
        self.name, self.known = name, tuple(known)
        super().__init__(f"unknown feature spec {name!r}; known feature specs: "
                         f"{', '.join(self.known) or 'none'}")

    def __reduce__(self) -> tuple:
        return type(self), (self.name, self.known)


class IncompatibleFeatures(_Problems):
    """A feature spec or learned set does not fit the loaded dataset's adapter (separation
    spec I-8); `.problems` says why."""


# --- Types -------------------------------------------------------------------------------------

def _set(obj: Any, name: str, value: Any) -> None:
    object.__setattr__(obj, name, value)


@dataclass(frozen=True, eq=False)
class FileDecl(Record):
    path: str                     # absolute
    relpath: str                  # relative to the manifest folder, as written
    channel: str = "main"
    checksum: str | None = None


@dataclass(frozen=True, eq=False)
class ReplicateDecl(Record):
    id: str
    kind: str
    parent: str | None
    files: tuple

    def __post_init__(self) -> None:
        if self.kind not in REPLICATE_KINDS:
            raise ValueError(f"replicate kind {self.kind!r} not in {REPLICATE_KINDS}")
        _set(self, "files", tuple(self.files))


@dataclass(frozen=True, eq=False)
class Manifest(Record):
    dataset_id: str
    adapter: str
    params: Mapping
    annotation: Mapping           # role -> FileDecl
    replicates: tuple             # ReplicateDecl
    analysis: Mapping
    root: str
    digests: Mapping              # relpath -> hex
    fingerprint: str
    adapter_version: str | None = None    # the version the build uses (stored: pinned or latest)
    adapter_pinned: bool = False          # [dataset] adapter_version was written
    features: Mapping = field(default_factory=dict)     # the [features] table

    def __post_init__(self) -> None:
        for name in ("params", "annotation", "analysis", "digests", "features"):
            _set(self, name, FrozenMap(dict(getattr(self, name))))
        _set(self, "replicates", tuple(self.replicates))


@dataclass(frozen=True, eq=False)
class UnitRecord(Record):
    id: str
    group: str
    length: int
    anchor: int
    meta: Mapping = field(default_factory=dict)

    def __post_init__(self) -> None:
        _set(self, "meta", FrozenMap(dict(self.meta)))


@dataclass(frozen=True, eq=False)
class Drop(Record):
    unit_id: str
    reason: str

    def __post_init__(self) -> None:
        if not (isinstance(self.reason, str) and REASON.match(self.reason)):
            raise ValueError(f"drop reason {self.reason!r} is not an upper-case code")


@dataclass(frozen=True, eq=False)
class LongCounts(Record):
    """One row per (unit, position) of one count file."""
    source: str
    unit_ids: np.ndarray
    positions: np.ndarray
    counts: np.ndarray

    def __post_init__(self) -> None:
        _set(self, "unit_ids", readonly(np.asarray(self.unit_ids, dtype=str)))
        _set(self, "positions", readonly(np.asarray(self.positions, dtype=np.int64)))
        _set(self, "counts", readonly(np.asarray(self.counts, dtype=np.int64)))
        if not len(self.unit_ids) == len(self.positions) == len(self.counts):
            raise ValueError("LongCounts columns differ in length")


@dataclass(frozen=True, eq=False)
class ReadAccount(Record):
    """Where the reads of one (replicate, channel) went."""
    total: int = 0
    assigned: int = 0
    out_of_window: int = 0
    unknown_unit: int = 0
    dropped_unit: int = 0

    def __add__(self, other: ReadAccount) -> ReadAccount:
        if not isinstance(other, ReadAccount):
            return NotImplemented
        return ReadAccount(*(getattr(self, f) + getattr(other, f) for f in ACCOUNT_FIELDS))

    @property
    def is_conserved(self) -> bool:
        return self.total == (self.assigned + self.out_of_window + self.unknown_unit
                              + self.dropped_unit)


@dataclass(frozen=True, eq=False)
class FeatureSet(Record):
    covariates: Mapping           # name -> core Feature
    hypotheses: Mapping           # name -> core Feature
    strata: Mapping               # name -> one integer array per unit
    # feature -> allowed roles, a subset of {"covariate", "hypothesis"}; a feature left out
    # gets the default of separation spec 7.3 (covariate; both for a hypothesis feature)
    roles: Mapping = field(default_factory=dict)

    def __post_init__(self) -> None:
        _set(self, "covariates", FrozenMap(dict(self.covariates)))
        _set(self, "hypotheses", FrozenMap(dict(self.hypotheses)))
        _set(self, "roles", FrozenMap({k: frozenset(v) for k, v in dict(self.roles).items()}))
        _set(self, "strata", FrozenMap({k: tuple(readonly(np.asarray(a)) for a in v)
                                        for k, v in dict(self.strata).items()}))

    @property
    def names(self) -> frozenset:
        """Every feature and stratum name (what `catalog` receives as `available`)."""
        return frozenset(self.covariates) | frozenset(self.hypotheses) | frozenset(self.strata)


@dataclass(frozen=True, eq=False)
class HypothesisDef(Record):
    name: str
    components: tuple
    stratum: str | None = None
    extra_baseline: tuple = ()
    plant: Callable[[Any, float], Mapping] | None = None     # (ds, delta) -> {component: vector}
    description: str = ""

    def __post_init__(self) -> None:
        _set(self, "components", tuple(self.components))
        _set(self, "extra_baseline", tuple(self.extra_baseline))


@dataclass(frozen=True, eq=False)
class QCReport(Record):
    units_annotated: int
    units_kept: int
    drops: tuple                  # Drop, sorted by unit id
    reads: Mapping                # (replicate, channel) -> ReadAccount
    depth: Mapping                # replicate -> (median, mean) reads per kept unit

    def __post_init__(self) -> None:
        _set(self, "drops", tuple(self.drops))
        _set(self, "reads", FrozenMap(dict(self.reads)))
        _set(self, "depth", FrozenMap({k: tuple(float(x) for x in v)
                                       for k, v in dict(self.depth).items()}))


@dataclass(frozen=True, eq=False)
class BuildResult(Record):
    dataset: Any                  # core.types.ReplicatedCounts
    qc: QCReport
    catalog: tuple                # HypothesisDef
    adapter: tuple                # (name, version)
    features: tuple = ()          # (feature spec name, version)
    roles: Mapping = field(default_factory=dict)    # feature -> frozenset of allowed roles
    exclusions: Mapping = field(default_factory=dict)   # learned set id -> {masked, dropped}

    def __post_init__(self) -> None:
        _set(self, "catalog", tuple(self.catalog))
        _set(self, "adapter", tuple(self.adapter))
        _set(self, "features", tuple(self.features))
        _set(self, "roles", FrozenMap({k: frozenset(v) for k, v in dict(self.roles).items()}))
        _set(self, "exclusions", FrozenMap({k: FrozenMap(dict(v))
                                            for k, v in dict(self.exclusions).items()}))


@dataclass(frozen=True)
class LoadedDataset:
    """What an adapter gives on one manifest, before any feature exists (separation spec 2.1):
    the read, units and count_tables stages, units without reads dropped."""
    manifest: Manifest
    adapter: Any                    # the Adapter instance
    params: Mapping[str, Any]       # resolved loader params
    raw: Any                        # adapter.read(...)
    records: tuple                  # UnitRecord, kept units, sorted by id
    drops: tuple                    # Drop
    n_annotated: int
    channels: tuple
    arrays: Mapping                 # (replicate, channel) -> {unit id: counts}
    accounts: Mapping               # (replicate, channel) -> ReadAccount


@dataclass(frozen=True, eq=False)
class FeatureSelection(Record):
    """Which feature spec (and version), its params and which learned sets a build uses."""
    spec: str | None = None         # feature spec name; None: the adapter's default
    version: str | None = None      # None: built-in, or the latest published
    params: Mapping = field(default_factory=dict)
    learned_sets: tuple = ()        # learned set ids, in order

    def __post_init__(self) -> None:
        _set(self, "params", FrozenMap(dict(self.params)))
        _set(self, "learned_sets", tuple(self.learned_sets))

    @property
    def is_default(self) -> bool:
        return (self.spec is None and self.version is None and not self.params
                and not self.learned_sets)


@dataclass(frozen=True, eq=False)
class RunReport(Record):
    dataset_id: str
    build_hit: bool
    spec_ids: tuple
    paths: Mapping                # table name (and "run") -> path

    def __post_init__(self) -> None:
        _set(self, "spec_ids", tuple(self.spec_ids))
        _set(self, "paths", FrozenMap(dict(self.paths)))

"""The discovery module contract (discovery spec section 4): what a discovery module is told,
what it may use and what it must return.

A discovery module is a first-party object with `info` and `extract(data, params, budget, rng)`
(optionally `merge`). It gets the consumed units only (`DiscoveryData`), read-only, and returns
a `CandidateSet` of JSON artifacts (utils.learned) that the orchestrator checks (EC-01 ..
EC-07). Nothing here imports a discovery module; the service passes one in.
"""
from __future__ import annotations

import dataclasses
import math
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

import numpy as np

from ...contracts import VERSION, DataError
from .learned import KNOWN_KINDS

MODULE_NAME = re.compile(r"[a-z][a-z0-9_]{1,39}\Z")
SCHEMES = ("adaptive", "blind", "insample")
MAX_DESCRIPTION = 280
PARAM_TYPES = ("number", "integer", "boolean", "string")
PARAM_KEYWORDS = frozenset({"type", "title", "description", "minimum", "maximum", "enum"})
SCHEMA_KEYWORDS = frozenset({"type", "properties", "required", "additionalProperties", "title",
                             "description"})


#: The codes of DiscoveryError (discovery spec 9.3), each with what it means.
DISCOVERY_CODES = {
    "PARAMS_INVALID": "the params, the scheme or the request are out of range",
    "SCHEME_NOT_ALLOWED": "the scheme is not allowed for this module or caller",
    "SCHEME_NOT_CERTIFIED": "the scheme is not certified for this module version",
    "DISCOVERY_DATA_MISSING": "the draft has no discovery data",
    "DATA_STAGES_INVALID": "the draft's data stages fail on the discovery data",
    "RUN_NOT_FOUND": "no such run",
    "RUN_STALE": "the run's data-contract hash is not the draft's",
    "CANDIDATE_UNKNOWN": "a selected candidate is unknown, dropped or WEAK",
    "FEATURE_NAME_CLASH": "a discovered feature name equals a hand-written one",
    "YAML_NOT_EDITABLE": "adapter.yaml cannot be edited in place",
    "FILE_OWNED_BY_DISCOVERY": "the path is written by discovery only",
    "PAYLOAD_TOO_LARGE": "the discovery data exceed the size limit",
    "DISCOVERY_MODULE_CONTRACT_VIOLATION": "the module broke the output contract",
    "DISCOVERY_MODULE_FAILED": "the module raised an exception",
}


class DiscoveryError(DataError):
    """A discovery request or run failed; `code` is one of DISCOVERY_CODES and `problems` says
    why."""

    def __init__(self, code: str, problems: Sequence[str]):
        if code not in DISCOVERY_CODES:
            raise ValueError(f"discovery error code {code!r} not in {sorted(DISCOVERY_CODES)}")
        self.code, self.problems = code, tuple(str(p) for p in problems)
        super().__init__(f"{code}: {'; '.join(self.problems)}")

    def __reduce__(self) -> tuple:
        return type(self), (self.code, self.problems)


class BudgetExceeded(DataError):
    """A discovery module ran past its Budget (`Budget.check`)."""


@dataclass(frozen=True)
class DiscoveryModuleInfo:
    name: str                               # registry key
    version: str                            # X.Y.Z; part of the run id
    uses_profiles: bool                     # False: receives counts=None, may run `blind`
    artifact_kinds: frozenset               # subset of learned.KNOWN_KINDS
    params_schema: Mapping[str, Any]        # the JSON Schema subset of `params_problems`
    defaults: Mapping[str, Any]             # valid under params_schema
    description: str                        # at most MAX_DESCRIPTION characters
    certified_schemes: frozenset = frozenset()   # schemes beyond adaptive and blind (section 11)


def schema_problems(schema: Any) -> list[str]:
    """Why a params schema is outside the supported subset: an object (`properties`, optional
    `required` and `additionalProperties: false`) whose properties are number, integer, boolean
    or string with `enum` (and optional minimum, maximum, title, description)."""
    if not (isinstance(schema, Mapping) and schema.get("type") == "object"):
        return ["params_schema: must be {type: object, properties: ...}"]
    problems = [f"params_schema.{k}: unsupported keyword" for k in schema
                if k not in SCHEMA_KEYWORDS]
    props = schema.get("properties", {})
    if not isinstance(props, Mapping):
        return [*problems, "params_schema.properties: must be a mapping"]
    if schema.get("additionalProperties", False) is not False:
        problems.append("params_schema.additionalProperties: only false is supported")
    required = schema.get("required", [])
    if not (isinstance(required, list) and all(r in props for r in required)):
        problems.append("params_schema.required: must list declared properties")
    for name, prop in props.items():
        path = f"params_schema.properties.{name}"
        if not isinstance(prop, Mapping) or prop.get("type") not in PARAM_TYPES:
            problems.append(f"{path}: type must be one of {list(PARAM_TYPES)}")
            continue
        problems += [f"{path}.{k}: unsupported keyword" for k in prop if k not in PARAM_KEYWORDS]
        if prop["type"] == "string" and not (isinstance(prop.get("enum"), list)
                                             and prop["enum"]
                                             and all(isinstance(v, str) for v in prop["enum"])):
            problems.append(f"{path}: a string needs a non-empty enum of strings")
        if prop["type"] != "string" and "enum" in prop:
            problems.append(f"{path}.enum: only a string takes an enum")
        if prop["type"] in ("boolean", "string") and ({"minimum", "maximum"} & set(prop)):
            problems.append(f"{path}: a {prop['type']} has no minimum or maximum")
    return problems


def params_problems(schema: Mapping[str, Any], params: Mapping[str, Any]) -> list[str]:
    """Every way `params` breaks a (supported) params schema, one line per path."""
    props = schema.get("properties", {})
    problems = [f"{k}: unknown parameter" for k in params if k not in props]
    problems += [f"{k}: missing" for k in schema.get("required", []) if k not in params]
    for name, value in params.items():
        prop = props.get(name)
        if prop is None:
            continue
        kind = prop["type"]
        ok = {"number": isinstance(value, int | float) and not isinstance(value, bool)
                        and math.isfinite(value),
              "integer": isinstance(value, int) and not isinstance(value, bool),
              "boolean": isinstance(value, bool),
              "string": isinstance(value, str)}[kind]
        if not ok:
            problems.append(f"{name}: {value!r} is not a{'n' if kind == 'integer' else ''} {kind}")
        elif kind == "string" and value not in prop["enum"]:
            problems.append(f"{name}: {value!r} not in {prop['enum']}")
        elif "minimum" in prop and value < prop["minimum"]:
            problems.append(f"{name}: {value!r} is below {prop['minimum']}")
        elif "maximum" in prop and value > prop["maximum"]:
            problems.append(f"{name}: {value!r} is above {prop['maximum']}")
    return problems


def info_problems(info: DiscoveryModuleInfo) -> list[str]:
    """Every way a module's info breaks section 4.1 (empty if none)."""
    problems = []
    if not MODULE_NAME.match(info.name):
        problems.append(f"name {info.name!r} does not match {MODULE_NAME.pattern[:-2]}")
    if not VERSION.match(info.version):
        problems.append(f"version {info.version!r} is not X.Y.Z")
    if not (info.artifact_kinds and set(info.artifact_kinds) <= KNOWN_KINDS):
        problems.append(f"artifact_kinds {sorted(info.artifact_kinds)} is not a non-empty "
                        f"subset of {sorted(KNOWN_KINDS)}")
    if len(info.description) > MAX_DESCRIPTION:
        problems.append(f"description longer than {MAX_DESCRIPTION} characters")
    found = schema_problems(info.params_schema)
    problems += found or [f"defaults: {p}" for p in params_problems(info.params_schema,
                                                                    info.defaults)]
    return problems


def allowed_schemes(info: DiscoveryModuleInfo) -> tuple[str, ...]:
    """The schemes the API offers for a module: adaptive, blind for a module that never sees
    profiles, and its certified ones (insample never)."""
    out = ["adaptive"] + ([] if info.uses_profiles else ["blind"])
    out += sorted(s for s in info.certified_schemes if s not in out and s != "insample")
    return tuple(out)


@dataclass(frozen=True)
class DiscoveryData:
    """The consumed units a module sees (section 4.3). Arrays are read-only."""
    unit_keys: np.ndarray                   # (n,) str
    sequences: tuple                        # (n,) str
    alphabet: str
    counts: np.ndarray | None               # (replicates, n, bins) int64; None if blind
    bin_labels: tuple
    replicate_ids: tuple

    def __post_init__(self) -> None:
        keys = np.array(self.unit_keys, dtype=str)
        keys.setflags(write=False)
        object.__setattr__(self, "unit_keys", keys)
        object.__setattr__(self, "sequences", tuple(self.sequences))
        if self.counts is not None:
            counts = np.array(self.counts, dtype=np.int64)
            counts.setflags(write=False)
            object.__setattr__(self, "counts", counts)

    def take(self, rows: np.ndarray) -> DiscoveryData:
        """The data of the units at `rows`, in that order."""
        rows = np.asarray(rows, dtype=np.int64)
        return dataclasses.replace(
            self, unit_keys=self.unit_keys[rows],
            sequences=tuple(self.sequences[k] for k in rows),
            counts=None if self.counts is None else self.counts[:, rows, :])


@dataclass
class Budget:
    """The limits of one `extract` call; the module calls `check()` at least once a second."""
    max_seconds: float = 600.0
    max_candidates: int = 200
    started: float = field(default_factory=time.monotonic)

    def check(self) -> None:
        """BudgetExceeded once the call has run longer than max_seconds."""
        if time.monotonic() - self.started > self.max_seconds:
            raise BudgetExceeded(f"the discovery module ran longer than {self.max_seconds:g} s")


@dataclass(frozen=True)
class Candidate:
    canonical_key: str                      # [A-Za-z0-9_:.-]{1,128}, stable within the module
    artifact: Mapping[str, Any]             # learned artifact JSON (utils.learned)
    label: str                              # at most 80 characters
    score: float                            # the module's rank score; diagnostic only
    support: int                            # training units with a non-zero value


@dataclass(frozen=True)
class CandidateSet:
    candidates: tuple                       # Candidate, best first
    diagnostics: Mapping[str, Any] = field(default_factory=dict)   # at most 32 entries

    def __post_init__(self) -> None:
        object.__setattr__(self, "candidates", tuple(self.candidates))


@dataclass(frozen=True)
class MergedCandidate:
    canonical_key: str
    label: str
    found_in: tuple                         # indices of the sets that contained it
    members: Mapping[int, Candidate]        # set index -> that set's candidate


@runtime_checkable
class DiscoveryModule(Protocol):
    info: DiscoveryModuleInfo

    def extract(self, data: DiscoveryData, params: Mapping[str, Any], budget: Budget,
                rng: np.random.Generator) -> CandidateSet: ...


def default_merge(sets: Sequence[CandidateSet]) -> list[MergedCandidate]:
    """Merge by exact canonical key, in order of first appearance."""
    out: dict[str, dict[int, Candidate]] = {}
    labels: dict[str, str] = {}
    for k, cs in enumerate(sets):
        for c in cs.candidates:
            out.setdefault(c.canonical_key, {}).setdefault(k, c)
            labels.setdefault(c.canonical_key, c.label)
    return [MergedCandidate(canonical_key=key, label=labels[key], found_in=tuple(members),
                            members=members) for key, members in out.items()]

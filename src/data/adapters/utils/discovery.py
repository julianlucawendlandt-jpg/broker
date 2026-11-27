"""The discovery module contract (discovery spec section 4): what a discovery module is told,
what it may use and what it must return.

A discovery module is a first-party object with `info` and `extract(data, params, budget, rng)`
(optionally `merge`). It gets the consumed units only (`DiscoveryData`), read-only, and returns
a `CandidateSet` of JSON artifacts (utils.learned) that the orchestrator checks (EC-01 ..
EC-08). Nothing here imports a discovery module; the service passes one in.

The redundancy rule (EC-08, discovery modules spec 5.1) lives here, not with the orchestrator,
because the modules apply the same rule to their own candidates.
"""
from __future__ import annotations

import dataclasses
import json
import math
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

import numpy as np

from ...contracts import VERSION, DataError
from .learned import (
    CANONICAL_KEY,
    KNOWN_KINDS,
    MAX_LABEL,
    alphabet_problems,
    score_artifact,
    validate_artifact,
)

MODULE_NAME = re.compile(r"[a-z][a-z0-9_]{1,39}\Z")
SCHEMES = ("adaptive", "blind", "insample")
MAX_DESCRIPTION = 280
MAX_SCORE_DESCRIPTION = 120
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
    score_description: str                  # what Candidate.score measures, 1 .. 120 characters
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
    if not (isinstance(info.score_description, str)
            and 1 <= len(info.score_description) <= MAX_SCORE_DESCRIPTION):
        problems.append(f"score_description must be 1 .. {MAX_SCORE_DESCRIPTION} characters")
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
class Strand:
    """One aligned strand of a unit set: a sequence per unit over the strand's own alphabet.

    Strands of one DiscoveryData are aligned: position j of every strand of a unit describes the
    same thing (for a workflow run, the same step), so all strands of a unit have one length.
    `legend` maps each symbol to what it stands for (for labels; never read by a module)."""
    sequences: tuple                        # (n,) str over `alphabet`
    alphabet: str
    legend: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "sequences", tuple(self.sequences))
        object.__setattr__(self, "legend", dict(self.legend))


@dataclass(frozen=True)
class DiscoveryData:
    """The consumed units a module sees (section 4.3). Arrays are read-only.

    `sequences` over `alphabet` is the strand a module reads. Units described by several aligned
    strands carry all of them in `strands` (name -> Strand); `strand(name)` gives the same units
    with that strand as `sequences`, so a module that knows one strand runs on any of them.
    `groups` names, per unit, the group it must stay with whenever units are split (the case a
    workflow run belongs to); None: every unit is its own group."""
    unit_keys: np.ndarray                   # (n,) str
    sequences: tuple                        # (n,) str
    alphabet: str
    counts: np.ndarray | None               # (replicates, n, bins) int64; None if blind
    bin_labels: tuple
    replicate_ids: tuple
    strands: Mapping[str, Strand] = field(default_factory=dict)
    groups: np.ndarray | None = None        # (n,) str

    def __post_init__(self) -> None:
        keys = np.array(self.unit_keys, dtype=str)
        keys.setflags(write=False)
        object.__setattr__(self, "unit_keys", keys)
        object.__setattr__(self, "sequences", tuple(self.sequences))
        if self.counts is not None:
            counts = np.array(self.counts, dtype=np.int64)
            counts.setflags(write=False)
            object.__setattr__(self, "counts", counts)
        object.__setattr__(self, "strands", dict(self.strands))
        if self.groups is not None:
            groups = np.array(self.groups, dtype=str)
            groups.setflags(write=False)
            object.__setattr__(self, "groups", groups)
        problems = self.strand_problems()
        if problems:
            raise ValueError("; ".join(problems))

    def strand_problems(self) -> list[str]:
        """Why the strands or groups do not fit the units (empty if they do)."""
        n = len(self.unit_keys)
        out = []
        if self.groups is not None and len(self.groups) != n:
            out.append(f"groups: {len(self.groups)} entries for {n} units")
        lengths = [len(s) for s in self.sequences]
        for name, strand in self.strands.items():
            if not isinstance(strand, Strand):
                out.append(f"strand {name!r}: not a Strand")
                continue
            out += [f"strand {name!r}: {p}" for p in alphabet_problems(strand.alphabet)]
            if len(strand.sequences) != n:
                out.append(f"strand {name!r}: {len(strand.sequences)} sequences for {n} units")
            elif [len(s) for s in strand.sequences] != lengths:
                out.append(f"strand {name!r}: not aligned with the units' sequences (a unit's "
                           "strands must have one length)")
        return out

    def strand(self, name: str) -> DiscoveryData:
        """The same units with strand `name` as the sequences a module reads."""
        if name not in self.strands:
            raise KeyError(f"no strand {name!r}; strands: {sorted(self.strands)}")
        s = self.strands[name]
        return dataclasses.replace(self, sequences=s.sequences, alphabet=s.alphabet)

    def take(self, rows: np.ndarray) -> DiscoveryData:
        """The data of the units at `rows`, in that order."""
        rows = np.asarray(rows, dtype=np.int64)
        return dataclasses.replace(
            self, unit_keys=self.unit_keys[rows],
            sequences=tuple(self.sequences[k] for k in rows),
            counts=None if self.counts is None else self.counts[:, rows, :],
            strands={name: dataclasses.replace(s, sequences=tuple(s.sequences[k] for k in rows))
                     for name, s in self.strands.items()},
            groups=None if self.groups is None else self.groups[rows])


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
    canonical_key: str                      # learned.CANONICAL_KEY, stable within the module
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


# --- Redundancy (EC-08) -------------------------------------------------------------------------

MAX_REDUNDANCY_UNITS = 20_000


@dataclass(frozen=True)
class RedundancyResult:
    key: str
    kept: bool
    of: str | None                  # the kept candidate it duplicates (dropped only)
    abs_rho: float | None           # the largest |rho| with a kept candidate (None: none yet)


def ranks(x: np.ndarray) -> np.ndarray:
    """Average ranks (1-based, ties averaged) of the finite values; NaN elsewhere."""
    out = np.full(len(x), np.nan)
    finite = np.isfinite(x)
    _, inverse, counts = np.unique(x[finite], return_inverse=True, return_counts=True)
    ends = np.cumsum(counts)
    out[finite] = ((ends - counts + 1 + ends) / 2)[inverse]
    return out


class RedundancyFilter:
    """The walk of EC-08: each offered candidate is compared with every candidate kept so far by
    |Spearman rho| on up to MAX_REDUNDANCY_UNITS units drawn once with `rng`, and dropped if the
    largest exceeds `rho` (1.0: nothing is dropped). With values missing (NaN), rho is taken on
    the units where both values are finite, each candidate ranked over its own finite values.
    A pair of which one is constant there has rho 0."""

    def __init__(self, n_units: int, rho: float, rng: np.random.Generator):
        self.rho = float(rho)
        self.rows = np.sort(rng.choice(n_units, size=min(n_units, MAX_REDUNDANCY_UNITS),
                                       replace=False))
        self.keys: list[str] = []
        self._x = np.zeros((0, len(self.rows)))      # ranks, 0 where missing
        self._xx = np.zeros((0, len(self.rows)))     # their squares
        self._m = np.zeros((0, len(self.rows)))      # 1 where finite

    def _abs_rho(self, x: np.ndarray, m: np.ndarray) -> np.ndarray:
        k = len(self.keys)
        X, M = self._x[:k], self._m[:k]
        n = M @ m
        sx, sy = X @ m, M @ x
        with np.errstate(invalid="ignore", divide="ignore"):
            cov = X @ x - sx * sy / n
            var_x = self._xx[:k] @ m - sx * sx / n
            var_y = M @ (x * x) - sy * sy / n
            rho = cov / np.sqrt(var_x * var_y)
        ok = (n > 1) & (var_x > 1e-9 * n * n) & (var_y > 1e-9 * n * n)
        return np.where(ok, np.abs(rho), 0.0)

    def offer(self, key: str, values: np.ndarray) -> RedundancyResult:
        """Compare a candidate's values (one per unit) with the kept ones; keep it unless
        redundant."""
        r = ranks(np.asarray(values, dtype=np.float64)[self.rows])
        m = np.isfinite(r).astype(np.float64)
        x = np.where(m > 0, r, 0.0)
        found = self._abs_rho(x, m) if self.keys else np.zeros(0)
        top = int(np.argmax(found)) if len(found) else -1
        largest = float(found[top]) if len(found) else None
        if largest is not None and largest > self.rho and self.rho < 1.0:
            return RedundancyResult(key=key, kept=False, of=self.keys[top], abs_rho=largest)
        if len(self.keys) == len(self._x):
            grow = np.zeros((max(16, len(self._x)), len(self.rows)))
            self._x, self._xx, self._m = (np.concatenate([a, grow])
                                          for a in (self._x, self._xx, self._m))
        k = len(self.keys)
        self._x[k], self._xx[k], self._m[k] = x, x * x, m
        self.keys.append(key)
        return RedundancyResult(key=key, kept=True, of=None, abs_rho=largest)


def redundancy_order(scores: Sequence[float], keys: Sequence[str]) -> list[int]:
    """The indices by score descending, then key ascending (EC-08's walk order)."""
    return sorted(range(len(keys)), key=lambda j: (-float(scores[j]), keys[j]))


def drop_redundant(values: np.ndarray, scores: np.ndarray, keys: Sequence[str], rho: float,
                   rng: np.random.Generator) -> list[RedundancyResult]:
    """EC-08 over candidates with `values` (n_candidates, n_units), in walk order."""
    values = np.asarray(values, dtype=np.float64)
    walk = RedundancyFilter(values.shape[1], rho, rng)
    return [walk.offer(keys[j], values[j]) for j in redundancy_order(scores, keys)]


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

# --- Calling a module and screening its output (EC-01 .. EC-06, EC-08) -----------------------

MAX_DIAGNOSTICS = 32


def number(v: Any) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)


def _json_value(v: Any) -> bool:
    try:
        json.dumps(v, sort_keys=True, allow_nan=False)
    except (TypeError, ValueError):
        return False
    return True


def contract_problems(cs: Any, max_candidates: int) -> list[str]:
    """EC-01, EC-02 and EC-06 of a module's output; any problem fails the run."""
    if not isinstance(cs, CandidateSet):
        return [f"EC-01: extract returned a {type(cs).__name__}, not a CandidateSet"]
    found = cs.candidates
    if len(found) > max_candidates:
        return [f"EC-01: {len(found)} candidates, more than max_candidates {max_candidates}"]
    if not all(isinstance(c, Candidate) for c in found):
        return ["EC-01: every candidate must be a Candidate"]
    problems = []
    keys = [c.canonical_key for c in found]
    bad = [k for k in keys if not (isinstance(k, str) and CANONICAL_KEY.match(k))]
    if bad:
        problems.append(f"EC-02: {bad[0]!r} is not a canonical key")
    elif len(set(keys)) != len(keys):
        problems.append("EC-02: canonical keys repeat within the set")
    for c in found:
        if not (isinstance(c.label, str) and len(c.label) <= MAX_LABEL):
            problems.append(f"EC-06: {c.canonical_key}: label must be text of at most "
                            f"{MAX_LABEL} characters")
        if not (number(c.score) and isinstance(c.support, int) and c.support >= 0
                and not isinstance(c.support, bool)):
            problems.append(f"EC-06: {c.canonical_key}: score must be finite and support a "
                            "count")
        if not (isinstance(c.artifact, Mapping) and _json_value(dict(c.artifact))):
            problems.append(f"EC-06: {c.canonical_key}: the artifact is not JSON data")
    diag = cs.diagnostics
    if not (isinstance(diag, Mapping) and len(diag) <= MAX_DIAGNOSTICS
            and all(isinstance(k, str) and len(k) <= MAX_LABEL
                    and (number(v) or isinstance(v, str) and len(v) <= MAX_DESCRIPTION)
                    for k, v in diag.items())):
        problems.append(f"EC-06: diagnostics must be at most {MAX_DIAGNOSTICS} entries of "
                        "finite numbers or short text")
    return problems


@dataclass(frozen=True)
class Dropped:
    candidate: Candidate
    reason: str                     # one of DROP_REASONS
    of: str | None = None           # REDUNDANT: the kept candidate it duplicates


def screen(cs: CandidateSet, data: DiscoveryData, kinds: frozenset
           ) -> tuple[list[Candidate], list[Dropped], np.ndarray]:
    """(valid candidates, the candidates dropped by EC-03 .. EC-05, the valid candidates' values
    (n_valid, n_units), NaN where a unit's window is shorter than the pattern) of a checked
    set; constancy is judged on the units of `data` with a value."""
    valid, dropped, rows = [], [], []
    for c in cs.candidates:
        artifact = dict(c.artifact)
        if artifact.get("kind") not in kinds or validate_artifact(artifact, data.alphabet):
            dropped.append(Dropped(c, "INVALID_ARTIFACT"))
            continue
        values = score_artifact(artifact, data.sequences, data.alphabet)
        held = values[~np.isnan(values)]
        if not len(held) or not np.isfinite(held).all():
            dropped.append(Dropped(c, "NON_FINITE"))
        elif (held == held[0]).all():
            dropped.append(Dropped(c, "CONSTANT"))
        else:
            valid.append(c)
            rows.append(values)
    return valid, dropped, np.array(rows).reshape(len(rows), len(data.unit_keys))


def drop_redundant_candidates(valid: Sequence[Candidate], values: np.ndarray, rho: float,
                              rng: np.random.Generator) -> tuple[list[Candidate], list[Dropped]]:
    """EC-08 on the screened candidates: (the kept ones in their order, the REDUNDANT ones)."""
    found = {r.key: r for r in drop_redundant(values, np.array([c.score for c in valid]),
                                              [c.canonical_key for c in valid], rho, rng)}
    return ([c for c in valid if found[c.canonical_key].kept],
            [Dropped(c, "REDUNDANT", found[c.canonical_key].of) for c in valid
             if not found[c.canonical_key].kept])


@dataclass(frozen=True)
class Limits:
    max_seconds: float
    max_candidates: int


def call(module: DiscoveryModule, data: DiscoveryData, params: Mapping[str, Any],
         rng: np.random.Generator, limits: Limits) -> CandidateSet:
    """One `extract` call, its output checked by EC-01, EC-02 and EC-06."""
    budget = Budget(max_seconds=limits.max_seconds, max_candidates=limits.max_candidates)
    try:
        cs = module.extract(data, dict(params), budget, rng)
    except BudgetExceeded:
        raise
    except Exception as err:            # noqa: BLE001 - the module's failure, reported
        raise DiscoveryError("DISCOVERY_MODULE_FAILED", [f"{type(err).__name__}: {err}"]
                             ) from None
    problems = contract_problems(cs, limits.max_candidates)
    if problems:
        raise DiscoveryError("DISCOVERY_MODULE_CONTRACT_VIOLATION", problems)
    return cs

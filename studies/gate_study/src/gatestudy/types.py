"""Immutable records of the study (SPEC section 7.2).

Conventions follow the framework: frozen dataclasses, read-only arrays, `FrozenMap` for mappings,
upper-case string enums.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .framework import FrozenMap

STAGES = ("SMOKE", "PILOT", "MAIN")
LOOPS = ("D1", "D2", "D3")
KINDS = ("ADD", "DROP", "CHALLENGE")
ROLES = ("DECISION", "ORACLE", "AA")
REGIONS = ("X", "Y", "ZONE")
STATUS_OK, STATUS_FAILED = "OK", "FAILED"
CLASSIFICATION, REGRESSION = "classification", "regression"

# Seed index streams (SPEC 4.3): decision 0-19, oracle 100-119, A/A 200-219.
SEED_OFFSET = FrozenMap({"DECISION": 0, "ORACLE": 100, "AA": 200})

# Labels the gate can give (framework labels plus NOT_EVALUATED).
RECOVERABLE = "RECOVERABLE"
ABSENT = "ABSENT_AT_ADEQUATE_POWER"
UNDERPOWERED = "UNDERPOWERED"
NOT_EVALUATED = "NOT_EVALUATED"
NON_IDENTIFIABLE = "NON_IDENTIFIABLE"


def readonly(a: Any, dtype: Any = None) -> np.ndarray:
    out = np.array(a, dtype=dtype, copy=True)
    out.setflags(write=False)
    return out


def plain(x: Any) -> Any:
    """A JSON-ready copy: mappings with sorted string keys, tuples and sets as lists (sets
    sorted), NaN as "NaN", numpy scalars as Python scalars."""
    if isinstance(x, Mapping):
        return {str(k): plain(v) for k, v in sorted(x.items(), key=lambda kv: str(kv[0]))}
    if isinstance(x, frozenset | set):
        return sorted(plain(v) for v in x)
    if isinstance(x, list | tuple):
        return [plain(v) for v in x]
    if isinstance(x, np.ndarray):
        return [plain(v) for v in x.tolist()]
    if isinstance(x, np.generic):
        return plain(x.item())
    if isinstance(x, float) and math.isnan(x):
        return "NaN"
    return x


def canonical_json(x: Any) -> str:
    return json.dumps(plain(x), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class UnitKey:
    """One (task, family, stage, replicate)."""
    task: str
    family: str
    stage: str
    replicate: int

    @property
    def cell(self) -> str:
        return f"{self.task}/{self.family}"


@dataclass(frozen=True, eq=False)
class Config:
    """A trained configuration: model family, hyperparameters (empty: the fixed settings of
    SPEC 4.2) and the components dropped from the full feature set."""
    family: str
    params: Mapping = field(default_factory=lambda: FrozenMap({}))
    dropped: frozenset = frozenset()

    def __post_init__(self) -> None:
        object.__setattr__(self, "params", FrozenMap(dict(self.params)))
        object.__setattr__(self, "dropped", frozenset(str(c) for c in self.dropped))

    @property
    def digest(self) -> str:
        """sha256 of the canonical JSON (keys sorted, NaN written "NaN")."""
        return sha256_text(canonical_json(
            {"family": self.family, "params": dict(self.params), "dropped": self.dropped}))

    def without(self, components: frozenset | set | tuple) -> Config:
        return Config(self.family, self.params, self.dropped | frozenset(components))

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Config) and self.digest == other.digest

    def __hash__(self) -> int:
        return hash(self.digest)


@dataclass(frozen=True, eq=False)
class Decision:
    """X is the richer or challenging configuration, Y the simpler or incumbent one. The true
    effect is U(Y) - U(X): positive means X is better."""
    unit: UnitKey
    loop: str
    decision_id: str
    kind: str
    x: Config
    y: Config
    incumbent: str
    component: str = ""


@dataclass(frozen=True, eq=False)
class Evidence:
    """The decision statistic on the first S seeds (SPEC 5.1). power is at delta_star and
    alpha_eff; ucb and p_ni use the arm's confidence level."""
    g: np.ndarray
    S: int
    gbar: float
    sd: float
    t: float
    p: float
    p_flip: float
    power: float
    ucb: float
    p_ni: float
    alpha_eff: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "g", readonly(self.g, dtype=np.float64))


@dataclass(frozen=True, eq=False)
class Outcome:
    """One decision under one arm."""
    decision: Decision
    arm: str
    label: str
    modifiers: frozenset
    choice: str
    seeds_read: int
    stop_reason: str
    evidence: Evidence | None
    p_adjusted: float = math.nan


@dataclass(frozen=True)
class Truth:
    """Oracle ground truth of a decision (SPEC 4.6)."""
    mu: float
    se: float
    region: str
    ambiguous: bool
    se_seed: float = math.nan
    se_audit: float = math.nan


@dataclass(frozen=True, eq=False)
class IdentResult:
    """Identifiability of the working linear design (SPEC 7.6).

    column_status    column -> NON_IDENTIFIABLE, WEAKLY_IDENTIFIED or IDENTIFIED, or ZERO_VARIANCE
                     (dropped before the analysis) or REFERENCE (the omitted level of a one-hot
                     group)
    sqrt_vif         column -> contrast SE of the column in the unit-diagonal design (sqrt VIF;
                     inf on a null direction; NaN for columns not in the design)
    component_status component -> the worst status among its analysed columns
    groups           connected components of the links, each a tuple of component names
    """
    column_status: Mapping
    sqrt_vif: Mapping
    component_status: Mapping
    groups: tuple
    null_directions: tuple

    def group_of(self, component: str) -> tuple:
        for g in self.groups:
            if component in g:
                return g
        raise KeyError(component)

    def linked(self, component: str) -> bool:
        return len(self.group_of(component)) > 1

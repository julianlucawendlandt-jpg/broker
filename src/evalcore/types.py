"""Layer 0: the immutable inputs and results of the evaluation core, and its exceptions.

Conventions follow `core.types`: frozen dataclasses with value equality (`Record`), mappings as
`FrozenMap`, arrays read-only, enumerated values upper-case strings.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, fields
from functools import cached_property
from typing import Any

import numpy as np

from core.types import FrozenMap, Record, Verdict, readonly

OVERALL = "*"                      # the scope of a comparison over all shared cases
MULTIPLICITY = ("HOLM", "NONE")


class EvalError(ValueError):
    """Base of the evaluation core's exceptions; `.problems` lists every problem found."""

    def __init__(self, problems: Sequence[str]):
        self.problems = tuple(str(p) for p in problems)
        super().__init__("; ".join(self.problems))

    def __reduce__(self) -> tuple:
        return type(self), (self.problems,)


class InvalidEvalData(EvalError):
    """An EvalData failed validation."""


class InvalidEvalSpec(EvalError):
    """An EvalSpec is invalid, or cannot be run on the data (it names a missing slice or
    version)."""


def _set(obj: Any, name: str, value: Any) -> None:
    object.__setattr__(obj, name, value)


def _digest(obj: Any) -> str:
    """sha256 of the canonical JSON of `obj` (arrays as lists)."""
    def plain(x: Any) -> Any:
        if isinstance(x, np.ndarray):
            return x.tolist()
        if isinstance(x, Mapping):
            return {str(k): plain(v) for k, v in sorted(x.items(), key=lambda kv: str(kv[0]))}
        if isinstance(x, list | tuple):
            return [plain(v) for v in x]
        if isinstance(x, float) and math.isnan(x):
            return "NaN"
        return x
    text = json.dumps(plain(obj), separators=(",", ":"), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True, eq=False)
class EvalData(Record):
    """One record per case run.

    cases          case ids, sorted and unique
    slices         slice name -> one bool per case (a case's slice membership never changes
                   between runs)
    case           per record: index into `cases`
    version        per record: the agent or workflow version that produced it
    run            per record: the pass over the case set it belongs to (a run id and repeat);
                   only used to measure flakiness and repeat consistency
    success        per record: whether the case run succeeded
    stage          per record: where it failed ("" for a success)
    versions       every version, in the order they were first run
    source         provenance (snapshot fingerprint, mapping name, ...)
    features       run feature name -> one bool per record: something that happened in that
                   case run (a step pattern), which may differ between runs of one case
    """
    cases: tuple
    slices: Mapping
    case: np.ndarray
    version: np.ndarray
    run: np.ndarray
    success: np.ndarray
    stage: np.ndarray
    versions: tuple
    source: Mapping = field(default_factory=dict)
    features: Mapping = field(default_factory=dict)

    def __post_init__(self) -> None:
        _set(self, "cases", tuple(str(c) for c in self.cases))
        _set(self, "versions", tuple(str(v) for v in self.versions))
        _set(self, "slices", FrozenMap({str(k): readonly(np.asarray(v), dtype=bool)
                                        for k, v in dict(self.slices).items()}))
        _set(self, "features", FrozenMap({str(k): readonly(np.asarray(v), dtype=bool)
                                          for k, v in dict(self.features).items()}))
        _set(self, "case", readonly(np.asarray(self.case), dtype=np.int64))
        for name in ("version", "run", "stage"):
            _set(self, name, readonly(np.asarray(getattr(self, name), dtype=str), dtype=str))
        _set(self, "success", readonly(np.asarray(self.success), dtype=bool))
        _set(self, "source", FrozenMap(dict(self.source)))
        problems = self.violations()
        if problems:
            raise InvalidEvalData(problems)

    def violations(self) -> list[str]:
        out = []
        n = len(self.case)
        if n == 0:
            out.append("no records")
        if list(self.cases) != sorted(set(self.cases)):
            out.append("cases are not sorted and unique")
        for name in ("version", "run", "success", "stage"):
            if len(getattr(self, name)) != n:
                out.append(f"{name} has {len(getattr(self, name))} entries, case {n}")
        if n and (self.case.min() < 0 or self.case.max() >= len(self.cases)):
            out.append("a record names a case index outside cases")
        for name, values in self.slices.items():
            if len(values) != len(self.cases):
                out.append(f"slice {name!r} has {len(values)} values for {len(self.cases)} cases")
        for name, values in self.features.items():
            if len(values) != n:
                out.append(f"feature {name!r} has {len(values)} values for {n} records")
        clash = sorted(set(self.slices) & set(self.features))
        if clash:
            out.append(f"names used for both a slice and a feature: {clash}")
        if len(set(self.versions)) != len(self.versions):
            out.append("versions are not unique")
        unknown = sorted(set(self.version.tolist()) - set(self.versions))
        if unknown:
            out.append(f"records name versions missing from versions: {unknown}")
        return out

    @property
    def n_records(self) -> int:
        return len(self.case)

    @cached_property
    def content_hash(self) -> str:
        doc = {"cases": self.cases, "slices": dict(self.slices), "case": self.case,
               "version": self.version, "run": self.run, "success": self.success,
               "stage": self.stage, "versions": self.versions}
        if self.features:               # without features the hash is what it always was
            doc["features"] = dict(self.features)
        return _digest(doc)


@dataclass(frozen=True, eq=False)
class EvalSpec(Record):
    """What to analyse and how.

    hypotheses     the slices to test (None: every slice of the data)
    baseline       slices every model adjusts for (a hypothesis is tested beyond them)
    versions       the versions whose slices are tested (None: every version)
    comparisons    (reference, candidate) version pairs (None: each version against the one run
                   before it)
    delta_star     the smallest drop in success rate (absolute, 0.10 = 10 points) that matters:
                   power is the chance to detect it, "ruled out" means a drop this large would
                   have been found
    multiplicity   HOLM: verdicts use Holm-adjusted p values over the tests of one family (the
                   hypotheses of one version; the scopes of one comparison); NONE: raw p values
    min_cases      fewest cases inside and outside a slice (or shared by a comparison scope)
                   for it to be evaluated
    """
    hypotheses: tuple | None = None
    baseline: tuple = ()
    versions: tuple | None = None
    comparisons: tuple | None = None
    alpha: float = 0.05
    power_target: float = 0.8
    delta_star: float = 0.10
    n_folds: int = 5
    n_perm: int = 1000
    n_boot: int = 1000
    n_sim: int = 200
    prior_sd: float = 2.5
    min_cases: int = 10
    multiplicity: str = "HOLM"
    overlap_threshold: float = 0.8
    seed: int = 0

    def __post_init__(self) -> None:
        if self.hypotheses is not None:
            _set(self, "hypotheses", tuple(str(h) for h in self.hypotheses))
        if self.versions is not None:
            _set(self, "versions", tuple(str(v) for v in self.versions))
        if self.comparisons is not None:
            _set(self, "comparisons", tuple((str(a), str(b)) for a, b in self.comparisons))
        _set(self, "baseline", tuple(str(b) for b in self.baseline))
        problems = []
        if not 0 < self.alpha < 1:
            problems.append(f"alpha: {self.alpha} not in (0, 1)")
        if not 0 < self.power_target < 1:
            problems.append(f"power_target: {self.power_target} not in (0, 1)")
        if not 0 < self.delta_star < 1:
            problems.append(f"delta_star: {self.delta_star} not in (0, 1)")
        for name, low in (("n_folds", 2), ("n_perm", 1), ("n_boot", 0), ("n_sim", 1),
                          ("min_cases", 1)):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or value < low:
                problems.append(f"{name}: {value!r} is not an integer >= {low}")
        if not self.prior_sd > 0:
            problems.append(f"prior_sd: {self.prior_sd} is not positive")
        if self.multiplicity not in MULTIPLICITY:
            problems.append(f"multiplicity: {self.multiplicity!r} not in {MULTIPLICITY}")
        if not 0 < self.overlap_threshold <= 1:
            problems.append(f"overlap_threshold: {self.overlap_threshold} not in (0, 1]")
        if len(self.baseline) > 4:
            problems.append("baseline: at most 4 slices")
        if self.comparisons is not None and any(a == b for a, b in self.comparisons):
            problems.append("comparisons: a version is compared with itself")
        if problems:
            raise InvalidEvalSpec(problems)

    @cached_property
    def content_hash(self) -> str:
        return _digest({f.name: getattr(self, f.name) for f in fields(self)})


# --- Results -----------------------------------------------------------------------------------

@dataclass(frozen=True, eq=False)
class VersionSummary(Record):
    """One version's success rate over its cases, with a case-clustered 95 % interval.

    flaky_share    among cases run at least twice: the share with mixed outcomes
    icc            share of outcome variance due to the case (1: every case always gives the
                   same outcome; 0: outcomes are pure run-to-run noise); None without a case
                   run at least twice
    stages         failure stage -> number of failed records
    """
    version: str
    n_cases: int
    n_records: int
    n_runs: int
    success_rate: float
    ci: tuple
    flaky_share: float | None
    icc: float | None
    stages: Mapping

    def __post_init__(self) -> None:
        _set(self, "ci", tuple(float(x) for x in self.ci))
        _set(self, "stages", FrozenMap(dict(self.stages)))


@dataclass(frozen=True, eq=False)
class SliceRate(Record):
    """One version's success rate inside and outside one slice (case means, case-clustered 95 %
    intervals); diff = inside - outside."""
    version: str
    slice: str
    n_in: int
    n_out: int
    rate_in: float
    ci_in: tuple
    rate_out: float
    ci_out: tuple
    diff: float
    ci_diff: tuple


@dataclass(frozen=True, eq=False)
class SliceFinding(Record):
    """Does slice `slice` explain one version's failures (beyond the baseline slices)?"""
    version: str
    slice: str
    verdict: Verdict


@dataclass(frozen=True, eq=False)
class Comparison(Record):
    """Did the success rate change from `reference` to `candidate` on the shared cases of
    `scope` (OVERALL or a slice)?"""
    reference: str
    candidate: str
    scope: str
    verdict: Verdict


@dataclass(frozen=True, eq=False)
class EvalReport(Record):
    provenance: Mapping
    summaries: tuple             # VersionSummary, in version order
    rates: tuple                 # SliceRate
    findings: tuple              # SliceFinding
    comparisons: tuple           # Comparison

    def __post_init__(self) -> None:
        _set(self, "provenance", FrozenMap(dict(self.provenance)))
        for name in ("summaries", "rates", "findings", "comparisons"):
            _set(self, name, tuple(getattr(self, name)))

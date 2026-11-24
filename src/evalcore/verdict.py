"""Layer 3: one label plus modifiers per slice finding and per comparison, with the recoverability
core's labels. Pure functions of the evidence: no fitting, no randomness.

Slice finding ("does this slice explain the version's failures?"), first match wins:
  1. not evaluated (too few cases inside or outside)      -> NOT_EVALUATED, reason
  2. the slice is a function of the baseline slices       -> NON_IDENTIFIABLE
  3. p_adjusted <= alpha and the gain interval is above 0  -> RECOVERABLE
  4. p_adjusted <= alpha otherwise                         -> UNDERPOWERED
  5. power to find a drop of delta_star >= power_target    -> ABSENT_AT_ADEQUATE_POWER
  6. otherwise                                             -> UNDERPOWERED

Comparison ("did the success rate change from reference to candidate?"):
  1. not evaluated (too few shared cases)                  -> NOT_EVALUATED, reason
  2. p_adjusted <= alpha                                   -> RECOVERABLE, with REGRESSION or
                                                              IMPROVEMENT
     (SLICE_SPECIFIC when the slice's change minus the other cases' change has an interval
     excluding 0: the change is concentrated in, or spares, this slice)
  3. power to find a drop of delta_star >= power_target    -> ABSENT_AT_ADEQUATE_POWER ("no drop
                                                              of delta_star or more")
  4. otherwise                                             -> UNDERPOWERED
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from core.types import FrozenMap, Verdict

from .types import EvalSpec


def _freeze(evidence: Mapping[str, Any]) -> FrozenMap:
    return FrozenMap({k: FrozenMap(v) if isinstance(v, Mapping) else v
                      for k, v in evidence.items() if k != "status"})


def slice_finding(evidence: Mapping[str, Any], p_adjusted: float | None,
                  spec: EvalSpec) -> Verdict:
    mods: set[str] = set()
    ev = {**evidence, "p_adjusted": p_adjusted}
    status = evidence["status"]

    def verdict(label: str, reason: str | None = None) -> Verdict:
        return Verdict(label=label, reason=reason, modifiers=frozenset(mods),
                       evidence=_freeze(ev))

    if evidence.get("overlaps"):
        mods.add("OVERLAPS_SLICE")
    if status == "NON_IDENTIFIABLE":
        return verdict("NON_IDENTIFIABLE")
    if status != "EVALUATED":
        return verdict("NOT_EVALUATED", status)
    if evidence.get("weak"):
        mods.add("WEAKLY_IDENTIFIED")
    if evidence.get("null") == "BETWEEN_CASES":
        mods.add("BETWEEN_CASES_ONLY")  # a run feature that never varies within a case
    if evidence["consistent"] == "FALSE":
        mods.add("REPEAT_INCONSISTENT")
    elif evidence["consistent"] == "NA":
        mods.add("SINGLE_RUN")
    if not evidence["ci"][0] > 0:
        mods.add("TRANSFER_IMPRECISE")
    rate_in, rate_out = evidence["rate_in"], evidence["rate_out"]
    if rate_in < rate_out:
        mods.add("FAILS_MORE")
    elif rate_in > rate_out:
        mods.add("FAILS_LESS")
    p = evidence["p"] if p_adjusted is None else p_adjusted
    if p <= spec.alpha and evidence["ci"][0] > 0:
        return verdict("RECOVERABLE")
    if p <= spec.alpha:
        return verdict("UNDERPOWERED")
    if evidence["power"] >= spec.power_target:
        return verdict("ABSENT_AT_ADEQUATE_POWER")
    return verdict("UNDERPOWERED")


def comparison(evidence: Mapping[str, Any], p_adjusted: float | None, spec: EvalSpec) -> Verdict:
    mods: set[str] = set()
    ev = {**evidence, "p_adjusted": p_adjusted}

    def verdict(label: str, reason: str | None = None) -> Verdict:
        return Verdict(label=label, reason=reason, modifiers=frozenset(mods),
                       evidence=_freeze(ev))

    if evidence["status"] != "EVALUATED":
        return verdict("NOT_EVALUATED", evidence["status"])
    low, high = evidence.get("ci_excess", (float("nan"), float("nan")))
    if high < 0 or low > 0:
        mods.add("SLICE_SPECIFIC")      # the slice changed more (or less) than the other cases
    p = evidence["p"] if p_adjusted is None else p_adjusted
    if p <= spec.alpha:
        mods.add("REGRESSION" if evidence["delta"] < 0 else "IMPROVEMENT")
        return verdict("RECOVERABLE")
    if evidence["power"] >= spec.power_target:
        return verdict("ABSENT_AT_ADEQUATE_POWER")
    return verdict("UNDERPOWERED")

"""Layer 5: combine the evidence for one hypothesis into one label plus modifiers.

Pure function of its arguments: no fitting, no randomness. Rules, first match wins:
  1. T4 or T5 did not run          -> NOT_EVALUATED, reason = the planner's skip reason
  2. structural_flag = TRUE         -> NON_IDENTIFIABLE
  3. p <= alpha and consistent TRUE -> RECOVERABLE   (consistent: every cross pair g_rw > 0)
  4. p <= alpha otherwise           -> UNDERPOWERED
  5. p > alpha and power at delta_star >= power_target -> ABSENT_AT_ADEQUATE_POWER
  6. otherwise                      -> UNDERPOWERED (with POWER_UNKNOWN if no power estimate)

With AnalysisSpec.multiplicity = HOLM (SC-47), p in rules 3-5 is the Holm-adjusted p over the
spec's hypotheses whose T5 ran (`holm`); the evidence then holds both p and p_adjusted.
Under the UNITS null the evidence also names the null's scheme (null_scheme,
informative_groups): GROUPS means only whole groups could be shuffled.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from .types import AnalysisSpec, Feature, FrozenMap, TaskOutcome, Verdict


def _ran(outcome: TaskOutcome | None) -> bool:
    return outcome is not None and outcome.status == "RAN"


def structural_flag(h: str, identifiability: TaskOutcome | None) -> str:
    """TRUE if h maps to a parameter or contrast with infinite SE in the IdentifiabilityResult,
    FALSE if finite, NA if T9 did not run (or h has no entry)."""
    if not _ran(identifiability):
        return "NA"
    se = identifiability.value.contrast_se.get(h)   # type: ignore[union-attr]
    if se is None:
        return "NA"
    return "TRUE" if math.isinf(se) else "FALSE"


def power_at_star(power: TaskOutcome | None,
                  forecast: TaskOutcome | None) -> tuple[float | None, str]:
    """(value, source): T7's power if it ran, else T6's forecast power, else (None, NONE)."""
    if _ran(power):
        return float(power.value.power), "SIMULATION"     # type: ignore[union-attr]
    if _ran(forecast) and forecast.value.power is not None:  # type: ignore[union-attr]
        return float(forecast.value.power), "FORECAST"  # type: ignore[union-attr]
    return None, "NONE"


def _shortest_run(feature: Feature | Sequence[Feature]) -> int | None:
    """The shortest interior run of constant feature value over all units and, for a bundle, all
    its component features (None if there is no interior run)."""
    if not isinstance(feature, Feature):
        runs = [r for r in (_shortest_run(f) for f in feature) if r is not None]
        return min(runs) if runs else None
    best = None
    for v in feature.values:
        v = np.asarray(v).reshape(len(v), -1)
        change = np.flatnonzero(np.any(v[1:] != v[:-1], axis=1)) + 1
        if len(change) >= 2:
            run = int(np.min(np.diff(change)))
            best = run if best is None else min(best, run)
    return best


def holm(p: Mapping[str, float]) -> dict[str, float]:
    """Holm-adjusted p-values: sorted ascending (ties by name), the i-th (from 0) becomes
    min(1, max over j <= i of (m - j) p_(j)), m = len(p)."""
    order = sorted(p, key=lambda h: (p[h], h))
    m, running, out = len(order), 0.0, {}
    for j, h in enumerate(order):
        running = max(running, min(1.0, (m - j) * float(p[h])))
        out[h] = running
    return out


def modifiers(transfer: TaskOutcome | None, dispersion: TaskOutcome | None,
              resolution: TaskOutcome | None, h: str, power_source: str,
              feature: Feature | Sequence[Feature] | None = None,
              identifiability: TaskOutcome | None = None) -> frozenset:
    """TRANSFER_INCONSISTENT: some headline pair g_rw <= 0 (transfer_consistent FALSE).
    TRANSFER_IMPRECISE: the headline interval's lower bound is <= 0 (or undefined).
    WEAKLY_IDENTIFIED: T9 ran and h's contrast is WEAKLY_IDENTIFIED (finite SE > se_max).
    MULTINOMIAL_COMPATIBLE, RESOLUTION_LIMITED, POWER_FROM_FORECAST, POWER_UNKNOWN as in the
    spec."""
    out = set()
    if _ran(transfer):
        if transfer.value.transfer_consistent == "FALSE":   # type: ignore[union-attr]
            out.add("TRANSFER_INCONSISTENT")
        if not transfer.value.ci_rw[0] > 0:                 # type: ignore[union-attr]
            out.add("TRANSFER_IMPRECISE")
    if _ran(dispersion) and dispersion.value.multinomial_compatible:     # type: ignore[union-attr]
        out.add("MULTINOMIAL_COMPATIBLE")
    if _ran(resolution) and feature is not None:
        widths = resolution.value.effective_width                       # type: ignore[union-attr]
        w_eff = widths.get(1.0) if 1.0 in widths else next(iter(widths.values()), None)
        run = _shortest_run(feature)
        if run is not None and (w_eff is None or run < w_eff):
            out.add("RESOLUTION_LIMITED")
    status = (identifiability.value.contrast_status              # type: ignore[union-attr]
              if _ran(identifiability) else {})
    if status.get(h) == "WEAKLY_IDENTIFIED":
        out.add("WEAKLY_IDENTIFIED")
    if power_source == "FORECAST":
        out.add("POWER_FROM_FORECAST")
    elif power_source == "NONE":
        out.add("POWER_UNKNOWN")
    return frozenset(out)


def decide(h: str, outcomes: Mapping[str, TaskOutcome], spec: AnalysisSpec,
           feature: Feature | Sequence[Feature] | None = None,
           p_adjusted: float | None = None) -> Verdict:
    """Verdict {label, reason, modifiers, evidence: g_rw, ci_rw, p, power, beta} for hypothesis
    h from the outcomes of T3-T9 (keyed by task) and alpha, power_target from the spec.
    `feature` (h's values; for a bundle, its component features) is needed only for
    RESOLUTION_LIMITED. `p_adjusted` (multiplicity HOLM) replaces T5's p in the rules and is
    added to the evidence."""
    get = outcomes.get
    t3, t4, t5 = get("T3"), get("T4"), get("T5")
    power, source = power_at_star(get("T7"), get("T6"))
    mods = set(modifiers(t4, t3, get("T8"), h, source, feature, get("T9")))
    evidence: dict[str, Any] = {
        "g_rw": t4.value.g_rw if _ran(t4) else None,              # type: ignore[union-attr]
        "ci_rw": t4.value.ci_rw if _ran(t4) else None,            # type: ignore[union-attr]
        "p": t5.value.p if _ran(t5) else None,                    # type: ignore[union-attr]
        "power": power, "power_source": source,
        "beta": t3.value.beta if _ran(t3) else None,              # type: ignore[union-attr]
    }
    if p_adjusted is not None:
        evidence["p_adjusted"] = float(p_adjusted)
    if _ran(t5) and t5.value.scheme != "POSITIONS":              # type: ignore[union-attr]
        # SC-47: GROUPS means the null could only shuffle whole groups (h is constant within
        # every group), so h is not separated from anything else that differs between groups
        evidence["null_scheme"] = t5.value.scheme                 # type: ignore[union-attr]
        evidence["informative_groups"] = t5.value.informative_groups  # type: ignore[union-attr]

    def verdict(label: str, reason: str | None = None) -> Verdict:
        return Verdict(label=label, reason=reason, modifiers=frozenset(mods),
                       evidence=FrozenMap(evidence))

    for o in (t4, t5):
        if not _ran(o):
            reason = o.reason if o is not None and o.status == "SKIPPED" else "UPSTREAM_FAILED"
            return verdict("NOT_EVALUATED", reason)
    if structural_flag(h, get("T9")) == "TRUE":
        return verdict("NON_IDENTIFIABLE")
    p, consistent = t5.value.p, t4.value.transfer_consistent    # type: ignore[union-attr]
    if p_adjusted is not None:
        p = p_adjusted
    if p <= spec.alpha and consistent == "TRUE":
        return verdict("RECOVERABLE")
    if p <= spec.alpha:
        return verdict("UNDERPOWERED")
    if power is not None and power >= spec.power_target:
        return verdict("ABSENT_AT_ADEQUATE_POWER")
    return verdict("UNDERPOWERED")

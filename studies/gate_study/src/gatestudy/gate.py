"""The verdict gate (SPEC 5.2, 5.3, 7.7).

Labels come from the framework's first-match rule `evalcore.verdict.comparison`; this module
only builds its evidence and adds the study's sequential stopping rule.
"""
from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

from . import stats
from .framework import EvalSpec, FrozenMap, Verdict, comparison_verdict
from .types import ABSENT, NON_IDENTIFIABLE, NOT_EVALUATED, RECOVERABLE, UNDERPOWERED, Evidence

STOP_RECOVERABLE, STOP_ABSENT, STOP_FUTILITY, STOP_MAX = "RECOVERABLE", "ABSENT", "FUTILITY", "MAX"


def evidence(g: np.ndarray, delta_star: float, alpha_eff: float,
             alpha_ci: float | None = None) -> Evidence:
    """The statistic of SPEC 5.1 on g. power is power(delta_star; S, sd, alpha_eff); ucb is at
    level alpha_ci (default alpha_eff)."""
    g = np.asarray(g, dtype=np.float64)
    a_ci = alpha_eff if alpha_ci is None else alpha_ci
    gbar, sd, t, p = stats.t_test(g)
    S = len(g)
    return Evidence(g=g, S=S, gbar=gbar, sd=sd, t=t, p=p, p_flip=stats.p_flip(g),
                    power=stats.power_t(delta_star, S, sd, alpha_eff),
                    ucb=stats.ucb(g, a_ci), p_ni=stats.p_ni(g, delta_star), alpha_eff=alpha_eff)


def _status(ev: Evidence, failed: bool) -> str:
    if failed:
        return "FIT_FAILED"
    if ev.S < 2:
        return "TOO_FEW_SEEDS"
    return "EVALUATED"


def decide(ev: Evidence, alpha_test: float, power_target: float,
           p_adjusted: float | None = None, linked: bool = False, failed: bool = False,
           use_flip: bool = False) -> Verdict:
    """The verdict on `ev`. linked: rule 0, NON_IDENTIFIABLE. failed: a fit the decision reads
    failed (SPEC 5.6), NOT_EVALUATED. use_flip: the sensitivity analysis with p_flip in place of
    the t-test p (SPEC 5.7)."""
    if linked:
        return Verdict(label=NON_IDENTIFIABLE, reason="LINKED", modifiers=frozenset(),
                       evidence=FrozenMap({"delta": ev.gbar, "p": ev.p, "power": ev.power}))
    p = ev.p_flip if use_flip else ev.p
    return comparison_verdict(
        {"status": _status(ev, failed), "delta": ev.gbar, "p": p, "power": ev.power},
        p_adjusted, EvalSpec(alpha=alpha_test, power_target=power_target))


def sequential(g20: np.ndarray, delta_star: float, alpha: float, power_target: float,
               looks: Sequence[int] = (5, 10, 15, 20), futility_power: float = 0.4,
               failed: bool = False, use_flip: bool = False
               ) -> tuple[Verdict, int, str, Evidence]:
    """VERDICT_SEQ (SPEC 5.3): looks at the given seed counts, each at alpha / len(looks).

    At each look S: p <= alpha_look gives RECOVERABLE; else power(delta_star; S) >= target gives
    ABSENT; else power(delta_star; S_max) < futility_power stops as UNDERPOWERED (FUTILITY); else
    the next look, or UNDERPOWERED (MAX) after the last. Returns (verdict, seeds_read,
    stop_reason, evidence at the stopping look)."""
    g20 = np.asarray(g20, dtype=np.float64)
    a_look = alpha / len(looks)
    s_max = looks[-1]
    if len(g20) < s_max:
        raise ValueError(f"{len(g20)} seeds for looks up to {s_max}")
    ev = evidence(g20[:looks[0]], delta_star, a_look)
    if failed:
        return decide(ev, a_look, power_target, failed=True), looks[0], STOP_MAX, ev
    for S in looks:
        ev = evidence(g20[:S], delta_star, a_look)
        v = decide(ev, a_look, power_target, use_flip=use_flip)
        if v.label == RECOVERABLE:
            return v, S, STOP_RECOVERABLE, ev
        if v.label == ABSENT:
            return v, S, STOP_ABSENT, ev
        if stats.power_t(delta_star, s_max, ev.sd, a_look) < futility_power:
            return v, S, STOP_FUTILITY, ev
    return v, s_max, STOP_MAX, ev


def choose(label: str, incumbent: str) -> str:
    """RECOVERABLE gives X, ABSENT_AT_ADEQUATE_POWER gives Y; UNDERPOWERED, NOT_EVALUATED and
    NON_IDENTIFIABLE keep the incumbent."""
    if incumbent not in ("X", "Y"):
        raise ValueError(f"incumbent {incumbent!r}")
    if label == RECOVERABLE:
        return "X"
    if label == ABSENT:
        return "Y"
    if label in (UNDERPOWERED, NOT_EVALUATED, NON_IDENTIFIABLE):
        return incumbent
    raise ValueError(f"label {label!r}")


def is_nan(x: float | None) -> bool:
    return x is None or (isinstance(x, float) and math.isnan(x))

"""A/A constructions for V1-V3 and X3 (SPEC 3, 7.8).

Every D1 configuration c of a unit (the full configuration and each full-minus-component
configuration) gives one A/A pair. For the full configuration X is its A/A stream 200-219; for
every other c, X is its oracle stream: oracle seed 100 + s scored on validation shard s. In both,
Y is the decision stream 0-19 of the same configuration on the same shards, and both streams fit
the same training rows, so the true effect is exactly 0 before the shift. Every per-example loss
of Y is shifted by k delta_star, so the true effect is k delta_star. V1 uses k = 0 with Y the
incumbent (a choice of X is a false accept); V2 uses k = 1 with X the incumbent (a choice of Y
is a wrong drop); V3 compares, per (cell, k, S), the mean forecast power at the true effect
k delta_star with the observed rate of RECOVERABLE. X3 uses the full configuration's pair only.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable

import numpy as np

from .rules import Arm, Context
from .stats import power_t
from .types import Config, Decision, Outcome, UnitKey

SHIFTS = (0.0, 0.5, 1.0, 1.5, 2.0)
V3_SEEDS = (5, 10, 20)


def stream(config: Config, full: Config) -> str:
    """The role of X in the A/A pair of `config`: the A/A stream for the full configuration,
    the oracle stream (scored on the shards) for every other D1 configuration."""
    return "AA" if config == full else "ORACLE"


def configs(full: Config, components: Iterable[str]) -> list[tuple[str, Config]]:
    """(component, configuration) of every A/A pair of a unit; component "" stands for the full
    configuration."""
    return [("", full)] + [(c, full.without({c})) for c in components]


def pairs(gains: Callable[..., tuple[np.ndarray, bool]], config: Config, full: Config,
          shift_k: float, delta_star: float) -> tuple[np.ndarray, bool]:
    """Per-seed gains of the A/A pair of `config` at shift k: X = its A/A or oracle stream,
    Y = its decision stream + k delta_star."""
    return gains(config, config, role_x=stream(config, full), role_y="DECISION",
                 shift=shift_k * delta_star)


def arm_list(s0: int, s_max: int) -> list[Arm]:
    """SIG@s0, NI@s0, VERDICT@S for S in {s0, 5, 10, 20} up to s_max, and VERDICT_SEQ."""
    sizes = sorted({s0, s_max, *[s for s in V3_SEEDS if s <= s_max]})
    tag = frozenset({"AA"})
    arms = [Arm(f"SIG@{s0}", "SIG", s0, tag), Arm(f"NI@{s0}", "NI", s0, tag)]
    arms += [Arm(f"VERDICT@{S}", "VERDICT", S, tag) for S in sizes]
    arms.append(Arm("VERDICT_SEQ", "VERDICT_SEQ", "SEQ", tag))
    return arms


def outcomes(unit: UnitKey, config: Config, component: str, g: np.ndarray, failed: bool,
             shift_k: float, ctx: Context, s0: int, s_max: int) -> list[tuple[Outcome, float]]:
    """(outcome, forecast power at the true effect k delta_star, at the arm's level and seeds)
    for every A/A arm and both incumbents, for the pair of `config` (`component` removed, or ""
    for the full configuration)."""
    out = []
    for inc in ("Y", "X"):
        d = Decision(unit=unit, loop="AA", decision_id=f"aa:{component}:{shift_k}:{inc}",
                     kind="ADD" if inc == "Y" else "DROP", x=config, y=config, incumbent=inc,
                     component=component)
        for a in arm_list(s0, s_max):
            o = a.choose(d, g, ctx, failed=failed)
            ev = o.evidence
            forecast = (power_t(shift_k * ctx.delta_star, o.seeds_read, ev.sd, ev.alpha_eff)
                        if ev is not None else float("nan"))
            out.append((o, forecast))
    return out

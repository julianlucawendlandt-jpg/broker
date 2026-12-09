"""The arms of SPEC 4.5: decision rules applied to cached evidence.

Each arm declares its seed budget and its loops, and `choose` reads only the seed prefix the arm is
entitled to. Budgets: an integer, "SBAR" (the compute-matched budget of the cell, SPEC 5.4) or
"SEQ" (VERDICT_SEQ's looks).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from . import gate
from .types import NOT_EVALUATED, Decision, Outcome

RULES = ("NAIVE", "ONE_SE", "SIG", "NI", "VERDICT", "VERDICT_SEQ")
FIXED = "FIXED"
NA = "NA"            # the label column of arms that give no verdict


@dataclass(frozen=True)
class Context:
    """What an arm needs beyond the evidence. sbar: the cell's matched budget (None until
    VERDICT_SEQ has run on the cell). use_flip: SPEC 5.7 sensitivity, p_flip in place of p."""
    delta_star: float
    alpha: float
    power_target: float
    looks: tuple
    futility_power: float
    sbar: int | None = None
    use_flip: bool = False


@dataclass(frozen=True)
class Arm:
    name: str
    rule: str
    budget: int | str
    loops: frozenset

    def seeds(self, ctx: Context) -> int:
        if self.budget == "SEQ":
            return ctx.looks[-1]
        if self.budget == "SBAR":
            if ctx.sbar is None:
                raise ValueError(f"{self.name}: the cell's matched budget is not known yet")
            return int(ctx.sbar)
        return int(self.budget)

    def choose(self, decision: Decision, g_all: np.ndarray, ctx: Context,
               failed: bool = False) -> Outcome:
        """The arm's choice for `decision` from the per-seed gains g_all (at least as many seeds
        as the arm may read; it reads only its prefix). failed: a fit the decision reads failed,
        so every arm gives NOT_EVALUATED and keeps the incumbent (SPEC 5.6)."""
        g_all = np.asarray(g_all, dtype=np.float64)
        inc = decision.incumbent
        if self.rule == "VERDICT_SEQ":
            v, read, stop, ev = gate.sequential(
                g_all[:ctx.looks[-1]], ctx.delta_star, ctx.alpha, ctx.power_target,
                ctx.looks, ctx.futility_power, failed=failed, use_flip=ctx.use_flip)
            return Outcome(decision=decision, arm=self.name, label=v.label,
                           modifiers=v.modifiers, choice=gate.choose(v.label, inc),
                           seeds_read=read, stop_reason=stop, evidence=ev)
        S = self.seeds(ctx)
        if len(g_all) < S:
            raise ValueError(f"{self.name}: {len(g_all)} seeds, needs {S}")
        ev = gate.evidence(g_all[:S], ctx.delta_star, ctx.alpha, alpha_ci=ctx.alpha)
        if failed:
            return Outcome(decision=decision, arm=self.name, label=NOT_EVALUATED,
                           modifiers=frozenset(), choice=inc, seeds_read=S, stop_reason=FIXED,
                           evidence=ev)
        if self.rule == "VERDICT":
            v = gate.decide(ev, ctx.alpha, ctx.power_target, use_flip=ctx.use_flip)
            return Outcome(decision=decision, arm=self.name, label=v.label,
                           modifiers=v.modifiers, choice=gate.choose(v.label, inc),
                           seeds_read=S, stop_reason=FIXED, evidence=ev)
        if self.rule == "NAIVE":
            x = ev.gbar > 0
        elif S < 2:
            return Outcome(decision=decision, arm=self.name, label=NOT_EVALUATED,
                           modifiers=frozenset(), choice=inc, seeds_read=S, stop_reason=FIXED,
                           evidence=ev)
        elif self.rule == "ONE_SE":
            x = ev.gbar > ev.sd / math.sqrt(S)
        elif self.rule == "SIG":
            x = (ev.p_flip if ctx.use_flip else ev.p) <= ctx.alpha
        elif self.rule == "NI":
            x = ev.ucb >= ctx.delta_star
        else:
            raise ValueError(f"rule {self.rule!r}")
        return Outcome(decision=decision, arm=self.name, label=NA, modifiers=frozenset(),
                       choice="X" if x else "Y", seeds_read=S, stop_reason=FIXED, evidence=ev)


def registry(s0: int = 5, s_max: int = 20) -> dict[str, Arm]:
    """Every arm of SPEC 4.5 for the seed budgets s0 (the small fixed budget) and s_max (all
    decision seeds). D2 arms are applied by loops.parallel with Holm (SPEC 4.4)."""
    D1, D2, D3 = frozenset({"D1"}), frozenset({"D2"}), frozenset({"D3"})
    arms = [
        Arm("NAIVE@1", "NAIVE", 1, D1 | D3),
        Arm(f"NAIVE@{s0}", "NAIVE", s0, D1 | D2),
        Arm("NAIVE@SBAR", "NAIVE", "SBAR", D1 | D3),
        Arm(f"NAIVE@{s_max}", "NAIVE", s_max, D1 | D3),
        Arm(f"ONE_SE@{s0}", "ONE_SE", s0, D1 | D2),
        Arm(f"SIG@{s0}", "SIG", s0, D1 | D2 | D3),
        Arm("SIG@SBAR", "SIG", "SBAR", D1),
        Arm(f"NI@{s0}", "NI", s0, D1 | D2),
        Arm(f"VERDICT@{s0}", "VERDICT", s0, D1),
        Arm(f"VERDICT@{s_max}", "VERDICT", s_max, D1),
        Arm("VERDICT_SEQ", "VERDICT_SEQ", "SEQ", D1 | D3),
    ]
    return {a.name: a for a in arms}


ARMS = registry()


def for_loop(arms: dict[str, Arm], loop: str) -> list[Arm]:
    return [a for a in arms.values() if loop in a.loops]

"""D2, parallel ablation (SPEC 4.4).

Each arm decides DROP for every component of the unit at once, on the first s0 seeds, and removes
everything it judged droppable. Test-based arms adjust p across the unit's tests with Holm and
compute power at alpha / m (the evalcore.run._alpha convention), m the number of evaluated tests.
VERDICT additionally forms identifiability groups and tests each group whole (X = full,
Y = full minus the group): an ABSENT group goes, any other verdict keeps it whole. VERDICT_NOID
is the same verdict on single components, without grouping.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from .. import gate
from ..framework import holm
from ..types import ABSENT, NON_IDENTIFIABLE, Config, Evidence

ARMS = ("NAIVE", "ONE_SE", "SIG", "NI", "VERDICT_NOID", "VERDICT")


def arm_names(s0: int) -> dict[str, str]:
    return {"NAIVE": f"NAIVE@{s0}", "ONE_SE": f"ONE_SE@{s0}", "SIG": f"SIG@{s0}",
            "NI": f"NI@{s0}", "VERDICT_NOID": f"VERDICT_NOID@{s0}", "VERDICT": f"VERDICT@{s0}"}


@dataclass(frozen=True, eq=False)
class Ablation:
    arm: str
    dropped: frozenset
    groups: tuple                 # VERDICT: (group, label) per tested group; others empty
    component_labels: dict        # component -> label (VERDICT arms), "NA" otherwise


def _adjusted(ps: Sequence[float]) -> list[float]:
    return holm([p if math.isfinite(p) else math.nan for p in ps])


def run(full: Config, components: Sequence[str], groups: Sequence[tuple],
        gains: Callable[[Config, Config], tuple[np.ndarray, bool]], s0: int,
        delta_star: float, alpha: float, power_target: float) -> list[Ablation]:
    """The final configuration of every D2 arm. gains(x, y): per-seed gains of X over Y and
    whether a fit they read failed."""
    def ev_of(dropped: tuple) -> tuple[Evidence, bool]:
        g, failed = gains(full, full.without(set(dropped)))
        g = np.asarray(g[:s0], dtype=np.float64)
        return gate.evidence(g, delta_star, alpha, alpha_ci=alpha), failed

    single = {c: ev_of((c,)) for c in components}
    out: list[Ablation] = []

    # Rule arms without tests.
    for name, keep in (("NAIVE", lambda e: e.gbar > 0),
                       ("ONE_SE", lambda e: e.gbar > e.sd / math.sqrt(e.S))):
        dropped = frozenset(c for c, (e, failed) in single.items() if not failed and not keep(e))
        out.append(Ablation(name, dropped, (), dict.fromkeys(components, "NA")))

    # Test-based arms on single components, Holm across the unit's tests.
    evaluated = [c for c in components if not single[c][1]]
    m = len(evaluated)
    a_eff = alpha / max(m, 1)
    p_sig = dict(zip(evaluated, _adjusted([single[c][0].p for c in evaluated]), strict=True))
    out.append(Ablation("SIG", frozenset(c for c in evaluated if not p_sig[c] <= alpha), (),
                        dict.fromkeys(components, "NA")))
    p_ni = dict(zip(evaluated, _adjusted([single[c][0].p_ni for c in evaluated]), strict=True))
    out.append(Ablation("NI", frozenset(c for c in evaluated if p_ni[c] <= alpha), (),
                        dict.fromkeys(components, "NA")))

    labels = {}
    for c in components:
        e, failed = single[c]
        e_eff = gate.evidence(e.g, delta_star, a_eff, alpha_ci=alpha)
        v = gate.decide(e_eff, alpha, power_target,
                        p_adjusted=p_sig.get(c) if not failed else None, failed=failed)
        labels[c] = v.label
    out.append(Ablation("VERDICT_NOID", frozenset(c for c in components if labels[c] == ABSENT),
                        (), labels))

    # Grouped VERDICT: one test per identifiability group.
    g_ev = []
    for grp in groups:
        e, failed = single[grp[0]] if len(grp) == 1 else ev_of(tuple(grp))
        g_ev.append((grp, e, failed))
    g_eval = [i for i, (_, _, failed) in enumerate(g_ev) if not failed]
    mg = len(g_eval)
    adj = _adjusted([g_ev[i][1].p for i in g_eval])
    p_grp = dict(zip(g_eval, adj, strict=True))
    tested, dropped, comp_labels = [], set(), {}
    for i, (grp, e, failed) in enumerate(g_ev):
        e_eff = gate.evidence(e.g, delta_star, alpha / max(mg, 1), alpha_ci=alpha)
        v = gate.decide(e_eff, alpha, power_target, p_adjusted=p_grp.get(i), failed=failed)
        tested.append((tuple(grp), v.label))
        if v.label == ABSENT:
            dropped.update(grp)
        for c in grp:
            comp_labels[c] = NON_IDENTIFIABLE if len(grp) > 1 else v.label
    out.append(Ablation("VERDICT", frozenset(dropped), tuple(tested), comp_labels))
    return out

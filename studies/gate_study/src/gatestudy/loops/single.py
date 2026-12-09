"""D1, single decisions (SPEC 4.4).

For each component j, X = the full configuration and Y = full minus j. Each pair yields two
decision records that share evidence and truth: ADD (incumbent Y: should j be added?) and DROP
(incumbent X: can j be removed?).

The arms are applied cell by cell, because the matched budget S-bar of a cell is the rounded-up
mean number of seeds VERDICT_SEQ read over the cell's D1 decisions (SPEC 5.4).
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy as np

from ..rules import Arm, Context
from ..types import NOT_EVALUATED, Config, Decision, Outcome, Truth, UnitKey, readonly


@dataclass(frozen=True, eq=False)
class Pair:
    """The cached evidence of one D1 pair: per-seed gains of X = full over Y = full - j on all
    decision seeds, whether a fit it reads failed, and the oracle truth."""
    unit: UnitKey
    component: str
    tag: str
    g: np.ndarray
    failed: bool
    truth: Truth

    def __post_init__(self) -> None:
        object.__setattr__(self, "g", readonly(self.g, dtype=np.float64))


def decisions(unit: UnitKey, full: Config, component: str) -> tuple[Decision, Decision]:
    y = full.without({component})
    return (Decision(unit=unit, loop="D1", decision_id=f"{component}:ADD", kind="ADD", x=full,
                     y=y, incumbent="Y", component=component),
            Decision(unit=unit, loop="D1", decision_id=f"{component}:DROP", kind="DROP",
                     x=full, y=y, incumbent="X", component=component))


def sbar(outcomes: Sequence[Outcome]) -> int:
    """ceil(mean seeds read by VERDICT_SEQ over the evaluated decisions)."""
    read = [o.seeds_read for o in outcomes if o.arm == "VERDICT_SEQ" and o.label != NOT_EVALUATED]
    if not read:
        raise ValueError("no evaluated VERDICT_SEQ decision in the cell")
    return math.ceil(float(np.mean(read)) - 1e-12)


def run_cell(pairs: Sequence[Pair], full_of: dict, arms: Sequence[Arm], ctx: Context
             ) -> tuple[list[tuple[Pair, Outcome]], int]:
    """Every arm on every D1 decision of one cell. full_of maps a unit to its full Config.
    Returns ((pair, outcome) rows, S-bar)."""
    rows: list[tuple[Pair, Outcome]] = []
    seq = [a for a in arms if a.budget == "SEQ"]
    fixed = [a for a in arms if a.budget not in ("SBAR", "SEQ")]
    matched = [a for a in arms if a.budget == "SBAR"]
    for p in pairs:
        for d in decisions(p.unit, full_of[p.unit], p.component):
            for a in seq + fixed:
                rows.append((p, a.choose(d, p.g, ctx, failed=p.failed)))
    s_bar = sbar([o for _, o in rows])
    ctx_m = replace(ctx, sbar=s_bar)
    for p in pairs:
        for d in decisions(p.unit, full_of[p.unit], p.component):
            for a in matched:
                rows.append((p, a.choose(d, p.g, ctx_m, failed=p.failed)))
    return rows, s_bar


def error(choice: str, region: str) -> float:
    """E1: 1 if X was chosen with mu <= 0 or Y with mu >= delta_star, 0 otherwise outside the
    zone; NaN in the zone or with unknown truth."""
    if region == "X":
        return float(choice == "Y")
    if region == "Y":
        return float(choice == "X")
    return math.nan

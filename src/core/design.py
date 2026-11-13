"""Layer 5: the cheapest experiment (replicates R, depth multiplier m) that reaches a target
power. The evaluator is injected: forecast by default, power.estimate for confirmation."""
from __future__ import annotations

from collections.abc import Callable, Mapping

from .types import Design, DesignChoice


def enumerate_designs(design_space: Mapping) -> list[Design]:
    """Every Design(R, m) of the replicate and depth-multiplier grids with R >= 2."""
    return [Design(R=int(r), m=float(m)) for r in design_space["replicates"] if r >= 2
            for m in design_space["depth_multipliers"]]


def cost(design: Design, prices: Mapping, base_reads: float) -> float:
    """R (c_lib + m c_seq): c_lib = per_library, c_seq = per_million_reads x base_reads / 1e6."""
    c_seq = prices["per_million_reads"] * base_reads / 1e6
    return design.R * (prices["per_library"] + design.m * c_seq)


def evaluate(design: Design, evaluator: Callable[[Design], float]) -> float:
    return float(evaluator(design))


def feasible(design: Design, evaluator: Callable[[Design], float], target: float) -> bool:
    return evaluate(design, evaluator) >= target


def choose(design_space: Mapping, prices: Mapping, base_reads: float,
           evaluator: Callable[[Design], float], target: float) -> DesignChoice:
    """FEASIBLE: the cheapest design reaching the target (ties: smaller R, then smaller m).
    INFEASIBLE: the most powerful design (ties: cheaper). frontier = every (design, cost,
    power) evaluated."""
    frontier = tuple((d, cost(d, prices, base_reads), evaluate(d, evaluator))
                     for d in enumerate_designs(design_space))
    if not frontier:
        raise ValueError("the design space holds no design with R >= 2")
    ok = [f for f in frontier if f[2] >= target]
    if ok:
        best, status = min(ok, key=lambda f: (f[1], f[0].R, f[0].m)), "FEASIBLE"
    else:
        best, status = min(frontier, key=lambda f: (-f[2], f[1], f[0].R)), "INFEASIBLE"
    return DesignChoice(status=status, design=best[0], cost=best[1], power=best[2],
                        frontier=frontier)

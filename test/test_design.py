"""Layer 5: core.design (DS-01 to DS-04).

Stub evaluator: power = min(1, R * n_eff(m * N0, beta) / I_target), target 1, N0 = 100,
R grid (2, 3, 4). It isolates the search from the statistics. Prices are given so that
c_seq = per_million_reads * base_reads / 1e6 with base_reads = 1e6.
"""
from __future__ import annotations

import math

import pytest

from core import design

N0 = 100
BASE_READS = 1_000_000


def _n_eff(n, beta):
    return n if math.isinf(beta) else n * (1 + beta) / (n + beta)


def _evaluator(beta, i_target):
    return lambda d: min(1.0, d.R * _n_eff(d.m * N0, beta) / i_target)


def _choose(beta, i_target, m_grid, c_seq):
    space = {"replicates": (2, 3, 4), "depth_multipliers": m_grid, "channels": ()}
    prices = {"per_library": 1000.0, "per_million_reads": c_seq, "per_channel": {}}
    return design.choose(space, prices, BASE_READS, _evaluator(beta, i_target), 1.0)


def test_ds01_cheap_sequencing_buys_depth():
    choice = _choose(math.inf, 800, (1, 2, 4, 8), 200.0)
    assert choice.status == "FEASIBLE"
    assert (choice.design.R, choice.design.m) == (2, 4)
    assert choice.cost == pytest.approx(3600, rel=1e-12)


def test_ds02_saturated_depth_buys_replicates():
    choice = _choose(50.0, 130, (1, 2, 4, 8), 2000.0)
    assert choice.status == "FEASIBLE"
    assert (choice.design.R, choice.design.m) == (4, 1)
    assert choice.cost == pytest.approx(12_000, rel=1e-12)


def test_ds03_infeasible_returns_the_most_powerful_design():
    choice = _choose(50.0, 200, (1, 2, 4), 2000.0)
    assert choice.status == "INFEASIBLE"
    assert (choice.design.R, choice.design.m) == (4, 4)
    assert choice.power == pytest.approx(4 * _n_eff(400, 50.0) / 200, rel=1e-12)   # 181.3/200


def test_ds04_cost_never_decreases_with_the_target():
    costs = [_choose(math.inf, i_target, (1, 2, 4, 8), 200.0).cost
             for i_target in range(100, 1001, 100)]
    assert all(b >= a for a, b in zip(costs, costs[1:], strict=False)), costs

import math

import numpy as np
import pytest

from gatestudy import oracle
from gatestudy.loops import parallel, select, single
from gatestudy.oracle import OracleStats
from gatestudy.rules import Context, registry
from gatestudy.types import Config, UnitKey


def test_region_boundaries():
    assert oracle.region(0.0, 0.1) == "Y"
    assert oracle.region(0.1, 0.1) == "X"
    assert oracle.region(0.05, 0.1) == "ZONE"
    assert oracle.region(-1.0, 0.1) == "Y" and oracle.region(math.nan, 0.1) == "UNKNOWN"


def test_error_definition():
    assert single.error("Y", "X") == 1.0 and single.error("X", "X") == 0.0
    assert single.error("X", "Y") == 1.0 and single.error("Y", "Y") == 0.0
    assert math.isnan(single.error("X", "ZONE"))


def test_truth_and_ambiguity():
    ox = OracleStats(u=np.array([1.0, 1.1, 0.9, 1.0]), mean_loss=np.array([1.0, 1.0, 1.0]))
    oy = OracleStats(u=np.array([1.5, 1.6, 1.4, 1.5]), mean_loss=np.array([1.5, 1.4, 1.6]))
    t = oracle.truth(ox, oy, 0.1)
    assert t.mu == pytest.approx(0.5) and t.region == "X"
    assert t.se_seed == pytest.approx(0.0) and t.se_audit == pytest.approx(
        np.std([0.5, 0.4, 0.6], ddof=1) / math.sqrt(3))
    assert oracle.ambiguous(0.15, 0.03, 0.1) and not oracle.ambiguous(0.5, 0.03, 0.1)


def test_failed_oracle_seeds_are_left_out():
    ox = OracleStats(u=np.array([1.0, math.nan, 1.0]), mean_loss=np.zeros(2))
    assert ox.U == 1.0 and ox.n_ok == 2


def ctx():
    return Context(0.1, 0.05, 0.8, (5, 10, 15, 20), 0.4)


def test_champion_challenger_regret_bookkeeping():
    unit = UnitKey("T1", "M2", "SMOKE", 0)
    cands = [Config("M2", {"learning_rate": v}) for v in (0.1, 0.2, 0.3)]
    better = {cands[1].digest}

    def gains(x, y):            # cands[1] beats everything by a wide margin, others tie
        g = 1.0 if x.digest in better else (-1.0 if y.digest in better else 0.0)
        return np.full(20, g) + np.linspace(-0.01, 0.01, 20), False

    arm = registry()["NAIVE@20"]
    sel = select.run(unit, cands, arm, ctx(), gains)
    assert sel.selected == cands[1]
    assert sel.pairs_read == 3 * 20                 # each configuration's seeds counted once
    seq = select.run(unit, cands, registry()["VERDICT_SEQ"], ctx(), gains)
    assert seq.selected == cands[1] and seq.pairs_read == 3 * 5


def test_parallel_grouped_verdict_keeps_a_linked_pair_whole():
    full = Config("M1")
    comps = ["a", "a_copy", "n"]

    def gains(x, y):
        dropped = y.dropped - x.dropped
        if dropped == {"a", "a_copy"}:
            return np.full(5, 1.0) + np.linspace(0, 0.01, 5), False   # dropping both hurts
        return np.linspace(-0.001, 0.001, 5), False                    # one alone does not

    abl = {a.arm: a for a in parallel.run(full, comps, (("a", "a_copy"), ("n",)), gains, 5,
                                          0.1, 0.05, 0.8)}
    assert abl["VERDICT_NOID"].dropped == {"a", "a_copy", "n"}       # the joint drop
    assert abl["VERDICT"].dropped == {"n"}
    assert abl["VERDICT"].component_labels["a"] == "NON_IDENTIFIABLE"

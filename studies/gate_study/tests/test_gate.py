import math

import numpy as np
import pytest

from gate_helpers import seq
from gatestudy import gate
from gatestudy.framework import derive
from gatestudy.types import ABSENT, NOT_EVALUATED, RECOVERABLE, UNDERPOWERED

LOOKS = (5, 10, 15, 20)


def test_recoverable_stop_at_first_look():
    g = np.r_[np.full(5, 1.0) + np.linspace(0, 0.01, 5), np.zeros(15)]
    v, read, stop, ev = seq(g, 0.1)
    assert (v.label, read, stop) == (RECOVERABLE, 5, gate.STOP_RECOVERABLE)
    assert ev.alpha_eff == pytest.approx(0.05 / 4)


def test_absent_stop():
    g = np.r_[np.full(5, 0.0) + np.linspace(-0.001, 0.001, 5), np.zeros(15)]
    v, read, stop, _ = seq(g, 1.0)
    assert (v.label, read, stop) == (ABSENT, 5, gate.STOP_ABSENT)


def test_futility_stop():
    g = np.r_[np.array([3.0, -3.0, 2.0, -2.5, 0.1]), np.zeros(15)]
    v, read, stop, _ = seq(g, 0.01)
    assert (v.label, read, stop) == (UNDERPOWERED, 5, gate.STOP_FUTILITY)


def test_max_stop_after_last_look():
    # Spread such that power at 20 seeds is between 0.4 and 0.8 at every look, p never small.
    gen = derive(5, "max")
    for _ in range(2000):
        g = gen.normal(0.0, 1.0, 20)
        v, read, stop, _ = seq(g, 0.95)
        if stop == gate.STOP_MAX:
            assert v.label == UNDERPOWERED and read == 20
            return
    pytest.fail("no MAX stop found")


def test_bonferroni_alpha_per_look():
    # p between alpha/4 and alpha at the first look must not stop as RECOVERABLE.
    gen = derive(5, "bonferroni")
    for _ in range(5000):
        g = gen.normal(0.5, 1.0, 20)
        ev = gate.evidence(g[:5], 0.1, 0.05 / 4)
        if 0.0125 < ev.p <= 0.05:
            _, read, stop, _ = seq(g, 0.5)
            assert not (stop == gate.STOP_RECOVERABLE and read == 5)
            return
    pytest.fail("no draw with p in (alpha/4, alpha]")


@pytest.mark.parametrize("label,incumbent,expected", [
    (RECOVERABLE, "X", "X"), (RECOVERABLE, "Y", "X"), (ABSENT, "X", "Y"), (ABSENT, "Y", "Y"),
    (UNDERPOWERED, "X", "X"), (UNDERPOWERED, "Y", "Y"), (NOT_EVALUATED, "X", "X"),
    (NOT_EVALUATED, "Y", "Y")])
def test_choose_table(label, incumbent, expected):
    assert gate.choose(label, incumbent) == expected


def test_not_evaluated_below_two_seeds_and_on_failure():
    ev = gate.evidence(np.array([1.0]), 0.1, 0.05)
    v = gate.decide(ev, 0.05, 0.8)
    assert v.label == NOT_EVALUATED and v.reason == "TOO_FEW_SEEDS"
    ev = gate.evidence(np.ones(5), 0.1, 0.05)
    assert gate.decide(ev, 0.05, 0.8, failed=True).label == NOT_EVALUATED
    assert gate.decide(ev, 0.05, 0.8, linked=True).label == "NON_IDENTIFIABLE"


def test_recoverable_is_an_improvement():
    ev = gate.evidence(np.array([1.0, 1.1, 0.9, 1.2, 1.0]), 0.1, 0.05)
    v = gate.decide(ev, 0.05, 0.8)
    assert v.label == RECOVERABLE and "IMPROVEMENT" in v.modifiers


def test_power_uses_alpha_eff():
    g = np.array([0.1, 0.3, -0.2, 0.4, 0.0])
    a = gate.evidence(g, 0.5, 0.05).power
    b = gate.evidence(g, 0.5, 0.0125).power
    assert b < a and not math.isnan(b)

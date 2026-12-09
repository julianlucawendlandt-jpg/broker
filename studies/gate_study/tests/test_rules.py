import numpy as np

from gatestudy.framework import derive
from gatestudy.rules import Context, registry
from gatestudy.types import Config, Decision, UnitKey

ARMS = registry(5, 20)
UNIT = UnitKey("T1", "M2", "SMOKE", 0)
FULL = Config("M2")


def decision(incumbent):
    return Decision(UNIT, "D1", "z01:X", "ADD" if incumbent == "Y" else "DROP", FULL,
                    FULL.without({"z01"}), incumbent, "z01")


def ctx(sbar=8):
    return Context(delta_star=0.2, alpha=0.05, power_target=0.8, looks=(5, 10, 15, 20),
                   futility_power=0.4, sbar=sbar)


def test_verdict5_equals_sig5_when_incumbent_is_y():
    gen = derive(4, "rules")
    d = decision("Y")
    for _ in range(3000):
        g = gen.normal(gen.normal(0, 0.3), abs(gen.normal(0, 0.5)) + 1e-3, 20)
        assert (ARMS["VERDICT@5"].choose(d, g, ctx()).choice
                == ARMS["SIG@5"].choose(d, g, ctx()).choice)


def test_each_arm_reads_only_its_prefix():
    gen = derive(4, "prefix")
    for name, arm in ARMS.items():
        S = arm.seeds(ctx())
        for inc in ("X", "Y"):
            for _ in range(50):
                g = gen.normal(0.05, 0.3, 20)
                h = g.copy()
                h[S:] = gen.normal(5.0, 9.0, 20 - S)      # change what the arm may not read
                a, b = arm.choose(decision(inc), g, ctx()), arm.choose(decision(inc), h, ctx())
                assert (a.choice, a.label, a.seeds_read) == (b.choice, b.label, b.seeds_read), name


def test_failed_decision_keeps_the_incumbent_for_every_arm():
    for arm in ARMS.values():
        for inc in ("X", "Y"):
            o = arm.choose(decision(inc), np.full(20, np.nan), ctx(), failed=True)
            assert o.label == "NOT_EVALUATED" and o.choice == inc

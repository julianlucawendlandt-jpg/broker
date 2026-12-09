"""G-6 and the grouping links (SPEC 7.6)."""
import math

import numpy as np
import pytest

from gatestudy import checks, identify
from gatestudy.framework import derive


@pytest.mark.parametrize("case", checks.identifiability_designs())
def test_g6_design(case):
    name, passed, detail = case
    assert passed, f"{name}: {detail}"


def _run(cols):
    names, X, comps = [], [], {}
    for comp, v in cols.items():
        names.append(comp)
        X.append(v)
        comps[comp] = (len(names) - 1,)
    return identify.analyse(np.column_stack(X), names, comps)


def test_sqrt_vif_values():
    gen = derive(6, "vif")
    n = 200_000
    a, e, c = gen.standard_normal((3, n))
    for rho, expect in ((0.95, 1 / math.sqrt(1 - 0.95 ** 2)), (0.999, 1 / math.sqrt(1 - 0.999 ** 2))):
        r = _run({"a": a, "b": rho * a + math.sqrt(1 - rho ** 2) * e, "c": c})
        assert r.sqrt_vif["b"] == pytest.approx(expect, rel=0.03)


def test_rho_095_is_not_linked():
    gen = derive(6, "095")
    a, e = gen.standard_normal((2, 5000))
    r = _run({"a": a, "b": 0.95 * a + math.sqrt(1 - 0.95 ** 2) * e})
    assert r.component_status["b"] == "IDENTIFIED" and not r.linked("b")


def test_groups_are_connected_components():
    gen = derive(6, "chain")
    a, b, c, d = gen.standard_normal((4, 3000))
    r = _run({"a": a, "a2": a.copy(), "b": b, "b2": b.copy(), "c": c, "s": a + c, "d": d})
    groups = {frozenset(g) for g in r.groups}
    assert frozenset({"a", "a2", "c", "s"}) in groups      # a = a2; s = a + c links a, c, s
    assert frozenset({"b", "b2"}) in groups
    assert frozenset({"d"}) in groups

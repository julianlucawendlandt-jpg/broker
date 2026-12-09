import math

import numpy as np
import pytest
from scipy import stats as sps

from gatestudy import stats
from gatestudy.framework import derive


def test_t_test_equals_scipy():
    gen = derive(1, "t")
    for S in (2, 5, 10, 20):
        for _ in range(20):
            g = gen.normal(0.1, 1.0, S)
            gbar, sd, t, p = stats.t_test(g)
            ref = sps.ttest_1samp(g, 0.0, alternative="greater")
            assert math.isclose(t, ref.statistic, rel_tol=1e-12)
            assert math.isclose(p, ref.pvalue, rel_tol=1e-10, abs_tol=1e-15)
            assert math.isclose(gbar, g.mean()) and math.isclose(sd, g.std(ddof=1))


def test_p_ni_at_most_alpha_exactly_when_ucb_at_most_delta_star():
    gen = derive(1, "ni")
    for _ in range(2000):
        S = int(gen.integers(2, 21))
        g = gen.normal(gen.normal(), 1.0, S)
        ds, alpha = abs(gen.normal()), 0.05
        u, p = stats.ucb(g, alpha), stats.p_ni(g, ds)
        if abs(u - ds) > 1e-9:          # away from the boundary, where rounding decides
            assert (p <= alpha) == (u <= ds)


def test_p_flip_hand_cases():
    assert stats.p_flip(np.ones(5)) == 1 / 32
    assert stats.p_flip(np.array([1.0, -1.0])) == 3 / 4          # sums 0, 2, -2, 0 >= 0
    assert stats.p_flip(np.array([2.0, 1.0])) == 1 / 4
    assert stats.p_flip(np.array([1.0, 0.0])) == 2 / 4           # the zero flips to a tie
    assert stats.p_flip(np.zeros(4)) == 1.0
    assert math.isnan(stats.p_flip(np.array([1.0])))


def test_p_flip_matches_brute_force():
    gen = derive(1, "flip")
    import itertools
    for S in (3, 6, 9):
        g = gen.normal(0.2, 1.0, S)
        signs = np.array(list(itertools.product([-1.0, 1.0], repeat=S)))
        brute = float(np.mean(signs @ g >= g.sum() - 1e-12))
        assert stats.p_flip(g) == pytest.approx(brute, abs=0)


def test_zero_spread_edge_cases():
    up, down = np.full(5, 0.3), np.full(5, -0.3)
    assert stats.t_test(up)[3] == 0.0 and stats.t_test(down)[3] == 1.0
    assert stats.power_t(0.1, 5, 0.0, 0.05) == 1.0
    assert stats.ucb(up, 0.05) == pytest.approx(0.3)
    assert stats.p_ni(up, 0.5) == 0.0 and stats.p_ni(up, 0.2) == 1.0
    assert math.isnan(stats.t_test(np.array([1.0]))[3])


def test_power_t_matches_noncentral_t():
    assert stats.power_t(0.0, 10, 1.0, 0.05) == pytest.approx(0.05, abs=1e-12)
    crit = sps.t.ppf(0.95, 9)
    assert stats.power_t(0.5, 10, 1.0, 0.05) == pytest.approx(
        1 - sps.nct.cdf(crit, 9, 0.5 * math.sqrt(10)), abs=1e-12)


def test_gains_are_mean_of_y_minus_x():
    lx = np.array([[1.0, 2.0], [3.0, 4.0]])
    ly = np.array([[2.0, 2.0], [3.0, 6.0]])
    assert stats.gains(lx, ly).tolist() == [0.5, 1.0]

import numpy as np

from gatestudy import stats
from gatestudy.framework import derive


def test_sign_flip_rejects_on_shifted_data():
    d = derive(2, "shift").normal(1.0, 1.0, 40)
    assert stats.sign_flip(d, 5000, derive(2, "f"), "two-sided") < 0.01
    assert stats.sign_flip(d, 5000, derive(2, "f"), "greater") < 0.01
    assert stats.sign_flip(d, 5000, derive(2, "f"), "less") > 0.99


def test_sign_flip_holds_alpha_on_null_data():
    gen = derive(2, "null")
    ps = [stats.sign_flip(gen.normal(0, 1, 30), 999, derive(2, "f", i)) for i in range(600)]
    rate = np.mean(np.array(ps) <= 0.05)
    assert 0.02 <= rate <= 0.08           # 0.05 +- 3.4 SE at n = 600


def test_bootstrap_is_stratified_by_task():
    blocks = np.array(["a1", "a2", "a3", "b1", "b2"])
    strata = np.array(["A", "A", "A", "B", "B"])
    gen = derive(3, "boot")
    for _ in range(50):
        idx = stats.bootstrap_indices(blocks, strata, gen)
        assert sum(strata[idx] == "A") == 3 and sum(strata[idx] == "B") == 2
    values = np.array([0.0, 0.0, 0.0, 1.0, 1.0])
    lo, hi = stats.cluster_bootstrap(values, blocks, strata, lambda v: float(v.mean()), 200,
                                     derive(3, "b"))
    assert lo == hi == 0.4                # the stratum mix is fixed, so the mean is too


def test_bootstrap_rejects_blocks_spanning_strata():
    import pytest
    with pytest.raises(ValueError):
        stats.cluster_bootstrap(np.zeros(2), np.array(["x", "x"]), np.array(["A", "B"]),
                                lambda v: 0.0, 10, derive(3, "c"))

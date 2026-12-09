import math

import numpy as np
import pytest

from gatestudy import splits
from gatestudy.framework import derive
from gatestudy.tasks import inject, realdata, synthetic


def test_var_eta_formula_and_monte_carlo():
    k = 0.3
    beta = synthetic.betas(k)
    assert synthetic.var_eta(k) == pytest.approx(np.sum(beta ** 2) + 0.25)
    gen = derive(7, "eta")
    z = gen.standard_normal((400_000, 16))
    eta = z @ beta + 0.5 * z[:, 3] * z[:, 4]
    assert eta.var() == pytest.approx(synthetic.var_eta(k), rel=0.01)


def test_t2_true_function_explains_half_the_variance():
    k = 0.3
    X, y, cols = synthetic.generate("T2", 400_000, derive(7, "t2"), k)
    eta = X @ synthetic.betas(k) + 0.5 * X[:, 3] * X[:, 4]
    r2 = 1 - np.var(y - eta) / np.var(y)
    assert r2 == pytest.approx(0.5, abs=0.01)
    assert cols[0] == "z01" and cols[-1] == "z16"


def test_t1_labels_are_binary():
    _, y, _ = synthetic.generate("T1", 1000, derive(7, "t1"), 0.3)
    assert set(np.unique(y).tolist()) <= {0, 1}


def test_copy_correlations_at_10000_rows():
    gen = derive(7, "copies")
    X = gen.standard_normal((10_000, 3))
    plan = inject.Plan(exact=1, rho=(0.999, 0.95), n_null=0, candidates=("a", "b", "c"),
                       sources=("a", "b", "c"))
    X2, cols, _, tags, src = inject.add_components(X, ("a", "b", "c"), plan, gen)
    assert cols[3:] == ("r1", "r2", "r3")
    assert np.array_equal(X2[:, 3], X2[:, 0])
    assert abs(np.corrcoef(X2[:, 4], X2[:, 1])[0, 1] - 0.999) <= 0.005
    assert abs(np.corrcoef(X2[:, 5], X2[:, 2])[0, 1] - 0.95) <= 0.005
    assert tags == {"r1": "COPY_EXACT", "r2": "COPY_0999", "r3": "COPY_095"}
    assert src == {"r1": "a", "r2": "b", "r3": "c"}


def test_permuted_nulls_are_uncorrelated_with_y():
    gen = derive(7, "nulls")
    X = gen.standard_normal((20_000, 4))
    y = X[:, 0] + X[:, 1] + 0.1 * gen.standard_normal(20_000)
    plan = inject.Plan(exact=0, rho=(), n_null=2, candidates=("a", "b", "c", "d"))
    X2, cols, _, tags, src = inject.add_components(X, ("a", "b", "c", "d"), plan, gen)
    assert cols[4:] == ("n1", "n2") and tags == {"n1": "NULL", "n2": "NULL"}
    for j in (4, 5):
        assert abs(np.corrcoef(X2[:, j], y)[0, 1]) < 4 / math.sqrt(20_000)
        source = X[:, ("a", "b", "c", "d").index(src[cols[j]])]
        assert np.array_equal(np.sort(X2[:, j]), np.sort(source))   # same marginal


def test_splits_are_disjoint_with_the_stated_sizes():
    s = splits.make(1000, (100, 20, 10, "rest"), derive(7, "split"))
    parts = [s.train, *s.shards, s.audit]
    allidx = np.concatenate(parts)
    assert len(allidx) == len(set(allidx.tolist())) == 1000
    assert len(s.train) == 100 and all(len(x) == 10 for x in s.shards) and len(s.audit) == 700
    s2 = splits.make(1000, (100, 20, 10, 50), derive(7, "split"))
    assert len(s2.audit) == 50 and s2.digest != s.digest
    with pytest.raises(ValueError):
        splits.make(100, (50, 20, 10, 10), derive(7, "split"))


def test_missing_real_data_names_the_path(tmp_path):
    with pytest.raises(realdata.DataUnavailable, match=str(tmp_path).replace("\\", "\\\\")):
        realdata.load("T4", str(tmp_path), download=False)


def test_injecting_on_selected_rows_equals_slicing_the_full_result():
    # registry.build passes the unit's rows so the full real-data matrix is never stacked; the
    # values must be those of the full injection, row for row.
    X = derive(7, "rows").standard_normal((5_000, 5))
    cols = ("a", "b", "c", "d", "e")
    plan = inject.Plan(exact=1, rho=(0.999, 0.95), n_null=2, candidates=cols)
    rows = derive(7, "pick").permutation(5_000)[:1_200]
    full = inject.add_components(X, cols, plan, derive(7, "inject"))
    part = inject.add_components(X, cols, plan, derive(7, "inject"), rows=rows)
    assert np.array_equal(part[0], full[0][rows])
    assert part[1:] == full[1:]

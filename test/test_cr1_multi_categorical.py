"""Core change request CR-1: MULTI_CATEGORICAL features (CR1-01 to CR1-05).

A per-position feature with several active levels per row, stored as an L x m index array.
See docs/SPEC_CHANGES.md, SC-07.
"""
from __future__ import annotations

import numpy as np
import pytest

import inputs
from core import binning, folds, models, nulls, simulate
from core import types as t
from core.models.utils import design

U1 = [[0, 5], [1, -1], [-1, -1], [2, 2]]
U2 = [[-1, -1], [-1, -1], [3, -1], [4, 0]]


def _tiny_multi():
    fields = inputs.tiny_fields(("R1", "R2"))
    fields["hypotheses"] = {**fields["hypotheses"],
                            "mc": t.Feature(kind="MULTI_CATEGORICAL", levels=6, values=[U1, U2])}
    return t.ReplicatedCounts(**fields)


def test_cr1_01_design_matrix_rows():
    ds = _tiny_multi()
    X = models.design_matrix(ds, ["u1"], [], ["mc"]).X.toarray()
    assert X.shape == (4, 6)
    np.testing.assert_array_equal(X[0], [1, 0, 0, 0, 0, 1])
    np.testing.assert_array_equal(X[1], [0, 1, 0, 0, 0, 0])
    np.testing.assert_array_equal(X[2], [0, 0, 0, 0, 0, 0])
    np.testing.assert_array_equal(X[3], [0, 0, 2, 0, 0, 0])     # a repeated level adds up


def _random_multi(ds, levels, m, seed):
    gen = np.random.default_rng(seed)
    per_unit = [gen.integers(-1, levels, size=(u.length, m)) for u in ds.units]
    dense = []
    for v in per_unit:
        d = np.zeros((len(v), levels))
        for row, entries in enumerate(v):
            for level in entries[entries >= 0]:
                d[row, level] += 1.0
        dense.append(d)
    return (t.Feature(kind="MULTI_CATEGORICAL", levels=levels, values=per_unit),
            t.Feature(kind="CONTINUOUS", values=dense, k=levels))


def _with_hypotheses(ds, extra):
    return t.ReplicatedCounts(replicates=ds.replicates, units=ds.units, counts=ds.counts,
                              channels=ds.channels, covariates=ds.covariates, strata=ds.strata,
                              hypotheses={**ds.hypotheses, **extra}, provenance=ds.provenance)


def test_cr1_02_glm_matches_the_dense_equivalent():
    ds, _ = inputs.synthetic(N=100, U=50, seed=2)
    multi, dense = _random_multi(ds, levels=12, m=3, seed=7)
    ds = _with_hypotheses(ds, {"mc": multi, "dense": dense})
    view = folds.make_view(ds, "R1", [u.id for u in ds.units], binning.bin_map(ds.units, 1),
                           "main")
    a = models.GLM(["pos"], ["mc"]).fit(view)
    b = models.GLM(["pos"], ["dense"]).fit(view)
    np.testing.assert_allclose(a.beta, b.beta, rtol=0, atol=1e-8)


def test_cr1_03_values_are_stored_as_indices():
    ds = _tiny_multi()
    for v in ds.hypotheses["mc"].values:
        assert v.dtype.kind == "i" and v.shape == (4, 2)
    # No L x levels array is built on construction: a feature with 10^12 levels validates
    # (as a dense array it would need terabytes).
    huge = t.Feature(kind="MULTI_CATEGORICAL", levels=10**12, values=[U1, U2])
    assert huge.n_columns == 10**12
    t.ReplicatedCounts(**{**inputs.tiny_fields(("R1", "R2")), "hypotheses": {"huge": huge}})


def test_cr1_03b_invalid_values_are_listed():
    bad = {"range": t.Feature(kind="MULTI_CATEGORICAL", levels=6, values=[[[0, 6]] * 4, U2]),
           "shape": t.Feature(kind="MULTI_CATEGORICAL", levels=6, values=[[0, 1, 2, 3], U2])}
    with pytest.raises(t.InvalidDataset) as err:
        t.ReplicatedCounts(**{**inputs.tiny_fields(("R1", "R2")), "hypotheses": bad})
    text = " ".join(err.value.violations)
    assert "range" in text and "shape" in text


def test_cr1_04_permutation_moves_whole_rows():
    ds = _tiny_multi()
    groups = nulls.permutation_groups(ds, "zone")
    feature = ds.hypotheses["mc"]
    for j in range(5):
        permuted = nulls.permute_feature(feature, groups, seed=3, j=j)
        assert permuted.kind == "MULTI_CATEGORICAL" and permuted.levels == 6
        for v, w, unit_groups in zip(feature.values, permuted.values, groups, strict=True):
            for g in unit_groups:
                assert sorted(map(tuple, v[g])) == sorted(map(tuple, w[g]))


def test_cr1_05_sparse_gram_equals_pair_gram(monkeypatch):
    # Added (SC-07): above PAIR_LIMIT pairs the information uses sparse products; the matrix
    # must be the same.
    ds, _ = inputs.synthetic(N=50, U=20, seed=4)
    multi, _ = _random_multi(ds, levels=12, m=4, seed=1)
    ds = _with_hypotheses(ds, {"mc": multi})
    X = models.design_matrix(ds, [u.id for u in ds.units], ["pos"], ["mc"]).X
    w = np.random.default_rng(0).random(X.shape[0])
    pairs = design._RowPattern(X).weighted_gram(w)
    monkeypatch.setattr(design, "PAIR_LIMIT", 0)
    pattern = design._RowPattern(X)
    assert pattern.sparse_gram
    np.testing.assert_allclose(pattern.weighted_gram(w), pairs, rtol=1e-12, atol=1e-12)


def test_cr1_06_planted_effect_sums_over_active_levels():
    ds = _tiny_multi()
    coef = np.array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
    eta = simulate.planted_eta({"u1": np.zeros(4), "u2": np.zeros(4)}, ds, [("mc", coef)])
    np.testing.assert_allclose(eta["u1"], [1 + 6, 2, 0, 3 + 3])
    np.testing.assert_allclose(eta["u2"], [0, 0, 4, 5 + 1])

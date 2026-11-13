"""Layer 2: core.models (MO-01 to MO-11)."""
from __future__ import annotations

import math

import numpy as np
import pytest
from scipy import sparse

import inputs
from core import binning, folds, models
from core import types as t
from inputs import LN2, LN3

WALD_Z = 1.959963984540054


def _view(ds, replicate, w=1, units=None):
    ids = list(units) if units is not None else [u.id for u in ds.units]
    return folds.make_view(ds, replicate, ids, binning.bin_map(ds.units, w), "main")


def _dense(X):
    return X.toarray() if sparse.issparse(X) else np.asarray(X)


def test_mo01_design_matrix_of_tiny():
    dm = models.design_matrix(inputs.tiny(), ["u1", "u2"], ["pos"], ["h1"])
    X = _dense(dm.X)
    assert X.shape == (8, 5)
    assert dm.blocks["pos"] == slice(0, 4)
    assert dm.blocks["h1"] == slice(4, 5)
    np.testing.assert_array_equal(X[2], [0, 0, 1, 0, 1])          # row (u1, i = 2)
    np.testing.assert_array_equal(dm.seg, [0, 0, 0, 0, 1, 1, 1, 1])
    np.testing.assert_array_equal(dm.pos, [0, 1, 2, 3, 0, 1, 2, 3])


def test_mo02_override_replaces_the_feature():
    override = t.Feature(kind="BINARY", values=[[1, 0, 0, 0], [1, 0, 0, 0]])
    dm = models.design_matrix(inputs.tiny(), ["u1", "u2"], ["pos"], ["h1"], {"h1": override})
    np.testing.assert_array_equal(_dense(dm.X)[:, 4], [1, 0, 0, 0, 1, 0, 0, 0])


def test_mo03_conditional_logp_ignores_per_unit_constants():
    X = sparse.identity(8, format="csr")
    beta = np.concatenate([np.log(inputs.RAMP) + 3.0, np.log(inputs.RAMP) - 7.5])
    logq = models.conditional_logp(X, beta, np.repeat([0, 1], 4), 2)
    np.testing.assert_allclose(logq, np.tile(np.log(inputs.RAMP), 2), rtol=0, atol=1e-12)


@pytest.mark.parametrize(("w", "q", "expected"), [
    (1, inputs.RAMP, (-14 * LN2, -15 * LN2)),
    (1, inputs.UNIFORM, (-16 * LN2, -12 * LN2)),
    (2, inputs.RAMP, (6 * LN3 - 16 * LN2, 2 * LN3 - 12 * LN2)),
    (2, inputs.UNIFORM, (-8 * LN2, -6 * LN2)),
])
def test_mo04_fixed_models_score_tiny_r2(w, q, expected):
    ds = inputs.tiny()
    view = _view(ds, "R2", w)
    ll, n = models.Fixed(q).fit(view).logprob(view)
    np.testing.assert_allclose([ll["u1"], ll["u2"]], expected, rtol=1e-10, atol=1e-12)
    assert (n["u1"], n["u2"]) == (8, 6)


def test_mo05_newton_solves_a_quadratic_in_one_step():
    def objective(beta):
        return 0.5 * float((beta[0] - 3.0) ** 2), np.array([beta[0] - 3.0]), np.array([[1.0]])

    beta, _ = models.newton_solve(objective, np.array([0.0]), tol=1e-12, max_iter=1)
    np.testing.assert_allclose(beta, [3.0], rtol=0, atol=1e-12)
    beta, info = models.newton_solve(objective, np.array([0.0]), tol=1e-12, max_iter=50)
    np.testing.assert_allclose(beta, [3.0], rtol=0, atol=1e-12)
    assert info["converged"]


def test_mo05b_newton_reports_failures():
    # Added (docs/SPEC_CHANGES.md, SC-28): a failed solve is reported, never called converged.
    def nan_objective(beta):
        return math.nan, np.array([1.0]), np.array([[1.0]])

    def wrong_curvature(beta):         # the "information" points uphill
        return 0.5 * float(beta[0] ** 2), np.array([beta[0]]), np.array([[-1.0]])

    def kinked(beta):                  # |b| with a quadratic model: steps overshoot forever
        return abs(float(beta[0])) + 1.0, np.array([np.sign(beta[0])]), np.array([[1e-12]])

    for objective, reason in ((nan_objective, "non-finite objective"),
                              (wrong_curvature, "not a descent direction (information not "
                                                "positive definite)"),
                              (kinked, "line search failed")):
        _, info = models.newton_solve(objective, np.array([1.0]))
        assert not info["converged"]
        assert info["reason"] == reason
    _, info = models.newton_solve(     # curvature overstated 10x: steps cover 1/10 of the way
        lambda b: (0.5 * float((b[0] - 100) ** 2), np.array([b[0] - 100]), np.array([[10.0]])),
        np.array([0.0]), max_iter=3)
    assert not info["converged"] and info["reason"] == "max_iter reached"


@pytest.mark.parametrize("scale", [1, 3])
def test_mo06_glm_recovers_the_pooled_share(scale):
    fields = inputs.tiny_fields(("R1", "R2"))
    fields["counts"] = {k: [[scale * y for y in c] for c in v] for k, v in fields["counts"].items()}
    ds = t.ReplicatedCounts(**fields)
    fit = models.GLM(["pos"], [], prior_sd=1e6).fit(_view(ds, "R1"))
    q = fit.position_probs(ds, ["u1", "u2"])
    for u in ("u1", "u2"):
        np.testing.assert_allclose(q[u], np.array([5, 3, 2, 6]) / 16, rtol=0, atol=1e-6)


def test_mo07_zero_hypothesis_coefficient_reduces_to_the_baseline():
    ds, _ = inputs.synthetic(U=50, R=1, seed=7)
    ids = [u.id for u in ds.units]
    full = models.GLM(["pos"], ["pause"], prior_sd=1.0).fit(_view(ds, "R1"))
    estimates, _ = full.params
    dm_full = models.design_matrix(ds, ids, ["pos"], ["pause"])
    dm_base = models.design_matrix(ds, ids, ["pos"], [])
    zeroed = np.array(estimates, dtype=float)
    zeroed[dm_full.blocks["pause"]] = 0.0
    a = models.conditional_logp(dm_full.X, zeroed, dm_full.seg, len(ids))
    b = models.conditional_logp(dm_base.X, zeroed[dm_full.blocks["pos"]], dm_base.seg, len(ids))
    np.testing.assert_allclose(np.exp(a), np.exp(b), rtol=0, atol=1e-12)


def test_mo08_fisher_information_matches_the_forecast():
    info = models.fisher_information(sparse.csr_matrix(np.array([[1.0], [0], [0], [0]])),
                                     inputs.UNIFORM, np.zeros(4, dtype=int), np.arange(4),
                                     np.array([100]))
    np.testing.assert_allclose(np.asarray(info), [[18.75]], rtol=1e-12)


def test_mo09_missing_feature():
    ds, _ = inputs.synthetic(U=20, R=1, seed=9)
    fit = models.GLM(["pos"], ["pause"]).fit(_view(ds, "R1"))
    fields = inputs.tiny_fields()
    fields["covariates"] = {"pos": t.Feature(kind="CATEGORICAL", levels=120,
                                             values=[[0, 1, 2, 3], [0, 1, 2, 3]])}
    without_pause = t.ReplicatedCounts(**fields)
    with pytest.raises(t.MissingFeature):
        fit.position_probs(without_pause, ["u1", "u2"])


def test_mo10_fit_cache_hits_and_misses():
    ds = inputs.tiny()
    view = _view(ds, "R1")
    cache = models.FitCache()
    model = models.GLM(["pos"], ["h1"])
    first = cache.get_or_fit(model, view)
    second = cache.get_or_fit(model, view)
    assert (cache.misses, cache.hits) == (1, 1)
    assert second is first
    override = t.Feature(kind="BINARY", values=[[1, 0, 0, 0], [1, 0, 0, 0]])
    cache.get_or_fit(model.with_overrides({"h1": override}), view)
    assert (cache.misses, cache.hits) == (2, 1)


@pytest.mark.slow
def test_mo11_wald_interval_covers_the_planted_effect():
    covered = 0
    for seed in range(200):
        ds, _ = inputs.synthetic(delta=0.5, N=200, U=500, R=1, seed=seed)
        fit = models.GLM(["pos"], ["pause"], prior_sd=10.0).fit(_view(ds, "R1"))
        estimates, covariance = fit.params
        j = models.design_matrix(ds, [u.id for u in ds.units[:1]], ["pos"], ["pause"]) \
            .blocks["pause"].start
        se = math.sqrt(float(np.asarray(covariance)[j, j]))
        covered += abs(float(estimates[j]) - 0.5) <= WALD_Z * se
    assert covered >= 176, f"covered 0.5 in {covered} of 200 seeds"

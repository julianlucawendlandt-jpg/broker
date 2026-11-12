"""Layer 2: core.simulate (S-01 to S-05)."""
from __future__ import annotations

import math

import numpy as np
import pytest

import checks
import inputs
from core import simulate
from core import types as t


def _template(U=50):
    ds, _ = inputs.synthetic(U=U, seed=11)
    return ds


def _eta0(ds):
    return {u.id: inputs.eta0(u.length) for u in ds.units}


def test_s01_output_is_a_valid_synthetic_dataset():
    template = _template()
    out = simulate.simulate(template, _eta0(template), [("pause", 0.5)], 50.0,
                            t.Design(R=3, N=200), seed=1)
    assert isinstance(out, t.ReplicatedCounts)
    assert [r.id for r in out.replicates] == ["R1", "R2", "R3"]
    assert all(r.kind == "INDEPENDENT" for r in out.replicates)
    assert out.n_independent == 3
    assert [(u.id, u.group, u.length, u.anchor) for u in out.units] == \
        [(u.id, u.group, u.length, u.anchor) for u in template.units]
    for field in ("covariates", "hypotheses"):
        got, want = getattr(out, field), getattr(template, field)
        assert set(got) == set(want)
        for name in want:
            assert got[name].kind == want[name].kind
            for a, b in zip(got[name].values, want[name].values, strict=True):
                np.testing.assert_array_equal(a, b)
    assert set(out.strata) == set(template.strata)
    for name in template.strata:
        for a, b in zip(out.strata[name], template.strata[name], strict=True):
            np.testing.assert_array_equal(a, b)
    assert out.provenance["synthetic"] is True
    assert "truth" in out.provenance


def test_s02_planted_profile():
    template = _template()
    eta0 = _eta0(template)
    planted = simulate.profile(simulate.planted_eta(eta0, template, [("pause", 0.5)]))
    plain = simulate.profile(simulate.planted_eta(eta0, template, []))
    for k, u in enumerate(template.units):
        x = np.asarray(template.hypotheses["pause"].values[k], dtype=float)
        np.testing.assert_allclose(planted[u.id], inputs.softmax(eta0[u.id] + 0.5 * x),
                                   rtol=0, atol=1e-12)
        np.testing.assert_allclose(plain[u.id], inputs.softmax(eta0[u.id]), rtol=0, atol=1e-12)


def test_s03_categorical_plant():
    cat = t.Feature(kind="CATEGORICAL", levels=3, values=[[0, 1, 2, -1], [2, -1, 0, 1]])
    template = inputs.tiny(hypotheses={"cat": cat})
    eta0 = {"u1": np.zeros(4), "u2": np.zeros(4)}
    eta = simulate.planted_eta(eta0, template, [("cat", np.array([0.0, 1.0, -1.0]))])
    np.testing.assert_array_equal(eta["u1"], [0.0, 1.0, -1.0, 0.0])
    np.testing.assert_array_equal(eta["u2"], [-1.0, 0.0, 0.0, 1.0])


def test_s04_fixed_depth_and_stable_replicate_streams():
    template = _template()
    depths = simulate.draw_depths(template, t.Design(R=2, N=200), seed=4)
    assert all(n == 200 for per_unit in depths.values() for n in per_unit.values())
    two = simulate.simulate(template, _eta0(template), [], 50.0, t.Design(R=2, N=200), seed=4)
    three = simulate.simulate(template, _eta0(template), [], 50.0, t.Design(R=3, N=200), seed=4)
    for rep in ("R1", "R2"):
        for a, b in zip(inputs.counts_of(two, rep), inputs.counts_of(three, rep), strict=True):
            np.testing.assert_array_equal(a, b)


def _last_count_draws(beta, M=20_000):
    """One unit, p = (0.1, 0.2, 0.3, 0.4), N = 50, M draws (M identical units, one each)."""
    units = [t.Unit(id=f"u{k:05d}", group="g0", length=4, anchor=0) for k in range(M)]
    template = t.ReplicatedCounts(
        replicates=[t.Replicate(id="R1", kind="INDEPENDENT", parent=None)], units=units,
        channels=["main"], counts={("R1", "main"): [np.ones(4, dtype=np.int64)] * M},
        covariates={}, strata={}, hypotheses={}, mechanistic={},
        provenance={"source": "test:S-05"})
    p = np.array([0.1, 0.2, 0.3, 0.4])
    out = simulate.simulate(template, {u.id: np.log(p) for u in units}, [], beta,
                            t.Design(R=1, N=50), seed=5)
    return np.array([c[3] for c in inputs.counts_of(out, "R1")])


@pytest.mark.slow
@pytest.mark.parametrize(("beta", "pmf"), [(math.inf, checks.binomial_pmf(50, 0.4)),
                                           (5.0, checks.beta_binomial_pmf(50, 2.0, 3.0))])
def test_s05_marginal_of_the_last_count(beta, pmf):
    assert checks.gof_pvalue(_last_count_draws(beta), pmf) >= checks.MIN_P

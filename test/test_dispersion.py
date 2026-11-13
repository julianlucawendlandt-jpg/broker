"""Layer 2: core.dispersion (D-01 to D-05)."""
from __future__ import annotations

import math

import pytest

import inputs
from core import binning, dispersion
from core import types as t


def _bm(ds, w=1):
    return binning.bin_map(ds.units, w)


# The moment statistic replaced the spec's (D, E0, K0) (docs/SPEC_CHANGES.md, SC-05).
@pytest.mark.parametrize(("unit", "S", "Q", "n2"), [(0, 1 / 8, 5 / 16, 8), (1, 1 / 4, 1 / 4, 6)])
def test_d01_pair_statistic_of_tiny(unit, S, Q, n2):
    ds = inputs.tiny()
    r1, r2 = inputs.counts_of(ds, "R1"), inputs.counts_of(ds, "R2")
    s = dispersion.pair_statistic(r1[unit], r2[unit])
    assert math.isclose(s.S, S, rel_tol=1e-12)
    assert math.isclose(s.Q, Q, rel_tol=1e-12)
    assert (s.n1, s.n2) == (8, n2)


def test_d02_collect_pairs():
    ds = inputs.tiny()
    assert len(dispersion.collect_pairs(ds, _bm(ds), 1)) == 2
    assert len(dispersion.collect_pairs(ds, _bm(ds), 7)) == 1
    three = inputs.with_replicate(ds, "R3", [[2, 2, 1, 3], [1, 3, 2, 2]])
    pairs = dispersion.collect_pairs(three, _bm(three), 1)
    assert len(pairs) == 6
    for unit in ("u1", "u2"):
        assert {frozenset((p.replicate_a, p.replicate_b)) for p in pairs if p.unit == unit} == \
            {frozenset(("R1", "R2")), frozenset(("R1", "R3")), frozenset(("R2", "R3"))}


def test_d03_identical_replicates_are_multinomial_compatible():
    ds = inputs.tiny()
    copy = inputs.with_replicate(ds, "R2", inputs.counts_of(ds, "R1"))
    assert dispersion.observed_ratio(dispersion.collect_pairs(copy, _bm(copy), 1)) == 0.0
    est = dispersion.estimate(copy, _bm(copy), 1, n_boot=50, seed=0)
    assert est.beta == math.inf
    assert est.multinomial_compatible


def test_d04_pseudo_and_too_few_replicates():
    ds = inputs.tiny()
    with pytest.raises(t.PseudoReplicate):
        dispersion.collect_pairs(ds, _bm(ds), 1, replicates=("R1", "R1a"))
    only_r1 = inputs.tiny(replicates=("R1",))
    with pytest.raises(t.TooFewReplicates):
        dispersion.collect_pairs(only_r1, _bm(only_r1), 1)


@pytest.mark.slow
def test_d05_ci_covers_beta_and_flags_multinomial_data():
    covered = compatible = 0
    for seed in range(50):
        ds, _ = inputs.synthetic(delta=0.0, N=200, U=2000, R=2, beta=50.0, seed=seed)
        est = dispersion.estimate(ds, _bm(ds), 1, n_boot=200, seed=seed)
        covered += est.ci[0] <= 50.0 <= est.ci[1]
        ds, _ = inputs.synthetic(delta=0.0, N=200, U=2000, R=2, beta=math.inf, seed=seed)
        compatible += dispersion.estimate(ds, _bm(ds), 1, n_boot=200, seed=seed)             .multinomial_compatible
    assert covered >= 40, f"ci contains 50 in {covered} of 50 seeds"
    assert compatible >= 40, f"multinomial_compatible in {compatible} of 50 seeds"


def test_d06_model_ratio_and_closed_form():
    ds, _ = inputs.synthetic(delta=0.0, N=50, U=200, R=2, beta=20.0, seed=3)
    pairs = dispersion.collect_pairs(ds, _bm(ds), 1)
    assert dispersion.model_ratio(math.inf, pairs) == 1.0
    assert dispersion.model_ratio(10.0, pairs) > dispersion.model_ratio(100.0, pairs) > 1.0
    beta = dispersion.solve_beta(pairs)
    assert math.isclose(dispersion.model_ratio(beta, pairs), dispersion.observed_ratio(pairs),
                        rel_tol=1e-10)

"""Phase 2: identifiability, folds, Shapley and the stratified nulls."""
from __future__ import annotations

import math

import numpy as np
import pytest

from phase2_attribution import blocks, folds, glm, nulls, shapley
from vcclib.seeds import SeedPath


def test_collinear_features_land_in_one_block(rng) -> None:
    base = rng.normal(size=(100, 1))
    values = np.hstack([base, base * 2 + rng.normal(scale=0.01, size=(100, 1)),
                        rng.normal(size=(100, 1))])
    check = blocks.analyse("test", ["a", "a_copy", "independent"], values)
    grouped = {frozenset(b.members) for b in check.blocks}
    assert frozenset({"a", "a_copy"}) in grouped
    assert frozenset({"independent"}) in grouped


def test_a_feature_with_no_variance_is_dropped_and_recorded(rng) -> None:
    """One cell line means cell-type features have no variance, which must be visible."""
    values = np.hstack([rng.normal(size=(50, 1)), np.ones((50, 1))])
    check = blocks.analyse("test", ["varies", "cell_line"], values)
    assert "cell_line" in check.dropped
    assert "no variance" in check.dropped["cell_line"]


def test_d_eff_decides_what_may_be_reported(rng) -> None:
    independent = blocks.analyse("wide", [f"f{i}" for i in range(20)],
                                 rng.normal(size=(500, 20)))
    assert independent.d_eff > blocks.MIN_INTERPRETABLE_DEFF
    assert independent.coefficients_interpretable
    base = rng.normal(size=(500, 1))
    collinear = blocks.analyse("narrow", [f"f{i}" for i in range(20)],
                               base + rng.normal(scale=0.01, size=(500, 20)))
    assert collinear.d_eff < blocks.MIN_INTERPRETABLE_DEFF
    assert not collinear.coefficients_interpretable


def test_folds_never_split_a_perturbation_or_a_cluster() -> None:
    names = [f"p{i}" for i in range(20)]
    clusters = {n: ("pair" if n in {"p0", "p1", "p2"} else n) for n in names}
    assignment = folds.build(names, dict.fromkeys(names, 1.0), clusters, 5)
    assert len({assignment.fold_of[n] for n in ("p0", "p1", "p2")}) == 1
    assert sorted(set(assignment.fold_of.values())) == [0, 1, 2, 3, 4]


def test_folds_are_balanced() -> None:
    names = [f"p{i}" for i in range(100)]
    assignment = folds.build(names, dict.fromkeys(names, 1.0), {n: n for n in names}, 5)
    sizes = np.bincount(list(assignment.fold_of.values()), minlength=5)
    assert sizes.max() - sizes.min() <= 1


def test_frozen_folds_refuse_to_be_quietly_regenerated(tmp_path) -> None:
    """Regenerating folds between runs makes two attributions incomparable."""
    names = [f"p{i}" for i in range(20)]
    first = folds.build(names, dict.fromkeys(names, 1.0), {n: n for n in names}, 5)
    folds.load_or_freeze(tmp_path / "folds.json", first)
    assert folds.load_or_freeze(tmp_path / "folds.json", first).digest == first.digest
    different = folds.build(names, dict.fromkeys(names, 1.0), {n: n for n in names}, 4)
    with pytest.raises(Exception, match="frozen once"):
        folds.load_or_freeze(tmp_path / "folds.json", different)


def test_coexpression_clusters_group_perturbations_with_the_same_effect(rng) -> None:
    shared = rng.normal(size=50)
    effects = np.vstack([shared, shared * 1.5 + rng.normal(scale=0.01, size=50),
                         rng.normal(size=50)])
    clusters = folds.coexpression_clusters(["a", "b", "c"], effects)
    assert clusters["a"] == clusters["b"]
    assert clusters["c"] != clusters["a"]


def test_shapley_values_are_exact_and_sum_to_the_total() -> None:
    """A value function whose Shapley values are known: additive weights plus one interaction."""
    weights = {"a": 3.0, "b": 2.0, "c": 1.0}

    def value(subset: frozenset[str]) -> float:
        return sum(weights[x] for x in subset) + (2.0 if {"a", "b"} <= subset else 0.0)

    result = {a.block: a.value for a in shapley.exhaustive(list(weights), value)}
    assert result == pytest.approx({"a": 4.0, "b": 3.0, "c": 1.0})
    assert sum(result.values()) == pytest.approx(value(frozenset(weights)))


def test_shapley_is_order_independent() -> None:
    """The property the spec requires: no ordering of the blocks decides the answer."""
    def value(subset: frozenset[str]) -> float:
        return float(len(subset) ** 2)

    forward = {a.block: a.value for a in shapley.exhaustive(["x", "y", "z"], value)}
    backward = {a.block: a.value for a in shapley.exhaustive(["z", "y", "x"], value)}
    assert forward == pytest.approx(backward)


def test_monte_carlo_shapley_converges_on_the_exact_value() -> None:
    weights = {k: float(i) for i, k in enumerate("abcde", start=1)}

    def value(subset: frozenset[str]) -> float:
        return sum(weights[x] for x in subset)

    sampled = {a.block: a for a in shapley.monte_carlo(
        list(weights), value, SeedPath.root(1).then(phase="t"), 300)}
    for name, weight in weights.items():
        assert sampled[name].value == pytest.approx(weight, abs=1e-9)


def test_shares_are_withheld_when_the_features_make_prediction_worse() -> None:
    """A negative total must not be divided into shares that rank blocks by the harm they did."""
    def value(subset: frozenset[str]) -> float:
        return -float(len(subset))

    for item in shapley.exhaustive(["a", "b"], value):
        assert math.isnan(item.share)


def test_permutation_stays_inside_its_stratum(rng) -> None:
    values = np.arange(60, dtype=float).reshape(-1, 1)
    strata = nulls.build_strata({"x": np.repeat(np.arange(6), 10)}, n_bins=6)
    permuted = nulls.permute_within(values, strata, SeedPath.root(2).then(phase="t"))
    for stratum in range(strata.n_strata):
        members = np.flatnonzero(strata.index == stratum)
        assert set(permuted[members, 0].tolist()) == set(values[members, 0].tolist())


def test_a_multi_column_block_is_permuted_as_one_thing(rng) -> None:
    """Permuting columns apart would test the columns, not the block."""
    values = np.column_stack([np.arange(40.0), np.arange(40.0) * 10])
    strata = nulls.build_strata({"x": np.zeros(40)}, n_bins=1)
    permuted = nulls.permute_within(values, strata, SeedPath.root(2).then(phase="t"))
    assert np.allclose(permuted[:, 1], permuted[:, 0] * 10)


def test_leverage_reports_when_a_null_has_no_power() -> None:
    """Strata of one cannot be permuted, which is a fact about the stratification."""
    strata = nulls.build_strata({"x": np.arange(10.0)}, n_bins=10)
    assert strata.leverage == 0.0


def test_a_block_with_no_real_signal_does_not_survive_its_null(rng) -> None:
    strata = nulls.build_strata({"x": rng.random(100)}, n_bins=5)
    draws = rng.normal(size=1000)
    result = nulls.test_block("noise", observed=float(np.median(draws)),
                              permuted_value=lambda j: float(draws[j]), strata=strata,
                              n_permutations=1000)
    assert not result.carries_signal
    assert result.p_value > 0.05


def test_a_block_with_real_signal_does_survive_its_null(rng) -> None:
    strata = nulls.build_strata({"x": rng.random(100)}, n_bins=5)
    draws = rng.normal(size=1000)
    result = nulls.test_block("real", observed=10.0,
                              permuted_value=lambda j: float(draws[j]), strata=strata,
                              n_permutations=1000)
    assert result.carries_signal
    assert result.p_value < 0.01


def test_held_out_likelihood_prefers_a_model_that_knows_something(rng) -> None:
    n = 300
    x = rng.normal(size=(n, 2))
    y = x @ np.array([1.5, -0.8]) + 0.3 + rng.normal(scale=0.5, size=n)
    fold = np.repeat(np.arange(5), n // 5)
    full = glm.heldout_log_likelihood(glm.design_matrix([x], n), y, fold, "gaussian")
    none = glm.heldout_log_likelihood(glm.design_matrix([], n), y, fold, "gaussian")
    assert np.nansum(full) > np.nansum(none)


@pytest.mark.parametrize("family", ["gaussian", "bernoulli", "negative_binomial"])
def test_every_family_recovers_the_coefficients_it_was_given(family, rng) -> None:
    n = 2000
    x = rng.normal(size=(n, 2))
    design = glm.design_matrix([x], n)
    truth = np.array([0.4, 0.8, -0.5])
    eta = design @ truth
    if family == "gaussian":
        y = eta + rng.normal(scale=0.5, size=n)
    elif family == "bernoulli":
        y = (rng.random(n) < 1 / (1 + np.exp(-eta))).astype(float)
    else:
        y = rng.poisson(np.exp(eta)).astype(float)
    fitted = glm.fit(design, y, family, prior_sd=100.0)
    assert fitted.converged
    assert fitted.coefficients == pytest.approx(truth, abs=0.25)


def test_rows_of_the_log_likelihood_sum_to_the_total(rng) -> None:
    n = 200
    design = glm.design_matrix([rng.normal(size=(n, 2))], n)
    y = design @ np.array([0.2, 1.0, -0.4]) + rng.normal(size=n)
    fitted = glm.fit(design, y, "gaussian")
    assert glm.log_likelihood_rows(fitted, design, y).sum() == pytest.approx(
        glm.log_likelihood(fitted, design, y))


def test_bin_count_is_chosen_so_the_null_has_power() -> None:
    """Crossing three variables at ten bins over 145 rows leaves nothing permutable."""
    assert nulls.bins_for(145, 3) == 3
    assert nulls.bins_for(45_000, 3) == nulls.MATCH_BINS
    assert nulls.bins_for(8, 3) == 2, "never fewer than two bins, which is no stratification"


def test_adaptive_strata_recover_the_leverage_fine_strata_lose(rng) -> None:
    """The measured failure: Level A's leverage was 0.15 at ten bins per variable."""
    n = 145
    variables = {"a": rng.random(n), "b": rng.random(n), "c": rng.random(n)}
    fine = nulls.build_strata(variables, n_bins=10)
    adaptive = nulls.build_strata(variables)
    assert fine.leverage < 0.3
    assert adaptive.leverage > 0.9
    assert adaptive.n_bins == 3

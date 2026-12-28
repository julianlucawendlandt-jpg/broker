"""The statistics written in this subfolder rather than imported from the framework."""
from __future__ import annotations

import math

import numpy as np
import pytest

from vcclib.seeds import SeedPath
from vcclib.stats import (
    benjamini_hochberg,
    cluster_bootstrap_ci,
    decile_bins,
    effective_rank,
    fit_decaying,
    fit_saturating,
    matched_strata,
    spearman_brown,
)


def test_benjamini_hochberg_matches_the_worked_example() -> None:
    p = [0.005, 0.04, 0.126, 0.14, 0.168, 0.25]
    # q_i = min over j >= i of (n / j) * p_j, enforced monotone from the largest p down.
    assert benjamini_hochberg(p) == pytest.approx([0.03, 0.12, 0.2016, 0.2016, 0.2016, 0.25],
                                                  rel=1e-9)


def test_benjamini_hochberg_is_monotone(rng) -> None:
    p = np.sort(rng.random(50))
    q = benjamini_hochberg(p)
    assert np.all(np.diff(q) >= -1e-12)
    assert np.all(np.asarray(q) <= 1.0 + 1e-12)


def test_benjamini_hochberg_is_less_conservative_than_holm() -> None:
    from evalcore.stats import holm

    p = [0.001, 0.01, 0.02, 0.03, 0.04]
    assert np.all(np.asarray(benjamini_hochberg(p)) <= np.asarray(holm(p)) + 1e-12)


def test_fit_saturating_recovers_its_own_parameters() -> None:
    m = np.array([25, 50, 100, 200, 400], dtype=float)
    fit = fit_saturating(m, 0.62 * m / (m + 80.0))
    assert fit.valid
    assert fit.asymptote == pytest.approx(0.62, rel=1e-6)
    assert fit.params[1] == pytest.approx(80.0, rel=1e-6)
    assert fit.n80(m) == 400


def test_fit_saturating_flags_a_poor_fit_rather_than_reporting_it() -> None:
    m = np.array([25, 50, 100, 200, 400], dtype=float)
    fit = fit_saturating(m, np.array([0.1, 0.9, 0.2, 0.8, 0.3]))
    assert not fit.valid
    assert fit.reason


def test_fit_saturating_needs_enough_rungs() -> None:
    fit = fit_saturating(np.array([25.0, 50.0]), np.array([0.1, 0.2]))
    assert not fit.valid


def test_fit_decaying_recovers_its_own_parameters() -> None:
    m = np.array([25, 50, 100, 200, 400], dtype=float)
    fit = fit_decaying(m, 0.02 + 5.0 / (m + 60.0))
    assert fit.valid
    assert fit.params == pytest.approx([0.02, 5.0, 60.0], rel=1e-4)


def test_spearman_brown_doubles_a_half_test() -> None:
    assert spearman_brown(0.5) == pytest.approx(2 / 3)
    assert spearman_brown(1.0) == pytest.approx(1.0)


def test_spearman_brown_is_undefined_at_or_below_zero() -> None:
    """cell-eval's own rule, kept so the cross-check compares like with like."""
    assert math.isnan(spearman_brown(0.0))
    assert math.isnan(spearman_brown(-0.1))


def test_effective_rank_of_the_identity_is_its_dimension() -> None:
    d_eff, condition = effective_rank(np.eye(3))
    assert d_eff == pytest.approx(3.0)
    assert condition == pytest.approx(1.0)


def test_effective_rank_collapses_when_features_are_collinear() -> None:
    correlation = np.full((5, 5), 0.999)
    np.fill_diagonal(correlation, 1.0)
    d_eff, condition = effective_rank(correlation)
    assert d_eff < 1.1
    assert condition > 100


def test_cluster_bootstrap_is_wider_than_resampling_rows(rng) -> None:
    """The reason the spec makes the cluster bootstrap mandatory, as a test.

    Rows within a perturbation are strongly dependent. Resampling rows ignores that and reports
    an interval far too narrow; resampling whole perturbations does not.
    """
    from evalcore.stats import bootstrap_mean

    cluster = np.repeat(np.arange(20), 50)
    values = np.repeat(rng.normal(size=20), 50) + rng.normal(scale=0.01, size=1000)
    lo, hi = cluster_bootstrap_ci(values, cluster, 500, SeedPath.root(1).then(phase="t"))
    flat_lo, flat_hi = bootstrap_mean(values, 500, 1, "flat")
    assert (hi - lo) > 5 * (flat_hi - flat_lo), (
        "resampling rows reports an interval far too narrow when rows share a perturbation")


def test_decile_bins_are_balanced(rng) -> None:
    bins = decile_bins(rng.random(1000), 10)
    sizes = np.bincount(bins, minlength=10)
    assert sizes.min() >= 80 and sizes.max() <= 120
    assert set(bins.tolist()) <= set(range(10))


def test_decile_bins_survive_heavy_ties() -> None:
    bins = decile_bins(np.zeros(100), 10)
    assert len(set(bins.tolist())) == 1, "all-tied values cannot be split into deciles"


def test_matched_strata_cross_their_inputs() -> None:
    index, n = matched_strata(np.array([0, 0, 1, 1]), np.array([0, 1, 0, 1]))
    assert n == 4
    assert len(set(index.tolist())) == 4

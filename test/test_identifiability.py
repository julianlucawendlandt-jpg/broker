"""Layer 4: core.identifiability (ID-01 to ID-08). TwoRate at a = b = 0, N = 100."""
from __future__ import annotations

import math

import numpy as np
import pytest

import inputs
from core import identifiability as idn
from core import models

THETA0 = np.zeros(2)
N = 100
FD = 1e-6    # information from central differences (step 1e-5) is accurate to about this


def _info(*channels, theta=THETA0, depth=N):
    return np.asarray(idn.total_information(inputs.two_rate(), theta, depth,
                                            [inputs.channel(c) for c in channels]))


def _analyse(*channels, theta=THETA0, depth=N, model=None, contrasts=None, se_max=1.0):
    return idn.analyse(model or inputs.two_rate(), theta, depth,
                       [inputs.channel(c) for c in channels], [], contrasts or {}, se_max)


def test_id01_occupancy_only_is_non_identifiable():
    np.testing.assert_allclose(_info(), [[25, -25], [-25, 25]], rtol=FD, atol=FD)
    result = _analyse()
    np.testing.assert_allclose(result.eigenvalues, [0, 50], rtol=FD, atol=1e-6 * 50)
    (direction,) = result.null_directions
    np.testing.assert_allclose(direction, np.array([1, 1]) / math.sqrt(2), atol=1e-6)
    assert result.status == "NON_IDENTIFIABLE"


def test_id02_channel_on_a_identifies_both():
    result = _analyse("C_a")
    np.testing.assert_allclose(result.eigenvalues, [30 - math.sqrt(650), 30 + math.sqrt(650)],
                               rtol=FD)
    np.testing.assert_allclose(result.eigenvalues, [4.50490, 55.49510], atol=5e-6)
    np.testing.assert_allclose(result.se, [math.sqrt(0.1), math.sqrt(0.14)], rtol=FD)
    assert len(result.null_directions) == 0
    assert result.status == "IDENTIFIED"


def test_id03_uninformative_channels():
    with_ab = _analyse("C_ab")
    (direction,) = with_ab.null_directions
    np.testing.assert_allclose(direction, np.array([1, 1]) / math.sqrt(2), atol=1e-6)
    np.testing.assert_allclose(_info("C_0"), _info(), rtol=0, atol=FD)


def test_id04_candidate_ranking():
    ranking = idn.rank_candidates(inputs.two_rate(), THETA0, N, [],
                                  [inputs.channel(c) for c in ("C_ab", "C_0", "C_a")])
    assert [getattr(c, "name", c) for c in ranking] == ["C_a", "C_0", "C_ab"]


def test_id05_contrast_standard_errors():
    info = _info()
    assert math.isclose(idn.contrast_se(info, np.array([1.0, -1.0])), 0.2, rel_tol=FD)
    assert idn.contrast_se(info, np.array([1.0, 1.0])) == math.inf


@pytest.mark.parametrize(("depth", "se"), [(100, 5.46), (10**6, 0.0546)])
def test_id06_practical_identifiability(depth, se):
    info = _info(theta=np.array([8.0, 0.0]), depth=depth)
    got = idn.contrast_se(info, np.array([1.0, -1.0]))
    assert float(f"{got:.3g}") == se
    # The spec's statement, checked on TwoRate itself through the per-contrast status (SC-03):
    # the model keeps its null direction a + b, but the contrast a - b is only weakly identified.
    result = _analyse(theta=np.array([8.0, 0.0]), depth=depth,
                      contrasts={"a-b": np.array([1.0, -1.0]), "a+b": np.array([1.0, 1.0])})
    assert result.status == "NON_IDENTIFIABLE"
    assert result.contrast_status["a-b"] == ("WEAKLY_IDENTIFIED" if depth == 100
                                             else "IDENTIFIED")
    assert result.contrast_status["a+b"] == "NON_IDENTIFIABLE"


def test_id08_rank_decisions_do_not_depend_on_parameter_units():
    # Added (SC-11). Rescaling a parameter rescales its row and column of I; the null space
    # (in the matching coordinates) and the contrast SEs must not change, however far apart
    # the scales are.
    info = np.array([[2.0, 0.5], [0.5, 1.0]])
    for k in (1e-6, 1.0, 1e6):
        scale = np.diag([1.0, k])
        scaled = scale @ info @ scale              # parameter 2 measured in units of 1/k
        assert idn.spectrum(scaled).null_directions == ()
        c = np.array([0.0, 1.0])
        assert math.isclose(idn.contrast_se(scaled, c), idn.contrast_se(info, c) / k,
                            rel_tol=1e-9)
    singular = np.array([[1.0, 1e6], [1e6, 1e12]])  # rank 1 with very different scales
    (v,) = idn.spectrum(singular).null_directions
    np.testing.assert_allclose(singular @ v, 0.0, atol=1e-6 * np.linalg.norm(singular))


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_id07_numerical_jacobian_matches_the_analytic_one(seed):
    gen = np.random.default_rng(seed)
    for _ in range(10):
        theta = gen.normal(scale=2.0, size=2)
        np.testing.assert_allclose(idn.jacobian(inputs.two_rate_logits, theta),
                                   inputs.two_rate_jacobian(theta), rtol=0, atol=1e-6)

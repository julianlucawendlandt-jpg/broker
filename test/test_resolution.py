"""Layer 4: core.resolution (RS-01 to RS-06). Tiny, reference baseline Uniform."""
from __future__ import annotations

import math

import numpy as np
import pytest

import inputs
from core import binning, folds, models, resolution


def _uniform_fit(ds, length=4):
    view = folds.make_view(ds, "R1", [u.id for u in ds.units], binning.bin_map(ds.units, 1),
                           "main")
    return models.Fixed(np.full(length, 1 / length)).fit(view)


def _r(ds, w, base=None):
    return resolution.agreement(ds, "R1", "R2", base or _uniform_fit(ds),
                                binning.bin_map(ds.units, w), 1)


def test_rs01_residuals_of_tiny_r1():
    ds = inputs.tiny()
    r1 = inputs.counts_of(ds, "R1")
    res = resolution.residuals({"u1": r1[0], "u2": r1[1]}, {"u1": inputs.UNIFORM,
                                                             "u2": inputs.UNIFORM},
                               binning.bin_map(ds.units, 1))
    np.testing.assert_allclose(res["u1"], [1 / 8, -1 / 8, -1 / 4, 1 / 4], rtol=0, atol=1e-12)
    np.testing.assert_allclose(res["u2"], [0, 0, 0, 0], rtol=0, atol=1e-12)


def test_rs02_agreement_width_one():
    assert math.isclose(_r(inputs.tiny(), 1), 2 / math.sqrt(55), rel_tol=1e-10)
    assert math.isclose(2 / math.sqrt(55), 36 / math.sqrt(90 * 198), rel_tol=1e-12)


def test_rs03_agreement_width_two_is_undefined():
    assert math.isnan(_r(inputs.tiny(), 2))


@pytest.mark.parametrize("w", [1, 2, 4, 8])
def test_rs04_a_copied_replicate_agrees_perfectly(w):
    # The spec states this on Tiny, but Tiny's R1 residuals vanish for w >= 2 (RS-03), so r is
    # NaN there. Synthetic has non-zero residuals at every width (see docs/SPEC_CHANGES.md).
    ds, _ = inputs.synthetic(N=100, U=30, R=2, seed=4)
    copy = inputs.with_replicate(ds, "R2", inputs.counts_of(ds, "R1"))
    assert math.isclose(_r(copy, w, _uniform_fit(copy, inputs.L_SYN)), 1.0, rel_tol=1e-12)


@pytest.mark.parametrize(("ci_lo", "expected"), [((0.1, 0.3, 0.55, 0.7), 4),
                                                 ((0.1, 0.3, 0.5, 0.4), 4),
                                                 ((0.1, 0.2, 0.3, 0.4), None)])
def test_rs05_effective_width(ci_lo, expected):
    curve = [(w, lo, lo, 1.0) for w, lo in zip((1, 2, 4, 8), ci_lo, strict=True)]
    assert resolution.effective_width(curve, 0.5) == expected


@pytest.mark.slow
def test_rs06_effective_width_shrinks_with_depth():
    widths = (1, 2, 4, 8, 16, 32)
    monotone = 0
    for seed in range(5):
        found = []
        for depth in (100, 1000, 10_000):
            ds, _ = inputs.synthetic(delta=1.0, N=depth, U=400, R=2, seed=seed)
            result = resolution.sweep(ds, models.GLM(["pos"], []), models.FitCache(), widths,
                                      (1.0,), 0.5, 1, 200, seed)
            w = result.effective_width[1.0]
            found.append(math.inf if w is None else w)
        monotone += found[0] >= found[1] >= found[2]
    assert monotone >= 4, f"non-increasing in {monotone} of 5 seeds"

"""Layer 1: core.thinning (TH-01 to TH-03)."""
from __future__ import annotations

import numpy as np
import pytest

import checks
import inputs
from core import thinning


def test_th01_fraction_one_and_zero():
    y = np.array([3, 1, 0, 4, 1000])
    np.testing.assert_array_equal(thinning.thin(y, 1.0, 0, ("k",)), y)
    np.testing.assert_array_equal(thinning.thin(y, 0.0, 0, ("k",)), np.zeros_like(y))


def test_th02_nested_thinning_is_monotone():
    ds = inputs.tiny(replicates=("R1", "R2"))
    out = thinning.thin_nested(ds, (1.0, 0.5, 0.25), seed=3)
    assert len(out) == 3
    for hi, lo in zip(out, out[1:], strict=False):
        for rep in ("R1", "R2"):
            for a, b in zip(inputs.counts_of(lo, rep), inputs.counts_of(hi, rep), strict=True):
                assert np.all(a <= b)


@pytest.mark.slow
def test_th03_thinning_is_binomial():
    draws = thinning.thin(np.full(20_000, 1000), 0.3, 0, ("TH-03",))
    assert checks.gof_pvalue(draws, checks.binomial_pmf(1000, 0.3)) >= checks.MIN_P

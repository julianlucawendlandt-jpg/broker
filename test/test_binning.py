"""Layer 1: core.binning (B-01 to B-05)."""
from __future__ import annotations

import numpy as np
import pytest

import inputs
from core import binning


@pytest.mark.parametrize(("w", "bin_of", "widths"), [(2, [0, 0, 1, 1], [2, 2]),
                                                     (3, [0, 0, 0, 1], [3, 1])])
def test_b01_bin_map_of_tiny(w, bin_of, widths):
    bm = binning.bin_map(inputs.tiny().units, w)
    for u in ("u1", "u2"):
        np.testing.assert_array_equal(bm.bin_of[u], bin_of)
        np.testing.assert_array_equal(bm.widths[u], widths)


def test_b02_anchor_shifts_bins():
    bin_of, widths = binning.bin_index(4, 1, 2)
    np.testing.assert_array_equal(bin_of, [0, 1, 1, 2])
    np.testing.assert_array_equal(widths, [1, 2, 1])


def test_b03_bin_counts_of_tiny():
    expected = {"R1": ([4, 4], [4, 4]), "R2": ([2, 6], [4, 2])}
    bin_of = np.array([0, 0, 1, 1])
    for rep, per_unit in expected.items():
        for y, want in zip(inputs.counts_of(inputs.tiny(), rep), per_unit, strict=True):
            np.testing.assert_array_equal(binning.bin_counts(y, bin_of, 2), want)


@pytest.mark.parametrize(("w", "bin_of", "expected"), [(2, [0, 0, 1, 1], [1 / 4, 3 / 4]),
                                                       (3, [0, 0, 0, 1], [1 / 2, 1 / 2])])
def test_b04_bin_probs_and_logprobs_of_ramp(w, bin_of, expected):
    bin_of = np.array(bin_of)
    n_bins = len(expected)
    probs = binning.bin_probs(inputs.RAMP, bin_of, n_bins)
    np.testing.assert_allclose(probs, expected, rtol=1e-12, atol=1e-12)
    logprobs = binning.bin_logprobs(np.log(inputs.RAMP), bin_of, n_bins)
    np.testing.assert_allclose(logprobs, np.log(probs), rtol=0, atol=1e-12)


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_b05_binned_totals_equal_unit_totals(seed):
    gen = np.random.default_rng(seed)
    for _ in range(100):
        length = int(gen.integers(1, 200))
        anchor = int(gen.integers(0, length))
        w = int(gen.integers(1, 2 * length + 1))
        y = gen.integers(0, 10**6, size=length)
        bin_of, widths = binning.bin_index(length, anchor, w)
        n_bins = len(widths)
        assert int(np.sum(widths)) == length
        assert int(binning.bin_counts(y, bin_of, n_bins).sum()) == int(y.sum())

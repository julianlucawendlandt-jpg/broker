"""Layer 1: core.numerics (NU-01, NU-02)."""
from __future__ import annotations

import math

import numpy as np

from core import numerics
from inputs import LN2


def test_nu01_segment_logsumexp_and_softmax():
    x = np.array([0.0, math.log(3.0), 0.0, 0.0])
    seg = np.array([0, 0, 1, 1])
    np.testing.assert_allclose(numerics.segment_logsumexp(x, seg, 2), [math.log(4.0), LN2],
                               rtol=1e-12, atol=1e-12)
    np.testing.assert_allclose(numerics.segment_softmax(x, seg, 2), [1 / 4, 3 / 4, 1 / 2, 1 / 2],
                               rtol=1e-12, atol=1e-12)


def test_nu02_no_overflow():
    out = numerics.segment_logsumexp(np.array([1000.0, 1000.0]), np.array([0, 0]), 1)
    assert np.all(np.isfinite(out))
    np.testing.assert_allclose(out, [1000.0 + LN2], rtol=1e-12)

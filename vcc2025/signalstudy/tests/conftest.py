"""Shared fixtures: a synthetic study small enough to run in a second and structured enough to
have a right answer.

The planted signal is deliberately put on one attribute only (`knockdown_efficacy`): a test that
asserts the ranking is meaningful needs one grouping that genuinely predicts the profiles and
several that do not, and the pooled baseline means an attribute that is independent of the
profiles earns a gain around zero rather than a small positive one.
"""
from __future__ import annotations

import numpy as np
import pytest

from signalstudy import attributes as pre
from signalstudy import encoding
from signalstudy.tensor import BasalStats, CountsTensor

N_UNITS, N_BINS, READS = 60, 120, 8000


@pytest.fixture
def unit_keys() -> tuple[str, ...]:
    return tuple(f"G{j:03d}" for j in range(N_UNITS))


@pytest.fixture
def values(unit_keys) -> dict[str, list]:
    """Attribute values whose quartiles are even by construction, so the support rule never
    fires in a test that is not about the support rule."""
    rng = np.random.default_rng(11)
    ladder = np.arange(N_UNITS, dtype=np.float64)
    return {
        "knockdown_efficacy": list(ladder),
        "target_basal_expression": list(rng.permutation(ladder)),
        "target_basal_dispersion": list(rng.permutation(ladder)),
        "target_detection_rate": list(rng.permutation(ladder)),
        "cells_per_perturbation": list(rng.permutation(ladder)),
        "median_depth": list(rng.permutation(ladder)),
        "dominant_batch": [f"batch{j % 4}" for j in range(N_UNITS)],
        "effect_magnitude": list(rng.permutation(ladder)),
    }


@pytest.fixture
def layout(unit_keys, values) -> encoding.Layout:
    return encoding.build(unit_keys, values, pre.ATTRIBUTES)


@pytest.fixture
def tensor(unit_keys, layout) -> CountsTensor:
    """Two replicates whose profiles depend on the `knockdown_efficacy` quartile and on nothing
    else."""
    rng = np.random.default_rng(5)
    base = rng.random(N_BINS) + 0.2
    level = layout.levels_of("knockdown_efficacy")
    counts = np.zeros((2, N_UNITS, N_BINS), dtype=np.int64)
    for side in range(2):
        for unit in range(N_UNITS):
            profile = base.copy()
            block = int(level[unit]) * 20
            profile[block:block + 20] *= 8.0
            counts[side, unit] = rng.multinomial(READS, profile / profile.sum())
    return CountsTensor(counts=counts, unit_keys=tuple(unit_keys),
                        bin_names=tuple(f"gene{j:04d}" for j in range(N_BINS)),
                        cells_per_half=tuple([25] * N_UNITS),
                        discarded=tuple([0] * N_UNITS))


@pytest.fixture
def basal(tensor) -> BasalStats:
    rng = np.random.default_rng(7)
    n = len(tensor.bin_names)
    return BasalStats(gene_names=np.array(tensor.bin_names, dtype=str),
                      mean=rng.random(n), dispersion=rng.random(n),
                      detection_rate=rng.random(n), n_cells=500, target_sum=50_000.0)

"""The discovery loss, data/discovery/objectives.py: discovery modules spec section 4, OB-01 ..
OB-13 (BD-05 is in test_data_boundary.py)."""
from __future__ import annotations

import math
import time

import numpy as np
import pytest
from discovery_synth import Effect, make_dataset

from data.discovery.objectives import bin_loglik, cross_rep_gain, pooled_probs

LN2 = math.log(2)


def separated(n_reps: int = 2) -> tuple[np.ndarray, np.ndarray]:
    """OB-05: 100 units of 100 reads each, group 0 all in bin 0, group 1 all in bin 1; units
    0, 1 in group 0, units 2, 3 in group 1 and so on, so each id parity holds both halves."""
    groups = np.arange(100) // 2 % 2
    counts = np.zeros((n_reps, 100, 2), dtype=np.int64)
    counts[:, groups == 0, 0] = counts[:, groups == 1, 1] = 100
    return counts, groups


@pytest.fixture(scope="module")
def null_counts():
    return make_dataset(10_000, (50, 200), "ACGT", seed=11).data.counts


def test_ob01_bin_loglik():
    assert bin_loglik([[2, 0], [1, 1]], [0.5, 0.5]) == pytest.approx([-1.386294361] * 2,
                                                                      abs=1e-9)


def test_ob02_empty_bins_add_nothing():
    out = bin_loglik([[3, 0]], [[1.0, 0.0]])
    assert out.tolist() == [0.0]


def test_ob03_zero_probability_with_reads_is_an_error():
    with pytest.raises(ValueError):
        bin_loglik([[1, 1]], [1.0, 0.0])


def test_ob04_pooled_probs():
    c = [[1, 3], [3, 1]]
    assert pooled_probs(c, pseudocount=0).tolist() == [[0.5, 0.5]]
    assert pooled_probs(c, np.array([0, 1]), pseudocount=0).tolist() == [[0.25, 0.75],
                                                                         [0.75, 0.25]]
    assert pooled_probs(c, np.array([0, 1]))[0] == pytest.approx([0.3, 0.7])
    assert pooled_probs(c, np.array([5, 2]), pseudocount=0).tolist() == [[0.75, 0.25],
                                                                         [0.25, 0.75]]


def test_ob05_a_perfect_split_gains_ln2():
    counts, groups = separated()
    out = cross_rep_gain(counts, groups, pseudocount=0)
    assert out.gain_per_read == pytest.approx(LN2)
    assert (out.n_reads_scored, out.cross_replicate) == (2 * 100 * 100, True)


def test_ob06_one_group_gains_exactly_nothing(null_counts):
    out = cross_rep_gain(null_counts, np.zeros(null_counts.shape[1], dtype=np.int64))
    assert out.gain_per_read == 0.0


def test_ob07_random_groups_gain_nothing_on_null_data(null_counts):
    gains = [cross_rep_gain(null_counts, np.random.default_rng(seed).integers(
        0, 2, null_counts.shape[1])).gain_per_read for seed in range(20)]
    assert np.mean(gains) <= 0
    assert max(abs(g) for g in gains) < 0.002


def test_ob08_incremental_gain():
    out = make_dataset(10_000, (50, 200), "ACGT", seed=12,
                       effects=[Effect(lambda s: s[0] in "AC", 1.0)])
    coarse = out.affected.astype(np.int64)
    counts = out.data.counts
    assert cross_rep_gain(counts, coarse).gain_per_read > 0.01
    assert cross_rep_gain(counts, coarse, baseline_groups=coarse).gain_per_read == 0.0
    fine = 2 * coarse + np.random.default_rng(0).integers(0, 2, len(coarse))
    assert abs(cross_rep_gain(counts, fine, baseline_groups=coarse).gain_per_read) < 0.001


def test_ob09_one_replicate_uses_two_folds():
    counts, groups = separated(n_reps=1)
    ids = np.arange(100, dtype=np.uint64)
    out = cross_rep_gain(counts, groups, unit_ids=ids, pseudocount=0)
    assert out.gain_per_read == pytest.approx(LN2)
    assert (out.n_reads_scored, out.cross_replicate) == (100 * 100, False)
    with pytest.raises(ValueError):
        cross_rep_gain(counts, groups)


def test_ob10_a_group_without_training_reads_uses_the_baseline():
    """Every unit reads 90 / 10; group 1 has no reads in replicate 0. Fitted there, its model is
    the baseline (gain ~0); a uniform pseudocount-only row would lose about 0.37 nats a read."""
    counts = np.tile([90, 10], (2, 54, 1))
    counts[0, 50:] = 0
    groups = (np.arange(54) >= 50).astype(np.int64)
    out = cross_rep_gain(counts, groups)
    assert math.isfinite(out.gain_per_read) and abs(out.gain_per_read) < 1e-4


@pytest.mark.parametrize("counts, groups", [
    (np.zeros((4, 2)), np.zeros(4, dtype=np.int64)),
    (np.zeros((2, 4, 2)), np.zeros(3, dtype=np.int64)),
    (np.zeros((2, 4, 2)), np.zeros(4)),
])
def test_ob11_bad_shapes_are_errors(counts, groups):
    with pytest.raises(ValueError):
        cross_rep_gain(counts, groups)


@pytest.mark.perf
@pytest.mark.slow
def test_ob12_fast_on_200k_units():
    rng = np.random.default_rng(0)
    counts = rng.poisson(30, (2, 200_000, 6))
    groups = rng.integers(0, 4, 200_000)
    cross_rep_gain(counts, groups)
    started = time.perf_counter()
    cross_rep_gain(counts, groups)
    assert time.perf_counter() - started < 0.05


def test_ob13_units_without_a_value_are_left_out():
    counts, groups = separated()
    rng = np.random.default_rng(0)
    extra = rng.integers(0, 50, (2, 10, 2))
    out = cross_rep_gain(np.concatenate([counts, extra], axis=1),
                         np.concatenate([groups, np.full(10, -1)]), pseudocount=0)
    assert out.gain_per_read == pytest.approx(LN2)
    assert out.n_reads_scored == 2 * 100 * 100
    base = cross_rep_gain(np.concatenate([counts, extra], axis=1),
                          np.concatenate([groups, np.zeros(10, dtype=np.int64)]),
                          baseline_groups=np.concatenate([np.zeros(100, dtype=np.int64),
                                                          np.full(10, -1)]), pseudocount=0)
    assert base.gain_per_read == pytest.approx(LN2)

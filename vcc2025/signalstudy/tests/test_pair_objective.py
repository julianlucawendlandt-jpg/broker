"""The pair-level objective.

The decisive properties are the two zeros. A feature that depends only on the measured gene, or
only on the knockout, must score exactly nothing - those are the questions the rest of the study
already answers, and a pair-level table that rewarded them would be measuring the same thing
again under a new name. Only genuine interaction can move this number.
"""
from __future__ import annotations

import numpy as np
import pytest

from signalstudy.pairs.objective import EXCLUDED, pair_gain

N_UNITS, N_BINS = 40, 300


@pytest.fixture
def flat():
    """Counts with no pair structure: every perturbation samples one shared gene profile."""
    rng = np.random.default_rng(11)
    shares = rng.dirichlet(np.full(N_BINS, 0.7))
    depth = rng.integers(40_000, 120_000, size=N_UNITS)
    return np.stack([np.stack([rng.multinomial(int(d), shares) for d in depth])
                     for _ in range(2)]).astype(np.float64)


def test_a_property_of_the_gene_alone_scores_exactly_zero(flat):
    """`F[k, g] = f(g)`. The pooled profile already carries everything a gene-level property can
    say, so the level factors sit at 1 and the two models coincide.

    The identity is exact without smoothing - at `pseudocount=0` the factors are 1.0 and the gain
    is machine epsilon - and the pseudocount perturbs it in proportion to itself. At the 0.5 the
    study uses the residue is ~2e-11 nats per read against ~1e-3 for a planted interaction, eight
    orders of magnitude down, so it cannot be mistaken for signal.
    """
    rng = np.random.default_rng(1)
    per_gene = rng.integers(0, 3, size=N_BINS)
    labels = np.repeat(per_gene[None, :], N_UNITS, axis=0)
    exact = pair_gain(flat, labels, pseudocount=0.0)
    assert exact.gain_per_read == pytest.approx(0.0, abs=1e-15)
    assert exact.factors == pytest.approx((1.0, 1.0, 1.0), abs=1e-15)
    smoothed = pair_gain(flat, labels)
    assert abs(smoothed.gain_per_read) < 1e-9


def test_a_property_of_the_knockout_alone_scores_exactly_zero(flat):
    """`F[k, g] = f(k)`. Within one perturbation every gene carries the same factor, which cancels
    in the normaliser."""
    rng = np.random.default_rng(2)
    per_unit = rng.integers(0, 3, size=N_UNITS)
    labels = np.repeat(per_unit[:, None], N_BINS, axis=1)
    found = pair_gain(flat, labels, pseudocount=0.0)
    assert found.gain_per_read == pytest.approx(0.0, abs=1e-15)
    assert abs(pair_gain(flat, labels).gain_per_read) < 1e-9


def test_a_planted_interaction_is_found(flat):
    """Half of each perturbation's own private gene block is pushed up; a feature that marks
    exactly those cells must earn a clearly positive gain."""
    rng = np.random.default_rng(3)
    marked = np.zeros((N_UNITS, N_BINS), dtype=bool)
    for unit in range(N_UNITS):
        marked[unit, rng.choice(N_BINS, 30, replace=False)] = True
    counts = flat.copy()
    counts[:, marked] *= 3.0
    found = pair_gain(counts, marked.astype(np.int64))
    assert found.gain_per_read > 1e-3
    assert found.factors[1] > 2.0 * found.factors[0]
    assert found.cross_replicate


def test_a_feature_unrelated_to_the_planted_interaction_scores_near_zero(flat):
    rng = np.random.default_rng(4)
    marked = np.zeros((N_UNITS, N_BINS), dtype=bool)
    for unit in range(N_UNITS):
        marked[unit, rng.choice(N_BINS, 30, replace=False)] = True
    counts = flat.copy()
    counts[:, marked] *= 3.0
    other = np.zeros((N_UNITS, N_BINS), dtype=np.int64)
    for unit in range(N_UNITS):
        other[unit, rng.choice(N_BINS, 30, replace=False)] = 1
    planted = pair_gain(counts, marked.astype(np.int64)).gain_per_read
    unrelated = pair_gain(counts, other).gain_per_read
    assert unrelated < planted / 20


def test_a_constant_feature_scores_zero(flat):
    found = pair_gain(flat, np.zeros((N_UNITS, N_BINS), dtype=np.int64))
    assert found.gain_per_read == 0.0
    assert found.n_levels == 1


def test_excluded_cells_are_left_out_of_both_models_and_the_read_count(flat):
    labels = np.zeros((N_UNITS, N_BINS), dtype=np.int64)
    labels[:, : N_BINS // 2] = EXCLUDED
    found = pair_gain(flat, labels)
    assert found.n_cells_scored == N_UNITS * (N_BINS - N_BINS // 2)
    assert found.n_reads_scored < flat.sum()


def test_the_gain_does_not_depend_on_which_half_is_fitted(flat):
    """Both directions are averaged, so swapping the replicates must give the same number."""
    rng = np.random.default_rng(5)
    marked = np.zeros((N_UNITS, N_BINS), dtype=bool)
    for unit in range(N_UNITS):
        marked[unit, rng.choice(N_BINS, 30, replace=False)] = True
    counts = flat.copy()
    counts[:, marked] *= 3.0
    forward = pair_gain(counts, marked.astype(np.int64)).gain_per_read
    backward = pair_gain(counts[::-1], marked.astype(np.int64)).gain_per_read
    assert forward == pytest.approx(backward, rel=1e-12)


def test_a_feature_seen_in_only_one_replicate_does_not_score(flat):
    """Noise planted in one half alone must not be rewarded, because the factors fitted on that
    half are scored against the other."""
    rng = np.random.default_rng(6)
    marked = np.zeros((N_UNITS, N_BINS), dtype=bool)
    for unit in range(N_UNITS):
        marked[unit, rng.choice(N_BINS, 30, replace=False)] = True
    counts = flat.copy()
    counts[0][marked] *= 3.0                      # one half only
    found = pair_gain(counts, marked.astype(np.int64))
    assert found.gain_per_read < 0


def test_the_sparse_path_matches_the_dense_one(flat):
    """`marked_gain` assembles the same number from (unit, level) aggregates. The exhaustive
    sweep runs on it, so any disagreement would mean the ranked table and the validated objective
    are two different things."""
    from signalstudy.pairs.objective import Baseline, marked_gain
    rng = np.random.default_rng(7)
    for size in (3, 30, 150):
        marked = [np.sort(rng.choice(N_BINS, size, replace=False)) for _ in range(N_UNITS)]
        labels = np.zeros((N_UNITS, N_BINS), dtype=np.int64)
        for unit, rows in enumerate(marked):
            labels[unit, rows] = 1
        dense = pair_gain(flat, labels)
        sparse = marked_gain(Baseline.of(flat), marked)
        assert sparse.gain_per_read == pytest.approx(dense.gain_per_read, rel=1e-10)
        assert sparse.n_reads_scored == dense.n_reads_scored
        assert sparse.factors == pytest.approx(dense.factors, rel=1e-9)


def test_the_sparse_path_agrees_on_a_planted_interaction(flat):
    from signalstudy.pairs.objective import Baseline, marked_gain
    rng = np.random.default_rng(8)
    marked = [np.sort(rng.choice(N_BINS, 30, replace=False)) for _ in range(N_UNITS)]
    labels = np.zeros((N_UNITS, N_BINS), dtype=np.int64)
    for unit, rows in enumerate(marked):
        labels[unit, rows] = 1
    counts = flat.copy()
    counts[:, labels.astype(bool)] *= 3.0
    dense = pair_gain(counts, labels)
    sparse = marked_gain(Baseline.of(counts), marked)
    assert dense.gain_per_read > 1e-3
    assert sparse.gain_per_read == pytest.approx(dense.gain_per_read, rel=1e-10)


def test_an_empty_feature_scores_zero(flat):
    from signalstudy.pairs.objective import Baseline, marked_gain
    found = marked_gain(Baseline.of(flat), [np.array([], dtype=int)] * N_UNITS)
    assert found.gain_per_read == 0.0


def test_a_single_direction_is_half_of_both(flat):
    """A block derived from one half is scored on the other only. The one-directional number must
    be the matching half of the two-directional one, not a different statistic."""
    from signalstudy.pairs.objective import Baseline, marked_gain
    rng = np.random.default_rng(9)
    marked = [np.sort(rng.choice(N_BINS, 30, replace=False)) for _ in range(N_UNITS)]
    counts = flat.copy()
    for unit, rows in enumerate(marked):
        counts[:, unit, rows] *= 3.0
    base = Baseline.of(counts)
    both = marked_gain(base, marked)
    forward = marked_gain(base, marked, "a_to_b")
    # Not exactly half: the two halves hold slightly different read totals, so scoring on B
    # alone counts B's reads rather than half of the pair's.
    assert forward.n_reads_scored * 2 == pytest.approx(both.n_reads_scored, rel=1e-2)
    assert forward.gain_per_read > 1e-3
    assert forward.gain_per_read == pytest.approx(both.gain_per_read, rel=0.25)


def test_the_pairing_null_collapses_a_real_interaction_but_not_a_gene_effect(flat):
    """The decisive property of the pair-level null. A planted interaction must lose its gain
    when the marked sets are dealt to other knockouts; a feature that works only because it marks
    unusual genes must keep it."""
    from signalstudy.pairs.nulls import pairing_null
    from signalstudy.pairs.objective import Baseline, marked_gain
    rng = np.random.default_rng(21)
    marked = [np.sort(rng.choice(N_BINS, 30, replace=False)).astype(np.int32)
              for _ in range(N_UNITS)]

    interaction = flat.copy()
    for unit, rows in enumerate(marked):
        interaction[:, unit, rows] *= 3.0            # each knockout moves its own genes
    base = Baseline.of(interaction)
    gain = marked_gain(base, marked).gain_per_read
    null = pairing_null(base, marked, 12, np.random.default_rng(1))
    assert gain > 1e-3
    assert gain > 20 * max(null.median, 1e-12)

    shared = np.sort(rng.choice(N_BINS, 30, replace=False)).astype(np.int32)
    gene_only = flat.copy()
    gene_only[:, :, shared] *= 3.0                   # the same genes move under every knockout
    same = [shared.copy() for _ in range(N_UNITS)]
    base = Baseline.of(gene_only)
    gain = marked_gain(base, same).gain_per_read
    null = pairing_null(base, same, 12, np.random.default_rng(1))
    assert abs(gain) < 1e-9                          # a gene-level effect scores nothing at all
    assert abs(null.median) < 1e-9


def test_excluding_a_bin_matches_the_dense_path(flat):
    """`Baseline.of(..., excluded=...)` must mean the same as labelling those cells EXCLUDED."""
    from signalstudy.pairs.objective import Baseline, marked_gain
    rng = np.random.default_rng(31)
    own = [np.array([unit % N_BINS], dtype=np.int32) for unit in range(N_UNITS)]
    marked = [np.sort(rng.choice(N_BINS, 30, replace=False)).astype(np.int32)
              for _ in range(N_UNITS)]
    marked = [rows[rows != own[unit][0]] for unit, rows in enumerate(marked)]
    labels = np.zeros((N_UNITS, N_BINS), dtype=np.int64)
    for unit, rows in enumerate(marked):
        labels[unit, rows] = 1
        labels[unit, own[unit]] = EXCLUDED
    dense = pair_gain(flat, labels)
    sparse = marked_gain(Baseline.of(flat, excluded=own), marked)
    assert sparse.gain_per_read == pytest.approx(dense.gain_per_read, rel=1e-9)
    assert sparse.n_reads_scored == dense.n_reads_scored


def test_excluding_the_target_stops_the_on_target_effect_leaking_into_the_complement(flat):
    """The bug this guards against. A feature marking most genes leaves the knocked-out gene
    almost alone at level 0; with the target merely demoted rather than dropped, the knockdown
    shows up as a large gain for a feature that says nothing."""
    from signalstudy.pairs.objective import Baseline, marked_gain
    own = [np.array([unit], dtype=np.int32) for unit in range(N_UNITS)]
    counts = flat.copy()
    for unit in range(N_UNITS):
        counts[:, unit, unit] *= 0.02                  # a strong on-target knockdown
    everything = np.arange(N_BINS, dtype=np.int32)
    marked = [everything[everything != unit] for unit in range(N_UNITS)]

    leaked = marked_gain(Baseline.of(counts), marked).gain_per_read
    clean = marked_gain(Baseline.of(counts, excluded=own), marked).gain_per_read
    assert leaked > 1e-4                               # the confound, reproduced
    assert abs(clean) < leaked / 1000                  # and removed

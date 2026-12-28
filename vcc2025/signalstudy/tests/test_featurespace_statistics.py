"""Permutation p-values and Benjamini-Hochberg.

The point of the two stages is resolution. A 50-draw null cannot report a p-value below 1/51, so
with tens of thousands of candidates the screen can only ever say "worth a closer look"; the
1,000-draw confirmation is what produces a number anyone may quote.
"""
from __future__ import annotations

import numpy as np
import pytest

from signalstudy.featurespace import statistics


def test_a_permutation_p_value_is_never_zero():
    """(1 + at least) / (1 + B). Nothing beat the observed gain, and the honest claim is still
    1/1001 rather than 0: a finite null cannot rule out the next draw."""
    beaten = statistics.NullDraws.of([0.0] * 1000, 1.0)
    assert beaten.p_value == pytest.approx(1 / 1001)
    assert statistics.NullDraws.of([0.0] * 50, 1.0).p_value == pytest.approx(1 / 51)


def test_the_p_value_counts_draws_that_reached_the_gain():
    draws = [0.0] * 90 + [2.0] * 10
    assert statistics.NullDraws.of(draws, 1.0).p_value == pytest.approx(11 / 101)
    assert statistics.NullDraws.of(draws, 3.0).p_value == pytest.approx(1 / 101)


def test_an_empty_null_claims_nothing():
    empty = statistics.NullDraws.empty()
    assert empty.p_value == 1.0
    assert empty.draws == 0
    assert np.isnan(empty.median)


def test_the_reportable_p_value_is_the_larger_of_the_two():
    """Both nulls must be beaten, so the weaker of the two results is what may be reported."""
    strong = statistics.NullDraws.of([0.0] * 1000, 1.0)
    weak = statistics.NullDraws.of([2.0] * 1000, 1.0)
    assert statistics.reportable(strong, weak) == weak.p_value
    assert statistics.reportable(weak, strong) == weak.p_value


def test_the_ratio_is_against_the_median_and_is_nan_at_a_zero_median():
    assert statistics.NullDraws.of([2.0] * 10, 8.0).ratio(8.0) == pytest.approx(4.0)
    assert np.isnan(statistics.NullDraws.of([0.0] * 10, 1.0).ratio(1.0))


def test_benjamini_hochberg_is_the_step_up_and_not_a_bonferroni():
    """Twenty p-values of 0.01: BH rejects all twenty where Bonferroni would reject none."""
    assert statistics.benjamini_hochberg([0.01] * 20, 0.05).sum() == 20
    # One small p-value among a thousand nulls does not survive.
    values = [0.02] + [0.9] * 999
    assert statistics.benjamini_hochberg(values, 0.05).sum() == 0
    # But one very small one does.
    values = [1e-6] + [0.9] * 999
    assert statistics.benjamini_hochberg(values, 0.05).sum() == 1


def test_benjamini_hochberg_rejects_everything_below_the_largest_passing_rank():
    """The step-up property: a p-value above its own threshold still survives when a larger one
    passes, which is what separates BH from testing each hypothesis on its own."""
    values = [0.001, 0.04, 0.045]
    found = statistics.benjamini_hochberg(values, 0.05)
    assert found.tolist() == [True, True, True]      # 0.045 <= 3*0.05/3, so all three go


def test_the_denominator_is_what_is_handed_in():
    """Shrinking the set to the survivors would inflate every q-value's significance; the
    generated set is the denominator, which is why unscreened relations enter it at p = 1."""
    # p = 0.01 on its own survives; the same p among a hundred nulls does not, because the
    # threshold for the smallest of 101 is 0.05/101. Counting only the screened relations in the
    # denominator would hand that significance back for free.
    assert statistics.benjamini_hochberg([0.01], 0.05).sum() == 1
    assert statistics.benjamini_hochberg([0.01] + [1.0] * 100, 0.05).sum() == 0
    assert statistics.benjamini_hochberg([0.0001] + [1.0] * 100, 0.05).sum() == 1


def test_q_values_are_monotone_and_bounded():
    values = [0.001, 0.2, 0.02, 0.9, 0.5]
    q = statistics.q_values(values)
    assert (q <= 1.0).all()
    order = np.argsort(values)
    assert (np.diff(q[order]) >= -1e-12).all()
    assert q[0] == pytest.approx(0.005)               # 0.001 * 5 / 1


def test_q_values_and_the_rejection_mask_agree():
    rng = np.random.default_rng(3)
    values = rng.random(500)
    values[:10] /= 10_000
    assert (statistics.q_values(values) <= 0.05).sum() == \
        statistics.benjamini_hochberg(values, 0.05).sum()


def test_an_empty_set_is_handled_rather_than_divided_by():
    assert statistics.benjamini_hochberg([], 0.05).tolist() == []
    assert statistics.q_values([]).tolist() == []
    assert statistics.expected_by_chance(0, 0.05) == 0.0


def test_what_chance_alone_would_produce():
    assert statistics.expected_by_chance(40_000, 0.05) == pytest.approx(2000.0)
    assert statistics.expected_by_chance(40_000, 0.05 * 0.05) == pytest.approx(100.0)


def test_a_block_tied_at_the_permutation_floor_needs_to_be_large_enough():
    """Why the first full run certified nothing, as arithmetic rather than as a surprise.

    A permutation test cannot return a p-value below 1/(B+1). BH rejects up to the largest rank k
    with p(k) <= k*q/m, so a block of n relations all tied at that floor passes only when
    1/(B+1) <= n*q/m, that is n >= m / ((B+1)*q). With B = 1,000, q = 0.05 and m = 20,498 that is
    410 - and the run found 14, so nothing survived. Resolution, not evidence, was the binding
    constraint, which is what the third stage exists to lift.
    """
    m, q, b = 20_498, 0.05, 1000
    floor = 1.0 / (b + 1)
    needed = m / ((b + 1) * q)
    assert 409 < needed < 411
    at_floor = 14
    values = [floor] * at_floor + [0.5] * (m - at_floor)
    assert statistics.benjamini_hochberg(values, q).sum() == 0
    # The same evidence with a block past the threshold is certified.
    big = [floor] * 411 + [0.5] * (m - 411)
    assert statistics.benjamini_hochberg(big, q).sum() == 411
    # And so are the same 14, once a hundred thousand draws can express how small their p is.
    finer = [1.0 / 100_001] * at_floor + [0.5] * (m - at_floor)
    assert statistics.benjamini_hochberg(finer, q).sum() == at_floor


def test_the_floor_is_the_only_place_more_draws_can_help():
    """A relation already beaten once in a thousand sits near 1e-3 whatever B becomes; one never
    beaten is bounded by the method. Only the second kind is worth re-drawing."""
    never = statistics.NullDraws.of([0.0] * 1000, 1.0)
    once = statistics.NullDraws.of([0.0] * 999 + [2.0], 1.0)
    assert never.at_least == 0 and once.at_least == 1
    assert never.p_value == pytest.approx(1 / 1001)
    assert once.p_value == pytest.approx(2 / 1001)
    # Ten times the draws moves the first by two orders of magnitude and the second not at all.
    assert statistics.NullDraws.of([0.0] * 100_000, 1.0).p_value == pytest.approx(1 / 100_001)
    assert statistics.NullDraws.of([0.0] * 99_900 + [2.0] * 100, 1.0).p_value == \
        pytest.approx(101 / 100_001, rel=1e-6)

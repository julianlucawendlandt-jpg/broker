"""The four validation gates' decision rules, and the planted-truth injection."""
from __future__ import annotations

import numpy as np
import pytest
from scipy import sparse

from gates import g1_planted, g2_null, g3_extrapolation, g4_parity
from vcclib.seeds import SeedPath


def _path(**keys: object) -> SeedPath:
    return SeedPath.root(20251218).then(phase="t", **keys)


def test_injection_keeps_counts_integral(counts_matrix) -> None:
    """The scorer takes counts; a fractional count is not a count, and it checks."""
    injected = g1_planted.inject(counts_matrix, rows=range(40), genes=(1, 3, 5),
                                 log2_fold_change=1.0, seed_path=_path(m=1))
    assert sparse.issparse(injected)
    assert np.allclose(injected.data, np.rint(injected.data))
    assert np.all(injected.data >= 0)


def test_injection_only_touches_genes_the_experiment_detected(counts_matrix) -> None:
    """Inventing counts where nothing was detected plants a signal no perturbation makes."""
    before = counts_matrix.toarray() > 0
    after = g1_planted.inject(counts_matrix, rows=range(counts_matrix.shape[0]),
                              genes=(0, 1, 2), log2_fold_change=2.0,
                              seed_path=_path(m=2)).toarray() > 0
    assert not np.any(after & ~before), "a structural zero must stay zero"


def test_a_zero_magnitude_plant_changes_nothing(counts_matrix) -> None:
    """G2's construction is G1's with nothing injected, so this path must be exact."""
    injected = g1_planted.inject(counts_matrix, rows=range(20), genes=(1, 2),
                                 log2_fold_change=0.0, seed_path=_path(m=0))
    assert np.array_equal(injected.toarray(), counts_matrix.toarray())


def test_injection_leaves_other_rows_and_genes_alone(counts_matrix) -> None:
    injected = g1_planted.inject(counts_matrix, rows=range(10), genes=(3,),
                                 log2_fold_change=2.0, seed_path=_path(m=3))
    dense_before, dense_after = counts_matrix.toarray(), injected.toarray()
    assert np.array_equal(dense_before[10:], dense_after[10:]), "untouched rows changed"
    untouched = [g for g in range(dense_before.shape[1]) if g != 3]
    assert np.array_equal(dense_before[:, untouched], dense_after[:, untouched])


def test_injection_moves_expression_the_way_it_was_told_to(counts_matrix) -> None:
    rows = range(counts_matrix.shape[0])
    up = g1_planted.inject(counts_matrix, rows, (1,), 2.0, _path(m=4))
    down = g1_planted.inject(counts_matrix, rows, (1,), -2.0, _path(m=5))
    assert up[:, 1].sum() > counts_matrix[:, 1].sum()
    assert down[:, 1].sum() < counts_matrix[:, 1].sum()


def test_monotonicity_detects_a_ceiling_that_tracks_the_injected_effect() -> None:
    """G1's requirement: a larger injected effect must give a larger measured ceiling."""
    tracking = g1_planted.monotonicity({0.0: 0.0, 0.25: 0.2, 0.5: 0.4, 1.0: 0.7, 2.0: 0.9})
    assert tracking["monotone"]
    assert tracking["spearman"] == pytest.approx(1.0)


def test_monotonicity_reports_a_ceiling_that_does_not_track() -> None:
    """The failure G1 exists to catch: the ceiling ignores what was injected."""
    flat = g1_planted.monotonicity({0.0: 0.5, 0.5: 0.4, 1.0: 0.6, 2.0: 0.3})
    assert not flat["monotone"]
    assert flat["smallest_step"] < 0


def test_null_calibration_passes_at_the_nominal_rate() -> None:
    """G2: with nothing injected, the measurable rate must be 0.05 within binomial error."""
    rows = ([{"metric": "mae", "measurable": "true"}] * 5
            + [{"metric": "mae", "measurable": "false"}] * 95)
    assert g2_null.calibration(rows)[0].passes
    assert g2_null.verdict(g2_null.calibration(rows))["passes"]


def test_null_calibration_fails_when_the_split_is_confounded() -> None:
    """The failure mode the gate exists for: far more measurable than chance allows."""
    rows = ([{"metric": "mae", "measurable": "true"}] * 40
            + [{"metric": "mae", "measurable": "false"}] * 60)
    calibration = g2_null.calibration(rows)[0]
    assert not calibration.passes
    assert calibration.rate > g2_null.NOMINAL_RATE
    reason = g2_null.verdict([calibration])["reason"]
    assert "0.05" in reason


def test_null_calibration_names_the_likely_cause_of_a_failure() -> None:
    """A gate that fails without saying what to look at has not done its job."""
    rows = [{"metric": "mae", "measurable": "true"}] * 50
    assert "stratification variable omitted" in str(
        g2_null.calibration(rows)[0].as_dict()["verdict"])


def test_null_calibration_also_fails_when_the_test_has_no_power() -> None:
    """Never rejecting is as wrong as rejecting too often, and must not pass as conservative."""
    rows = [{"metric": "mae", "measurable": "false"}] * 1000
    assert not g2_null.calibration(rows)[0].passes


#: A slope needs more than one point, so the gate is exercised over a panel of perturbations
#: rather than one — which is also how it runs for real.
PANEL = tuple(f"p{i}" for i in range(12))


def test_extrapolation_calibration_accepts_a_faithful_extrapolation() -> None:
    """G3: a fit on the small rungs must predict the rung that was actually measured."""
    rungs = (25, 50, 100, 400)
    ladders = {(name, "overlap_at_N"): {m: a * m / (m + 80.0) for m in rungs}
               for name, a in zip(PANEL, np.linspace(0.3, 0.9, len(PANEL)), strict=True)}
    comparisons = g3_extrapolation.compare(ladders, dict.fromkeys(PANEL, 800))
    assert len(comparisons) == len(PANEL)
    for comparison in comparisons:
        assert comparison.predicted == pytest.approx(comparison.observed, rel=1e-5)
    body = g3_extrapolation.verdict(comparisons)
    assert body["passes"]
    assert body["metrics"]["overlap_at_N"]["slope"] == pytest.approx(1.0, abs=0.01)


def test_extrapolation_calibration_rejects_a_fit_that_misses_the_measured_rung() -> None:
    """A curve fitted to the small rungs that does not reach the measured one must fail.

    This is the real failure: the small rungs look like they are levelling off, and then the
    top rung is far above where the curve said it would be. The gate's answer is to report the
    ceilings at half size and say so, rather than to extrapolate anyway.
    """
    ladders = {(name, "overlap_at_N"): {25: 0.10, 50: 0.14, 100: 0.17, 400: 0.85}
               for name in PANEL}
    comparisons = g3_extrapolation.compare(ladders, dict.fromkeys(PANEL, 800))
    assert comparisons, "a fittable ladder should produce a comparison"
    body = g3_extrapolation.verdict(comparisons)
    assert not body["passes"]
    assert "half size" in body["reason"]


def test_a_slope_cannot_be_fitted_through_a_single_point() -> None:
    """One perturbation is not a calibration, and must not be reported as one."""
    curve = {m: 0.6 * m / (m + 80.0) for m in (25, 50, 100, 400)}
    one = g3_extrapolation.compare({("A", "overlap_at_N"): curve}, {"A": 800})
    assert not g3_extrapolation.verdict(one)["passes"]


def test_extrapolation_skips_a_ladder_it_cannot_honestly_test() -> None:
    """A fit that saw every rung is not a test of extrapolation."""
    assert g3_extrapolation.compare({("A", "mae"): {25: 0.1, 50: 0.2}}, {"A": 100}) == []


def test_aggregation_parity_recovers_the_official_direction_of_each_metric() -> None:
    """A direct test that MAE is not flipped twice, and DES and PDS not at all."""
    pytest.importorskip("cell_eval", reason="the official aggregation is the thing under test")
    from vcclib.scorer import ScoreTable

    def table(mae: float, des: float, pds: float) -> ScoreTable:
        names = [f"p{i}" for i in range(4)]
        return ScoreTable(
            values={"mae": dict.fromkeys(names, mae),
                    "overlap_at_N": dict.fromkeys(names, des),
                    "discrimination_score_l1": dict.fromkeys(names, pds)},
            scorer="test", version="test", official=False)

    baseline = g4_parity.describe_frame(table(0.03, 0.15, 0.5))
    better = g4_parity.describe_frame(table(0.02, 0.20, 0.6))
    worse = g4_parity.describe_frame(table(0.05, 0.10, 0.4))
    good = g4_parity.aggregation_parity(better, baseline)
    bad = g4_parity.aggregation_parity(worse, baseline)
    # The pipeline must reproduce the official baseline-relative score exactly, for all three.
    assert good["passes"], good["reason"]
    assert bad["passes"], bad["reason"]
    # And a model better on every metric must come out ahead, which fails if MAE is flipped
    # twice: a lower MAE would then be scored as worse.
    assert (sum(good["ours"].values()) > sum(bad["ours"].values()))
    assert good["ours"]["mae"] > 0 and bad["ours"]["mae"] == 0


def test_the_parity_gate_states_what_it_does_not_prove() -> None:
    """Arc published the metrics and the aggregation rule, but no per-metric leaderboard values."""
    body = g4_parity.verdict([], {"agrees": True}, {"within": True})
    assert "leaderboard" in str(body).lower()

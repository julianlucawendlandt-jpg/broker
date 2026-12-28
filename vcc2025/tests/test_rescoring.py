"""Phase 3: attainment's normalisation, its anomalies, and the headroom set's three clauses."""
from __future__ import annotations

import math

import pytest

from phase3_rescoring import attainment, headroom


def _reference(metric: str, ceiling: float = 0.6, null: float = 0.1,
               measurable: bool = True) -> attainment.Reference:
    names = ["A", "B", "C"]
    return attainment.Reference(
        metric=metric, null=dict.fromkeys(names, null),
        ceiling=dict.fromkeys(names, ceiling),
        measurable=dict.fromkeys(names, measurable),
        n_cells=dict.fromkeys(names, 1000.0), effect=dict.fromkeys(names, 4.0))


def test_attainment_is_zero_at_the_null_and_one_at_the_ceiling() -> None:
    assert attainment.attainment(0.1, 0.1, 0.6) == pytest.approx(0.0)
    assert attainment.attainment(0.6, 0.1, 0.6) == pytest.approx(1.0)
    assert attainment.attainment(0.35, 0.1, 0.6) == pytest.approx(0.5)


def test_attainment_reads_the_same_way_for_mae_without_flipping_anything() -> None:
    """Lower is better for MAE, so both ends of the span are negative and the ratio is not.

    No metric is flipped by hand anywhere in this pipeline; subtracting the null from both ends
    is what makes one formula serve all three.
    """
    null, ceiling = 0.05, 0.02  # a smaller error is a better ceiling
    assert attainment.attainment(0.05, null, ceiling) == pytest.approx(0.0)
    assert attainment.attainment(0.02, null, ceiling) == pytest.approx(1.0)
    assert attainment.attainment(0.035, null, ceiling) == pytest.approx(0.5)


def test_attainment_is_undefined_when_the_ceiling_equals_the_null() -> None:
    """Nothing is measurable there, so the ratio would divide noise by noise."""
    assert math.isnan(attainment.attainment(0.3, 0.2, 0.2))


def test_a_score_above_the_ceiling_is_kept_and_flagged_not_clipped() -> None:
    """Clipping would hide the evidence and present the artefact as a success."""
    reference = _reference("overlap_at_N")
    rows = attainment.rows("suspect", {"A": 0.9}, reference, {"A": 9})
    assert rows[0]["attainment"] > 1.0
    assert rows[0]["anomalous"]
    assert "investigate" in str(rows[0]["note"])
    assert attainment.anomalies(rows) == [dict(rows[0])]


def test_a_score_below_the_null_gives_negative_attainment() -> None:
    """Worse than a plausible wrong answer is a real result and is reported as one."""
    rows = attainment.rows("bad", {"A": 0.0}, _reference("overlap_at_N"), {"A": 0})
    assert rows[0]["attainment"] < 0.0
    assert not rows[0]["anomalous"]


def test_ceiling_deciles_put_the_best_measured_last_whatever_the_metric() -> None:
    names = [f"p{i}" for i in range(20)]
    rising = attainment.Reference(
        metric="overlap_at_N", null=dict.fromkeys(names, 0.0),
        ceiling={n: i / 20 for i, n in enumerate(names)},
        measurable=dict.fromkeys(names, True), n_cells=dict.fromkeys(names, 1.0),
        effect=dict.fromkeys(names, 1.0))
    falling = attainment.Reference(
        metric="mae", null=dict.fromkeys(names, 1.0),
        ceiling={n: i / 20 for i, n in enumerate(names)},
        measurable=dict.fromkeys(names, True), n_cells=dict.fromkeys(names, 1.0),
        effect=dict.fromkeys(names, 1.0))
    assert attainment.ceiling_deciles(rising)["p19"] == 9
    assert attainment.ceiling_deciles(falling)["p19"] == 0, (
        "for MAE the largest ceiling value is the worst measured")


def test_the_non_measurable_share_is_of_the_raw_score() -> None:
    """A leaderboard ranks on the raw score, so this is what says if it measured anything."""
    reference = _reference("overlap_at_N")
    rows = attainment.rows("m", {"A": 0.4, "B": 0.4, "C": 0.4}, reference, {})
    for row in rows[1:]:
        row["measurable"] = False
    share = attainment.non_measurable_share("m", rows, reference)
    assert share["n_non_measurable"] == 2
    assert share["share_from_non_measurable"] == pytest.approx(2 / 3)


def test_headroom_requires_all_three_clauses() -> None:
    names = ["real_big_missed", "not_measurable", "small_ceiling", "already_solved"]
    ceilings = {"real_big_missed": 0.9, "not_measurable": 0.9, "small_ceiling": 0.1,
                "already_solved": 0.9}
    q = {"real_big_missed": 0.001, "not_measurable": 0.5, "small_ceiling": 0.001,
         "already_solved": 0.001}
    best = {"real_big_missed": 0.1, "not_measurable": 0.1, "small_ceiling": 0.1,
            "already_solved": 0.95}
    rows = [{"model": "m", "metric": "overlap_at_N", "target_gene": n, "attainment": v}
            for n, v in best.items()]
    built = headroom.build("overlap_at_N", rows, q, ceilings, sign=1,
                           covariates={n: {} for n in names})
    assert [m["target_gene"] for m in built.members] == ["real_big_missed"]
    assert built.n_considered == 4
    assert built.n_measurable == 3
    assert built.n_upper_tertile == 2


def test_the_headroom_funnel_is_reported() -> None:
    """Each clause's effect must be visible, not just the surviving list."""
    built = headroom.build("overlap_at_N", [], {}, {}, 1, {})
    report = built.as_dict()
    assert set(report["funnel"]) == {"considered", "measurable_at_q",
                                     "and_upper_tertile_ceiling",
                                     "and_best_attainment_below_threshold"}
    assert "panel" in report["caveat"]


def test_best_attainment_is_taken_across_every_model() -> None:
    """'No model captures it' means no model, so one model finding it removes the member."""
    rows = [{"model": "weak", "metric": "overlap_at_N", "target_gene": "A",
             "attainment": 0.1},
            {"model": "strong", "metric": "overlap_at_N", "target_gene": "A",
             "attainment": 0.8}]
    built = headroom.build("overlap_at_N", rows, {"A": 0.001}, {"A": 0.9}, 1, {"A": {}})
    assert built.members == ()
    assert built.models == ("strong", "weak")


def test_tertiles_are_oriented_so_two_is_always_best_measured() -> None:
    ceilings = {f"p{i}": float(i) for i in range(9)}
    assert headroom.tertiles(ceilings, 1)["p8"] == 2
    assert headroom.tertiles(ceilings, -1)["p8"] == 0

"""Comparing two pair-level runs."""
from __future__ import annotations

from signalstudy.pairs.compare import compare, summarise

COLS = ("rank", "name", "family", "origin", "n_marked", "gain_per_read",
        "gain_over_pairing_null", "survives")


def _row(rank, name, gain, survives, family="gene set", origin="listed",
         marked=100) -> dict:
    return {"rank": rank, "name": name, "family": family, "origin": origin,
            "n_marked": str(marked), "gain_per_read": str(gain),
            "gain_over_pairing_null": "100", "survives": survives}


def test_replication_is_counted_only_over_what_held_before():
    before = {r["name"]: r for r in [
        _row("00001", "kept", 1e-5, "both"),
        _row("00002", "lost", 9e-6, "both"),
        _row("00003", "never", 1e-8, "neither"),
    ]}
    after = {r["name"]: r for r in [
        _row("00001", "kept", 1.1e-5, "both"),
        _row("00004", "lost", 8e-6, "genes only"),
        _row("00003", "never", 2e-8, "both"),
        _row("00002", "fresh", 5e-6, "both"),
    ]}
    found = summarise(compare(before, after))
    assert found["cleared_both_before"] == 2
    assert found["replicated"] == 1
    assert found["replication_rate"] == 0.5
    assert found["lost"] == 1 and found["lost_names"] == ["lost"]
    assert found["promoted_by_the_larger_run"] == 1        # "never" went neither -> both
    assert found["new_and_clearing_both"] == 1 and found["new_names"] == ["fresh"]


def test_a_hypothesis_only_the_larger_run_can_pose_is_marked_new():
    rows = compare({}, {"fresh": _row("00001", "fresh", 1e-5, "both")})
    assert [r["status"] for r in rows] == ["only_after"]
    assert rows[0]["gain_before"] == "" and rows[0]["gain_ratio"] == ""


def test_rank_change_is_positive_when_a_hypothesis_moves_up():
    rows = compare({"x": _row("00050", "x", 1e-6, "both")},
                   {"x": _row("00007", "x", 2e-6, "both")})
    assert rows[0]["rank_change"] == 43
    assert rows[0]["gain_ratio"] == 2.0

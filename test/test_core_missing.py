"""CR-1 (discovery spec 5.4, docs/SPEC_CHANGES.md SC-45): a CONTINUOUS feature may be NaN at
every position of a unit; the planner leaves such units out of every task that uses the
feature and of no other task (CO-01)."""
from __future__ import annotations

import dataclasses

import numpy as np
import pytest

import inputs
from core import planner
from core import types as t


def with_score(ds: t.ReplicatedCounts, missing: np.ndarray) -> t.ReplicatedCounts:
    """ds with a CONTINUOUS hypothesis "score", NaN at every position of the `missing` units."""
    rng = np.random.default_rng(7)
    values = [np.full(u.length, np.nan) if gone else np.full(u.length, rng.normal())
              for u, gone in zip(ds.units, missing, strict=True)]
    score = t.Feature(kind="CONTINUOUS", values=values)
    return dataclasses.replace(ds, hypotheses={**ds.hypotheses, "score": score})


def units_of(result: t.ResultSet, h: str) -> set[str]:
    return {g.unit for pair in result.value("T4", h).per_pair for g in pair.unit_gains}


def test_co01_missing_values_leave_only_the_tasks_that_use_them():
    base, _ = inputs.synthetic(N=100, U=50, seed=1)
    missing = np.random.default_rng(3).random(len(base.units)) < 0.3
    ds = with_score(base, missing)
    assert ds.feature("score").missing.tolist() == missing.tolist()
    spec = inputs.spec(n_perm=9, n_sim=5, n_boot=20, bin_widths=(1,), depth_fractions=(1.0,),
                       hypotheses=("pause", "score"))
    both = planner.run(ds, spec)
    alone = planner.run(ds, dataclasses.replace(spec, hypotheses=("pause",)))

    complete = {u.id for u, gone in zip(ds.units, missing, strict=True) if not gone}
    assert units_of(both, "score") == units_of(both, "pause") & complete
    assert both.value("T4", "score").n_units < both.value("T4", "pause").n_units
    for task, h in [("T1", None), ("T2", None), ("T3", None), ("T8", None), ("T4", "pause"),
                    ("T5", "pause"), ("T10", "pause")]:
        assert both.outcomes[(task, h)] == alone.outcomes[(task, h)], (task, h)
    assert both.value("T10", "score").label != "NOT_EVALUATED"


def test_co01_a_feature_missing_everywhere_is_not_evaluated():
    base, _ = inputs.synthetic(N=100, U=50, seed=1)
    ds = with_score(base, np.ones(len(base.units), dtype=bool))
    spec = inputs.spec(n_perm=9, n_sim=5, n_boot=20, bin_widths=(1,), depth_fractions=(1.0,),
                       hypotheses=("score",))
    result = planner.run(ds, spec)
    verdict = result.value("T10", "score")
    assert (verdict.label, verdict.reason) == ("NOT_EVALUATED", "NO_HELD_OUT_GROUP")
    assert {result.outcomes[(task, "score")].reason for task in ("T4", "T6", "T7", "T11")} == {
        "NO_HELD_OUT_GROUP"}


def test_co01_partly_missing_units_are_refused():
    base, _ = inputs.synthetic(N=100, U=50, seed=1)
    values = [np.zeros(u.length) for u in base.units]
    values[0] = np.where(np.arange(base.units[0].length) == 0, np.nan, 0.0)
    with pytest.raises(t.InvalidDataset, match="NaN at every position"):
        dataclasses.replace(base, hypotheses={"score": t.Feature("CONTINUOUS", values)})

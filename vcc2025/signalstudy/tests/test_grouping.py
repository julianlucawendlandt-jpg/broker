"""The grouping layer: labels come from the artifact, and the batched score equals the single
one."""
from __future__ import annotations

import numpy as np
import pytest

from signalstudy import grouping


def test_labels_come_from_the_artifact(layout):
    field = layout.field("knockdown_efficacy")
    labels = grouping.labels_for(field.artifact, layout.sequences, layout.alphabet)
    assert np.array_equal(labels, layout.levels_of("knockdown_efficacy"))


def test_batch_gain_equals_the_single_call(tensor, layout, unit_keys):
    rng = np.random.default_rng(2)
    rows = []
    for size in (12, 20, 30, 25, 18):
        members = rng.choice(len(unit_keys), size, replace=False)
        indicator = np.zeros(len(unit_keys))
        indicator[members] = 1.0
        rows.append(indicator)
    batched = grouping.batch_gain(tensor.counts, np.stack(rows), chunk=2)
    single = [grouping.gain(tensor.counts, row.astype(np.int64)).gain_per_read for row in rows]
    assert np.allclose(batched, single, rtol=0, atol=0)


def test_the_planted_attribute_outscores_the_others(tensor, layout):
    """The planted grouping wins by a wide margin, but the others do not sit at zero.

    A grouping that is independent of the planted one still earns a real gain: a unit's profile
    is the same in both replicates, so any group's composition of planted levels is the same on
    the fitting side and the scoring side, and the group mean carries that composition. Only a
    grouping that is re-drawn between the replicates scores nothing. This is why the study needs
    the ranking and the stability measurement rather than a test of "is the gain positive".
    """
    scores = {f.name: grouping.gain(tensor.counts,
                                    layout.levels_of(f.name)).gain_per_read
              for f in layout.fields}
    best = max(scores, key=lambda name: scores[name])
    runner_up = max(v for k, v in scores.items() if k != best)
    assert best == "knockdown_efficacy"
    assert scores[best] > 5 * runner_up
    assert runner_up > 0


def test_support_needs_two_groups_and_a_floor():
    labels = np.array([0] * 12 + [1] * 9)
    assert not grouping.supported(labels, 10)
    assert grouping.supported(labels, 9)
    assert not grouping.supported(np.zeros(40, dtype=np.int64), 1)


def test_dropped_units_leave_the_objective(tensor, layout):
    labels = layout.levels_of("knockdown_efficacy").copy()
    labels[:5] = grouping.DROPPED
    result = grouping.gain(tensor.counts, labels)
    whole = grouping.gain(tensor.counts, layout.levels_of("knockdown_efficacy"))
    assert result.n_reads_scored < whole.n_reads_scored
    assert grouping.DROPPED not in grouping.group_sizes(labels)


def test_a_non_integer_artifact_value_is_refused(layout):
    density = {**layout.field("median_depth").artifact, "mode": "density"}
    with pytest.raises(ValueError, match="count and presence"):
        grouping.labels_for(density, layout.sequences, layout.alphabet)


def test_describe_renders_sizes(layout):
    sizes = grouping.group_sizes(layout.levels_of("knockdown_efficacy"))
    assert grouping.describe(sizes) == "0:15|1:15|2:15|3:15"

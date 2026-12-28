"""The encoding's one guarantee: a candidate's artifact reads back the grouping it was built
from. Everything else in the study rests on it."""
from __future__ import annotations

import numpy as np
import pytest

from signalstudy import attributes as pre
from signalstudy import encoding
from signalstudy.errors import EncodingError


def test_every_field_artifact_reads_back_its_levels(layout, values):
    for field in layout.fields:
        back = layout.levels_of(field.name)
        assert back.min() == 0
        assert back.max() == field.levels - 1
        assert sorted(np.bincount(back)) == sorted(field.group_sizes)


def test_quartiles_are_quartiles(layout):
    field = layout.field("knockdown_efficacy")
    assert field.levels == 4
    assert sum(field.group_sizes) == len(layout.unit_keys)
    assert max(field.group_sizes) - min(field.group_sizes) <= 1


def test_barcodes_are_distinct_and_membership_is_exact(layout, unit_keys):
    members = list(unit_keys[3:17])
    artifact = layout.barcode.artifact(layout.codes_of(members))
    found = encoding.score_artifact(artifact, layout.sequences, layout.alphabet)
    expected = np.array([1.0 if key in set(members) else 0.0 for key in unit_keys])
    assert np.array_equal(found, expected)
    assert layout.barcode.members_of(artifact) == frozenset(layout.codes_of(members))


def test_a_level_field_artifact_is_not_read_as_a_barcode(layout):
    assert layout.barcode.members_of(layout.field("median_depth").artifact) == frozenset()


def test_support_collapses_a_sparse_level(unit_keys):
    """Half the units sit at zero, so two of the four quartile edges coincide and the bins that
    survive must still each hold at least the minimum support."""
    skewed = [0.0] * (len(unit_keys) // 2) + [float(j) for j in range(len(unit_keys) // 2)]
    attribute = pre.Attribute("skewed", "x", "quantile", "", quantiles=4)
    layout = encoding.build(unit_keys, {"skewed": skewed}, (attribute,))
    sizes = layout.field("skewed").group_sizes
    assert min(sizes) >= pre.MIN_SUPPORT
    assert len(sizes) >= 2
    assert sum(sizes) == len(unit_keys)


def test_a_mass_at_one_value_does_not_swallow_the_tail(unit_keys):
    """The bug side="right" caused: every unit on a cut edge moves up a bin, so a zero-inflated
    attribute becomes constant and its tail is lost."""
    mass = [0.0] * (len(unit_keys) - 20) + [5.0] * 20
    attribute = pre.Attribute("zeroish", "x", "quantile", "", quantiles=4)
    layout = encoding.build(unit_keys, {"zeroish": mass}, (attribute,))
    field = layout.field("zeroish")
    assert field.levels == 2
    assert field.group_sizes == (len(unit_keys) - 20, 20)


def test_a_constant_attribute_is_dropped_with_a_note(unit_keys):
    attribute = pre.Attribute("flat", "x", "quantile", "")
    layout = encoding.build(unit_keys, {"flat": [1.0] * len(unit_keys)}, (attribute,))
    assert layout.fields == ()
    assert any("one level only" in note for note in layout.notes)


def test_categorical_collapses_rare_levels(unit_keys):
    names = [f"b{j}" for j in range(len(unit_keys) - 20)] + ["big"] * 20
    attribute = pre.Attribute("many", "x", "categorical", "")
    layout = encoding.build(unit_keys, {"many": names}, (attribute,))
    field = layout.field("many")
    assert min(field.group_sizes) >= pre.MIN_SUPPORT
    assert any("other" in label for label in field.level_labels)


def test_barcode_width_covers_the_units():
    assert encoding.barcode_width(145) == 4
    assert encoding.barcode_width(18_533) == 8
    assert 4 ** encoding.barcode_width(18_533) >= 18_533


def test_a_partition_too_large_to_name_is_refused(layout):
    wide = encoding.Barcode(start=0, width=8)
    codes = [wide.code(j) for j in range(encoding.MAX_MEMBERS + 1)]
    with pytest.raises(EncodingError, match="above the"):
        wide.artifact(codes)


def test_the_layout_digest_follows_the_encoding(unit_keys, values, layout):
    other = dict(values)
    other["median_depth"] = list(reversed(other["median_depth"]))
    assert encoding.build(unit_keys, other, pre.ATTRIBUTES).digest != layout.digest


def test_the_barcode_shortcut_equals_score_artifact(layout, unit_keys):
    """The module reads a discovered candidate's values off the units' codes instead of
    re-encoding every sequence. The two must give the same numbers, or the run would be ranked
    on one quantity and screened on another."""
    codes = layout.barcode.codes_in(layout.sequences)
    for size in (11, 23, len(unit_keys) - 12):
        artifact = layout.barcode.artifact(layout.codes_of(list(unit_keys[:size])))
        fast = layout.barcode.values(codes, artifact)
        slow = encoding.score_artifact(artifact, layout.sequences, layout.alphabet)
        assert np.array_equal(fast, slow)


def test_the_shortcut_ignores_a_level_field_artifact(layout):
    """A level field's artifact names `C`, which is not a barcode, so the shortcut returns zeros
    rather than a wrong grouping; the module only ever applies it to barcode artifacts."""
    codes = layout.barcode.codes_in(layout.sequences)
    found = layout.barcode.values(codes, layout.field("median_depth").artifact)
    assert not found.any()


def test_the_position_map_is_built_once(layout):
    assert layout._position_of is layout._position_of
    assert layout._position_of[layout.unit_keys[7]] == 7

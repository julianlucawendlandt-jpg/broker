"""The feature table as unit-level attributes."""
from __future__ import annotations

import numpy as np
import pytest

from signalstudy.featurespace import unitlevel
from signalstudy.inputs import Inputs
from signalstudy.tensor import CountsTensor

UNITS = tuple(f"K{i:02d}" for i in range(60))


@pytest.fixture
def features(tmp_path):
    """A features.tsv holding one column of each shape the bridge has to decide about."""
    rows = ["\t".join(("gene", "basal_mean", "chromosome", "ensembl_id", "paralogs",
                       "knockdown_efficacy", "thin", "flat"))]
    for position, unit in enumerate(UNITS):
        rows.append("\t".join((
            unit, f"{position * 0.5:.3f}", f"chr{position % 6 + 1}", f"ENSG{position:05d}",
            f"P{position};P{position + 1}", f"{-position / 10:.2f}",
            "7" if position < 5 else "", "same")))
    rows.append("\t".join(("NOT_A_UNIT", "9.9", "chr1", "ENSG99999", "P1", "-1.0", "", "same")))
    path = tmp_path / "features.tsv"
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def found():
    counts = np.ones((2, len(UNITS), 12), dtype=np.int64)
    tensor = CountsTensor(counts=counts, unit_keys=UNITS,
                          bin_names=tuple(f"G{j}" for j in range(12)))
    return Inputs(tensor=tensor, values={"existing": [1.0] * len(UNITS)},
                  declared=(), mapping="perturbations")


def test_a_numeric_column_becomes_a_quantile_attribute(features, found):
    merged = unitlevel.merge(found, features, UNITS)
    built = {a.name: a for a in merged.declared}
    assert built[f"{unitlevel.PREFIX}basal_mean"].kind == "quantile"
    assert merged.values[f"{unitlevel.PREFIX}basal_mean"][:3] == [0.0, 0.5, 1.0]
    assert built[f"{unitlevel.PREFIX}basal_mean"].source == "features.tsv:basal_mean"


def test_a_label_column_becomes_a_categorical_attribute(features, found):
    merged = unitlevel.merge(found, features, UNITS)
    built = {a.name: a for a in merged.declared}
    assert built[f"{unitlevel.PREFIX}chromosome"].kind == "categorical"
    assert merged.values[f"{unitlevel.PREFIX}chromosome"][0] == "chr1"


def test_the_three_columns_already_in_the_frozen_list_are_not_added_again(features, found):
    """Testing one hypothesis under two names would inflate every correction's denominator."""
    merged = unitlevel.merge(found, features, UNITS)
    names = {a.name for a in merged.declared}
    assert f"{unitlevel.PREFIX}knockdown_efficacy" not in names
    assert "already in the frozen list" in merged.notes[-1]


def test_a_set_column_is_not_a_unit_grouping(features, found):
    merged = unitlevel.merge(found, features, UNITS)
    assert f"{unitlevel.PREFIX}paralogs" not in {a.name for a in merged.declared}
    left = unitlevel.summary(features, UNITS)["not_carried_over"]
    assert "set-valued" in left["paralogs"]


def test_a_column_with_one_level_per_unit_is_not_a_grouping(features, found):
    """`ensembl_id` names each unit rather than grouping any of them."""
    merged = unitlevel.merge(found, features, UNITS)
    assert f"{unitlevel.PREFIX}ensembl_id" not in {a.name for a in merged.declared}
    assert "distinct levels" in unitlevel.summary(features, UNITS)["not_carried_over"]["ensembl_id"]


def test_a_column_too_thin_to_group_is_left_out_with_the_count(features, found):
    left = unitlevel.summary(features, UNITS)["not_carried_over"]
    assert left["thin"] == f"only 5 of {len(UNITS)} units have a value"


def test_a_constant_column_is_kept_as_a_categorical_not_a_quantile(features, found):
    """One level cannot be binned into quartiles, but it is still declared, so the ranked table
    shows that it was tested and earned nothing."""
    built = {a.name: a for a in unitlevel.merge(found, features, UNITS).declared}
    assert built[f"{unitlevel.PREFIX}flat"].kind == "categorical"


def test_a_unit_the_table_does_not_hold_gets_no_value_rather_than_a_wrong_one(found, features):
    """A unit absent from the table is never given another unit's value. For a numeric column the
    gap sends it down the binning path and it becomes `missing`; for a label column it stays
    `None`, which the categorical encoder reads as its own level."""
    keys = ("K00", "MISSING", *UNITS[2:])
    merged = unitlevel.merge(found, features, keys)
    assert merged.values[f"{unitlevel.PREFIX}basal_mean"][1] == "missing"
    assert merged.values[f"{unitlevel.PREFIX}chromosome"][1] is None


def test_the_existing_attributes_are_kept_untouched(features, found):
    merged = unitlevel.merge(found, features, UNITS)
    assert merged.values["existing"] == found.values["existing"]
    assert merged.mapping == found.mapping
    assert merged.tensor is found.tensor


def test_a_file_that_is_not_a_feature_table_is_refused(tmp_path, found):
    path = tmp_path / "other.tsv"
    path.write_text("a\tb\n1\t2\n", encoding="utf-8")
    with pytest.raises(Exception, match="no 'gene' column"):
        unitlevel.merge(found, path, UNITS)


def test_a_numeric_column_with_a_gap_is_binned_here_with_missing_as_its_own_level(found,
                                                                                  tmp_path):
    """The encoder refuses a non-finite quantile value, and rightly. One knocked-out gene has no
    GENCODE model, so dropping every column with a gap would cost almost the whole table for the
    sake of one gene. The column is binned here instead and the gap becomes a level."""
    rows = ["gene\tn_exons"]
    for position, unit in enumerate(UNITS):
        rows.append(f"{unit}\t" + ("" if position == 3 else str(position)))
    path = tmp_path / "features.tsv"
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    merged = unitlevel.merge(found, path, UNITS)
    built = {a.name: a for a in merged.declared}[f"{unitlevel.PREFIX}n_exons"]
    assert built.kind == "categorical"
    got = merged.values[f"{unitlevel.PREFIX}n_exons"]
    assert got[3] == "missing"
    assert None not in got
    assert set(got) - {"missing"} <= {f"q{i}" for i in range(1, unitlevel.QUANTILES + 1)}
    # and the bins are the quantile bins, so the grouping is the one a quantile would have made
    assert got[0] == "q1" and got[-1] == f"q{unitlevel.QUANTILES}"


def test_a_complete_numeric_column_stays_an_ordered_quantile_attribute(features, found):
    """Only the incomplete ones are rebinned; a complete column keeps its cut points, which the
    report prints."""
    built = {a.name: a for a in unitlevel.merge(found, features, UNITS).declared}
    assert built[f"{unitlevel.PREFIX}basal_mean"].kind == "quantile"

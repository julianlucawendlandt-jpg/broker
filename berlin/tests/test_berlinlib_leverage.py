"""The pre-check that decides whether a null can move a hypothesis at all.

Every use case runs `leverage` before it fits anything, and three of them pick their null by it,
so the three shares and the `decisive`/`usable` rule are tested here directly rather than only
through a use case.
"""
from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from berlinlib.leverage import USABLE, Leverage, leverage
from berlinlib.numbers_de import decimal, euro, thousands
from core.types import Feature

POSITIONS, UNITS = "POSITIONS", "UNITS"


def binary(*rows: Sequence[int]) -> Feature:
    return Feature(kind="BINARY", values=tuple(np.array(r, dtype=np.int64) for r in rows))


def labels(*rows: Sequence[int]) -> tuple:
    return tuple(np.array(r, dtype=np.int64) for r in rows)


class TestWithinStrata:
    def test_a_feature_constant_inside_every_stratum_cannot_be_shuffled(self) -> None:
        """Two strata of two positions each, the feature constant in both: nothing to exchange."""
        item = leverage(binary([1, 1, 0, 0]), labels([0, 0, 1, 1]), "h", POSITIONS)
        assert item.within_strata == 0.0
        assert item.decisive == 0.0 and not item.usable

    def test_a_feature_that_varies_inside_a_stratum_can_be_shuffled(self) -> None:
        item = leverage(binary([1, 0, 1, 0]), labels([0, 0, 1, 1]), "h", POSITIONS)
        assert item.within_strata == 1.0
        assert item.usable and item.stratified

    def test_the_share_counts_cells_not_units(self) -> None:
        """One unit with four strata, one of them movable: a quarter."""
        item = leverage(binary([1, 0, 1, 1, 0, 0, 1, 1]),
                        labels([0, 0, 1, 1, 2, 2, 3, 3]), "h", POSITIONS)
        assert item.within_strata == 0.25


class TestWithinUnits:
    def test_an_unstratified_null_asks_the_whole_unit(self) -> None:
        item = leverage(binary([1, 1, 0, 0], [1, 1, 1, 1]), None, "h", POSITIONS)
        assert item.within_units == 0.5          # the first unit varies, the second does not
        assert item.stratified is False
        assert item.decisive == item.within_units

    def test_a_feature_constant_in_every_unit_leaves_the_null_empty(self) -> None:
        item = leverage(binary([1, 1, 1], [0, 0, 0]), None, "h", POSITIONS)
        assert item.within_units == 0.0 and not item.usable
        assert item.between_units == 1.0         # but the UNITS null would have everything to do


class TestBetweenUnits:
    def test_units_carrying_the_same_array_cannot_be_exchanged(self) -> None:
        item = leverage(binary([1, 0, 1], [1, 0, 1], [1, 0, 1]), None, "h", UNITS)
        assert item.between_units == 0.0 and not item.usable

    def test_a_single_differing_unit_is_counted_against_the_rest(self) -> None:
        item = leverage(binary([1, 0, 1], [1, 0, 1], [0, 1, 0]), None, "h", UNITS)
        assert item.between_units == 0.5         # one of the two units after the first differs
        assert item.usable

    def test_one_unit_alone_has_nothing_to_exchange_with(self) -> None:
        item = leverage(binary([1, 0, 1]), None, "h", UNITS)
        assert item.between_units == 0.0 and not item.usable


class TestDecisiveNumber:
    def test_the_units_null_reads_the_share_between_units(self) -> None:
        item = Leverage(hypothesis="h", within_strata=1.0, between_units=0.3, null=UNITS,
                        within_units=1.0)
        assert item.decisive == 0.3

    def test_a_stratified_positions_null_reads_the_share_inside_the_strata(self) -> None:
        item = Leverage(hypothesis="h", within_strata=0.2, between_units=1.0, null=POSITIONS,
                        within_units=1.0, stratified=True)
        assert item.decisive == 0.2

    def test_an_unstratified_positions_null_reads_the_share_inside_the_units(self) -> None:
        item = Leverage(hypothesis="h", within_strata=0.0, between_units=1.0, null=POSITIONS,
                        within_units=0.7, stratified=False)
        assert item.decisive == 0.7

    def test_the_threshold_is_a_share_not_a_count(self) -> None:
        under = Leverage(hypothesis="h", within_strata=0.0, between_units=USABLE, null=UNITS)
        over = Leverage(hypothesis="h", within_strata=0.0, between_units=USABLE * 2, null=UNITS)
        assert not under.usable and over.usable

    def test_the_table_row_names_all_three_shares_and_the_decisive_one(self) -> None:
        row = Leverage(hypothesis="h", within_strata=0.1, between_units=0.2, null=UNITS,
                       within_units=0.3).as_dict()
        assert row["beweglichkeit_in_schichten"] == 0.1
        assert row["beweglichkeit_in_einheiten"] == 0.3
        assert row["beweglichkeit_zwischen_einheiten"] == 0.2
        assert row["massgeblich"] == 0.2 and row["testbar"] is True


class TestContinuousFeatures:
    def test_a_continuous_feature_is_compared_by_value_not_by_identity(self) -> None:
        feature = Feature(kind="CONTINUOUS",
                          values=(np.array([0.5, 0.5, 0.5]), np.array([0.5, 0.5, 0.5])))
        assert leverage(feature, None, "h", UNITS).between_units == 0.0

    def test_two_different_continuous_profiles_can_be_exchanged(self) -> None:
        feature = Feature(kind="CONTINUOUS",
                          values=(np.array([0.1, 0.9, 0.5]), np.array([0.9, 0.1, 0.5])))
        item = leverage(feature, None, "h", UNITS)
        assert item.between_units == 1.0 and item.within_units == 1.0


class TestGermanNumbers:
    def test_thousands_use_a_full_stop(self) -> None:
        assert thousands(1_062_621) == "1.062.621"
        assert thousands(999) == "999"
        assert thousands(8100.0) == "8.100"

    def test_a_decimal_uses_a_comma_and_keeps_the_thousands(self) -> None:
        assert decimal(12.84) == "12,8"
        assert decimal(1234.5, 2) == "1.234,50"

    def test_money_is_whole_euro(self) -> None:
        assert euro(8100) == "8.100 EUR"

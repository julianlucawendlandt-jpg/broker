"""The bridge to the core: count accounting, unit selection and the built `ReplicatedCounts`."""
from __future__ import annotations

import pytest

from berlinlib import geo, panel, verdicts
from berlinlib.errors import PanelProblem
from core.types import FrozenMap, InvalidDataset, Verdict


def small_panel(length: int = 4) -> panel.CountPanel:
    p = panel.CountPanel(length=length, replicates=panel.independent(["2023", "2024"]))
    for unit, group in (("a1", "a"), ("a2", "a"), ("b1", "b")):
        p.declare(unit, group)
    return p


class TestAccounting:
    def test_every_count_is_accounted_for(self) -> None:
        p = small_panel()
        p.add("a1", "2023", 0, 5)
        p.add("a1", "2023", 9, 7)            # outside the axis
        p.add("zz", "2023", 0, 3)            # unknown unit
        p.add("a1", "1999", 0, 2)            # unknown replicate
        account = p.account
        assert account.as_dict() == {"offered": 17, "assigned": 5, "outside_axis": 7,
                                     "unknown_unit": 3, "unknown_replicate": 2}
        assert account.balanced

    def test_a_profile_is_added_in_one_go(self) -> None:
        p = small_panel()
        p.add_profile("b1", "2024", [1, 2, 3, 4])
        assert p.total("b1", "2024") == 10
        assert list(p.profile("b1", "2024")) == [1, 2, 3, 4]

    def test_a_profile_of_the_wrong_length_is_refused(self) -> None:
        with pytest.raises(PanelProblem, match="length 3"):
            small_panel().add_profile("a1", "2023", [1, 2, 3])

    def test_a_negative_count_is_refused(self) -> None:
        with pytest.raises(PanelProblem, match="negative"):
            small_panel().add_profile("a1", "2023", [1, -2, 3, 4])

    def test_an_unknown_unit_in_a_profile_is_accounted_not_raised(self) -> None:
        p = small_panel()
        p.add_profile("zz", "2023", [1, 1, 1, 1])
        assert p.account.unknown_unit == 4
        assert p.account.balanced


class TestUnitSelection:
    def test_complete_units_need_every_independent_replicate(self) -> None:
        p = small_panel()
        p.add_profile("a1", "2023", [1, 1, 1, 1])
        p.add_profile("a1", "2024", [2, 0, 0, 0])
        p.add_profile("a2", "2023", [5, 0, 0, 0])            # nothing in 2024
        assert p.complete_units() == ["a1"]
        assert p.filled_units() == ["a1", "a2"]
        assert p.complete_units(min_total=3) == []

    def test_keep_copies_only_the_wanted_units(self) -> None:
        p = small_panel()
        p.add_profile("a1", "2023", [1, 0, 0, 0])
        p.add_profile("b1", "2023", [0, 2, 0, 0])
        kept = p.keep(["a1"])
        assert kept.unit_ids == ("a1",)
        assert kept.total("a1", "2023") == 1
        assert kept.group_of("a1") == "a"

    def test_keeping_an_unknown_unit_is_refused(self) -> None:
        with pytest.raises(PanelProblem, match="not in the panel"):
            small_panel().keep(["nope"])

    def test_a_unit_cannot_sit_in_two_groups(self) -> None:
        p = small_panel()
        with pytest.raises(PanelProblem, match="is declared in group"):
            p.declare("a1", "other")


class TestBuild:
    def test_the_built_dataset_matches_the_panel(self) -> None:
        p = small_panel()
        p.add_profile("a1", "2023", [3, 1, 0, 0])
        p.add_profile("a1", "2024", [2, 2, 0, 0])
        p.add_profile("a2", "2023", [0, 0, 1, 1])
        p.add_profile("a2", "2024", [0, 0, 2, 0])
        p.add_profile("b1", "2023", [1, 1, 1, 1])
        p.add_profile("b1", "2024", [0, 1, 1, 0])
        dataset = p.build(provenance={"source": "test"})
        assert dataset.independent == ("2023", "2024")
        assert [u.id for u in dataset.units] == ["a1", "a2", "b1"]
        assert [u.group for u in dataset.units] == ["a", "a", "b"]
        assert all(u.length == 4 and u.anchor == 0 for u in dataset.units)
        assert list(dataset.totals("2023")) == [4, 2, 4]
        assert dataset.provenance["source"] == "test"

    def test_an_empty_panel_is_refused(self) -> None:
        empty = panel.CountPanel(length=4, replicates=panel.independent(["r"]))
        with pytest.raises(PanelProblem, match="no unit"):
            empty.build()

    def test_features_follow_the_panel_unit_order(self) -> None:
        p = small_panel()
        for unit in p.unit_ids:
            p.add_profile(unit, "2023", [1, 1, 1, 1])
            p.add_profile(unit, "2024", [1, 1, 1, 1])
        units = p.unit_ids
        flag = panel.binary_feature(units, lambda u: [int(u.startswith("a"))] * 4)
        hour = panel.categorical_feature(units, lambda u: list(range(4)), levels=4)
        amount = panel.continuous_feature(units, lambda u: [0.5, 1.5, 2.5, 3.5])
        groups = panel.stratum(units, lambda u: [0, 0, 1, 1])
        dataset = p.build(covariates={"hour": hour}, hypotheses={"flag": flag, "mm": amount},
                          strata={"half": groups})
        assert dataset.feature("flag").n_columns == 1
        assert dataset.feature("hour").n_columns == 4
        assert dataset.feature("mm").kind == "CONTINUOUS"
        assert list(dataset.feature("flag").values[0]) == [1, 1, 1, 1]      # a1
        assert list(dataset.feature("flag").values[2]) == [0, 0, 0, 0]      # b1
        assert dataset.has_strata

    def test_a_feature_of_the_wrong_length_reaches_the_core_check(self) -> None:
        p = small_panel()
        for unit in p.unit_ids:
            p.add_profile(unit, "2023", [1, 1, 1, 1])
            p.add_profile(unit, "2024", [1, 1, 1, 1])
        bad = panel.binary_feature(p.unit_ids, lambda u: [1, 0])
        with pytest.raises(InvalidDataset, match="wrong length"):
            p.build(hypotheses={"bad": bad})

    def test_pseudo_replicates_declare_their_parent(self) -> None:
        reps = (*panel.independent(["2023"]), *panel.pseudo(["2023_lft"], parent="2023"))
        p = panel.CountPanel(length=2, replicates=reps)
        p.declare("u", "g")
        p.add_profile("u", "2023", [1, 1])
        p.add_profile("u", "2023_lft", [1, 0])
        dataset = p.build()
        assert dataset.independent == ("2023",)
        assert dataset.n_independent == 1

    def test_duplicate_replicates_are_refused(self) -> None:
        with pytest.raises(PanelProblem, match="not unique"):
            panel.CountPanel(length=2, replicates=panel.independent(["r", "r"]))

    def test_a_panel_needs_a_replicate_and_a_positive_length(self) -> None:
        with pytest.raises(PanelProblem) as err:
            panel.CountPanel(length=0, replicates=())
        assert len(err.value.problems) == 2


class TestGeometry:
    def test_a_point_represents_itself(self) -> None:
        assert geo.representative_point({"type": "Point", "coordinates": [3.0, 4.0]}) == (3.0, 4.0)

    def test_a_square_has_its_centre_as_centroid(self) -> None:
        square = {"type": "Polygon",
                  "coordinates": [[[0, 0], [2, 0], [2, 2], [0, 2], [0, 0]]]}
        x, y = geo.representative_point(square)
        assert (round(x, 9), round(y, 9)) == (1.0, 1.0)

    def test_a_multipolygon_is_weighted_by_area(self) -> None:
        shape = {"type": "MultiPolygon", "coordinates": [
            [[[0, 0], [2, 0], [2, 2], [0, 2], [0, 0]]],         # area 4, centre x = 1
            [[[10, 0], [11, 0], [11, 1], [10, 1], [10, 0]]],    # area 1, centre x = 10.5
        ]}
        x, _ = geo.representative_point(shape)
        assert round(x, 9) == round((4 * 1.0 + 1 * 10.5) / 5, 9)

    def test_a_degenerate_ring_falls_back_to_the_mean_point(self) -> None:
        line = {"type": "Polygon", "coordinates": [[[0, 0], [2, 0], [0, 0]]]}
        assert geo.representative_point(line) is not None

    def test_an_empty_geometry_has_no_point(self) -> None:
        assert geo.representative_point(None) is None
        assert geo.representative_point({"type": "Polygon", "coordinates": []}) is None

    def test_nearest_distance_is_in_metres(self) -> None:
        assert geo.nearest_distance((0.0, 0.0), [(3.0, 4.0), (100.0, 0.0)]) == 5.0
        assert geo.nearest_distance((0.0, 0.0), []) == float("inf")


class TestVerdictWording:
    @pytest.mark.parametrize("label", ["RECOVERABLE", "ABSENT_AT_ADEQUATE_POWER",
                                       "UNDERPOWERED", "NON_IDENTIFIABLE", "NOT_EVALUATED"])
    def test_every_core_label_has_a_symbol_and_a_sentence(self, label: str) -> None:
        step = verdicts.light(Verdict(label=label, reason=None, modifiers=frozenset(),
                                      evidence=FrozenMap({})))
        assert step.symbol and step.label and step.sentence.endswith(".")

    def test_an_unknown_label_falls_back(self) -> None:
        step = verdicts.light(Verdict(label="WHATEVER", reason=None, modifiers=frozenset(),
                                      evidence=FrozenMap({})))
        assert step.label == "nicht geprüft"

    def test_a_description_carries_reason_modifiers_and_numbers(self) -> None:
        verdict = Verdict(label="UNDERPOWERED", reason="NO_CROSS_PAIR",
                          modifiers=frozenset({"POWER_UNKNOWN"}),
                          evidence=FrozenMap({"g_rw": 1.5e-4, "p": 0.33, "power": 0.4}))
        text = verdicts.describe("Regen", verdict)
        assert "Regen: zu wenig Daten" in text
        assert "keine zwei unabhängigen Wiederholungen" in text
        assert "keine Schätzung" in text
        assert "p = 0.3300" in text

    def test_an_unknown_reason_is_passed_through(self) -> None:
        assert verdicts.reason_text("SOMETHING_NEW") == "SOMETHING_NEW"
        assert verdicts.reason_text(None) == ""

    def test_the_traffic_light_never_relies_on_colour_alone(self) -> None:
        symbols = {step.symbol for step in verdicts.LIGHTS.values()}
        labels = {step.label for step in verdicts.LIGHTS.values()}
        assert len(symbols) == len(verdicts.LIGHTS)
        assert len(labels) == len(verdicts.LIGHTS)

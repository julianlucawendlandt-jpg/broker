"""Use case 5: reading the residents matrix, the row checks, and the neighbourhood features.

The offline tests write small matrices into a temporary cache, in exactly the published column
layout (`ZEIT;RAUMID;BEZ;PGR;BZR;PLR;E_E;E_EM;E_EW` plus the two age tilings), and read them back
through the same code path a real run uses. The tests that fetch the catalogued link and the
agency's download host are marked `network`.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np
import pytest

from berlinlib.cache import Cache
from berlinlib.errors import DataProblem, SourceUnavailable
from uc5_einwohner import analysis, dataset, features, sources

#: A small axis: four fine bands tiled by two coarse ones.
FINE = ("E_E00_01", "E_E01_06", "E_E06_18", "E_E18_110")
COARSE = ("E_EU6", "E_E6U110")


def matrix(rows: Sequence[Mapping[str, object]], *, fine: Sequence[str] = FINE,
           coarse: Sequence[str] = COARSE, period: str = "202512") -> str:
    """A residents matrix as text, in the published format (semicolons, quoted keys)."""
    header = ["ZEIT", "RAUMID", "BEZ", "PGR", "BZR", "PLR", "E_E", "E_EM", "E_EW",
              *fine, *coarse]
    lines = [";".join(f'"{name}"' for name in header)]
    for row in rows:
        values = [f'"{period}"', f'"{row["RAUMID"]}"', f'"{str(row["RAUMID"])[:2]}"',
                  f'"{str(row["RAUMID"])[2:4]}"', f'"{str(row["RAUMID"])[4:6]}"',
                  f'"{str(row["RAUMID"])[6:]}"']
        values += [str(row.get(name, "NA")) for name in ("E_E", "E_EM", "E_EW")]
        values += [str(row.get(name, "NA")) for name in (*fine, *coarse)]
        lines.append(";".join(values))
    return "\n".join(lines) + "\n"


def room(raumid: str, counts: Sequence[int], *, male: int | None = None) -> dict:
    """One consistent row: the sums are derived from `counts`, never written by hand."""
    total = sum(counts)
    men = total // 2 if male is None else male
    return {"RAUMID": raumid, "E_E": total, "E_EM": men, "E_EW": total - men,
            FINE[0]: counts[0], FINE[1]: counts[1], FINE[2]: counts[2], FINE[3]: counts[3],
            COARSE[0]: counts[0] + counts[1], COARSE[1]: counts[2] + counts[3]}


def write_matrix(cache: Cache, body: str, *, period: str = "202512") -> None:
    """A matrix in the cache, under the name `sources.residents` reads."""
    name = sources.filename(period)
    path = cache.root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    cache.adopt(name, sources.catalogue_url(period))


#: Two districts with three planning rooms each, in two Bezirksregionen per district.
def city(profiles: Mapping[str, Sequence[int]]) -> str:
    return matrix([room(raumid, counts) for raumid, counts in profiles.items()])


DISTRICT_ONE = {"01100101": (10, 40, 60, 400), "01100102": (12, 44, 66, 380),
                "01100203": (4, 10, 20, 500), "01100204": (5, 12, 22, 520)}
DISTRICT_TWO = {"02100101": (11, 42, 58, 410), "02100102": (9, 38, 62, 390),
                "02100203": (3, 11, 19, 505), "02100204": (6, 13, 21, 515)}


class TestReadingTheMatrix:
    def test_a_consistent_file_is_read_with_both_tilings(self, cache: Cache) -> None:
        write_matrix(cache, city(DISTRICT_ONE))
        read = sources.read_matrix(cache.root / sources.filename())
        assert len(read.rooms) == 4
        assert [band.column for band in read.fine] == list(FINE)
        assert [band.column for band in read.coarse] == list(COARSE)
        assert read.index == (0, 0, 1, 1)
        assert read.consistent
        assert read.residents == sum(sum(c) for c in DISTRICT_ONE.values())

    def test_the_age_bands_carry_their_bounds_and_width(self, cache: Cache) -> None:
        write_matrix(cache, city(DISTRICT_ONE))
        read = sources.read_matrix(cache.root / sources.filename())
        first, last = read.fine[0], read.fine[-1]
        assert (first.lo, first.hi, first.width) == (0, 1, 1)
        assert (last.lo, last.hi, last.width) == (18, 110, 92)
        assert first.label == "0 bis unter 1"

    def test_a_row_without_numbers_is_withheld_not_zero(self, cache: Cache) -> None:
        rows = [room("01100101", (10, 40, 60, 400)), {"RAUMID": "01100102"}]
        write_matrix(cache, matrix(rows))
        read = sources.read_matrix(cache.root / sources.filename())
        assert read.withheld == ["01100102"]
        assert len(read.rooms) == 1
        assert read.balanced
        assert any("NA" in note for note in read.notes)

    def test_a_row_outside_berlin_is_counted_separately(self, cache: Cache) -> None:
        rows = [room("01100101", (10, 40, 60, 400)), room("99100102", (1, 2, 3, 4))]
        write_matrix(cache, matrix(rows))
        read = sources.read_matrix(cache.root / sources.filename())
        assert read.unknown_district == 1
        assert read.balanced

    def test_a_file_with_no_counted_room_is_an_error(self, cache: Cache) -> None:
        write_matrix(cache, matrix([{"RAUMID": "01100101"}]))
        with pytest.raises(DataProblem):
            sources.read_matrix(cache.root / sources.filename())

    def test_a_missing_column_names_itself(self, cache: Cache) -> None:
        body = city(DISTRICT_ONE).replace('"E_EM";', "")
        lines = body.splitlines()
        body = "\n".join([lines[0], *(line.replace(";", ";", 1) for line in lines[1:])])
        write_matrix(cache, body)
        with pytest.raises(DataProblem) as found:
            sources.read_matrix(cache.root / sources.filename())
        assert any("E_EM" in problem for problem in found.value.problems)

    def test_the_reading_summarises_itself_in_german(self, cache: Cache) -> None:
        write_matrix(cache, city(DISTRICT_ONE))
        read = sources.read_matrix(cache.root / sources.filename())
        assert "Einwohner" in read.summary()
        assert "31.12.2025" in read.summary()
        assert read.as_dict()["planungsraeume"] == 4


class TestTheRowChecks:
    """The published identities: the file is checked against itself, not believed."""

    def test_a_total_that_disagrees_with_the_fine_bands_is_reported(self, cache: Cache) -> None:
        broken = room("01100101", (10, 40, 60, 400))
        broken["E_E"] = int(broken["E_E"]) + 7
        write_matrix(cache, matrix([broken, room("01100102", (1, 2, 3, 4))]))
        read = sources.read_matrix(cache.root / sources.filename())
        assert read.checks[sources.CHECKS[0]] == ["01100101"]
        assert not read.consistent

    def test_a_sex_split_that_does_not_add_up_is_reported(self, cache: Cache) -> None:
        broken = room("01100101", (10, 40, 60, 400), male=1)
        broken["E_EW"] = 1
        write_matrix(cache, matrix([broken]))
        read = sources.read_matrix(cache.root / sources.filename())
        assert read.checks[sources.CHECKS[2]] == ["01100101"]

    def test_a_coarse_band_that_is_not_the_sum_of_its_fine_bands_is_reported(
            self, cache: Cache) -> None:
        broken = room("01100101", (10, 40, 60, 400))
        broken[COARSE[0]] = int(broken[COARSE[0]]) + 1   # one person moved between the tilings
        broken[COARSE[1]] = int(broken[COARSE[1]]) - 1
        write_matrix(cache, matrix([broken]))
        read = sources.read_matrix(cache.root / sources.filename())
        assert read.checks[sources.CHECKS[3]] == ["01100101"]
        assert read.checks[sources.CHECKS[1]] == []       # the coarse total still adds up


class TestTheAgeAxis:
    def test_bands_that_leave_a_gap_are_refused(self) -> None:
        with pytest.raises(DataProblem) as found:
            sources.parse_bands(["E_E00_01", "E_E06_18", "E_EU6", "E_E6U18"])
        assert any("E_E00_01" in problem for problem in found.value.problems)

    def test_an_axis_that_does_not_start_at_zero_is_refused(self) -> None:
        with pytest.raises(DataProblem):
            sources.parse_bands(["E_E01_06", "E_E06_18", "E_EU6", "E_E6U18"])

    def test_a_file_without_age_columns_is_refused(self) -> None:
        with pytest.raises(DataProblem):
            sources.parse_bands(["ZEIT", "RAUMID", "E_E"])

    def test_the_coarse_tiling_is_read_off_the_header_not_assumed(self) -> None:
        fine, coarse = sources.parse_bands([*FINE, *COARSE, "E_E", "RAUMID"])
        assert sources.coarse_index(fine, coarse) == (0, 0, 1, 1)

    def test_a_fine_band_that_crosses_two_coarse_bands_is_refused(self) -> None:
        fine, _ = sources.parse_bands(["E_E00_10", "E_E10_110", "E_EU6", "E_E6U110"])
        _, coarse = sources.parse_bands(["E_E00_10", "E_E10_110", "E_EU6", "E_E6U110"])
        with pytest.raises(DataProblem):
            sources.coarse_index(fine, coarse)


class TestTheDesigns:
    def test_the_rooms_design_has_one_replicate_and_groups_by_district(
            self, cache: Cache) -> None:
        write_matrix(cache, city({**DISTRICT_ONE, **DISTRICT_TWO}))
        read = sources.read_matrix(cache.root / sources.filename())
        built = dataset.build_panel(read, design=dataset.RAEUME, min_total=1)
        assert built.panel.replicate_ids == (dataset.TOTAL_REPLICATE,)
        assert len(built.unit_ids) == 8
        assert {built.panel.group_of(u) for u in built.unit_ids} == {"Mitte",
                                                                    "Friedrichshain-Kreuzberg"}
        assert built.report.account.balanced

    def test_the_regions_design_splits_a_region_into_two_halves(self, cache: Cache) -> None:
        write_matrix(cache, city({**DISTRICT_ONE, **DISTRICT_TWO}))
        read = sources.read_matrix(cache.root / sources.filename())
        built = dataset.build_panel(read, design=dataset.REGIONEN, min_total=1)
        assert built.panel.replicate_ids == dataset.HALVES
        assert set(built.unit_ids) == {"011001", "011002", "021001", "021002"}
        first = built.panel.profile("011001", dataset.HALVES[0])
        second = built.panel.profile("011001", dataset.HALVES[1])
        assert int(first.sum() + second.sum()) == sum(sum(DISTRICT_ONE[r])
                                                      for r in ("01100101", "01100102"))

    def test_a_region_of_one_room_cannot_be_halved_and_says_so(self, cache: Cache) -> None:
        write_matrix(cache, city({"01100101": (10, 40, 60, 400),
                                  "01100203": (4, 10, 20, 500),
                                  "01100204": (5, 12, 22, 520),
                                  "02100101": (11, 42, 58, 410),
                                  "02100102": (9, 38, 62, 390)}))
        read = sources.read_matrix(cache.root / sources.filename())
        built = dataset.build_panel(read, design=dataset.REGIONEN, min_total=1)
        assert built.report.unsplittable == 1
        assert "011001" not in built.unit_ids
        assert any("Planungsraum" in note for note in built.report.notes)

    def test_a_room_below_the_threshold_is_not_counted(self, cache: Cache) -> None:
        write_matrix(cache, city({**DISTRICT_ONE, "01100301": (1, 1, 1, 1)}))
        read = sources.read_matrix(cache.root / sources.filename())
        built = dataset.build_panel(read, design=dataset.RAEUME, min_total=100)
        assert built.report.too_small == 1
        assert "01100301" not in built.unit_ids
        assert built.report.balanced

    def test_an_unknown_design_is_refused(self, cache: Cache) -> None:
        write_matrix(cache, city(DISTRICT_ONE))
        read = sources.read_matrix(cache.root / sources.filename())
        with pytest.raises(DataProblem):
            dataset.build_panel(read, design="BEZIRKE")

    def test_a_neighbourhood_level_below_the_unit_is_refused(self) -> None:
        with pytest.raises(DataProblem):
            dataset.parent_level_for(dataset.REGIONEN, 6)
        assert dataset.parent_level_for(dataset.REGIONEN, 4) == 4
        assert dataset.parent_level_for(dataset.RAEUME, None) == 6


class TestTheFeatures:
    def built(self, cache: Cache, *, level: int | None = None) -> dataset.AgePanel:
        write_matrix(cache, city({**DISTRICT_ONE, **DISTRICT_TWO}))
        read = sources.read_matrix(cache.root / sources.filename())
        return dataset.build_panel(read, design=dataset.RAEUME, min_total=1, level=level)

    def test_the_baseline_is_the_publishers_own_coarse_class(self, cache: Cache) -> None:
        built = self.built(cache)
        feature_set = features.build(built)
        coarse = feature_set.covariates[features.COARSE_CLASS]
        assert coarse.kind == "CATEGORICAL"
        assert coarse.levels == 2
        assert list(coarse.values[0]) == [0, 0, 1, 1]

    def test_the_band_width_is_the_same_in_every_unit(self, cache: Cache) -> None:
        built = self.built(cache)
        feature = features.band_width(built.bands, built.unit_ids)
        assert feature.kind == "CONTINUOUS"
        assert np.allclose(feature.values[0], np.log([1, 5, 12, 92]))
        assert all(np.array_equal(feature.values[0], row) for row in feature.values)

    def test_a_neighbour_profile_leaves_the_unit_itself_out(self, cache: Cache) -> None:
        built = self.built(cache)
        profiles = features.neighbour_profiles(built)
        own = np.asarray(built.units["01100101"].profile, dtype=np.float64)
        other = np.asarray(built.units["01100102"].profile, dtype=np.float64)
        expected = np.log((other + 0.5) / (other.sum() + 0.5 * len(built.bands)))
        assert np.allclose(profiles["01100101"], expected)
        assert not np.allclose(profiles["01100101"], np.log(own / own.sum()))

    def test_a_unit_without_neighbours_has_no_profile_and_is_reported(self,
                                                                      cache: Cache) -> None:
        write_matrix(cache, city({"01100101": (10, 40, 60, 400),
                                  "01100203": (4, 10, 20, 500),
                                  "02100101": (11, 42, 58, 410)}))
        read = sources.read_matrix(cache.root / sources.filename())
        built = dataset.build_panel(read, design=dataset.RAEUME, min_total=1)
        feature_set = features.build(built)
        assert feature_set.dropped["ohne_nachbarn"] == 3
        values = feature_set.hypotheses[features.NEIGHBOURS].values
        assert all(np.isnan(row).all() for row in values)

    def test_a_wider_level_makes_more_units_neighbours(self, cache: Cache) -> None:
        narrow = features.neighbour_profiles(self.built(cache))
        wide = features.neighbour_profiles(self.built(cache, level=2))
        assert not np.allclose(narrow["01100101"], wide["01100101"])

    def test_the_far_placebo_comes_from_another_district(self, cache: Cache) -> None:
        built = self.built(cache)
        pairs = features.partner_pairs(built, same_district=False)
        assert pairs
        for unit, other in pairs.items():
            assert built.units[other].district != built.units[unit].district

    def test_the_near_placebo_comes_from_the_same_district(self, cache: Cache) -> None:
        built = self.built(cache)
        pairs = features.partner_pairs(built, same_district=True)
        assert pairs
        for unit, other in pairs.items():
            assert built.units[other].district == built.units[unit].district
            assert other != unit

    def test_every_hypothesis_knows_its_null_and_its_baseline(self, cache: Cache) -> None:
        built = self.built(cache)
        feature_set = features.build(built)
        assert set(feature_set.hypotheses) == set(features.ALL_HYPOTHESES)
        for name in features.ALL_HYPOTHESES:
            assert name in features.NULL_FOR
            assert feature_set.baseline_for[name] == (features.COARSE_CLASS,)

    def test_only_the_wanted_hypotheses_are_built(self, cache: Cache) -> None:
        built = self.built(cache)
        feature_set = features.build(built, wanted=(features.BAND_WIDTH,))
        assert tuple(feature_set.hypotheses) == (features.BAND_WIDTH,)


class TestLeverage:
    """Which null can move which feature is measured, not assumed."""

    def test_the_band_width_can_only_be_moved_by_the_positions_null(self,
                                                                    cache: Cache) -> None:
        write_matrix(cache, city({**DISTRICT_ONE, **DISTRICT_TWO}))
        read = sources.read_matrix(cache.root / sources.filename())
        built = dataset.build_panel(read, design=dataset.RAEUME, min_total=1)
        feature_set = features.build(built)
        found = {lev.hypothesis: lev for lev in features.leverages(
            feature_set.hypotheses, feature_set.strata, list(features.ALL_HYPOTHESES))}
        assert found[features.BAND_WIDTH].null == "POSITIONS"
        assert found[features.BAND_WIDTH].within_units == 1.0
        assert found[features.BAND_WIDTH].between_units == 0.0
        assert found[features.BAND_WIDTH].usable

    def test_a_neighbour_profile_can_only_be_moved_by_the_units_null(self,
                                                                     cache: Cache) -> None:
        write_matrix(cache, city({**DISTRICT_ONE, **DISTRICT_TWO}))
        read = sources.read_matrix(cache.root / sources.filename())
        built = dataset.build_panel(read, design=dataset.RAEUME, min_total=1)
        feature_set = features.build(built)
        found = {lev.hypothesis: lev for lev in features.leverages(
            feature_set.hypotheses, feature_set.strata, [features.NEIGHBOURS])}
        assert found[features.NEIGHBOURS].null == "UNITS"
        assert found[features.NEIGHBOURS].between_units == 1.0
        assert found[features.NEIGHBOURS].usable


class TestThePasses:
    def test_the_hypotheses_are_grouped_by_their_null(self) -> None:
        steps = analysis.passes(list(features.ALL_HYPOTHESES))
        by_null = {step.null: set(step.hypotheses) for step in steps}
        assert by_null["POSITIONS"] == {features.BAND_WIDTH}
        assert by_null["UNITS"] == {features.NEIGHBOURS, features.PLACEBO,
                                    features.PLACEBO_NEAR}

    def test_one_pass_carries_one_baseline(self) -> None:
        steps = analysis.passes([features.NEIGHBOURS],
                                {features.NEIGHBOURS: (features.COARSE_CLASS,)})
        assert len(steps) == 1
        spec = analysis.spec_for(steps[0], analysis.QUICK)
        assert spec.baseline_covariates == (features.COARSE_CLASS,)
        assert spec.null == "UNITS"
        assert spec.multiplicity == "HOLM"

    def test_without_a_hypothesis_there_is_still_a_pass(self) -> None:
        assert analysis.passes([])[0].hypotheses == ()


class TestTheCatalogueLink:
    def test_a_link_that_serves_html_is_reported_as_html(self) -> None:
        checked = sources.LinkCheck("u", 200, "text/html", "HTML", "x")
        assert checked.as_row()[3] == "HTML"
        assert list(sources.LINK_HEADER)[3] == "liefert"

    def test_the_urls_a_run_checks_are_the_catalogued_and_the_measured_one(self) -> None:
        urls = sources.links_of("202512")
        assert urls[0] == sources.catalogue_url("202512")
        assert urls[1] == sources.DIRECT["202512"]
        assert sources.links_of("201912") == (sources.catalogue_url("201912"),)

    def test_a_year_without_a_direct_link_asks_for_the_file_by_hand(self, cache: Cache) -> None:
        with pytest.raises(SourceUnavailable) as found:
            sources.fetch_matrix(cache, "190012")
        assert found.value.expected_name == sources.filename("190012")
        assert "190012" in (found.value.remedy or "")

    def test_a_file_placed_by_hand_is_used_without_any_download(self, cache: Cache) -> None:
        write_matrix(cache, city(DISTRICT_ONE), period="190012")
        path, served, note = sources.fetch_matrix(cache, "190012")
        assert path.name == sources.filename("190012")
        assert note is None
        assert served == sources.catalogue_url("190012")

    def test_the_source_record_names_both_urls(self, cache: Cache) -> None:
        write_matrix(cache, city(DISTRICT_ONE))
        read = sources.read_matrix(cache.root / sources.filename())
        read.served_by = sources.DIRECT["202512"]
        record = sources.source_record(read)
        assert record["katalogisierte_datei"] == sources.catalogue_url("202512")
        assert record["tatsaechlich_gelesen"] == sources.DIRECT["202512"]
        assert "CC BY" in record["lizenz"]


class TestTheWholeAnalysis:
    @pytest.mark.slow
    def test_a_planted_neighbourhood_effect_is_recovered(self, tmp_path) -> None:
        """Twelve districts in which neighbouring rooms share a profile: recoverable."""
        rng = np.random.default_rng(5)
        profiles: dict[str, Sequence[int]] = {}
        for district in range(1, 13):
            for region in range(1, 4):
                shape = rng.dirichlet(np.array([2.0, 6.0, 9.0, 40.0]) * (1 + region))
                for plr in range(1, 4):
                    counts = rng.multinomial(4000, shape)
                    profiles[f"{district:02d}{region:02d}{region:02d}{plr:02d}"] = list(counts)
        cache = Cache(tmp_path / "cache")
        write_matrix(cache, city(profiles))
        read = sources.read_matrix(cache.root / sources.filename())
        data, feature_set, built = analysis.prepare(read, min_total=1,
                                                    wanted=(features.NEIGHBOURS,))
        assert built.report.districts_used == 12
        result = analysis.analyse(data, list(feature_set.hypotheses),
                                  baseline_for=feature_set.baseline_for,
                                  settings={**analysis.QUICK, "min_total": 1})
        verdict = result.verdicts[features.NEIGHBOURS]
        assert verdict.label == "RECOVERABLE"


@pytest.mark.network
class TestThePublishedFile:
    def test_the_catalogued_link_serves_a_web_page_not_a_csv(self) -> None:
        found = sources.check_link(sources.catalogue_url())
        assert found.status == 200
        assert found.serves == "HTML"
        assert "html" in (found.content_type or "")

    def test_an_older_reference_dates_link_serves_a_web_page_too(self) -> None:
        """The catalogue entries before the LOR-2021 rename carry the same defect.

        One of the seven dates measured for the README is checked here, so the claim that this is
        not one year's accident stays testable without seven requests per run.
        """
        older = "https://www.statistik-berlin-brandenburg.de/opendata/EWR201912E_Matrix.csv"
        found = sources.check_link(older)
        assert found.status == 200
        assert found.serves == "HTML"

    def test_the_agencys_download_host_serves_the_csv(self) -> None:
        found = sources.check_link(sources.DIRECT[sources.PERIOD])
        assert found.status == 200
        assert found.serves == "CSV"

    def test_the_published_file_is_consistent_with_itself(self, live_cache: Cache) -> None:
        read = sources.residents(live_cache)
        assert read.consistent, read.checks
        assert len(read.fine) == 32
        assert len(read.coarse) == 9
        assert read.residents > 3_500_000
        assert len(read.districts()) == 12

    def test_the_catalogue_finding_is_passed_on_to_the_reading(self, tmp_path) -> None:
        read = sources.residents(Cache(tmp_path / "cache"))
        assert read.served_by == sources.DIRECT[sources.PERIOD]
        assert read.catalogue_note is not None
        assert "HTML" in read.catalogue_note or "html" in read.catalogue_note

    def test_both_designs_build_from_the_published_file(self, live_cache: Cache) -> None:
        read = sources.residents(live_cache)
        for design in dataset.DESIGNS:
            built = dataset.build_panel(read, design=design)
            assert built.report.account.balanced
            assert built.report.districts_used == 12
            assert len(built.bands) == 32

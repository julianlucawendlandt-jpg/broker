"""Use case 4: reading the national accident file, the exposure design, and the lighting field.

The offline tests write a small national file into a temporary cache -- in the publisher's own
layout, a semicolon CSV inside a ZIP -- and read it back through the code path a real run uses.
The tests that read the published archives are marked `network`.
"""
from __future__ import annotations

import collections
import urllib.error
import urllib.request
import zipfile
from collections.abc import Mapping, Sequence
from statistics import mean

import numpy as np
import pytest

from berlinlib import lor, solar
from berlinlib.cache import USER_AGENT, Cache
from berlinlib.errors import DataProblem
from uc4_unfaelle import analysis, dataset, features, sources

MITTE, SPANDAU = "01", "05"


def accident_row(*, district: str = MITTE, year: int = 2023, month: int = 1, hour: int = 12,
                 weekday: int = 3, severity: int = sources.SLIGHT,
                 lighting: int = sources.DAYLIGHT, road: int = sources.DRY,
                 bicycle: bool = False, pedestrian: bool = False, motorbike: bool = False,
                 state: str = sources.BERLIN) -> dict[str, str]:
    """One row in the columns the Unfallatlas publishes."""
    return {
        "ULAND": state, "UKREIS": district, "UJAHR": str(year), "UMONAT": f"{month:02d}",
        "USTUNDE": f"{hour:02d}", "UWOCHENTAG": str(weekday), "UKATEGORIE": str(severity),
        "ULICHTVERH": str(lighting), "IstStrassenzustand": str(road),
        "IstRad": "1" if bicycle else "0", "IstPKW": "0" if bicycle else "1",
        "IstFuss": "1" if pedestrian else "0", "IstKrad": "1" if motorbike else "0",
        "IstGkfz": "0", "IstSonstige": "0",
    }


def write_accidents(cache: Cache, year: int, rows: Sequence[Mapping[str, str]], *,
                    member: str | None = None) -> None:
    """A national archive in the cache, as the publisher ships it."""
    name = f"unfallatlas_{year}.zip"
    path = cache.root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [";".join(sources.COLUMNS)]
    lines += [";".join(row[column] for column in sources.COLUMNS) for row in rows]
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("csv/schema.ini", "[Unfallorte]\nFormat=Delimited(;)\n")
        archive.writestr(member or f"csv/Unfallorte{year}_LinRef.csv",
                         "\n".join(lines) + "\n")
    cache.adopt(name, sources.RAW.format(year=year))


def planted(cache: Cache, *, years: Sequence[int] = (2023, 2024), per_hour: int = 2,
            dark_extra: int = 6) -> sources.Reading:
    """Every district, every month, with extra bicycle accidents in proportion to the darkness.

    The extra accidents follow the **computed** dark share of the hour (`features.dark_share`),
    not a fixed block of evening hours, and each district gets its own strength. Both matter: a
    plant that is identical in every district cannot be disturbed by the `UNITS` null, because
    exchanging the feature arrays of two district-months of the same month exchanges nothing.
    """
    strength = {district: 0.5 + index / (len(lor.DISTRICTS) - 1)
                for index, district in enumerate(sorted(lor.DISTRICTS))}
    dark = {month: [mean(solar.dark_fraction(day, hour)
                         for day in features.days_of(month)) for hour in range(24)]
            for month in range(1, 13)}
    for year in years:
        rows = []
        for district in lor.DISTRICTS:
            for month in range(1, 13):
                for hour in range(24):
                    for _ in range(per_hour):
                        rows.append(accident_row(district=district, year=year, month=month,
                                                 hour=hour, bicycle=False))
                        rows.append(accident_row(district=district, year=year, month=month,
                                                 hour=hour, bicycle=True))
                    extra = round(dark_extra * dark[month][hour] * strength[district])
                    for _ in range(extra):
                        rows.append(accident_row(district=district, year=year, month=month,
                                                 hour=hour, bicycle=True,
                                                 lighting=sources.DARKNESS))
        write_accidents(cache, year, rows)
    return sources.accidents(cache, years)


class TestSources:
    def test_only_berlin_is_counted_and_everything_else_is_tallied(self, cache: Cache) -> None:
        write_accidents(cache, 2023, [accident_row(), accident_row(state="09"),
                                      accident_row(state="11", district="99")])
        read = sources.accidents(cache, [2023])
        assert read.counted == 1 and read.other_state == 1 and read.unknown_district == 1
        assert read.balanced

    def test_the_district_number_is_the_official_one(self, cache: Cache) -> None:
        write_accidents(cache, 2023, [accident_row(district=MITTE),
                                      accident_row(district=SPANDAU)])
        read = sources.accidents(cache, [2023])
        assert {a.district for a in read.accidents} == {"Mitte", "Spandau"}

    def test_a_row_with_an_impossible_hour_is_not_counted(self, cache: Cache) -> None:
        row = accident_row()
        row["USTUNDE"] = "99"
        write_accidents(cache, 2023, [row, accident_row()])
        read = sources.accidents(cache, [2023])
        assert read.counted == 1 and read.balanced
        assert read.unreadable + read.unknown_district == 1

    def test_a_year_without_one_berlin_accident_is_an_error_not_an_empty_result(
            self, cache: Cache) -> None:
        """2016 and 2017 are published, hold a quarter million rows, and none of them Berlin's."""
        write_accidents(cache, 2017, [accident_row(year=2017, state="09")])
        with pytest.raises(DataProblem, match="no Berlin accident"):
            sources.accidents(cache, [2017])

    def test_a_field_is_read_under_every_name_it_has_ever_had(self, cache: Cache) -> None:
        """2018 spells the road condition STRZUSTAND and the rest IstSonstig."""
        row = accident_row(year=2018, road=sources.WET)
        old_spelling = {"STRZUSTAND" if k == "IstStrassenzustand" else
                        "IstSonstig" if k == "IstSonstige" else k: v for k, v in row.items()}
        columns = tuple(old_spelling)
        name = "unfallatlas_2018.zip"
        path = cache.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [";".join(columns), ";".join(old_spelling[c] for c in columns)]
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("csv/Unfallorte2018_LinRef.csv", "\n".join(lines) + "\n")
        cache.adopt(name, sources.RAW.format(year=2018))
        read = sources.accidents(cache, [2018])
        assert read.counted == 1
        assert read.accidents[0].road == sources.WET
        assert not read.missing_fields

    def test_a_field_no_name_of_which_is_in_the_file_is_reported(self) -> None:
        assert "road" in sources.missing_fields(["ULAND", "UKREIS", "UJAHR"])
        assert not sources.missing_fields(sources.COLUMNS)

    def test_the_2016_layout_with_a_txt_member_is_read_too(self, cache: Cache) -> None:
        write_accidents(cache, 2016, [accident_row(year=2016)],
                        member="csv/Unfallorte_2016_LinRef.txt")
        assert sources.accidents(cache, [2016]).counted == 1

    def test_an_archive_without_a_table_is_a_data_problem(self, cache: Cache) -> None:
        path = cache.root / "unfallatlas_2023.zip"
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("csv/schema.ini", "[x]\n")
        cache.adopt("unfallatlas_2023.zip", sources.RAW.format(year=2023))
        with pytest.raises(DataProblem):
            sources.accidents(cache, [2023])

    def test_a_group_is_counted_against_everything_that_is_not_in_it(self,
                                                                     cache: Cache) -> None:
        write_accidents(cache, 2023, [accident_row(bicycle=True), accident_row(bicycle=True),
                                      accident_row(pedestrian=True), accident_row()])
        read = sources.accidents(cache, [2023])
        inside, outside = sources.counts_of(read, "rad")
        assert (len(inside), len(outside)) == (2, 2)
        assert sources.counts_of(read, "alle") == (read.accidents, ())

    def test_severity_is_read_from_the_category(self, cache: Cache) -> None:
        write_accidents(cache, 2023, [accident_row(severity=sources.KILLED),
                                      accident_row(severity=sources.SEVERE),
                                      accident_row(severity=sources.SLIGHT)])
        read = sources.accidents(cache, [2023])
        assert sum(a.hurt_badly for a in read.accidents) == 2
        assert len(sources.counts_of(read, "schwer")[0]) == 2

    def test_an_unknown_group_is_refused(self, cache: Cache) -> None:
        write_accidents(cache, 2023, [accident_row()])
        with pytest.raises(DataProblem):
            sources.counts_of(sources.accidents(cache, [2023]), "radfahrer")


class TestDataset:
    def test_the_axis_is_the_clock_hour(self, cache: Cache) -> None:
        read = planted(cache, years=(2023,))
        built = dataset.build_panel(read, years=[2023])
        assert built.panel.length == 24
        assert built.report.units == 12 * 12

    def test_the_comparison_group_does_not_become_counts(self, cache: Cache) -> None:
        read = planted(cache, years=(2023,))
        built = dataset.build_panel(read, years=[2023], outcome="rad")
        counted = sum(int(built.panel.profile(u, dataset.TOTAL_REPLICATE).sum())
                      for u in built.unit_ids)
        assert counted == built.report.counted
        assert built.report.comparison > 0
        assert built.report.balanced
        assert set(built.comparison) == set(built.unit_ids)

    def test_every_published_year_is_a_replicate_of_the_same_month(self, cache: Cache) -> None:
        read = planted(cache)
        built = dataset.build_panel(read, design=dataset.JAHRE)
        assert built.panel.replicate_ids == ("jahr_2023", "jahr_2024")
        assert built.report.units == 12 * 12

    def test_the_year_design_needs_two_years(self, cache: Cache) -> None:
        read = planted(cache, years=(2023,))
        with pytest.raises(DataProblem):
            dataset.build_panel(read, design=dataset.JAHRE, years=[2023])

    def test_a_district_month_below_the_threshold_is_left_out(self, cache: Cache) -> None:
        write_accidents(cache, 2023, [accident_row(bicycle=True)])
        read = sources.accidents(cache, [2023])
        assert dataset.build_panel(read, min_total=2).unit_ids == ()
        assert dataset.build_panel(read, min_total=1).unit_ids == ("Mitte/2023-01",)

    def test_the_whole_group_has_no_comparison_group(self, cache: Cache) -> None:
        read = planted(cache, years=(2023,))
        built = dataset.build_panel(read, years=[2023], outcome=sources.WHOLE)
        assert built.report.comparison == 0
        assert all(not profile.any() for profile in built.comparison.values())

    def test_the_recorded_darkness_is_a_share_per_month_and_hour(self, cache: Cache) -> None:
        write_accidents(cache, 2023, [
            accident_row(hour=20, lighting=sources.DARKNESS),
            accident_row(hour=20, lighting=sources.DAYLIGHT),
            accident_row(hour=12, lighting=sources.DAYLIGHT)])
        read = sources.accidents(cache, [2023])
        recorded = dataset.recorded_darkness(read.accidents)
        assert recorded[(1, 20)] == 0.5 and recorded[(1, 12)] == 0.0

    def test_the_report_states_what_was_counted_against_what(self, cache: Cache) -> None:
        read = planted(cache, years=(2023,))
        built = dataset.build_panel(read, years=[2023], outcome="rad")
        assert "Fahrrad" in built.report.summary()
        assert any("vergleichsprofil" in note for note in built.report.notes)


class TestFeatures:
    UNIT_IDS = ("Mitte/2023-01", "Mitte/2023-07")

    def test_the_month_is_read_from_either_unit_id(self) -> None:
        assert features.month_of("Mitte/2023-07") == 7
        assert features.month_of("Mitte/M07") == 7
        with pytest.raises(ValueError, match="no month"):
            features.month_of("Mitte/Juli")

    def test_darkness_differs_between_january_and_july(self) -> None:
        feature = features.dark_share_feature(self.UNIT_IDS)
        january, july = feature.values
        assert january[17] > 0.9 and july[17] == 0.0
        assert january.sum() > july.sum()

    def test_the_night_is_the_same_array_in_every_unit(self) -> None:
        feature = features.night_feature(self.UNIT_IDS)
        assert np.array_equal(feature.values[0], feature.values[1])
        assert feature.values[0][3] == 1 and feature.values[0][12] == 0

    def test_the_exposure_is_finite_even_for_an_hour_nobody_crashed_in(self) -> None:
        profiles = {unit: np.zeros(24, dtype=np.int64) for unit in self.UNIT_IDS}
        profiles[self.UNIT_IDS[0]][8] = 10
        feature = features.comparison_feature(profiles, self.UNIT_IDS)
        assert np.isfinite(feature.values[0]).all()
        assert feature.values[0][8] > feature.values[0][3]

    def test_the_recorded_lighting_follows_the_month_of_the_unit(self) -> None:
        recorded = {(1, 17): 0.9, (7, 17): 0.1}
        feature = features.police_dark_feature(recorded, self.UNIT_IDS)
        assert feature.values[0][17] == 0.9 and feature.values[1][17] == 0.1

    def test_the_police_field_has_to_beat_the_computed_sun(self) -> None:
        built = features.build(self.UNIT_IDS, {}, {(1, 17): 0.9})
        assert built.baseline_for[features.POLICE_DARK] == (
            features.DAY_PART, features.COMPARISON, features.DARK_SHARE)
        assert built.baseline_for[features.DARK_SHARE] == (features.DAY_PART,
                                                            features.COMPARISON)

    def test_without_a_comparison_group_there_is_no_exposure_and_no_light_field(self) -> None:
        built = features.build(self.UNIT_IDS, {}, {(1, 17): 0.9}, with_comparison=False)
        assert features.COMPARISON not in built.covariates
        assert features.POLICE_DARK not in built.hypotheses
        assert features.POLICE_DARK in built.dropped
        assert built.baseline_for[features.DARK_SHARE] == (features.DAY_PART,)

    def test_the_assigned_nulls_can_move_their_features(self) -> None:
        built = features.build(self.UNIT_IDS, {}, {(1, 17): 0.9, (7, 17): 0.1})
        for item in features.leverages(built.hypotheses, {}, list(built.hypotheses)):
            assert item.usable, item


class TestAnalysis:
    def test_each_null_and_baseline_gets_its_own_pass(self) -> None:
        built = features.build(("Mitte/2023-01", "Mitte/2023-07"), {}, {(1, 17): 0.9})
        steps = analysis.passes(list(built.hypotheses), built.baseline_for)
        assert len(steps) == 3
        assert {step.null for step in steps} == {"UNITS", "POSITIONS"}
        longest = max(steps, key=lambda s: len(s.baseline))
        assert longest.hypotheses == (features.POLICE_DARK,)
        assert features.DARK_SHARE in longest.baseline

    def test_the_pass_decides_the_baseline_of_its_spec(self) -> None:
        step, = analysis.passes([features.NIGHT])
        spec = analysis.spec_for(step, analysis.DEFAULTS)
        assert spec.null == "POSITIONS"
        assert spec.baseline_covariates == (features.DAY_PART, features.COMPARISON)

    def test_preparing_a_dataset_carries_the_exposure(self, cache: Cache) -> None:
        read = planted(cache, years=(2023,))
        data, feature_set, _built = analysis.prepare(read, years=[2023], outcome="rad")
        assert features.COMPARISON in data.covariates
        assert set(data.hypotheses) == set(features.ALL_HYPOTHESES)
        assert feature_set.baseline_for[features.POLICE_DARK][-1] == features.DARK_SHARE


@pytest.mark.slow
class TestEndToEnd:
    def test_planted_darkness_is_found_for_the_group_it_was_planted_in(self,
                                                                       cache: Cache) -> None:
        read = planted(cache, years=(2023,), dark_extra=8)
        data, feature_set, _built = analysis.prepare(read, years=[2023], outcome="rad")
        result = analysis.analyse(data, [features.DARK_SHARE],
                                  baseline_for=feature_set.baseline_for,
                                  settings={**analysis.QUICK, "n_folds": 3})
        assert result.verdicts[features.DARK_SHARE].label == "RECOVERABLE"


@pytest.mark.network
class TestPublishedFiles:
    def test_berlin_is_in_the_national_file_from_2018(self, live_cache: Cache) -> None:
        """2017 holds no Berlin accident at all, and saying so is an error, not an empty panel."""
        with pytest.raises(DataProblem) as found:
            sources.accidents(live_cache, [2017])
        assert "2017" in str(found.value)
        assert str(sources.FIRST_BERLIN_YEAR) in str(found.value)
        assert sources.accidents(live_cache, [2018]).counted > 10_000

    def test_the_lighting_code_means_what_the_code_list_says(self, live_cache: Cache) -> None:
        read = sources.accidents(live_cache, [2023])
        by_hour = collections.defaultdict(collections.Counter)
        for accident in read.accidents:
            by_hour[accident.lighting][accident.hour] += 1
        assert 12 <= by_hour[sources.DAYLIGHT].most_common(1)[0][0] <= 17
        assert by_hour[sources.DARKNESS].most_common(1)[0][0] >= 18

    def test_the_road_condition_code_means_what_the_code_list_says(self,
                                                                   live_cache: Cache) -> None:
        read = sources.accidents(live_cache, [2023])
        by_month = collections.defaultdict(collections.Counter)
        for accident in read.accidents:
            by_month[accident.road][accident.month] += 1
        assert by_month[sources.SLIPPERY].most_common(1)[0][0] in (1, 2, 11, 12)
        assert by_month[sources.DRY].most_common(1)[0][0] in range(4, 10)

    def test_the_district_numbers_sit_where_the_districts_are(self, live_cache: Cache) -> None:
        """Spandau is the westernmost district, Marzahn-Hellersdorf the easternmost."""
        read = sources.accidents(live_cache, [2023])
        counts = collections.Counter(a.district for a in read.accidents)
        assert set(counts) == set(lor.NAMES)
        assert counts["Mitte"] == max(counts.values())

    def test_the_catalogued_berlin_csv_carries_no_lighting_field(self) -> None:
        """The reason this use case reads the nationwide file: what Berlin's own CSV contains.

        Berlin's accident CSV holds one row per person involved, with the mode of travel, age
        and injury -- but no lighting field, which is the hypothesis `polizei_dunkelheit`, and no
        accident-level participation flags, which are the groups. Its reachability is a separate
        matter and is not asserted here: the same URL answered HTTP 403 on 2026-12-15 and HTTP
        200 on 2026-12-16, so the test accepts either and only looks inside when it is served.
        """
        request = urllib.request.Request(
            sources.BERLIN_CSV, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                header = response.read(4096).split(b"\r\n", 1)[0].decode("utf-8", "replace")
        except urllib.error.HTTPError as refused:
            assert refused.code in (401, 403, 404)      # the state measured on 2026-12-15
            return
        columns = [name.strip().lower() for name in header.split(";")]
        assert "uhrzeit" in columns and "artvkstala" in columns
        assert not [name for name in columns if "licht" in name]
        assert not [name for name in columns if name.startswith("ist")]

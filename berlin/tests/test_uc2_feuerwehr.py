"""Use case 2: the mapping onto both cores, the null the hypotheses need, and the time goal.

The offline tests write small CSV files into a temporary cache and read them back through the
same code path the real run uses, so the parsing, the accounting and the two designs are checked
without downloading anything. The tests that read the published data are marked `network`.
"""
from __future__ import annotations

import datetime as dt
import json

import numpy as np
import pytest

from berlinlib import evalreport
from berlinlib.cache import Cache
from berlinlib.errors import DataProblem, SourceUnavailable
from berlinlib.leverage import leverage
from berlinlib.timeaxis import DAYS_OF_YEAR, DayOfYear
from core.types import FrozenMap, ReplicatedCounts, Verdict
from evalcore import run as evalrun
from evalcore.types import OVERALL, EvalData
from uc2_feuerwehr import analysis, dataset, features, sources, zeitziel

DISTRICTS = ("Mitte", "Pankow", "Spandau", "Neukölln")


def write_missions(cache: Cache, year: int, rows: list[tuple[str, str, str]]) -> None:
    """A mission file in the cache, in the columns the brigade publishes."""
    header = ",".join(sources.MISSION_COLUMNS)
    body = "\n".join(",".join(row) for row in rows)
    path = cache.root / f"bf_mission_data_{year}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(f"{header}\n{body}\n".encode())
    cache.adopt(path.name, sources.mission_url(year))


def planted_missions(cache: Cache, year: int, *, per_day: int = 3,
                     districts: tuple[str, ...] = DISTRICTS,
                     kinds: tuple[str, ...] = ("Rettungsdienst", "Brand")) -> int:
    """Every day of `year` with `per_day` missions in every district and kind, plus 29 February
    if the year has one (so a test can see it dropped)."""
    rows = []
    for index in range(DAYS_OF_YEAR):
        day = DayOfYear.date_of(year, index).isoformat()
        for district in districts:
            for kind in kinds:
                rows += [(day, kind, district)] * per_day
    leap = []
    try:
        leap = [(dt.date(year, 2, 29).isoformat(), kinds[0], districts[0])]
    except ValueError:
        pass
    write_missions(cache, year, rows + leap)
    return len(rows) + len(leap)


def write_rooms(cache: Cache, year: int, rows: list[dict[str, object]]) -> None:
    """A planning-room file with the columns part B reads."""
    columns = ["planning_room_id", "planning_room_name", "mission_count_all",
               "mission_count_ems_critical", "mission_count_ems_critical_timegoal_computed",
               "mission_count_ems_critical_timegoal_reached",
               "mission_count_fire_timegoal_computed", "mission_count_fire_timegoal_reached",
               "response_time_ems_critical_median"]
    lines = [",".join(columns)]
    for row in rows:
        lines.append(",".join(str(row.get(c, "")) for c in columns))
    path = cache.root / f"bf_planning_rooms_{year}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(("\n".join(lines) + "\n").encode())
    cache.adopt(path.name, sources.planning_room_url(year))


def room(room_id: str, computed: int, reached: int, **extra: object) -> dict[str, object]:
    return {"planning_room_id": room_id, "planning_room_name": f"Raum {room_id}",
            "mission_count_all": computed * 2, "mission_count_ems_critical": computed,
            "mission_count_ems_critical_timegoal_computed": computed,
            "mission_count_ems_critical_timegoal_reached": reached, **extra}


class TestSources:
    def test_every_published_label_maps_to_a_kind(self) -> None:
        assert set(sources.KIND_OF.values()) == set(sources.KINDS)
        assert sources.KIND_OF["Rettungsdienst mit Technischer Hilfeleistung"] == \
            sources.KIND_OF["Rettungsdienst"]

    def test_a_date_that_is_not_one_is_reported_not_guessed(self) -> None:
        assert sources.parse_date("2024-02-29") == dt.date(2024, 2, 29)
        assert sources.parse_date("2024-02-30 00:00:00") is None
        assert sources.parse_date("") is None
        assert sources.parse_date("nicht erfasst") is None

    def test_every_row_is_either_counted_or_accounted_for(self, cache: Cache) -> None:
        write_missions(cache, 2024, [
            ("2024-01-01", "Rettungsdienst", "Mitte"),
            ("2024-01-01", "Brand", "Mitte"),
            ("2024-02-29", "Rettungsdienst", "Mitte"),      # not on the axis
            ("2023-12-31", "Rettungsdienst", "Mitte"),      # another year
            ("2024-01-02", "Rettungsdienst", "Potsdam"),    # not a Berlin district
            ("2024-01-02", "Hausbesuch", "Mitte"),          # not a published kind
            ("", "Rettungsdienst", "Mitte"),                # no date
            ("2024-01-03", "Notverlegung", "Mitte"),        # a kind not asked for
        ])
        got = sources.mission_days(cache, 2024, kinds=("rettungsdienst", "brand"))
        assert got.balanced
        assert got.rows == 8
        assert got.counted == 2
        assert (got.leap_day, got.other_year, got.unknown_district) == (1, 1, 1)
        assert (got.unknown_kind, got.no_date, got.other_kind) == (1, 1, 1)
        assert got.profile("Mitte", "rettungsdienst")[0] == 1
        assert got.total() == 2

    def test_a_year_without_a_single_mission_is_an_error_not_an_empty_panel(
            self, cache: Cache) -> None:
        write_missions(cache, 2024, [("2024-01-01", "Notverlegung", "Mitte")])
        with pytest.raises(DataProblem):
            sources.mission_days(cache, 2024, kinds=("brand",))

    def test_an_unknown_kind_is_refused_before_anything_is_downloaded(self,
                                                                     cache: Cache) -> None:
        with pytest.raises(DataProblem):
            sources.mission_days(cache, 2024, kinds=("feuerloescher",))

    def test_a_planning_room_carries_its_district_and_its_share(self, cache: Cache) -> None:
        write_rooms(cache, 2024, [room("01100101", 100, 47), room("12345678", 0, 0)])
        rooms = sources.planning_rooms(cache, 2024)
        assert [r.room_id for r in rooms] == ["01100101", "12345678"]
        assert rooms[0].district_id == "01"
        assert rooms[0].share_reached == pytest.approx(0.47)
        assert rooms[1].share_reached is None

    def test_the_attribution_names_the_brigade_and_the_licence(self) -> None:
        record = sources.source_record([2024, 2025])
        assert record["lizenz"] == "CC BY 4.0"
        assert "Berliner Feuerwehr" in record["quellenvermerk"]
        assert record["katalog"].startswith("https://daten.berlin.de/")


class TestDataset:
    def test_the_season_design_is_district_by_year_by_kind(self, cache: Cache) -> None:
        planted_missions(cache, 2024, per_day=2)
        built = dataset.build_panel(cache, design=dataset.SEASON, years=(2024,),
                                    kinds=("rettungsdienst", "brand"), districts=DISTRICTS)
        assert len(built.unit_ids) == len(DISTRICTS) * 2
        assert built.report.districts_used == len(DISTRICTS)
        assert built.report.account.balanced
        unit = built.units["Mitte/2024/brand"]
        assert unit.district == "Mitte" and unit.year == 2024
        assert built.panel.group_of(unit.id) == "Mitte"
        profile = built.panel.profile(unit.id, dataset.TOTAL_REPLICATE)
        assert profile.shape == (DAYS_OF_YEAR,)
        assert int(profile.sum()) == 2 * DAYS_OF_YEAR

    def test_the_twenty_ninth_of_february_is_counted_and_then_left_off_the_axis(
            self, cache: Cache) -> None:
        planted_missions(cache, 2024, per_day=1)
        built = dataset.build_panel(cache, design=dataset.SEASON, years=(2024,),
                                    kinds=("rettungsdienst",), districts=DISTRICTS)
        assert built.report.leap_day == 1
        assert any("29. Februar" in note for note in built.report.notes)

    def test_the_year_design_makes_every_year_a_replicate(self, cache: Cache) -> None:
        for year in (2023, 2024):
            planted_missions(cache, year, per_day=2)
        built = dataset.build_panel(cache, design=dataset.YEARS, years=(2023, 2024),
                                    kinds=("brand",), districts=DISTRICTS)
        assert set(built.panel.replicate_ids) == {"jahr_2023", "jahr_2024"}
        assert len(built.unit_ids) == len(DISTRICTS)
        assert built.units == {}                 # a unit of this design names no year
        assert built.panel.total("Mitte/brand", "jahr_2023") == 2 * DAYS_OF_YEAR

    def test_the_year_design_refuses_a_single_year(self, cache: Cache) -> None:
        with pytest.raises(DataProblem):
            dataset.build_panel(cache, design=dataset.YEARS, years=(2024,))

    def test_an_unknown_district_is_refused(self, cache: Cache) -> None:
        with pytest.raises(DataProblem):
            dataset.build_panel(cache, design=dataset.SEASON, years=(2024,),
                                districts=("Köpenick",))

    def test_a_unit_below_the_threshold_is_dropped_not_padded(self, cache: Cache) -> None:
        rows = [("2024-03-01", "Brand", "Mitte")] * 5
        rows += [("2024-03-01", "Brand", "Pankow")] * 50
        write_missions(cache, 2024, rows)
        built = dataset.build_panel(cache, design=dataset.SEASON, years=(2024,),
                                    kinds=("brand",), districts=("Mitte", "Pankow"),
                                    min_total=10)
        assert built.unit_ids == ("Pankow/2024/brand",)


class TestFeatures:
    def test_the_month_of_a_position_does_not_depend_on_the_year(self) -> None:
        months = features.month_index()
        assert len(months) == DAYS_OF_YEAR
        assert months[0] == 0 and months[-1] == 11
        assert list(np.bincount(months)) == [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
        for year in (2023, 2024):                 # a leap year and an ordinary one
            per_year = [DayOfYear.date_of(year, p).month - 1 for p in range(DAYS_OF_YEAR)]
            assert per_year == list(months)

    def test_the_weekday_does_depend_on_the_year_which_is_why_it_is_built_per_unit(self) -> None:
        units = {u.id: u for u in (dataset.DayUnit("Mitte", 2023, "brand"),
                                   dataset.DayUnit("Mitte", 2024, "brand"))}
        ids = sorted(units)
        built = features.baseline(units, ids)
        first, second = built[features.WEEKDAY].values
        assert not np.array_equal(first, second)
        assert built[features.MONTH].values[0].tolist() == features.month_index().tolist()

    def test_the_reference_baseline_carries_the_month_only(self) -> None:
        built = features.reference_baseline(["Mitte/brand", "Pankow/brand"])
        assert set(built) == {features.MONTH}
        assert built[features.MONTH].values[0].tolist() == features.month_index().tolist()

    def test_the_turn_of_the_year_is_two_days_and_the_same_in_every_district(self) -> None:
        units = {u.id: u for u in (dataset.DayUnit("Mitte", 2024, "brand"),
                                   dataset.DayUnit("Pankow", 2024, "brand"))}
        ids = sorted(units)
        feature = features.new_year_feature(units, ids)
        assert int(np.asarray(feature.values[0]).sum()) == 2
        stratum = features.month_stratum(units, ids)[features.MONTH_STRATUM]
        found = leverage(feature, stratum, features.NEW_YEAR, "POSITIONS")
        assert found.usable                       # the month stratum can move it
        between = leverage(feature, stratum, features.NEW_YEAR, "UNITS")
        assert between.between_units == 0.0       # every district of one year is identical
        assert not between.usable

    def test_every_hypothesis_is_assigned_the_stratified_positions_null(self) -> None:
        for name in features.ALL_HYPOTHESES:
            assert features.NULL_FOR[name] == ("POSITIONS", features.MONTH_STRATUM)

    def test_a_hypothesis_whose_source_is_missing_is_reported_not_raised(
            self, cache: Cache, monkeypatch: pytest.MonkeyPatch) -> None:
        def unreachable(*_args: object, **_kwargs: object) -> object:
            raise SourceUnavailable("https://example.invalid", "nicht erreichbar", "später")

        monkeypatch.setattr(features.dwd, "daily_max_temperature", unreachable)
        units = {u.id: u for u in (dataset.DayUnit("Mitte", 2024, "brand"),)}
        built = features.build(cache, units, sorted(units),
                               wanted=(features.HEAT, features.NEW_YEAR))
        assert features.NEW_YEAR in built.hypotheses          # computed, needs no source
        assert features.HEAT not in built.hypotheses
        assert features.HEAT in built.dropped
        assert "DWD" in built.dropped[features.HEAT]


class TestAnalysis:
    def test_one_null_means_one_pass(self) -> None:
        steps = analysis.passes([features.HEAT, features.HOLIDAY, features.SCHOOL])
        assert len(steps) == 1
        assert steps[0].null == "POSITIONS"
        assert steps[0].strata == features.MONTH_STRATUM
        assert set(steps[0].hypotheses) == {features.HEAT, features.HOLIDAY, features.SCHOOL}

    def test_without_a_hypothesis_there_is_still_a_pass_for_the_global_tasks(self) -> None:
        steps = analysis.passes([])
        assert len(steps) == 1 and steps[0].hypotheses == ()

    def test_the_spec_follows_the_settings(self) -> None:
        step = analysis.passes([features.HEAT])[0]
        spec = analysis.spec_for(step, analysis.DEFAULTS)
        assert spec.baseline_covariates == (features.WEEKDAY, features.MONTH)
        assert spec.evidence == "GROUPS" and spec.null == "POSITIONS"
        assert spec.strata == features.MONTH_STRATUM

    def test_the_year_design_runs_with_the_month_alone(self) -> None:
        step = analysis.passes([])[0]
        spec = analysis.spec_for(step, {**analysis.DEFAULTS, "evidence": "REPLICATES",
                                        "baseline": (features.MONTH,)})
        assert spec.baseline_covariates == (features.MONTH,)
        assert spec.evidence == "REPLICATES"

    def test_quick_is_only_cheaper_never_different(self) -> None:
        differing = {k for k in analysis.DEFAULTS if analysis.QUICK[k] != analysis.DEFAULTS[k]}
        assert differing == {"n_perm", "n_sim", "n_boot"}


class TestZeitziel:
    def test_the_published_counts_are_expanded_into_one_record_per_mission(
            self, cache: Cache) -> None:
        write_rooms(cache, 2024, [room("01100101", 10, 4), room("02200202", 20, 11)])
        write_rooms(cache, 2025, [room("01100101", 10, 6), room("02200202", 20, 14)])
        data, report = zeitziel.build(cache, (2024, 2025), with_slices=False)
        assert data.n_records == 60
        assert report.per_year[2024] == (30, 15)
        assert report.per_year[2025] == (30, 20)
        assert data.versions == ("2024", "2025")
        assert set(data.cases) == {"01100101", "02200202"}
        assert int(np.asarray(data.success).sum()) == 35
        assert set(np.asarray(data.stage).tolist()) == {"", zeitziel.MISSED}

    def test_a_room_without_a_measured_mission_is_counted_not_invented(self,
                                                                      cache: Cache) -> None:
        for year in (2024, 2025):
            write_rooms(cache, year, [room("01100101", 10, 5), room("02200202", 0, 0)])
        _data, report = zeitziel.build(cache, (2024, 2025), with_slices=False)
        assert report.rooms_without_data == 2
        assert report.rooms == 2                 # it stays a case, it just has no record

    def test_more_reached_than_measured_is_capped_and_reported(self, cache: Cache) -> None:
        for year in (2024, 2025):
            write_rooms(cache, year, [room("01100101", 10, 12)])
        data, report = zeitziel.build(cache, (2024, 2025), with_slices=False)
        assert report.reached_above_computed == 2
        assert int(np.asarray(data.success).sum()) == 20

    def test_a_base_that_moves_is_stated_next_to_the_rates(self, cache: Cache) -> None:
        write_rooms(cache, 2024, [room("01100101", 1000, 470)])
        write_rooms(cache, 2025, [room("01100101", 700, 420)])
        _data, report = zeitziel.build(cache, (2024, 2025), with_slices=False)
        assert report.share(2024) == pytest.approx(0.47)
        assert report.share(2025) == pytest.approx(0.6)
        change = report.base_change()
        assert change == [(2024, 2025, pytest.approx(-0.3))]
        assert any("Grundgesamtheit" in warning for warning in report.warnings)
        assert report.warnings and not any("Grundgesamtheit" in note for note in report.notes)

    def test_the_fire_goal_reads_the_fire_columns(self, cache: Cache) -> None:
        for year in (2024, 2025):
            write_rooms(cache, year, [room("01100101", 100, 50,
                                           mission_count_fire_timegoal_computed=8,
                                           mission_count_fire_timegoal_reached=6)])
        data, report = zeitziel.build(cache, (2024, 2025), goal=zeitziel.FIRE,
                                      with_slices=False)
        assert data.n_records == 16
        assert report.per_year[2024] == (8, 6)

    def test_comparing_one_year_with_itself_is_refused(self, cache: Cache) -> None:
        write_rooms(cache, 2024, [room("01100101", 10, 5)])
        with pytest.raises(DataProblem):
            zeitziel.build(cache, (2024,), with_slices=False)

    def test_an_unknown_goal_is_refused(self, cache: Cache) -> None:
        with pytest.raises(DataProblem):
            zeitziel.counts_of(sources.RoomYear("01", "x", 2024, 0, 0, 0, 0, 0, 0, None),
                               "antwortzeit")

    def test_a_missing_geometry_leaves_the_slices_out_and_says_so(
            self, cache: Cache, monkeypatch: pytest.MonkeyPatch) -> None:
        def unreachable(*_args: object, **_kwargs: object) -> object:
            raise SourceUnavailable("https://example.invalid", "nicht erreichbar", "später")

        monkeypatch.setattr(zeitziel.sources, "planning_room_shapes", unreachable)
        report = zeitziel.BuildReport(goal=zeitziel.EMS, years=(2024, 2025))
        slices = zeitziel.room_slices(cache, ["01100101"], report)
        assert slices == {}
        assert report.notes and "LOR" in report.notes[0]

    def test_a_missing_station_layer_still_leaves_the_other_slices(
            self, cache: Cache, monkeypatch: pytest.MonkeyPatch) -> None:
        def unreachable(*_args: object, **_kwargs: object) -> object:
            raise SourceUnavailable("https://example.invalid", "nicht erreichbar", "später")

        _write_fake_geometry(cache)
        monkeypatch.setattr(zeitziel.sources, "fire_station_points", unreachable)
        report = zeitziel.BuildReport(goal=zeitziel.EMS, years=(2024, 2025))
        slices = zeitziel.room_slices(cache, ["01100101", "02200202"], report)
        assert set(slices) == {zeitziel.OUTER, zeitziel.LARGE}
        assert any("weite_anfahrt" in note for note in report.notes)

    def test_the_slices_come_from_the_geometry(self, cache: Cache) -> None:
        _write_fake_geometry(cache)
        report = zeitziel.BuildReport(goal=zeitziel.EMS, years=(2024, 2025))
        slices = zeitziel.room_slices(cache, ["01100101", "02200202", "03300303"], report)
        assert set(slices) == {zeitziel.OUTER, zeitziel.LARGE, zeitziel.FAR}
        assert slices[zeitziel.OUTER].tolist() == [False, True, True]
        assert slices[zeitziel.FAR].tolist() == [False, False, True]

    def test_the_spec_follows_the_settings(self) -> None:
        spec = zeitziel.spec_for({**zeitziel.DEFAULTS, "delta_star": 0.07})
        assert spec.delta_star == pytest.approx(0.07)
        assert spec.multiplicity == "HOLM"
        assert spec.hypotheses is None            # every slice of the data is tested


def _write_fake_geometry(cache: Cache) -> None:
    """A tiny WFS answer for each of the two layers part B reads."""
    rooms = {
        "01100101": (0.0, 0.0, "Innere Stadt", 100_000.0),
        "02200202": (1000.0, 0.0, "Äußere Stadt", 200_000.0),
        "03300303": (5000.0, 0.0, "Äußere Stadt", 300_000.0),
    }
    features_json = [
        {"type": "Feature",
         "properties": {"plr_id": room_id, "stadtraum_name": space, "finhalt": area},
         "geometry": {"type": "Polygon", "coordinates": [[[x, y], [x + 10, y], [x + 10, y + 10],
                                                          [x, y + 10], [x, y]]]}}
        for room_id, (x, y, space, area) in rooms.items()
    ]
    stations = [
        {"type": "Feature", "properties": {"name": "Wache"},
         "geometry": {"type": "Point", "coordinates": [0.0, 0.0]}},
        {"type": "Feature", "properties": {"name": "Wache 2"},
         "geometry": {"type": "Point", "coordinates": [1200.0, 0.0]}},
    ]
    for name, payload in (
            (f"wfs/{sources.LOR_SERVICE}_{sources.LOR_LAYER}.geojson", features_json),
            (f"wfs/{sources.STATION_SERVICE}_{sources.STATION_LAYER}.geojson", stations)):
        path = cache.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"type": "FeatureCollection", "features": payload}),
                        encoding="utf-8")
        cache.adopt(name, "test")


class TestEvalReport:
    def _verdict(self, label: str, **evidence: object) -> Verdict:
        return Verdict(label=label, reason=None, modifiers=frozenset({"IMPROVEMENT"}),
                       evidence=FrozenMap(evidence))

    def test_a_comparison_is_described_as_a_change_not_as_an_effect(self) -> None:
        from evalcore.types import Comparison
        comparison = Comparison(reference="2024", candidate="2025", scope=OVERALL,
                                verdict=self._verdict("RECOVERABLE", rate_reference=0.47,
                                                      rate_candidate=0.6, delta=0.13,
                                                      ci=(0.12, 0.14), p=0.001, power=1.0))
        text = evalreport.describe_comparison(comparison)
        assert "insgesamt" in text
        assert "nachweislich geändert" in text
        assert "47,0" in text.replace(".", ",") and "60,0" in text.replace(".", ",")
        assert "Verbesserung" in text

    def test_a_finding_is_described_with_both_rates(self) -> None:
        from evalcore.types import SliceFinding
        finding = SliceFinding(version="2024", slice=zeitziel.OUTER,
                               verdict=self._verdict("RECOVERABLE", rate_in=0.40,
                                                     rate_out=0.56, g=0.01, ci=(0.008, 0.013),
                                                     p=0.002, power=0.9))
        text = evalreport.describe_finding(finding)
        assert zeitziel.OUTER in text
        assert "innerhalb" in text and "außerhalb" in text

    def test_every_row_has_a_value_for_every_column(self) -> None:
        from evalcore.types import Comparison, SliceFinding
        findings = [SliceFinding(version="2024", slice="x",
                                 verdict=self._verdict("UNDERPOWERED"))]
        comparisons = [Comparison(reference="a", candidate="b", scope=OVERALL,
                                  verdict=self._verdict("NOT_EVALUATED"))]
        assert all(len(row) == len(evalreport.FINDING_HEADER)
                   for row in evalreport.finding_rows(findings))
        assert all(len(row) == len(evalreport.COMPARISON_HEADER)
                   for row in evalreport.comparison_rows(comparisons))


class TestEvaluationOnPlantedData:
    """One full pass of the evaluation core on an outcome with a known slice effect."""

    def _data(self, *, inside: float, outside: float, rooms: int = 40,
              per_room: int = 50) -> EvalData:
        rng = np.random.default_rng(11)
        ids = [f"{i:08d}" for i in range(rooms)]
        outer = np.array([i % 2 == 1 for i in range(rooms)], dtype=bool)
        case, version, success = [], [], []
        for version_name in ("2024", "2025"):
            for index in range(rooms):
                rate = inside if outer[index] else outside
                drawn = rng.random(per_room) < rate
                case += [index] * per_room
                version += [version_name] * per_room
                success.append(drawn)
        flat = np.concatenate(success)
        return EvalData(cases=ids, slices={zeitziel.OUTER: outer},
                        case=np.array(case, dtype=np.int64),
                        version=np.array(version), run=np.array(version), success=flat,
                        stage=np.where(flat, "", zeitziel.MISSED),
                        versions=("2024", "2025"))

    @pytest.mark.slow
    def test_a_planted_gap_is_found(self) -> None:
        data = self._data(inside=0.35, outside=0.65)
        spec = zeitziel.spec_for({**zeitziel.QUICK, "n_perm": 99, "n_sim": 20, "n_boot": 50})
        result = evalrun.analyse(data, spec)
        finding = next(f for f in result.findings if f.version == "2024")
        assert finding.verdict.label == "RECOVERABLE"
        assert "FAILS_MORE" in finding.verdict.modifiers

    @pytest.mark.slow
    def test_two_identical_years_are_not_reported_as_a_change(self) -> None:
        data = self._data(inside=0.5, outside=0.5)
        spec = zeitziel.spec_for({**zeitziel.QUICK, "n_perm": 99, "n_sim": 20, "n_boot": 50,
                                  "delta_star": 0.1})
        result = evalrun.analyse(data, spec)
        overall = next(c for c in result.comparisons if c.scope == OVERALL)
        assert overall.verdict.label in ("ABSENT_AT_ADEQUATE_POWER", "UNDERPOWERED")
        assert "REGRESSION" not in overall.verdict.modifiers


# --- tests that read the published data ------------------------------------------------------

@pytest.mark.network
class TestLiveSources:
    def test_a_year_of_missions_balances(self, live_cache: Cache) -> None:
        got = sources.mission_days(live_cache, 2024, kinds=tuple(sources.KINDS))
        assert got.balanced
        assert got.rows > 400_000
        assert set(got.districts()) == set(sources.DISTRICTS)
        assert got.leap_day > 0                   # 2024 is a leap year

    def test_every_year_publishes_all_planning_rooms(self, live_cache: Cache) -> None:
        rooms = sources.planning_rooms(live_cache, 2024)
        assert len(rooms) == 542
        assert sum(r.ems_computed for r in rooms) > 100_000
        assert all(r.ems_reached <= r.ems_computed for r in rooms)

    def test_the_geometry_covers_every_planning_room(self, live_cache: Cache) -> None:
        shapes = sources.planning_room_shapes(live_cache)
        rooms = sources.planning_rooms(live_cache, 2024)
        assert {r.room_id for r in rooms} <= set(shapes)
        spaces = {str(f.get("stadtraum_name")) for f in shapes.values()}
        assert spaces == {"Innere Stadt", zeitziel.OUTER_CITY}

    def test_every_room_has_a_fire_station_within_the_city(self, live_cache: Cache) -> None:
        shapes = sources.planning_room_shapes(live_cache)
        stations = sources.fire_station_points(live_cache)
        assert len(stations) > 50
        distances = sources.nearest_station_metres(shapes, stations)
        assert len(distances) == len(shapes)
        assert max(distances.values()) < 10_000   # metres, EPSG:25833

    @pytest.mark.slow
    def test_the_season_design_builds_from_the_real_data(self, live_cache: Cache) -> None:
        built = dataset.build_panel(live_cache, design=dataset.SEASON, years=(2024,),
                                    kinds=("brand",))
        assert len(built.unit_ids) == 12
        assert built.report.account.balanced
        data: ReplicatedCounts = built.panel.build(
            covariates=features.baseline(built.units, built.unit_ids))
        assert all(u.length == DAYS_OF_YEAR for u in data.units)
        assert data.independent == (dataset.TOTAL_REPLICATE,)

    @pytest.mark.slow
    def test_the_time_goal_data_covers_every_year(self, live_cache: Cache) -> None:
        data, report = zeitziel.build(live_cache, (2023, 2024, 2025))
        assert data.n_records == sum(c for c, _r in report.per_year.values())
        assert report.rooms == 542
        assert set(data.slices) == {zeitziel.OUTER, zeitziel.FAR, zeitziel.LARGE}

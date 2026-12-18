"""Use case 3: reading the theft periods, placing them on the clock, and the sharpness ablation.

The offline tests write a small theft file into a temporary cache and read it back through the
same code path the real run uses. The tests that read the published file are marked `network`.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping

import numpy as np
import pytest

from berlinlib import lor
from berlinlib.cache import Cache
from berlinlib.errors import DataProblem
from berlinlib.leverage import leverage
from berlinlib.timeaxis import HOURS_OF_DAY
from uc3_fahrraddiebstahl import analysis, dataset, features, sources

MITTE, PANKOW = "01100308", "03601142"          # two planning-room keys, two districts


def theft_row(start: dt.datetime, end: dt.datetime, lor_key: str = MITTE, *,
              reported: dt.date | None = None, offence: str = sources.THEFT,
              attempt: str = "Nein", kind: str = "Herrenfahrrad",
              damage: str = "500") -> dict[str, str]:
    """One row in the columns the police publish."""
    return {
        "ANGELEGT_AM": (reported or end.date()).strftime("%d.%m.%Y"),
        "TATZEIT_ANFANG_DATUM": start.strftime("%d.%m.%Y"),
        "TATZEIT_ANFANG_STUNDE": f"{start.hour:02d}",
        "TATZEIT_ENDE_DATUM": end.strftime("%d.%m.%Y"),
        "TATZEIT_ENDE_STUNDE": f"{end.hour:02d}",
        "LOR": lor_key, "SCHADENSHOEHE": damage, "VERSUCH": attempt,
        "ART_DES_FAHRRADS": kind, "DELIKT": offence,
        "ERFASSUNGSGRUND": "Sonstiger schwerer Diebstahl von Fahrrädern",
    }


def write_thefts(cache: Cache, rows: list[dict[str, str]]) -> None:
    """A theft file in the cache, in the file's own encoding (cp1252)."""
    lines = [",".join(sources.COLUMNS)]
    lines += [",".join(row[column] for column in sources.COLUMNS) for row in rows]
    path = cache.root / sources.FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(("\n".join(lines) + "\n").encode("cp1252"))
    cache.adopt(sources.FILENAME, sources.URL)


def planted_thefts(cache: Cache, *, years: tuple[int, ...] = (2025, 2026),
                   per_month: int = 30, hour: int = 18, width: int = 1) -> None:
    """Every month of every year with `per_month` thefts at `hour`, in two districts."""
    rows = []
    for year in years:
        for month in range(1, 13):
            for index in range(per_month):
                day = dt.date(year, month, min(index % 28 + 1, 28))
                start = dt.datetime.combine(day, dt.time(hour))
                for key in (MITTE, PANKOW):
                    rows.append(theft_row(start, start + dt.timedelta(hours=width),
                                          key, reported=dt.date(year, month, 28)))
    write_thefts(cache, rows)


class TestSources:
    def test_a_period_is_read_as_a_period_not_as_a_moment(self, cache: Cache) -> None:
        start = dt.datetime(2025, 3, 1, 22)
        write_thefts(cache, [theft_row(start, start + dt.timedelta(hours=4))])
        read = sources.thefts(cache)
        theft = read.thefts[0]
        assert theft.hours == 4
        assert theft.midpoint == dt.datetime(2025, 3, 2, 0)      # across midnight
        assert theft.district == "Mitte" and theft.region == "011003"

    def test_a_period_of_one_hour_has_its_midpoint_at_its_start(self, cache: Cache) -> None:
        start = dt.datetime(2025, 3, 1, 9)
        write_thefts(cache, [theft_row(start, start + dt.timedelta(hours=1))])
        theft = sources.thefts(cache).thefts[0]
        assert theft.hours == 1 and theft.midpoint == start

    def test_every_row_is_either_read_or_accounted_for(self, cache: Cache) -> None:
        start = dt.datetime(2025, 3, 1, 9)
        write_thefts(cache, [
            theft_row(start, start + dt.timedelta(hours=1)),
            theft_row(start, start + dt.timedelta(hours=1), offence=sources.BURGLARY),
            theft_row(start, start + dt.timedelta(hours=1), attempt="Ja"),
            theft_row(start, start + dt.timedelta(hours=1), lor_key="99999999"),
            theft_row(start + dt.timedelta(hours=3), start),          # end before start
        ])
        read = sources.thefts(cache)
        assert read.balanced
        assert read.rows == 5 and len(read.thefts) == 1
        assert (read.other_offence, read.attempt, read.unknown_lor) == (1, 1, 1)
        assert read.reversed_period == 1

    def test_an_unparsable_time_is_counted_never_guessed(self, cache: Cache) -> None:
        start = dt.datetime(2025, 3, 1, 9)
        row = theft_row(start, start + dt.timedelta(hours=1))
        write_thefts(cache, [{**row, "TATZEIT_ANFANG_STUNDE": "99"},
                             {**row, "TATZEIT_ENDE_DATUM": "31.02.2025"},
                             row])
        read = sources.thefts(cache)
        assert read.no_time == 2 and len(read.thefts) == 1
        assert read.balanced

    def test_a_file_without_a_single_theft_is_an_error(self, cache: Cache) -> None:
        start = dt.datetime(2025, 3, 1, 9)
        write_thefts(cache, [theft_row(start, start, offence=sources.BURGLARY)])
        with pytest.raises(DataProblem):
            sources.thefts(cache)

    def test_the_attribution_names_the_police_and_the_licence(self, cache: Cache) -> None:
        start = dt.datetime(2025, 3, 1, 9)
        write_thefts(cache, [theft_row(start, start)])
        record = sources.source_record(sources.thefts(cache))
        assert record["lizenz"] == "CC BY"
        assert "Polizei Berlin" in record["quellenvermerk"]
        assert record["katalog"].startswith("https://daten.berlin.de/")
        assert record["zeitraum"].startswith("2025-03-01")


class TestDataset:
    def test_a_theft_lands_on_the_hour_of_its_midpoint(self, cache: Cache) -> None:
        start = dt.datetime(2025, 3, 1, 20)
        write_thefts(cache, [theft_row(start, start + dt.timedelta(hours=2))])
        built = dataset.build_panel(cache, max_hours=2, cutoff_days=0)
        unit = built.units["Mitte/2025-03"]
        profile = built.panel.profile(unit.id, dataset.TOTAL_REPLICATE)
        assert profile.shape == (HOURS_OF_DAY,)
        assert profile[21] == 1 and profile.sum() == 1

    def test_a_vague_record_is_counted_and_dropped_not_spread(self, cache: Cache) -> None:
        start = dt.datetime(2025, 3, 1, 8)
        write_thefts(cache, [theft_row(start, start + dt.timedelta(hours=1)),
                             theft_row(start, start + dt.timedelta(hours=30))])
        built = dataset.build_panel(cache, max_hours=2, cutoff_days=0)
        assert built.report.counted == 1
        assert built.report.too_vague == 1
        assert built.report.balanced
        assert built.report.sharp_share == pytest.approx(0.5)
        assert any("verworfen" in note for note in built.report.notes)

    def test_the_most_recent_days_are_left_out(self, cache: Cache) -> None:
        recent = dt.datetime(2025, 3, 20, 8)
        older = dt.datetime(2025, 3, 1, 8)
        write_thefts(cache, [
            theft_row(recent, recent + dt.timedelta(hours=1), reported=dt.date(2025, 3, 20)),
            theft_row(older, older + dt.timedelta(hours=1), reported=dt.date(2025, 3, 20)),
        ])
        built = dataset.build_panel(cache, max_hours=2, cutoff_days=14)
        assert built.report.cutoff == dt.date(2025, 3, 6)
        assert built.report.counted == 1 and built.report.too_recent == 1

    def test_the_month_design_groups_by_district(self, cache: Cache) -> None:
        planted_thefts(cache, years=(2025,), per_month=5)
        built = dataset.build_panel(cache, design=dataset.MONTHS, cutoff_days=0, min_total=1)
        assert len(built.unit_ids) == 24                      # two districts, twelve months
        assert built.report.districts_used == 2
        assert built.panel.group_of("Pankow/2025-07") == "Pankow"
        assert built.report.account.balanced

    def test_the_year_design_makes_every_year_a_replicate(self, cache: Cache) -> None:
        planted_thefts(cache, per_month=5)
        built = dataset.build_panel(cache, design=dataset.YEARS, cutoff_days=0, min_total=1)
        assert set(built.panel.replicate_ids) == {"jahr_2025", "jahr_2026"}
        assert len(built.unit_ids) == 24                      # two districts, twelve months
        assert built.units == {}
        assert built.panel.total("Mitte/M07", "jahr_2025") == 5

    def test_the_year_design_refuses_a_single_year(self, cache: Cache) -> None:
        planted_thefts(cache, years=(2025,), per_month=3)
        with pytest.raises(DataProblem):
            dataset.build_panel(cache, design=dataset.YEARS, cutoff_days=0, min_total=1)

    def test_a_negative_sharpness_is_refused(self, cache: Cache) -> None:
        planted_thefts(cache, years=(2025,), per_month=1)
        with pytest.raises(DataProblem):
            dataset.build_panel(cache, max_hours=-1, cutoff_days=0)

    def test_an_unknown_district_is_refused(self, cache: Cache) -> None:
        planted_thefts(cache, years=(2025,), per_month=1)
        with pytest.raises(DataProblem):
            dataset.build_panel(cache, districts=("Köpenick",), cutoff_days=0)

    def test_a_month_knows_its_own_days(self) -> None:
        assert len(dataset.MonthUnit("Mitte", 2024, 2).days()) == 29      # a leap year
        assert len(dataset.MonthUnit("Mitte", 2025, 2).days()) == 28
        assert len(dataset.MonthUnit("Mitte", 2025, 12).days()) == 31     # across the year end
        assert dataset.MonthUnit("Mitte", 2025, 12).middle_day() == dt.date(2025, 12, 16)


#: Three month units: midwinter and midsummer in one district, midwinter in another.
UNITS: Mapping[str, dataset.MonthUnit] = {
    u.id: u for u in (dataset.MonthUnit("Mitte", 2025, 1),
                      dataset.MonthUnit("Mitte", 2025, 6),
                      dataset.MonthUnit("Pankow", 2025, 1))
}


class TestFeatures:

    def test_the_baseline_is_four_blocks_not_twenty_four_hours(self) -> None:
        ids = sorted(UNITS)
        built = features.baseline(ids)
        assert set(built) == {features.DAY_PART}
        values = built[features.DAY_PART].values[0]
        assert built[features.DAY_PART].levels == 4
        assert list(values) == [h // 6 for h in range(HOURS_OF_DAY)]

    def test_darkness_moves_with_the_season(self) -> None:
        ids = sorted(UNITS)
        feature = features.dark_share_feature(UNITS, ids)
        by_unit = dict(zip(ids, feature.values, strict=True))
        january = np.asarray(by_unit["Mitte/2025-01"])
        june = np.asarray(by_unit["Mitte/2025-06"])
        assert january[17] > 0.9                         # 17:00 is dark in January
        assert june[17] == pytest.approx(0.0)            # and light in June
        assert january.sum() > june.sum()

    def test_night_is_the_same_array_everywhere_which_decides_its_null(self) -> None:
        ids = sorted(UNITS)
        night = features.night_feature(ids)
        found = leverage(night, None, features.NIGHT, "POSITIONS")
        assert found.between_units == 0.0                # nothing to exchange between units
        assert found.within_units == 1.0                 # but the hours inside a unit do vary
        assert found.usable
        assert not leverage(night, None, features.NIGHT, "UNITS").usable

    def test_darkness_is_exchanged_between_units(self) -> None:
        # Two of the three units are the same month in different districts and therefore carry
        # the same array; only the summer month differs. Half the units being exchangeable is
        # exactly what the measure should report.
        ids = sorted(UNITS)
        dark = features.dark_share_feature(UNITS, ids)
        found = leverage(dark, None, features.DARK_SHARE, "UNITS")
        assert found.between_units == pytest.approx(0.5)
        assert found.usable

    def test_darkness_over_a_whole_year_is_exchangeable_almost_everywhere(self) -> None:
        year = {u.id: u for u in (dataset.MonthUnit("Mitte", 2025, m) for m in range(1, 13))}
        ids = sorted(year)
        found = leverage(features.dark_share_feature(year, ids), None, features.DARK_SHARE,
                         "UNITS")
        assert found.between_units == 1.0
        assert found.usable

    def test_twilight_is_one_or_two_hours_of_the_day(self) -> None:
        ids = sorted(UNITS)
        values = np.asarray(features.twilight_feature(UNITS, ids).values[0])
        assert 1 <= int(values.sum()) <= 2
        assert values.shape == (HOURS_OF_DAY,)

    def test_every_hypothesis_has_an_assigned_null(self) -> None:
        for name in features.ALL_HYPOTHESES:
            null, stratum = features.NULL_FOR[name]
            assert null in ("POSITIONS", "UNITS") and stratum is None

    def test_a_build_needs_no_source_at_all(self) -> None:
        built = features.build(UNITS, sorted(UNITS))
        assert set(built.hypotheses) == set(features.ALL_HYPOTHESES)
        assert built.dropped == {}
        assert built.strata == {}
        assert any("berechnet" in note for note in built.notes)


class TestAnalysis:
    def test_the_two_nulls_are_two_passes(self) -> None:
        steps = {s.null: s for s in analysis.passes(list(features.ALL_HYPOTHESES))}
        assert set(steps) == {"POSITIONS", "UNITS"}
        assert steps["POSITIONS"].hypotheses == (features.NIGHT,)
        assert set(steps["UNITS"].hypotheses) == {features.DARK_SHARE, features.DARK,
                                                  features.TWILIGHT}
        assert all(s.strata is None for s in steps.values())

    def test_without_a_hypothesis_there_is_still_a_pass(self) -> None:
        steps = analysis.passes([])
        assert len(steps) == 1 and steps[0].hypotheses == ()

    def test_the_spec_carries_the_coarse_baseline(self) -> None:
        step = analysis.passes([features.NIGHT])[0]
        spec = analysis.spec_for(step, analysis.DEFAULTS)
        assert spec.baseline_covariates == (features.DAY_PART,)
        assert spec.evidence == "GROUPS" and spec.strata is None

    def test_quick_is_only_cheaper_never_different(self) -> None:
        differing = {k for k in analysis.DEFAULTS if analysis.QUICK[k] != analysis.DEFAULTS[k]}
        assert differing == {"n_perm", "n_sim", "n_boot"}

    def test_the_sharpness_curve_counts_more_the_vaguer_it_gets(self, cache: Cache) -> None:
        start = dt.datetime(2025, 3, 1, 20)
        rows = []
        for width in (1, 1, 1, 8, 8, 30):
            rows.append(theft_row(start, start + dt.timedelta(hours=width),
                                  reported=dt.date(2025, 3, 1)))
        write_thefts(cache, rows)
        read = sources.thefts(cache)
        counted = []
        for width in (1, 12, 72):
            built = dataset.build_panel(cache, max_hours=width, cutoff_days=0, min_total=1,
                                        reading=read)
            counted.append(built.report.counted)
        assert counted == [3, 5, 6]
        assert counted == sorted(counted)

    @pytest.mark.slow
    def test_the_curve_runs_the_same_analysis_at_each_width(self, cache: Cache) -> None:
        planted_thefts(cache, per_month=40, hour=18, width=1)
        steps = analysis.sharpness_curve(
            cache, [features.NIGHT], widths=(1, 24),
            settings={**analysis.QUICK, "n_perm": 19, "n_sim": 5, "n_boot": 20,
                      "n_folds": 2, "min_total": 5},
            cutoff_days=0)
        assert [s.max_hours for s in steps] == [1, 24]
        assert all(features.NIGHT in s.verdicts for s in steps)
        assert all(len(row) == len(analysis.SHARPNESS_HEADER)
                   for s in steps for row in s.as_rows())


# --- tests that read the published data ------------------------------------------------------

@pytest.mark.network
class TestLiveSources:
    def test_the_published_file_balances(self, live_cache: Cache) -> None:
        read = sources.thefts(live_cache)
        assert read.balanced
        assert read.rows > 20_000
        assert read.no_time == 0                 # the police file has no unparsable time
        window = read.window
        assert window is not None and window[1].year - window[0].year <= 1

    def test_no_period_is_wider_than_the_catalogue_promises(self, live_cache: Cache) -> None:
        read = sources.thefts(live_cache)
        widest = max(t.hours for t in read.thefts)
        assert widest <= sources.CAP_HOURS
        per_year = {}
        for theft in read.thefts:
            per_year.setdefault(theft.start.year, []).append(theft.hours)
        assert len(per_year) >= 2
        for hours in per_year.values():          # both years are under the same cap
            assert max(hours) <= sources.CAP_HOURS

    def test_a_quarter_of_the_records_pin_the_hour_down(self, live_cache: Cache) -> None:
        read = sources.thefts(live_cache)
        sharp = [t for t in read.thefts if t.hours <= 2]
        assert 0.15 < len(sharp) / len(read.thefts) < 0.45

    def test_every_key_in_the_file_is_a_berlin_planning_room(self, live_cache: Cache) -> None:
        read = sources.thefts(live_cache)
        assert read.unknown_lor == 0
        assert {t.district for t in read.thefts} <= set(lor.NAMES)

    @pytest.mark.slow
    def test_the_month_design_builds_from_the_real_data(self, live_cache: Cache) -> None:
        built = dataset.build_panel(live_cache, design=dataset.MONTHS, max_hours=2,
                                    min_total=20)
        assert built.report.account.balanced
        assert built.report.units > 50
        feature_set = features.build(built.units, built.unit_ids)
        data = built.build(covariates=feature_set.covariates,
                           hypotheses=feature_set.hypotheses)
        assert all(u.length == HOURS_OF_DAY for u in data.units)
        assert data.independent == (dataset.TOTAL_REPLICATE,)

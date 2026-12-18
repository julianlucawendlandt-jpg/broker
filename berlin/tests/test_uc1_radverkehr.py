"""Use case 1: the mapping onto the core, the null each hypothesis needs, and the campaign plan.

The offline tests build a small synthetic counting panel with a *planted* hourly pattern, so
they check the arithmetic and the wiring without downloading anything. The tests that read the
real open data are marked `network`.
"""
from __future__ import annotations

import datetime as dt

import numpy as np
import pytest

from berlinlib import panel
from berlinlib.cache import Cache
from berlinlib.timeaxis import HOURS_OF_WEEK, HourOfWeek
from core.types import ReplicatedCounts
from uc1_radverkehr import analysis, campaign, dataset, features, sources

MONDAY = dt.date(2024, 1, 1)                 # a Monday, so week 2024-W01 starts here


def week_units(stations: int = 6, weeks: int = 8,
               step: int = 1) -> dict[str, dataset.WeekUnit]:
    """`stations x weeks` units of the weather design, starting at 2024-W01.

    `step` is the gap between the weeks in weeks: 1 gives consecutive weeks, 6 spreads them
    across the year, which matters wherever the season is part of what is being tested.
    """
    made = [dataset.WeekUnit(station_id=f"s{s}", monday=MONDAY + dt.timedelta(weeks=w * step))
            for s in range(stations) for w in range(weeks)]
    return {unit.id: unit for unit in made}


def planted_panel(units: dict[str, dataset.WeekUnit], flagged, *, effect: float = 0.5,
                  per_unit: int = 20_000, seed: int = 7) -> panel.CountPanel:
    """A panel whose hourly profile is a commuter rhythm times `exp(effect)` where `flagged`.

    This is the same device the core's own power analysis uses: plant a known effect into a
    realistic baseline, so a test can assert that it is found and that noise alone is not.
    """
    rng = np.random.default_rng(seed)
    hours = np.array([HourOfWeek.hour_of(p) for p in range(HOURS_OF_WEEK)])
    weekday = np.array([HourOfWeek.weekday_of(p) for p in range(HOURS_OF_WEEK)])
    rhythm = (0.4 + np.exp(-0.5 * ((hours - 8) / 1.5) ** 2)
              + 1.2 * np.exp(-0.5 * ((hours - 17) / 2.0) ** 2))
    rhythm = rhythm * np.where(weekday < 5, 1.0, 0.55)
    board = panel.CountPanel(length=HOURS_OF_WEEK,
                             replicates=panel.independent([dataset.TOTAL_REPLICATE]))
    for unit_id, unit in units.items():
        board.declare(unit_id, unit.station_id)
        shape = rhythm * np.exp(effect * np.asarray(flagged(unit_id), dtype=float))
        probabilities = shape / shape.sum()
        counts = rng.multinomial(per_unit, probabilities)
        board.add_profile(unit_id, dataset.TOTAL_REPLICATE, counts)
    return board


def rainy(unit_id: str, units: dict[str, dataset.WeekUnit], seed: int = 3) -> np.ndarray:
    """A reproducible rain pattern: whole days are wet or dry, independently per unit."""
    unit = units[unit_id]
    rng = np.random.default_rng(abs(hash((unit.station_id, unit.monday.toordinal(), seed)))
                                % (2 ** 32))
    wet_days = rng.random(7) < 0.4
    return np.array([int(wet_days[HourOfWeek.weekday_of(p)]) for p in range(HOURS_OF_WEEK)])


class TestWeekUnit:
    def test_the_id_names_station_and_iso_week(self) -> None:
        unit = dataset.WeekUnit(station_id="100024661", monday=dt.date(2024, 5, 13))
        assert unit.id == "100024661/2024-W20"
        assert unit.week == "2024-W20"

    def test_positions_map_back_to_days_and_hours(self) -> None:
        unit = dataset.WeekUnit(station_id="s", monday=MONDAY)
        assert unit.date_at(0) == MONDAY and unit.hour_at(0) == 0
        assert unit.date_at(167) == MONDAY + dt.timedelta(days=6)
        assert unit.hour_at(167) == 23
        assert {unit.date_at(p) for p in range(HOURS_OF_WEEK)} == {
            MONDAY + dt.timedelta(days=k) for k in range(7)}


class TestFeatures:
    def test_the_baseline_is_hour_and_weekday(self) -> None:
        units = week_units(2, 2)
        built = features.baseline(sorted(units))
        assert set(built) == {features.HOUR, features.WEEKDAY}
        assert built[features.HOUR].n_columns == 24
        assert built[features.WEEKDAY].n_columns == 7

    def test_the_stratum_is_the_clock_hour(self) -> None:
        units = week_units(2, 2)
        stratum = features.hour_stratum(sorted(units))[features.HOUR_STRATUM]
        assert len(np.unique(stratum[0])) == 24
        assert list(stratum[0][:3]) == [0, 1, 2]

    def test_darkness_follows_the_season(self) -> None:
        winter = dataset.WeekUnit(station_id="s", monday=dt.date(2024, 12, 16))
        summer = dataset.WeekUnit(station_id="s", monday=dt.date(2024, 6, 17))
        units = {winter.id: winter, summer.id: summer}
        feature = features.darkness_feature(units, [winter.id, summer.id])
        dark_at_17 = [v[17] for v in feature.values]          # Monday 17:00 of each week
        assert dark_at_17 == [1, 0]

    def test_a_public_holiday_marks_a_whole_day(self) -> None:
        unit = dataset.WeekUnit(station_id="s", monday=dt.date(2024, 3, 4))   # 8 March is Friday
        feature = features.holiday_feature({unit.id: unit}, [unit.id])
        values = feature.values[0]
        assert values[4 * 24:5 * 24].sum() == 24                              # the Friday
        assert values.sum() == 24

    def test_a_school_holiday_marks_the_days_it_is_given(self) -> None:
        unit = dataset.WeekUnit(station_id="s", monday=MONDAY)
        holidays = {MONDAY, MONDAY + dt.timedelta(days=1)}
        feature = features.school_feature({unit.id: unit}, [unit.id], holidays)
        assert feature.values[0].sum() == 48

    def test_rain_only_covers_weeks_the_series_measures(self) -> None:
        units = week_units(1, 2)
        ids = sorted(units)
        first = units[ids[0]]
        covered = {(first.date_at(p), first.hour_at(p)): 0.0 for p in range(HOURS_OF_WEEK)}
        series = type("S", (), {"values": covered})()
        built, usable = features.rain_features(units, series, ids)
        assert usable == [ids[0]]
        assert set(built) == {features.RAIN, features.RAIN_MM}
        assert built[features.RAIN].n_columns == 1

    def test_rain_reports_no_usable_week_when_nothing_is_measured(self) -> None:
        units = week_units(1, 1)
        series = type("S", (), {"values": {}})()
        assert features.rain_features(units, series, sorted(units)) == ({}, [])


class TestLeverage:
    """The pre-check that decides which null a hypothesis can be tested against at all."""

    def test_a_feature_that_varies_within_the_day_can_be_shuffled(self) -> None:
        units = week_units(3, 4)
        ids = sorted(units)
        feature = panel.binary_feature(ids, lambda u: rainy(u, units))
        stratum = features.hour_stratum(ids)[features.HOUR_STRATUM]
        found = features.leverage(feature, stratum, features.RAIN, "POSITIONS")
        assert found.within_strata > 0.5
        assert found.usable

    def test_darkness_cannot_be_shuffled_within_a_clock_hour(self) -> None:
        # Within four consecutive weeks sunrise barely moves, so every profile carries the
        # same value at a given clock hour: the stratified POSITIONS null has nothing to
        # exchange, and only the UNITS null is left.
        units = week_units(3, 4)
        ids = sorted(units)
        feature = features.darkness_feature(units, ids)
        stratum = features.hour_stratum(ids)[features.HOUR_STRATUM]
        within = features.leverage(feature, stratum, features.DARKNESS, "POSITIONS")
        between = features.leverage(feature, stratum, features.DARKNESS, "UNITS")
        assert within.within_strata == 0.0
        assert not within.usable                 # the POSITIONS null would be empty
        assert between.between_units > 0.0
        assert between.usable                    # the UNITS null is the right one

    def test_darkness_gains_leverage_from_weeks_across_the_year(self) -> None:
        # Four consecutive weeks of January have nearly the same daylight, so even the UNITS
        # null has little to exchange; weeks spread over the year differ a great deal. The
        # leverage check says so before anything is computed, which is the point of having it.
        def between_units(step: int) -> float:
            units = week_units(3, 8, step=step)
            ids = sorted(units)
            feature = features.darkness_feature(units, ids)
            stratum = features.hour_stratum(ids)[features.HOUR_STRATUM]
            return features.leverage(feature, stratum, features.DARKNESS, "UNITS").between_units

        spread, close = between_units(6), between_units(1)
        assert spread > 0.9                      # 0.79 on the real 2024 data
        assert close < spread

    def test_a_constant_feature_has_no_leverage_at_all(self) -> None:
        units = week_units(2, 2)
        ids = sorted(units)
        feature = panel.binary_feature(ids, lambda _u: np.ones(HOURS_OF_WEEK, dtype=int))
        stratum = features.hour_stratum(ids)[features.HOUR_STRATUM]
        for null in ("POSITIONS", "UNITS"):
            assert not features.leverage(feature, stratum, "konstant", null).usable

    def test_the_assigned_null_is_the_one_reported(self) -> None:
        units = week_units(2, 3)
        ids = sorted(units)
        built = {features.DARKNESS: features.darkness_feature(units, ids),
                 features.HOLIDAY: features.holiday_feature(units, ids)}
        strata = features.hour_stratum(ids)
        found = {x.hypothesis: x.null for x in features.leverages(built, strata, list(built))}
        assert found == {features.DARKNESS: "UNITS", features.HOLIDAY: "POSITIONS"}


class TestPasses:
    def test_hypotheses_are_grouped_by_their_null(self) -> None:
        steps = analysis.passes([features.RAIN, features.DARKNESS, features.HOLIDAY])
        by_null = {s.null: s.hypotheses for s in steps}
        assert set(by_null) == {"POSITIONS", "UNITS"}
        assert set(by_null["POSITIONS"]) == {features.RAIN, features.HOLIDAY}
        assert by_null["UNITS"] == (features.DARKNESS,)

    def test_the_positions_pass_carries_the_stratum_and_the_units_pass_does_not(self) -> None:
        steps = {s.null: s for s in analysis.passes([features.RAIN, features.DARKNESS])}
        assert steps["POSITIONS"].strata == features.HOUR_STRATUM
        assert steps["UNITS"].strata is None

    def test_without_a_hypothesis_there_is_still_one_pass(self) -> None:
        # The global tasks -- dispersion and resolution -- belong to no hypothesis, and
        # measuring them is a reason to run on its own.
        steps = analysis.passes([])
        assert len(steps) == 1 and steps[0].hypotheses == ()

    def test_the_spec_of_a_pass_uses_held_out_stations_by_default(self) -> None:
        step = analysis.passes([features.RAIN])[0]
        spec = analysis.spec_for(step, analysis.DEFAULTS)
        assert spec.evidence == "GROUPS"
        assert spec.multiplicity == "HOLM"
        assert spec.baseline_covariates == (features.HOUR, features.WEEKDAY)
        assert spec.strata == features.HOUR_STRATUM

    def test_the_evidence_can_be_switched_to_replicates(self) -> None:
        step = analysis.passes([])[0]
        spec = analysis.spec_for(step, {**analysis.DEFAULTS, "evidence": "REPLICATES"})
        assert spec.evidence == "REPLICATES"

    def test_quick_is_coarser_but_still_lets_holm_reach_alpha(self) -> None:
        assert analysis.QUICK["n_perm"] < analysis.DEFAULTS["n_perm"]
        smallest = 3 / (analysis.QUICK["n_perm"] + 1)        # three hypotheses in one family
        assert smallest <= analysis.QUICK["alpha"]


class TestPrices:
    def test_the_core_prices_reproduce_the_campaign_cost(self) -> None:
        prices = campaign.CampaignPrices(per_site=1000.0, per_week=200.0, weeks_at_reference=1.0)
        base_reads = 25_000.0
        core = prices.core_prices(base_reads)
        for sites, weeks in ((2, 1.0), (3, 2.0), (5, 4.0)):
            from core.design import cost as core_cost
            from core.types import Design
            expected = prices.cost(sites, weeks)
            got = core_cost(Design(R=sites, m=weeks), core, base_reads)
            assert got == pytest.approx(expected, rel=1e-9)

    def test_pricing_needs_a_positive_reference_depth(self) -> None:
        with pytest.raises(ValueError, match="base_reads"):
            campaign.CampaignPrices().core_prices(0.0)

    def test_cost_is_linear_in_both_axes(self) -> None:
        prices = campaign.CampaignPrices(per_site=100.0, per_week=10.0)
        assert prices.cost(1, 0) == 100.0
        assert prices.cost(4, 3) == 4 * (100.0 + 3 * 10.0)


class TestPlanningTemplate:
    def test_units_are_regrouped_into_exactly_n_folds_blocks(self) -> None:
        units = week_units(6, 4)
        board = planted_panel(units, lambda u: rainy(u, units))
        data = board.build(covariates=features.baseline(sorted(units)))
        for n_folds in (2, 3, 5):
            template = campaign.planning_template(data, n_folds)
            assert len({u.group for u in template.units}) == n_folds
            assert [u.id for u in template.units] == [u.id for u in data.units]
            assert template.totals(dataset.TOTAL_REPLICATE).tolist() == \
                data.totals(dataset.TOTAL_REPLICATE).tolist()

    def test_regrouping_keeps_every_count(self) -> None:
        units = week_units(4, 3)
        data = planted_panel(units, lambda u: rainy(u, units)).build(
            covariates=features.baseline(sorted(units)))
        template = campaign.planning_template(data, 2)
        assert template.content_hash != data.content_hash      # the groups did change
        assert sum(int(y.sum()) for y in template.counts[(dataset.TOTAL_REPLICATE, "main")]) == \
            sum(int(y.sum()) for y in data.counts[(dataset.TOTAL_REPLICATE, "main")])


def planted_dataset(stations: int = 6, weeks: int = 6, effect: float = 0.5) -> tuple:
    """(dataset, units) with a planted rain effect and the rain hypothesis attached."""
    units = week_units(stations, weeks)
    board = planted_panel(units, lambda u: rainy(u, units), effect=effect)
    ids = board.unit_ids
    rain = panel.binary_feature(ids, lambda u: rainy(u, units))
    data = board.build(covariates=features.baseline(ids), hypotheses={features.RAIN: rain},
                       strata=features.hour_stratum(ids))
    return data, units


class TestForecast:
    def test_a_planted_effect_is_forecast_as_detectable(self) -> None:
        data, _units = planted_dataset()
        found = campaign.forecast(data, features.RAIN, beta=500.0, effect=0.5,
                                  covariates=campaign.default_covariates(), n_folds=3)
        assert found.signal_per_count > 0
        assert found.power > 0.9
        assert found.mde is not None and found.mde < 0.5
        assert found.columns == 1
        assert found.n_folds == 3

    def test_a_smaller_effect_needs_more_data(self) -> None:
        data, _units = planted_dataset()
        big = campaign.forecast(data, features.RAIN, beta=500.0, effect=0.5,
                                covariates=campaign.default_covariates(), n_folds=3)
        small = campaign.forecast(data, features.RAIN, beta=500.0, effect=0.05,
                                  covariates=campaign.default_covariates(), n_folds=3)
        assert small.power < big.power
        assert small.signal_per_count == pytest.approx(big.signal_per_count, rel=1e-9)

    def test_the_signal_per_count_does_not_depend_on_the_effect(self) -> None:
        # s = delta^2 x s_unit, so s_unit is a property of the data alone; the campaign plan
        # relies on that to price a whole grid from one fit.
        data, _units = planted_dataset()
        values = {campaign.forecast(data, features.RAIN, beta=500.0, effect=e,
                                    covariates=campaign.default_covariates(),
                                    n_folds=3).signal_per_count
                  for e in (0.1, 0.5, 2.0)}
        assert len(values) == 1


class TestFrontier:
    def test_power_rises_with_sites_and_weeks_and_cost_follows(self) -> None:
        data, _units = planted_dataset()
        found = campaign.frontier(data, features.RAIN, beta=500.0, effect=0.1,
                                  covariates=campaign.default_covariates(), n_folds=3,
                                  prices=campaign.CampaignPrices(),
                                  sites_grid=(3, 6, 12), weeks_grid=(1, 2, 4))
        by_design = {(d.sites, d.weeks): d for d in found.designs}
        assert by_design[(3, 1.0)].power <= by_design[(3, 4.0)].power
        assert by_design[(3, 1.0)].power <= by_design[(12, 1.0)].power
        assert by_design[(3, 1.0)].cost < by_design[(12, 1.0)].cost

    def test_designs_with_fewer_sites_than_blocks_are_not_priced(self) -> None:
        data, _units = planted_dataset()
        found = campaign.frontier(data, features.RAIN, beta=500.0, effect=0.1,
                                  covariates=campaign.default_covariates(), n_folds=5,
                                  prices=campaign.CampaignPrices(),
                                  sites_grid=(2, 3, 5, 8), weeks_grid=(1,))
        assert {d.sites for d in found.designs} == {5, 8}

    def test_the_chosen_design_is_the_cheapest_that_reaches_the_target(self) -> None:
        data, _units = planted_dataset()
        found = campaign.frontier(data, features.RAIN, beta=500.0, effect=0.2,
                                  covariates=campaign.default_covariates(), n_folds=3,
                                  prices=campaign.CampaignPrices(),
                                  sites_grid=(3, 6, 12), weeks_grid=(1, 2, 4),
                                  power_target=0.8)
        feasible = [d for d in found.designs if d.reaches_target]
        if feasible:
            assert found.chosen is not None
            assert found.chosen.cost == min(d.cost for d in feasible)
            assert "Trennschärfe" in found.summary()
        else:
            assert found.chosen is None
            assert "Kein Entwurf" in found.summary()

    def test_a_bigger_campaign_detects_a_smaller_effect(self) -> None:
        data, _units = planted_dataset()
        found = campaign.frontier(data, features.RAIN, beta=500.0, effect=0.1,
                                  covariates=campaign.default_covariates(), n_folds=3,
                                  prices=campaign.CampaignPrices(),
                                  sites_grid=(3, 12), weeks_grid=(1, 8))
        by_design = {(d.sites, d.weeks): d for d in found.designs}
        small, large = by_design[(3, 1.0)], by_design[(12, 8.0)]
        assert small.mde is not None and large.mde is not None
        assert large.mde < small.mde

    def test_every_row_has_a_value_for_every_column(self) -> None:
        data, _units = planted_dataset()
        found = campaign.frontier(data, features.RAIN, beta=500.0, effect=0.2,
                                  covariates=campaign.default_covariates(), n_folds=3,
                                  prices=campaign.CampaignPrices(),
                                  sites_grid=(3,), weeks_grid=(1, 2))
        assert all(len(row) == len(campaign.FRONTIER_HEADER) for row in found.rows())


class TestDesignMde:
    def test_no_signal_means_no_detectable_effect(self) -> None:
        t = np.full(10, 1000.0)
        assert campaign.design_mde(0.0, t, 500.0, 1, 5, 0.05, 0.8, 1.0) is None

    def test_a_larger_campaign_lowers_the_detectable_effect(self) -> None:
        t = np.full(20, 5000.0)
        small = campaign.design_mde(1e-5, t, 500.0, 1, 5, 0.05, 0.8, 1.0)
        large = campaign.design_mde(1e-5, t, 500.0, 1, 5, 0.05, 0.8, 50.0)
        assert small is not None and large is not None and large < small

    def test_a_campaign_too_small_for_any_effect_reports_none(self) -> None:
        t = np.full(20, 5000.0)
        assert campaign.design_mde(1e-12, t, 500.0, 1, 5, 0.05, 0.8, 1.0) is None

    def test_an_unreachable_target_is_reported_as_none(self) -> None:
        t = np.full(10, 10.0)
        assert campaign.design_mde(1e-30, t, 1.0, 1, 5, 0.05, 0.99, 1.0) is None


class TestAnalysisOnPlantedData:
    """One full pass of the core on data with a known effect, and one with none."""

    @pytest.mark.slow
    def test_a_planted_effect_is_recoverable(self) -> None:
        data, _units = planted_dataset(stations=6, weeks=6, effect=0.5)
        result = analysis.analyse(data, [features.RAIN],
                                  settings={"n_perm": 39, "n_sim": 5, "n_boot": 50,
                                            "n_folds": 3, "min_total": 100})
        verdict = result.verdicts[features.RAIN]
        assert verdict.label == "RECOVERABLE"
        assert verdict.evidence["g_rw"] > 0

    @pytest.mark.slow
    def test_without_a_planted_effect_the_verdict_is_not_recoverable(self) -> None:
        units = week_units(6, 6)
        board = planted_panel(units, lambda u: np.zeros(HOURS_OF_WEEK), effect=0.0)
        ids = board.unit_ids
        rain = panel.binary_feature(ids, lambda u: rainy(u, units))
        data = board.build(covariates=features.baseline(ids),
                           hypotheses={features.RAIN: rain},
                           strata=features.hour_stratum(ids))
        result = analysis.analyse(data, [features.RAIN],
                                  settings={"n_perm": 39, "n_sim": 5, "n_boot": 50,
                                            "n_folds": 3, "min_total": 100})
        assert result.verdicts[features.RAIN].label != "RECOVERABLE"


class TestDepthCurve:
    @pytest.mark.slow
    def test_thinning_keeps_fewer_counts_at_every_step(self) -> None:
        data, _units = planted_dataset(stations=6, weeks=4)
        steps = campaign.depth_curve(data, [features.RAIN], fractions=(1.0, 0.25),
                                     settings={"n_perm": 19, "n_sim": 3, "n_boot": 0,
                                               "n_folds": 3, "min_total": 100})
        assert [s.fraction for s in steps] == [1.0, 0.25]
        assert steps[1].counts < steps[0].counts
        assert all(len(row) == len(campaign.DEPTH_HEADER) for s in steps for row in s.as_rows())


class TestBuildGuards:
    def test_an_unknown_design_is_refused(self, cache: Cache) -> None:
        from berlinlib.errors import DataProblem
        with pytest.raises(DataProblem, match="design"):
            dataset.build_panel(cache, design="SOMETHING")

    def test_an_unknown_direction_mode_is_refused(self, cache: Cache) -> None:
        from berlinlib.errors import DataProblem
        with pytest.raises(DataProblem, match="directions"):
            dataset.build_panel(cache, directions="sideways")

    def test_the_year_design_needs_two_years(self, cache: Cache) -> None:
        from berlinlib.errors import DataProblem
        with pytest.raises(DataProblem, match="at least two years"):
            dataset.build_panel(cache, design=dataset.YEARS, years=[2024])


class TestReportedProvenance:
    def test_the_source_record_names_provider_licence_and_dataset(self) -> None:
        record = sources.source_record()
        assert "dl-de/by-2-0" == record["lizenz"]
        assert record["katalog"].startswith("https://daten.berlin.de/")
        assert "Senatsverwaltung" in record["quellenvermerk"]
        assert "Berlin zählt Mobilität" in record["quellenvermerk"]


# --- tests that read the published data ------------------------------------------------------

@pytest.mark.network
class TestLiveSources:
    def test_the_station_registry_is_complete(self, live_cache: Cache) -> None:
        registry = sources.stations(live_cache)
        assert len(registry) >= 20
        for station in registry.values():
            assert station.directions and set(station.directions) <= set(sources.DIRECTIONS)
            assert station.name and station.district

    def test_a_station_delivers_hourly_counts_in_local_time(self, live_cache: Cache) -> None:
        registry = sources.stations(live_cache)
        station = registry["100024661"]                       # Jannowitzbrücke, both directions
        hours = list(sources.hourly_counts(live_cache, station, years=[2024]))
        assert 8000 < len(hours) < 8800
        assert all(h.moment.year == 2024 for h in hours)
        assert set(hours[0].per_direction) == {"lft", "rgt"}

    def test_a_one_way_station_reports_only_the_direction_it_counts(self,
                                                                   live_cache: Cache) -> None:
        registry = sources.stations(live_cache)
        one_way = [s for s in registry.values() if not s.bidirectional]
        assert one_way, "the metadata should mark at least one single-direction station"
        hours = list(sources.hourly_counts(live_cache, one_way[0], years=[2024]))
        assert all(len(h.per_direction) == 1 for h in hours)

    @pytest.mark.slow
    def test_the_weather_design_builds_from_the_real_data(self, live_cache: Cache) -> None:
        built = dataset.build_panel(live_cache, design=dataset.WEATHER, years=[2024],
                                    station_ids=["100024661", "100032152"])
        assert built.report.weeks_complete > 40
        assert built.report.account.balanced
        data: ReplicatedCounts = built.panel.build(
            covariates=features.baseline(built.unit_ids))
        assert all(u.length == HOURS_OF_WEEK for u in data.units)
        assert data.independent == (dataset.TOTAL_REPLICATE,)

    @pytest.mark.slow
    def test_rain_covers_most_weeks(self, live_cache: Cache) -> None:
        built = dataset.build_panel(live_cache, design=dataset.WEATHER, years=[2024],
                                    station_ids=["100024661"])
        feature_set = features.build(live_cache, built.units, built.unit_ids,
                                     wanted=(features.RAIN,))
        assert features.RAIN in feature_set.hypotheses
        assert len(feature_set.unit_ids) >= 0.9 * len(built.unit_ids)

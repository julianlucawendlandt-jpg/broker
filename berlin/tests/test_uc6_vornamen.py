"""Use case 6: reading the name lists, the four censoring scenarios, and the placebo.

The offline tests write small name files into a temporary cache, in exactly the documented
structure (`common_names` > district > name > sex > position, plus `rare_names` and
`unique_names`), and read them back through the same code path a real run uses. The tests that
read the published files are marked `network`.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence

import numpy as np
import pytest

from berlinlib.cache import Cache
from berlinlib.errors import DataProblem
from uc6_vornamen import analysis, dataset, features, sources

MITTE = "mitte"
PANKOW = "pankow"
SPANDAU = "spandau"


def payload(common: Mapping[str, Mapping[str, Mapping[str, Mapping[str, int]]]], *,
            rare: Mapping | None = None, unique: int = 0, year: int = 2023) -> dict:
    """One year's file, in the structure the publisher documents."""
    return {"documentation": f"Counts for all given names for newborn children in Berlin in "
                             f"{year}.",
            "year": year, "common_names": common, "rare_names": dict(rare or {}),
            "unique_names": unique}


def write_cohort(cache: Cache, year: int, body: Mapping) -> None:
    """A name file in the cache, under the name `sources.cohort` reads."""
    name = f"vornamen_{year}.json"
    path = cache.root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    cache.adopt(name, sources.RAW.format(year=year))


def simple_cohort(year: int, *, names: Sequence[str] = ("Marie", "Max"),
                  counts: Mapping[str, int] | None = None, rare: Mapping | None = None,
                  unique: int = 0) -> dict:
    """A cohort in which every name sits in the same three offices with the same counts."""
    per_office = dict(counts or {MITTE: 10, PANKOW: 8, SPANDAU: 6})
    common: dict = {office: {} for office in per_office}
    for index, name in enumerate(names):
        sex = "w" if index % 2 == 0 else "m"
        for office, count in per_office.items():
            common[office][name] = {sex: {"1": count}}
    return payload(common, rare=rare, unique=unique, year=year)


def leaning_cohort(year: int, *, names: Sequence[str], home: Sequence[str],
                   strong: int = 30, weak: int = 3,
                   sizes: Sequence[float] | None = None) -> dict:
    """A cohort in which name `i` leans to office `home[i]`: a reproducible profile.

    `sizes` scales a name's counts, which is how a fixture gets names of different frequency
    without changing the shape of their profiles.
    """
    offices = sorted(set(home))
    scale = list(sizes) if sizes is not None else [1.0] * len(names)
    common: dict = {office: {} for office in offices}
    for name, mine, factor in zip(names, home, scale, strict=True):
        for office in offices:
            count = round((strong if office == mine else weak) * factor)
            common[office][name] = {"w": {"1": max(count, 2)}}
    return payload(common, year=year)


class TestSources:
    def test_the_counts_of_all_name_positions_are_summed(self, cache: Cache) -> None:
        write_cohort(cache, 2023, payload({MITTE: {"Marie": {"w": {"1": 5, "2": 2, "3": 1}}}}))
        cohort = sources.cohort(cache, 2023)
        assert cohort.visible == {("Marie", "w"): {"Mitte": 8}}
        assert cohort.positions_counted is True

    def test_a_year_without_name_positions_is_read_too(self, cache: Cache) -> None:
        write_cohort(cache, 2015, payload({MITTE: {"Marie": {"w": 5}}}, year=2015))
        cohort = sources.cohort(cache, 2015)
        assert cohort.visible == {("Marie", "w"): {"Mitte": 5}}
        assert cohort.positions_counted is False

    def test_the_removed_mass_is_kept_apart_from_the_visible_one(self, cache: Cache) -> None:
        write_cohort(cache, 2023, payload({MITTE: {"Marie": {"w": {"1": 5}}}},
                                          rare={"Kayla": {"w": {"1": 9, "2": 2}}}, unique=100))
        cohort = sources.cohort(cache, 2023)
        assert cohort.visible_total == 5
        assert cohort.censored == {("Kayla", "w"): 11}
        assert cohort.unique_total == 100
        assert cohort.total == 116
        assert cohort.visible_share == pytest.approx(5 / 116)

    def test_a_district_the_file_invents_is_counted_not_dropped(self, cache: Cache) -> None:
        write_cohort(cache, 2023, payload({MITTE: {"Marie": {"w": {"1": 5}}},
                                           "atlantis": {"Marie": {"w": {"1": 7}}}}))
        cohort = sources.cohort(cache, 2023)
        assert cohort.visible_total == 5 and cohort.unknown_office == 7

    def test_every_office_appears_even_when_it_registered_nobody(self, cache: Cache) -> None:
        write_cohort(cache, 2023, payload({MITTE: {"Marie": {"w": {"1": 5}}}}))
        cohort = sources.cohort(cache, 2023)
        assert set(cohort.per_office) == set(dataset.OFFICE_AXIS)
        assert cohort.per_office["Reinickendorf"] == 0

    def test_a_file_without_the_documented_keys_is_a_data_problem(self, cache: Cache) -> None:
        write_cohort(cache, 2023, {"common_names": {MITTE: {}}})
        with pytest.raises(DataProblem):
            sources.cohort(cache, 2023)

    def test_a_year_before_the_first_published_one_is_refused(self, cache: Cache) -> None:
        with pytest.raises(DataProblem):
            sources.cohort(cache, sources.FIRST_YEAR - 1)


class TestCensoringScenarios:
    def _cohort(self) -> sources.Cohort:
        return sources.parse(
            payload({MITTE: {"Marie": {"w": {"1": 10}}}, PANKOW: {"Marie": {"w": {"1": 4}}},
                     SPANDAU: {"Max": {"m": {"1": 7}}}},
                    rare={"Marie": {"w": {"1": 20}}}), 2023)

    def test_nothing_is_added_when_the_file_is_read_as_published(self) -> None:
        cohort = self._cohort()
        assert dataset.censored_profile(cohort, "Marie", "w", dataset.IGNORE) == {}

    def test_the_removed_mass_goes_only_where_the_name_is_missing(self) -> None:
        placed = dataset.censored_profile(self._cohort(), "Marie", "w", dataset.PROPORTIONAL)
        assert "Mitte" not in placed and "Pankow" not in placed
        assert sum(placed.values()) == 20

    def test_the_extremes_put_everything_into_one_single_office(self) -> None:
        cohort = self._cohort()
        smallest = dataset.censored_profile(cohort, "Marie", "w", dataset.SMALLEST)
        largest = dataset.censored_profile(cohort, "Marie", "w", dataset.LARGEST)
        assert list(smallest.values()) == [20] and list(largest.values()) == [20]
        assert next(iter(largest)) == "Spandau"            # the only office with any count left
        assert next(iter(smallest)) != "Spandau"

    def test_mass_that_has_nowhere_to_go_is_reported_not_placed(self) -> None:
        """A name visible in all twelve offices was suppressed in none of them."""
        everywhere = {slug: {"Marie": {"w": {"1": 2}}} for slug in sources.OFFICES}
        cohort = sources.parse(payload(everywhere, rare={"Marie": {"w": {"1": 5}}}), 2023)
        assert dataset.censored_profile(cohort, "Marie", "w", dataset.PROPORTIONAL) == {}
        _after, added, unplaceable = dataset.applied(cohort, dataset.PROPORTIONAL)
        assert added == 0 and unplaceable == 5

    def test_applying_a_scenario_keeps_the_total_and_clears_the_censored_mass(self) -> None:
        cohort = self._cohort()
        before = cohort.visible_total
        after, added, unplaceable = dataset.applied(cohort, dataset.PROPORTIONAL)
        assert added == 20 and unplaceable == 0
        assert after.visible_total == before + 20
        assert after.censored == {}
        assert sum(after.per_office.values()) == after.visible_total

    def test_an_unknown_scenario_is_refused(self) -> None:
        with pytest.raises(DataProblem):
            dataset.censored_profile(self._cohort(), "Marie", "w", "VIELLEICHT")


class TestDataset:
    def _read(self, years: Sequence[int] = (2022, 2023)) -> dict:
        return {year: sources.parse(simple_cohort(year), year) for year in years}

    def test_the_axis_is_the_twelve_offices(self) -> None:
        built = dataset.build_panel(self._read(), min_total=1)
        assert built.panel.length == 12
        assert dataset.OFFICE_AXIS[0] == "Charlottenburg-Wilmersdorf"

    def test_the_cohort_design_counts_the_latest_year_only(self) -> None:
        built = dataset.build_panel(self._read(), design=dataset.KOHORTE, min_total=1)
        assert built.report.years == (2023,)
        assert built.panel.replicate_ids == (dataset.TOTAL_REPLICATE,)

    def test_the_cohort_design_groups_a_name_by_its_first_letter(self) -> None:
        built = dataset.build_panel(self._read(), min_total=1)
        assert built.panel.group_of("Marie/w") == "M"
        assert built.panel.group_of("Max/m") == "M"

    def test_every_cohort_is_a_replicate_of_the_same_name(self) -> None:
        built = dataset.build_panel(self._read(), design=dataset.JAHRGAENGE, min_total=1)
        assert built.panel.replicate_ids == ("jahrgang_2022", "jahrgang_2023")
        assert built.panel.total("Marie/w", "jahrgang_2022") == 24

    def test_the_cohort_comparison_needs_two_cohorts(self) -> None:
        with pytest.raises(DataProblem):
            dataset.build_panel(self._read((2023,)), design=dataset.JAHRGAENGE)

    def test_a_name_too_small_to_carry_a_profile_is_left_out(self) -> None:
        built = dataset.build_panel(self._read(), min_total=25)
        assert built.unit_ids == ()
        assert dataset.build_panel(self._read(), min_total=24).unit_ids == ("Marie/w", "Max/m")

    def test_every_name_giving_is_accounted_for(self) -> None:
        built = dataset.build_panel(self._read(), min_total=1)
        assert built.report.balanced
        assert built.report.account.assigned == built.report.visible

    def test_a_scenario_shows_up_in_the_build_report(self) -> None:
        read = {2023: sources.parse(simple_cohort(2023, rare={"Mika": {"w": {"1": 4}}}), 2023)}
        built = dataset.build_panel(read, min_total=1, censoring=dataset.LARGEST)
        assert built.report.added == 4
        assert built.report.balanced
        assert "GROESSTE" in built.report.summary()

    def test_the_report_always_says_what_the_district_actually_is(self) -> None:
        built = dataset.build_panel(self._read(), min_total=1)
        assert any("Standesamt" in note for note in built.report.notes)


UNITS = ("Marie/w", "Max/m")


class TestFeatures:
    def _cohorts(self) -> tuple:
        past = sources.parse(simple_cohort(2022), 2022)
        now = sources.parse(simple_cohort(2023), 2023)
        return now, past

    def test_names_that_all_share_one_profile_cannot_be_exchanged(self) -> None:
        """The pre-check earns its keep here: identical profiles leave the null nothing to do."""
        now, past = self._cohorts()
        built = features.build(now, past, UNITS)
        item, = features.leverages(built.hypotheses, {}, [features.PAST_PROFILE])
        assert item.between_units == 0.0 and not item.usable

    def test_the_office_size_is_the_same_array_in_every_name(self) -> None:
        now, _past = self._cohorts()
        feature = features.office_share(now, UNITS)
        assert np.allclose(feature.values[0], feature.values[1])
        assert np.all(feature.values[0] < 0)               # a log share

    def test_an_office_a_name_is_missing_from_stays_finite(self) -> None:
        now, _past = self._cohorts()
        profile = features.profile_of(now, "Marie/w")
        assert np.isfinite(profile).all()
        assert profile[dataset.OFFICE_INDEX["Reinickendorf"]] < profile[
            dataset.OFFICE_INDEX["Mitte"]]

    def test_a_name_without_a_past_carries_no_hypothesis(self) -> None:
        now, past = self._cohorts()
        built = features.build(now, past, (*UNITS, "Neu/w"))
        values = built.hypotheses[features.PAST_PROFILE].values[2]
        assert np.isnan(values).all()
        assert built.dropped["ohne_vorjahr"] == 1

    def test_without_a_reference_cohort_no_hypothesis_is_built_at_all(self) -> None:
        now, _past = self._cohorts()
        built = features.build(now, None, UNITS)
        assert built.hypotheses == {}
        assert set(built.dropped) == set(features.ALL_HYPOTHESES)
        assert features.OFFICE_SHARE in built.covariates

    def test_the_placebo_is_another_name_of_almost_the_same_size(self) -> None:
        _now, past = self._cohorts()
        pairs = features.placebo_pairs(past, UNITS)
        assert pairs == {"Marie/w": "Max/m", "Max/m": "Marie/w"}
        totals = {u: past.total_of(*sources.split_unit(u)) for u in UNITS}
        assert totals["Marie/w"] == totals["Max/m"]

    def test_the_placebo_carries_the_other_name_s_profile(self) -> None:
        past = sources.parse(leaning_cohort(2022, names=("Ada", "Bea"),
                                            home=(MITTE, PANKOW)), 2022)
        now = sources.parse(leaning_cohort(2023, names=("Ada", "Bea"),
                                           home=(MITTE, PANKOW)), 2023)
        units = ("Ada/w", "Bea/w")
        built = features.build(now, past, units)
        own = built.hypotheses[features.PAST_PROFILE].values
        other = built.hypotheses[features.PLACEBO].values
        assert np.allclose(own[0], other[1]) and np.allclose(own[1], other[0])

    def test_a_rarer_name_gets_a_larger_weight_than_a_common_one(self) -> None:
        past = sources.parse(
            payload({MITTE: {"Haeufig": {"w": {"1": 100}}, "Selten": {"w": {"1": 4}}}}), 2022)
        scale = features.rarity(past, ("Haeufig/w", "Selten/w"))
        assert scale["Selten/w"] > scale["Haeufig/w"]

    def test_the_units_null_can_move_every_hypothesis(self) -> None:
        """Names with *different* profiles: there is something to exchange between them."""
        names, home, sizes = ("Ada", "Bea", "Cem"), (MITTE, PANKOW, SPANDAU), (1.0, 3.0, 8.0)
        past = sources.parse(leaning_cohort(2022, names=names, home=home, sizes=sizes), 2022)
        now = sources.parse(leaning_cohort(2023, names=names, home=home, sizes=sizes), 2023)
        built = features.build(now, past, ("Ada/w", "Bea/w", "Cem/w"))
        for item in features.leverages(built.hypotheses, {}, list(built.hypotheses)):
            assert item.null == "UNITS"
            assert item.usable, item


class TestAnalysis:
    def test_a_hypothesis_with_its_own_baseline_runs_in_its_own_pass(self) -> None:
        steps = analysis.passes(list(features.ALL_HYPOTHESES))
        assert len(steps) == 2
        by_baseline = {step.baseline: set(step.hypotheses) for step in steps}
        assert by_baseline[(features.OFFICE_SHARE,)] == {features.PAST_PROFILE,
                                                         features.PLACEBO}
        assert by_baseline[(features.OFFICE_SHARE, features.PAST_PROFILE)] == {
            features.RARE_PAST}

    def test_the_pass_decides_the_baseline_of_its_spec(self) -> None:
        step, = analysis.passes([features.RARE_PAST])
        spec = analysis.spec_for(step, analysis.DEFAULTS)
        assert spec.baseline_covariates == (features.OFFICE_SHARE, features.PAST_PROFILE)
        assert spec.hypotheses == (features.RARE_PAST,)
        assert spec.null == "UNITS"

    def test_the_office_axis_is_never_binned(self) -> None:
        assert analysis.DEFAULTS["bin_widths"] == (1,)

    def test_preparing_a_dataset_uses_the_year_before_as_the_reference(self) -> None:
        read = {year: sources.parse(simple_cohort(year), year) for year in (2022, 2023)}
        data, feature_set, built = analysis.prepare(read, min_total=1)
        assert feature_set.reference_year == 2022
        assert built.report.years == (2023,)
        assert set(data.hypotheses) == set(features.ALL_HYPOTHESES)
        assert features.OFFICE_SHARE in data.covariates

    def test_a_scenario_reaches_the_counts_and_the_reference_alike(self) -> None:
        read = {year: sources.parse(simple_cohort(year, rare={"Mika": {"w": {"1": 6}}}), year)
                for year in (2022, 2023)}
        _data, _features, built = analysis.prepare(read, min_total=1,
                                                   censoring=dataset.PROPORTIONAL)
        assert built.report.added == 6
        assert ("Mika", "w") in built.cohorts[2023].visible


@pytest.mark.slow
class TestEndToEnd:
    def test_a_profile_that_repeats_is_found_and_the_placebo_is_not(self) -> None:
        """Planted data: twenty names, each leaning to its own office in both cohorts."""
        letters = "ABCDEFGHIJKLMNOPQRST"
        names = [letter * 3 for letter in letters]         # one held-out group per name
        home = [dataset.OFFICE_AXIS[i % len(dataset.OFFICE_AXIS)] for i in range(len(names))]
        slugs = {name: slug for slug, name in sources.OFFICES.items()}
        read = {year: sources.parse(
            leaning_cohort(year, names=names, home=[slugs[h] for h in home]), year)
            for year in (2022, 2023)}
        data, feature_set, _built = analysis.prepare(read, min_total=10)
        result = analysis.analyse(data, list(feature_set.hypotheses),
                                  settings={**analysis.QUICK, "n_folds": 3})
        assert result.verdicts[features.PAST_PROFILE].label == "RECOVERABLE"
        assert result.verdicts[features.PLACEBO].label != "RECOVERABLE"


@pytest.mark.network
class TestPublishedFiles:
    def test_the_published_file_has_the_documented_structure(self, live_cache: Cache) -> None:
        cohort = sources.cohort(live_cache, 2023)
        assert set(cohort.per_office) == set(dataset.OFFICE_AXIS)
        assert cohort.unknown_office == 0
        assert cohort.positions_counted is True
        assert cohort.visible_total + cohort.censored_total + cohort.unique_total == cohort.total

    def test_most_name_givings_are_invisible_at_district_level(self, live_cache: Cache) -> None:
        cohort = sources.cohort(live_cache, 2023)
        assert 0.5 < cohort.visible_share < 0.65        # measured 0.569 in 2023
        assert cohort.censored_total > 10_000 and cohort.unique_total > 10_000

    def test_the_office_sizes_are_hospitals_not_populations(self, live_cache: Cache) -> None:
        cohort = sources.cohort(live_cache, 2023)
        counts = cohort.per_office
        assert counts["Tempelhof-Schöneberg"] > 10 * counts["Reinickendorf"]
        assert counts["Steglitz-Zehlendorf"] < counts["Spandau"]

    def test_the_name_positions_begin_in_2017(self, live_cache: Cache) -> None:
        assert sources.cohort(live_cache, 2016).positions_counted is False
        assert sources.cohort(live_cache, sources.POSITION_FROM).positions_counted is True

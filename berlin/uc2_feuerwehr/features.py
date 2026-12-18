"""The hypotheses of use case 2, as per-day features, and the null they are tested against.

A hypothesis here is a property of a *day of a district-year*: it was a hot day, it was the
turn of the year, it was a public holiday, it was a school holiday, this much rain fell. The
core then asks whether knowing it predicts, in districts the fit never saw, on which days of
the year the missions fell.

The null matters as much as the hypothesis
-------------------------------------------
Shuffling a heat wave freely over the 365 days would destroy the seasonal shape as well as the
heat, and the test would "find" an effect that is only the summer. The stratum `monat` solves
that: a day's feature is exchanged **only with other days of the same month of the same
district-year**. What is left to explain is then precisely "this day in July was 31 degrees and
that day in July was 22".

The counterpart of use case 1's darkness problem shows up here on the other side: the weather
comes from one station, so within one year every district carries the *same* feature array.
The `UNITS` null, which exchanges whole arrays between units, therefore has nothing to
exchange at all -- `berlinlib.leverage` measures that, and `NULL_FOR` consequently assigns
every hypothesis of this use case to the stratified `POSITIONS` null.

External sources
----------------
Temperature and rainfall come from the DWD (named source), school holidays from the official
OpenHolidays calendar; the public holidays and the turn of the year are computed, so they add
no source at all.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np

from berlinlib import calendar_de, dwd, panel
from berlinlib.cache import Cache
from berlinlib.errors import SourceUnavailable
from berlinlib.leverage import Leverage, leverage
from berlinlib.timeaxis import DAYS_OF_YEAR, MONTHS_DE, DayOfYear
from core.types import Feature

from .dataset import DayUnit

#: Baseline covariates: the shape every district-year shares, which a hypothesis has to beat.
WEEKDAY = "wochentag"            # CATEGORICAL(7): Monday .. Sunday
MONTH = "monat_des_jahres"       # CATEGORICAL(12): January .. December

#: The stratum of the POSITIONS null: exchange only within the same month.
MONTH_STRATUM = "monat"

#: The hypotheses this use case can build.
HEAT = "hitzetag"                # BINARY: the maximum temperature reached HEAT_THRESHOLD
MAX_TEMP = "hoechsttemperatur"   # CONTINUOUS: the maximum temperature in degrees Celsius
RAIN_MM = "niederschlag_mm"      # CONTINUOUS: millimetres of rain on that day
NEW_YEAR = "jahreswechsel"       # BINARY: 31 December or 1 January
HOLIDAY = "feiertag"             # BINARY: a Berlin public holiday
SCHOOL = "ferientag"             # BINARY: a Berlin school holiday

ALL_HYPOTHESES = (HEAT, MAX_TEMP, RAIN_MM, NEW_YEAR, HOLIDAY, SCHOOL)

#: Degrees Celsius from which a day counts as a hot day (the DWD's own "heißer Tag").
HEAT_THRESHOLD = 30.0

#: Which null each hypothesis is tested against, and within which stratum. Every hypothesis of
#: this use case is a property of the calendar day, which varies inside a month but not between
#: the districts of one year, so the stratified POSITIONS null is the only one with leverage.
NULL_FOR: Mapping[str, tuple[str, str | None]] = {
    name: ("POSITIONS", MONTH_STRATUM) for name in ALL_HYPOTHESES
}


@dataclass
class FeatureSet:
    """The features of one build, the units they are defined on, and what was left out."""
    covariates: dict = field(default_factory=dict)
    hypotheses: dict = field(default_factory=dict)
    strata: dict = field(default_factory=dict)
    unit_ids: tuple = ()
    dropped: dict = field(default_factory=dict)      # hypothesis -> why it is not there
    notes: list = field(default_factory=list)

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(self.hypotheses)

    def as_dict(self) -> dict:
        return {"hypothesen": list(self.hypotheses), "kovariaten": list(self.covariates),
                "schichten": list(self.strata), "einheiten": len(self.unit_ids),
                "entfallen": dict(self.dropped), "hinweise": list(self.notes)}


# --- the position grid of one unit -----------------------------------------------------------

def days_of(unit: DayUnit) -> list[dt.date]:
    """The calendar date of every one of the year's 365 positions."""
    return [unit.date_at(p) for p in range(DAYS_OF_YEAR)]


def _per_day(units: Mapping[str, DayUnit], unit_ids: Sequence[str],
             value: object) -> dict[str, np.ndarray]:
    """`value(date)` for every day of every unit, as one array per unit."""
    return {u: np.array([value(day) for day in days_of(units[u])]) for u in unit_ids}


# --- the features ------------------------------------------------------------------------------

def baseline(units: Mapping[str, DayUnit], unit_ids: Sequence[str]) -> dict[str, Feature]:
    """The baseline covariates: weekday and month.

    Together they are the weekly rhythm and the season. They are *additive*, not a free profile
    over all 365 days: the interaction of month and weekday stays unexplained, which is where a
    hypothesis can earn its gain. Both are properties of the date, so in a leap year they are
    not the same array as in an ordinary one -- they are therefore built per unit, not once.
    """
    weekdays = _per_day(units, unit_ids, lambda day: day.weekday())
    months = _per_day(units, unit_ids, lambda day: day.month - 1)
    return {
        WEEKDAY: panel.categorical_feature(unit_ids, lambda u: weekdays[u], levels=7),
        MONTH: panel.categorical_feature(unit_ids, lambda u: months[u], levels=12),
    }


def month_index() -> np.ndarray:
    """The month of every one of the 365 positions, 0-based.

    With 29 February off the axis, a position means the same calendar date in every year, so
    this array does not depend on the year -- unlike the weekday, which does.
    """
    return np.array([DayOfYear.date_of(2023, p).month - 1 for p in range(DAYS_OF_YEAR)],
                    dtype=np.int64)


def reference_baseline(unit_ids: Sequence[str]) -> dict[str, Feature]:
    """The baseline of the `YEARS` design: the month alone.

    A unit of that design pools several years, and the weekday of a position differs between
    them, so no weekday covariate can be attached to it. The month can (see `month_index`),
    and the season is the part of the shape that matters for the dispersion between years.
    """
    months = month_index()
    return {MONTH: panel.categorical_feature(unit_ids, lambda _u: months, levels=12)}


def reference_stratum(unit_ids: Sequence[str]) -> dict[str, tuple]:
    """The month stratum of the `YEARS` design, built from the position alone."""
    months = month_index()
    return {MONTH_STRATUM: panel.stratum(unit_ids, lambda _u: months)}


def month_stratum(units: Mapping[str, DayUnit],
                  unit_ids: Sequence[str]) -> dict[str, tuple]:
    """The stratum the POSITIONS null exchanges within: the month."""
    months = _per_day(units, unit_ids, lambda day: day.month - 1)
    return {MONTH_STRATUM: panel.stratum(unit_ids, lambda u: months[u])}


def month_labels() -> tuple[str, ...]:
    return MONTHS_DE


def temperature_features(units: Mapping[str, DayUnit], unit_ids: Sequence[str],
                         series: dwd.Series) -> dict[str, Feature]:
    """The hot-day flag and the maximum temperature itself."""
    celsius = _per_day(units, unit_ids, lambda day: float(series.values[day]))
    return {
        HEAT: panel.binary_feature(unit_ids,
                                   lambda u: (celsius[u] >= HEAT_THRESHOLD).astype(np.int64)),
        MAX_TEMP: panel.continuous_feature(unit_ids, lambda u: celsius[u]),
    }


def rain_feature(units: Mapping[str, DayUnit], unit_ids: Sequence[str],
                 series: dwd.Series) -> Feature:
    """Millimetres of rain on each day."""
    millimetres = _per_day(units, unit_ids, lambda day: float(series.values[day]))
    return panel.continuous_feature(unit_ids, lambda u: millimetres[u])


def new_year_feature(units: Mapping[str, DayUnit], unit_ids: Sequence[str]) -> Feature:
    """Whether the day is 31 December or 1 January (computed, no source needed).

    Both days are taken together: the fireworks of one night fall on either side of midnight,
    and the brigade's own note on the turn of the year 2024/25 says the emergency *call* counts
    of that night are incomplete -- the missions, which is what is counted here, are not.
    """
    def flag(day: dt.date) -> int:
        return int((day.month, day.day) in ((12, 31), (1, 1)))

    values = _per_day(units, unit_ids, flag)
    return panel.binary_feature(unit_ids, lambda u: values[u].astype(np.int64))


def holiday_feature(units: Mapping[str, DayUnit], unit_ids: Sequence[str]) -> Feature:
    """Whether the day is a Berlin public holiday."""
    values = _per_day(units, unit_ids, lambda day: int(calendar_de.is_public_holiday(day)))
    return panel.binary_feature(unit_ids, lambda u: values[u].astype(np.int64))


def school_feature(units: Mapping[str, DayUnit], unit_ids: Sequence[str],
                   holidays: set[dt.date]) -> Feature:
    """Whether the day is a Berlin school holiday."""
    values = _per_day(units, unit_ids, lambda day: int(day in holidays))
    return panel.binary_feature(unit_ids, lambda u: values[u].astype(np.int64))


# --- can the null actually move this feature? --------------------------------------------------

def leverages(dataset_features: Mapping[str, Feature], strata: Mapping[str, tuple],
              names: Sequence[str]) -> list[Leverage]:
    """The leverage of every named hypothesis under the null it is assigned."""
    out = []
    for name in names:
        null, stratum_name = NULL_FOR.get(name, ("POSITIONS", MONTH_STRATUM))
        stratum = strata.get(stratum_name) if stratum_name else None
        out.append(leverage(dataset_features[name], stratum, name, null))
    return out


# --- assembling everything ---------------------------------------------------------------------

def _covered(units: Mapping[str, DayUnit], unit_ids: Sequence[str],
             series: dwd.Series) -> list[str]:
    """The units whose every day has a measurement in `series`."""
    return [u for u in unit_ids if all(day in series.values for day in days_of(units[u]))]


def build(cache: Cache, units: Mapping[str, DayUnit], unit_ids: Sequence[str], *,
          wanted: Sequence[str] = ALL_HYPOTHESES) -> FeatureSet:
    """Every requested hypothesis that the sources allow, on the units they all cover.

    The unit list is narrowed first by the weather (a year with an unmeasured day cannot carry
    a temperature feature), then every feature is built on that one list, so all of them have
    exactly one value array per unit in the same order.

    A hypothesis whose source is unavailable is reported in `dropped` and simply not built; the
    run then tests the others instead of failing.
    """
    out = FeatureSet(unit_ids=tuple(unit_ids))
    ids = list(unit_ids)
    wants_temperature = HEAT in wanted or MAX_TEMP in wanted
    temperature: dwd.Series | None = None
    rain: dwd.Series | None = None

    for name, reader, wanted_now in ((HEAT, dwd.daily_max_temperature, wants_temperature),
                                     (RAIN_MM, dwd.daily_precipitation, RAIN_MM in wanted)):
        if not wanted_now:
            continue
        try:
            series = reader(cache)
        except SourceUnavailable as err:
            out.dropped[name] = f"DWD nicht erreichbar: {err.detail}"
            continue
        covered = _covered(units, ids, series)
        if not covered:
            out.dropped[name] = "kein Jahr ist lückenlos gemessen"
            continue
        if len(covered) < len(ids):
            out.notes.append(
                f"{len(ids) - len(covered)} von {len(ids)} Einheiten haben Tage ohne "
                f"Messung ({series.quantity}) und entfallen für alle Hypothesen")
        ids = covered
        if name == HEAT:
            temperature = series
        else:
            rain = series

    if temperature is not None:
        out.hypotheses.update({name: feature
                               for name, feature in temperature_features(units, ids,
                                                                         temperature).items()
                               if name in wanted})
    if rain is not None:
        out.hypotheses[RAIN_MM] = rain_feature(units, ids, rain)
    if temperature is not None or rain is not None:
        out.notes.append(f"Wetter: {dwd.ATTRIBUTION}")
    if NEW_YEAR in wanted:
        out.hypotheses[NEW_YEAR] = new_year_feature(units, ids)
    if HOLIDAY in wanted:
        out.hypotheses[HOLIDAY] = holiday_feature(units, ids)
    if SCHOOL in wanted:
        years = sorted({units[u].year for u in ids})
        try:
            holidays = calendar_de.school_holiday_days(years, cache)
        except SourceUnavailable as err:
            out.dropped[SCHOOL] = f"Ferienkalender nicht erreichbar: {err.detail}"
        else:
            out.hypotheses[SCHOOL] = school_feature(units, ids, holidays)
            out.notes.append("Schulferien: OpenHolidays API (openholidaysapi.org), "
                             "amtlicher Ferienkalender der Länder")

    out.covariates = baseline(units, ids)
    out.strata = month_stratum(units, ids)
    out.unit_ids = tuple(ids)
    return out

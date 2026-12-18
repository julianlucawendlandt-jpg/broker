"""The hypotheses of use case 1, as per-position features, and the null they are tested against.

A hypothesis here is a property of an *hour of a station-week*: it rained in that hour, it was
dark in that hour, that hour belonged to a public holiday. The core then asks whether knowing it
predicts, on stations the fit never saw, where within the week the bicycles were counted.

The null matters as much as the hypothesis
-------------------------------------------
Shuffling a rain pattern freely across the 168 hours would destroy the daily rhythm as well as
the rain, and the test would "find" an effect that is only the rhythm. The framework's strata
solve that: with `stunde_des_tages` as the stratum, rain is exchanged **only between the same
clock hour of different days of the same week**. What is left to explain is then precisely
"this Tuesday at 17:00 it rained and that Thursday at 17:00 it did not".

That works for a feature that varies between the days of one week. It does **not** work for
darkness, which at a fixed clock hour is practically the same on all seven days of one week:
there is nothing left to exchange inside a stratum, and the test would be empty. `leverage`
measures exactly that before anything is computed, and `NULL_FOR` names the null each
hypothesis has to be tested with -- darkness is exchanged between whole weeks of the same
station instead (the core's `UNITS` null).

External sources
----------------
Rain comes from the DWD (named source under clause 3.1), school holidays from the official
OpenHolidays calendar; darkness and the public holidays are computed, so they add no source at
all.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np

from berlinlib import calendar_de, dwd, panel, solar
from berlinlib.cache import Cache
from berlinlib.errors import SourceUnavailable
from berlinlib.leverage import Leverage, leverage
from berlinlib.timeaxis import HOURS_OF_WEEK, HourOfWeek
from core.types import Feature

from .dataset import WeekUnit

#: Baseline covariates: the shape every unit shares, which a hypothesis has to beat.
HOUR = "stunde"                  # CATEGORICAL(24): the clock hour
WEEKDAY = "wochentag"            # CATEGORICAL(7): Monday .. Sunday

#: The stratum of the POSITIONS null: exchange only within the same clock hour.
HOUR_STRATUM = "stunde_des_tages"

#: The hypotheses this use case can build.
RAIN = "regen"                   # BINARY: it rained in this hour
RAIN_MM = "regen_mm"             # CONTINUOUS: millimetres in this hour
DARKNESS = "dunkelheit"          # BINARY: the sun was down for most of this hour
HOLIDAY = "feiertag"             # BINARY: this hour belongs to a public holiday
SCHOOL = "ferientag"             # BINARY: this hour belongs to a Berlin school holiday

#: Which null each hypothesis must be tested against, and within which stratum.
#: `POSITIONS` exchanges hours inside a week, `UNITS` exchanges whole weeks between the weeks
#: of one station.
NULL_FOR: Mapping[str, tuple[str, str | None]] = {
    RAIN: ("POSITIONS", HOUR_STRATUM),
    RAIN_MM: ("POSITIONS", HOUR_STRATUM),
    HOLIDAY: ("POSITIONS", HOUR_STRATUM),
    DARKNESS: ("UNITS", None),
    SCHOOL: ("UNITS", None),
}

#: Millimetres above which an hour counts as rainy.
RAIN_THRESHOLD = 0.0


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

def _days_and_hours(unit: WeekUnit) -> list[tuple[dt.date, int]]:
    """The (calendar day, clock hour) of every one of the week's 168 positions."""
    return [(unit.date_at(p), HourOfWeek.hour_of(p)) for p in range(HOURS_OF_WEEK)]


def hour_index() -> np.ndarray:
    return np.array([HourOfWeek.hour_of(p) for p in range(HOURS_OF_WEEK)], dtype=np.int64)


def weekday_index() -> np.ndarray:
    return np.array([HourOfWeek.weekday_of(p) for p in range(HOURS_OF_WEEK)], dtype=np.int64)


# --- the features ------------------------------------------------------------------------------

def baseline(unit_ids: Sequence[str]) -> dict[str, Feature]:
    """The baseline covariates: clock hour and weekday.

    Together they are the city-wide daily rhythm and the weekday level. They are *additive*,
    not a free profile over all 168 positions: the interaction of weekday and hour stays
    unexplained, which is where a hypothesis can earn its gain.
    """
    hours, weekdays = hour_index(), weekday_index()
    return {
        HOUR: panel.categorical_feature(unit_ids, lambda _u: hours, levels=24),
        WEEKDAY: panel.categorical_feature(unit_ids, lambda _u: weekdays, levels=7),
    }


def hour_stratum(unit_ids: Sequence[str]) -> dict[str, tuple]:
    """The stratum the POSITIONS null exchanges within: the clock hour."""
    hours = hour_index()
    return {HOUR_STRATUM: panel.stratum(unit_ids, lambda _u: hours)}


def rain_features(units: Mapping[str, WeekUnit], series: dwd.Series,
                  unit_ids: Sequence[str]) -> tuple[dict[str, Feature], list[str]]:
    """(the rain features, the unit ids the weather covers completely).

    A unit whose week has even one hour without a measurement is left out of the returned ids:
    a binary feature cannot say "unknown", and calling an unmeasured hour dry would invent dry
    weather.
    """
    usable = [u for u in unit_ids
              if all((day, hour) in series.values for day, hour in _days_and_hours(units[u]))]
    if not usable:
        return {}, []

    def millimetres(unit_id: str) -> np.ndarray:
        unit = units[unit_id]
        return np.array([series.values[(day, hour)]
                         for day, hour in _days_and_hours(unit)], dtype=np.float64)

    return ({RAIN: panel.binary_feature(usable,
                                        lambda u: (millimetres(u) > RAIN_THRESHOLD).astype(int)),
             RAIN_MM: panel.continuous_feature(usable, millimetres)},
            usable)


def darkness_feature(units: Mapping[str, WeekUnit], unit_ids: Sequence[str]) -> Feature:
    """Whether the sun was down for most of each hour (computed, no source needed)."""
    def values(unit_id: str) -> np.ndarray:
        return np.array([int(solar.is_dark(day, hour))
                         for day, hour in _days_and_hours(units[unit_id])], dtype=np.int64)

    return panel.binary_feature(unit_ids, values)


def holiday_feature(units: Mapping[str, WeekUnit], unit_ids: Sequence[str]) -> Feature:
    """Whether each hour belongs to a Berlin public holiday."""
    def values(unit_id: str) -> np.ndarray:
        return np.array([int(calendar_de.is_public_holiday(day))
                         for day, _hour in _days_and_hours(units[unit_id])], dtype=np.int64)

    return panel.binary_feature(unit_ids, values)


def school_feature(units: Mapping[str, WeekUnit], unit_ids: Sequence[str],
                   holidays: set[dt.date]) -> Feature:
    """Whether each hour belongs to a Berlin school holiday."""
    def values(unit_id: str) -> np.ndarray:
        return np.array([int(day in holidays)
                         for day, _hour in _days_and_hours(units[unit_id])], dtype=np.int64)

    return panel.binary_feature(unit_ids, values)


# --- can the null actually move this feature? --------------------------------------------------

def leverages(dataset_features: Mapping[str, Feature], strata: Mapping[str, tuple],
              names: Sequence[str]) -> list[Leverage]:
    """The leverage of every named hypothesis under the null it is assigned."""
    out = []
    for name in names:
        null, stratum_name = NULL_FOR.get(name, ("POSITIONS", HOUR_STRATUM))
        stratum = strata.get(stratum_name) if stratum_name else None
        out.append(leverage(dataset_features[name], stratum, name, null))
    return out


# --- assembling everything ---------------------------------------------------------------------

def build(cache: Cache, units: Mapping[str, WeekUnit], unit_ids: Sequence[str], *,
          wanted: Sequence[str] = (RAIN, RAIN_MM, DARKNESS, HOLIDAY, SCHOOL)) -> FeatureSet:
    """Every requested hypothesis that the sources allow, on the units they all cover.

    The unit list is fixed first (the weather decides it, because a week with an unmeasured
    hour cannot carry a rain feature), then every feature is built on that one list, so all of
    them have exactly one value array per unit in the same order.

    A hypothesis whose source is unavailable is reported in `dropped` and simply not built; the
    run then tests the others instead of failing.
    """
    out = FeatureSet(unit_ids=tuple(unit_ids))
    ids = list(unit_ids)
    series: dwd.Series | None = None
    wants_rain = RAIN in wanted or RAIN_MM in wanted

    if wants_rain:
        try:
            series = dwd.hourly_precipitation(cache)
        except SourceUnavailable as err:
            out.dropped[RAIN] = f"DWD nicht erreichbar: {err.detail}"
        else:
            covered = [u for u in ids if all((day, hour) in series.values
                                             for day, hour in _days_and_hours(units[u]))]
            if not covered:
                out.dropped[RAIN] = "keine Woche ist lückenlos mit Niederschlag belegt"
                series = None
            else:
                if len(covered) < len(ids):
                    out.notes.append(
                        f"{len(ids) - len(covered)} von {len(ids)} Wochen haben Stunden ohne "
                        "Niederschlagsmessung und entfallen für alle Hypothesen")
                ids = covered

    if series is not None:
        features, _ = rain_features(units, series, ids)
        out.hypotheses.update({name: feature for name, feature in features.items()
                               if name in wanted})
        out.notes.append(f"Niederschlag: {dwd.ATTRIBUTION}")
    if DARKNESS in wanted:
        out.hypotheses[DARKNESS] = darkness_feature(units, ids)
    if HOLIDAY in wanted:
        out.hypotheses[HOLIDAY] = holiday_feature(units, ids)
    if SCHOOL in wanted:
        years = sorted({units[u].monday.year for u in ids}
                       | {units[u].monday.year + 1 for u in ids})
        try:
            holidays = calendar_de.school_holiday_days(years, cache)
        except SourceUnavailable as err:
            out.dropped[SCHOOL] = f"Ferienkalender nicht erreichbar: {err.detail}"
        else:
            out.hypotheses[SCHOOL] = school_feature(units, ids, holidays)
            out.notes.append("Schulferien: OpenHolidays API (openholidaysapi.org), "
                             "amtlicher Ferienkalender der Länder")

    out.covariates = baseline(ids)
    out.strata = hour_stratum(ids)
    out.unit_ids = tuple(ids)
    return out

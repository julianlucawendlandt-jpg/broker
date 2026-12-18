"""The counting stations as the core's units, positions and replicates.

The mapping, and why each part of it is what it is
--------------------------------------------------
| core          | here                            | why                                      |
| ------------- | ------------------------------- | ---------------------------------------- |
| unit          | station x calendar week         | one week is one readout of one station   |
| position      | hour of the week, 0 .. 167      | keeps the daily rhythm and the weekday   |
| group         | the station                     | held-out evidence = held-out stations    |
| count y       | bicycles counted in that hour   | the thing the sensor produces            |
| replicate     | see below                       | depends on the design                    |

The core conditions on each unit's total and asks *where* within the unit the counts fall. For
a counting station that is exactly the right question: the overall level of cycling at a
location (its volume, the season, the weather of the whole week) divides out, and what is tested
is the **shape of the weekly profile**. Stations with very different volumes become directly
comparable, which is why a quiet side street and Jannowitzbrücke can be pooled at all.

Two designs, because one dataset cannot answer both questions
-------------------------------------------------------------
A feature in the core belongs to a *unit* and is the same in every replicate. Weather is not:
the rain in week 20 of 2023 is not the rain in week 20 of 2024. That forces a choice, and this
module offers both halves of it:

- `WEATHER` -- unit = station x **dated** week, one independent replicate (the station's total),
  evidence from **held-out stations** (`evidence = GROUPS`). Weather and holidays are genuine
  properties of the unit. This is the design the hypotheses are tested in.
- `YEARS` -- unit = station x **week number**, one independent replicate **per year**, evidence
  held out across replicates. The same calendar week of different years really is an
  independent repetition of the same measurement, so this design measures the two numbers the
  campaign plan needs: the dispersion between repetitions (beta) and the finest hour grid the
  data support. It carries no weather hypothesis, by construction.

Counts that are not there
-------------------------
A sensor outage is not a quiet hour. A week is used only if **every** one of its 168 hours is
present for every direction the station counts; incomplete weeks are dropped and counted in the
build report, never filled with zeros. That is also the reason the data feedback asks for an
outage flag in the published file.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np

from berlinlib import numbers_de, panel
from berlinlib.cache import Cache
from berlinlib.errors import DataProblem
from berlinlib.timeaxis import HOURS_OF_WEEK, HourOfWeek, week_id
from core.types import ReplicatedCounts

from . import sources
from .sources import MISSING, Station

#: The two designs this module can build.
WEATHER = "WEATHER"
YEARS = "YEARS"
DESIGNS = (WEATHER, YEARS)

#: How the travel directions are represented.
TOTAL = "total"                  # one replicate: both directions summed
PSEUDO = "pseudo"                # additionally both directions as PSEUDO replicates
DIRECTION_MODES = (TOTAL, PSEUDO)

TOTAL_REPLICATE = "gesamt"


@dataclass(frozen=True)
class WeekUnit:
    """One unit of the weather design: a station in a dated calendar week."""
    station_id: str
    monday: dt.date

    @property
    def id(self) -> str:
        return f"{self.station_id}/{week_id(self.monday)}"

    @property
    def week(self) -> str:
        return week_id(self.monday)

    def date_at(self, position: int) -> dt.date:
        """The calendar day of a position of the week (Monday is position 0 .. 23)."""
        return self.monday + dt.timedelta(days=HourOfWeek.weekday_of(position))

    def hour_at(self, position: int) -> int:
        return HourOfWeek.hour_of(position)


@dataclass
class BuildReport:
    """What the build read, kept and dropped -- printed with every run."""
    design: str
    years: tuple
    stations_offered: int = 0
    stations_used: int = 0
    stations_dropped: tuple = ()
    hours_read: int = 0
    duplicate_hours: int = 0
    weeks_seen: int = 0
    weeks_complete: int = 0
    weeks_used: int = 0
    units: int = 0
    account: panel.PanelAccount = field(default_factory=panel.PanelAccount)
    notes: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"design": self.design, "years": list(self.years),
                "stations_offered": self.stations_offered, "stations_used": self.stations_used,
                "stations_dropped": list(self.stations_dropped),
                "hours_read": self.hours_read, "duplicate_hours": self.duplicate_hours,
                "weeks_seen": self.weeks_seen, "weeks_complete": self.weeks_complete,
                "weeks_used": self.weeks_used, "units": self.units,
                "counts": self.account.as_dict(), "notes": list(self.notes)}

    def summary(self) -> str:
        share = (100.0 * self.weeks_complete / self.weeks_seen) if self.weeks_seen else 0.0
        counted = numbers_de.thousands(self.account.assigned)
        return (f"{self.design}: {self.units} Einheiten aus {self.stations_used} Zählstellen, "
                f"{self.weeks_complete} von {self.weeks_seen} Wochen vollständig "
                f"({share:.1f} %), {counted} Fahrräder gezählt")


@dataclass(frozen=True)
class WeeklyPanel:
    """A built panel with everything needed to attach features to it."""
    panel: panel.CountPanel
    units: Mapping[str, WeekUnit]        # unit id -> unit, for the weather design
    weeks: Mapping[str, int]             # unit id -> ISO week number, for the year design
    stations: Mapping[str, Station]
    report: BuildReport

    @property
    def unit_ids(self) -> tuple[str, ...]:
        return self.panel.unit_ids

    def build(self, **features: object) -> ReplicatedCounts:
        return self.panel.build(**features)        # type: ignore[arg-type]


# --- reading the weeks ----------------------------------------------------------------------

@dataclass(frozen=True)
class WeekProfiles:
    """One station-week: a 168-array per counted direction, MISSING where no count arrived."""
    station_id: str
    monday: dt.date
    per_direction: Mapping[str, np.ndarray]

    @property
    def complete(self) -> bool:
        return all(not (values == MISSING).any() for values in self.per_direction.values())

    def total(self) -> np.ndarray:
        """The station's total per hour (only meaningful for a complete week)."""
        stacked = np.stack([np.maximum(v, 0) for v in self.per_direction.values()])
        return stacked.sum(axis=0).astype(np.int64)


def _monday(date: dt.date) -> dt.date:
    return date - dt.timedelta(days=date.weekday())


def read_weeks(cache: Cache, station: Station, years: Sequence[int],
               report: BuildReport) -> list[WeekProfiles]:
    """Every calendar week of `station` whose ISO week falls in `years`, complete or not.

    Hours of the adjacent years are read as well, because the first and last week of a year
    reach into them; only weeks whose ISO year is wanted are returned.
    """
    wanted = set(years)
    margin = sorted(wanted | {y - 1 for y in wanted} | {y + 1 for y in wanted})
    buckets: dict[dt.date, dict[str, np.ndarray]] = {}
    for hour in sources.hourly_counts(cache, station, years=margin):
        report.hours_read += 1
        monday = _monday(hour.moment.date())
        position = HourOfWeek.index(hour.moment)
        week = buckets.get(monday)
        if week is None:
            week = {d: np.full(HOURS_OF_WEEK, MISSING, dtype=np.int64)
                    for d in station.directions}
            buckets[monday] = week
        for direction, value in hour.per_direction.items():
            if week[direction][position] != MISSING:
                report.duplicate_hours += 1
                continue                       # the repeated hour of the autumn clock change
            week[direction][position] = value
    return [WeekProfiles(station_id=station.segment_id, monday=monday, per_direction=values)
            for monday, values in sorted(buckets.items())
            if week_id(monday)[:4] in {str(y) for y in wanted}]


# --- building the designs -------------------------------------------------------------------

def _select_stations(registry: Mapping[str, Station], station_ids: Iterable[str] | None,
                     directions: str, report: BuildReport) -> dict[str, Station]:
    chosen = dict(registry) if station_ids is None else {
        s: registry[s] for s in station_ids if s in registry}
    unknown = sorted(set(station_ids or ()) - set(registry))
    if unknown:
        raise DataProblem([f"unknown counting station {s!r}" for s in unknown])
    report.stations_offered = len(chosen)
    if directions == PSEUDO:
        dropped = tuple(sorted(s for s, st in chosen.items() if not st.bidirectional))
        if dropped:
            report.stations_dropped = dropped
            report.notes.append(
                f"{len(dropped)} Zählstellen zählen nur eine Fahrtrichtung und entfallen, weil "
                "die Richtungen als Teilmessungen (PSEUDO) geführt werden")
        chosen = {s: st for s, st in chosen.items() if st.bidirectional}
    report.stations_used = len(chosen)
    if not chosen:
        raise DataProblem(["no counting station is left after the selection"])
    return chosen


def _replicates(design: str, years: Sequence[int], directions: str) -> tuple:
    if design == YEARS:
        return panel.independent(str(y) for y in years)
    reps = panel.independent([TOTAL_REPLICATE])
    if directions == PSEUDO:
        reps += panel.pseudo((f"richtung_{d}" for d in sources.DIRECTIONS),
                             parent=TOTAL_REPLICATE)
    return reps


def build_panel(cache: Cache, *, design: str = WEATHER, years: Sequence[int] = (2024,),
                station_ids: Iterable[str] | None = None, directions: str = TOTAL,
                min_total: int = 1) -> WeeklyPanel:
    """The panel of one design.

    `years` are ISO years; `station_ids` selects stations (default: all); `directions` is
    `TOTAL` or `PSEUDO`; `min_total` is the fewest bicycles a unit must have.
    """
    if design not in DESIGNS:
        raise DataProblem([f"design {design!r} not in {DESIGNS}"])
    if directions not in DIRECTION_MODES:
        raise DataProblem([f"directions {directions!r} not in {DIRECTION_MODES}"])
    years = tuple(sorted({int(y) for y in years}))
    if design == YEARS and len(years) < 2:
        raise DataProblem([("the YEARS design needs at least two years, so that the "
                            "same calendar week is measured twice")])
    report = BuildReport(design=design, years=years)
    registry = sources.stations(cache)
    chosen = _select_stations(registry, station_ids, directions, report)
    board = panel.CountPanel(length=HOURS_OF_WEEK,
                             replicates=_replicates(design, years, directions))

    units: dict[str, WeekUnit] = {}
    weeks: dict[str, int] = {}
    for station in chosen.values():
        for week in read_weeks(cache, station, years, report):
            report.weeks_seen += 1
            if not week.complete:
                continue
            report.weeks_complete += 1
            if design == WEATHER:
                _add_weather_week(board, station, week, directions, units)
            else:
                _add_year_week(board, station, week, weeks)

    keep = (board.complete_units(min_total) if design == YEARS
            else board.filled_units(min_total))
    board = board.keep(keep)
    report.weeks_used = len(keep)
    report.units = len(keep)
    report.account = board.account
    units = {u: units[u] for u in board.unit_ids if u in units}
    weeks = {u: weeks[u] for u in board.unit_ids if u in weeks}
    if design == YEARS:
        report.notes.append(
            "Einheiten sind Zählstelle x Kalenderwochennummer; jede Einheit muss in jedem Jahr "
            "eine vollständige Woche haben, sonst entfällt sie")
    return WeeklyPanel(panel=board, units=units, weeks=weeks, stations=chosen, report=report)


def _add_weather_week(board: panel.CountPanel, station: Station, week: WeekProfiles,
                      directions: str, units: dict[str, WeekUnit]) -> None:
    unit = WeekUnit(station_id=station.segment_id, monday=week.monday)
    board.declare(unit.id, station.segment_id)
    units[unit.id] = unit
    board.add_profile(unit.id, TOTAL_REPLICATE, week.total())
    if directions == PSEUDO:
        for direction in sources.DIRECTIONS:
            values = week.per_direction.get(direction)
            board.add_profile(unit.id, f"richtung_{direction}",
                              np.zeros(HOURS_OF_WEEK, dtype=np.int64) if values is None
                              else np.maximum(values, 0))


def _add_year_week(board: panel.CountPanel, station: Station, week: WeekProfiles,
                   weeks: dict[str, int]) -> None:
    year, number = week.monday.isocalendar().year, week.monday.isocalendar().week
    unit_id = f"{station.segment_id}/W{number:02d}"
    board.declare(unit_id, station.segment_id)
    weeks[unit_id] = number
    board.add_profile(unit_id, str(year), week.total())

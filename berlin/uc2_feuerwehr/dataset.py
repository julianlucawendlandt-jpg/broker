"""Part A: the fire brigade's missions as a replicated counting panel on the day of the year.

The positional axis is the calendar day: 365 positions, 29 February dropped, so a position
means the same date in every year (`berlinlib.timeaxis.DayOfYear`). A count is one mission.

Two designs, for the same reason as in use case 1
-------------------------------------------------
A feature in the core belongs to a *unit* and is the same in every replicate of it. A hypothesis
about a particular day -- it was 31 degrees, it was New Year's Eve, it was a public holiday --
therefore only exists if the unit names one year. Hence:

* `SEASON`: a unit is *district x year x kind of mission*, with one independent replicate. The
  evidence is held out **across districts** (`evidence=GROUPS`): does the effect found in nine
  districts predict where the missions fell in the three the fit never saw.
* `YEARS`: a unit is *district x kind of mission* and every year is a replicate of it. No
  calendar feature can be attached (the years differ), but repetitions of the same position are
  what the dispersion between replicates and the resolution of the axis are measured from --
  the numbers part A's forecast needs.

Nothing is filled in. A district-year is used as it is published; a day with no mission is a
zero, which is a measurement, not a gap -- unlike use case 1, where an unmeasured hour had to
be dropped, the brigade's data cover every day.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from berlinlib import numbers_de, panel
from berlinlib.cache import Cache
from berlinlib.errors import DataProblem
from berlinlib.timeaxis import DAYS_OF_YEAR, DayOfYear
from core.types import ReplicatedCounts

from . import sources

#: The two designs, and the replicate the SEASON design counts into.
SEASON = "SEASON"
YEARS = "YEARS"
DESIGNS = (SEASON, YEARS)
TOTAL_REPLICATE = "gesamt"


def year_replicate(year: int) -> str:
    return f"jahr_{year}"


@dataclass(frozen=True)
class DayUnit:
    """One district, one year and one kind of mission: a 365-day profile of the demand."""
    district: str
    year: int
    kind: str

    @property
    def id(self) -> str:
        return f"{self.district}/{self.year}/{self.kind}"

    def date_at(self, position: int):
        """The calendar date at `position` of this unit's year."""
        return DayOfYear.date_of(self.year, position)

    @property
    def label(self) -> str:
        return f"{self.district}, {self.year}, {self.kind}"


@dataclass
class BuildReport:
    """What was read and what was left out, in numbers a report can print."""
    design: str
    years: tuple
    kinds: tuple
    rows_read: int = 0
    counted: int = 0
    leap_day: int = 0
    other_kind: int = 0
    unknown_kind: int = 0
    unknown_district: int = 0
    other_year: int = 0
    no_date: int = 0
    districts_used: int = 0
    units: int = 0
    account: panel.PanelAccount = field(default_factory=panel.PanelAccount)
    notes: list = field(default_factory=list)

    def add(self, year: sources.MissionYear) -> None:
        self.rows_read += year.rows
        self.counted += year.counted
        self.leap_day += year.leap_day
        self.other_kind += year.other_kind
        self.unknown_kind += year.unknown_kind
        self.unknown_district += year.unknown_district
        self.other_year += year.other_year
        self.no_date += year.no_date

    def as_dict(self) -> dict:
        return {"entwurf": self.design, "jahre": list(self.years), "einsatzarten":
                list(self.kinds), "zeilen_gelesen": self.rows_read, "gezaehlt": self.counted,
                "schalttag_verworfen": self.leap_day,
                "andere_einsatzart": self.other_kind,
                "unbekannte_einsatzart": self.unknown_kind,
                "unbekannter_bezirk": self.unknown_district, "anderes_jahr": self.other_year,
                "ohne_datum": self.no_date, "bezirke": self.districts_used,
                "einheiten": self.units, "zuordnung": self.account.as_dict(),
                "hinweise": list(self.notes)}

    def summary(self) -> str:
        counted = numbers_de.thousands(self.counted)
        return (f"{self.design}: {self.units} Einheiten aus {self.districts_used} Bezirken, "
                f"{counted} Einsätze gezählt, {self.leap_day} am 29. Februar verworfen")


@dataclass(frozen=True)
class DailyPanel:
    """The panel of one design, with the units it was built from."""
    panel: panel.CountPanel
    units: Mapping[str, DayUnit]          # unit id -> unit (SEASON only; YEARS has no year)
    report: BuildReport

    @property
    def unit_ids(self) -> tuple[str, ...]:
        return self.panel.unit_ids

    def build(self, **features: object) -> ReplicatedCounts:
        """The core dataset: `covariates=`, `hypotheses=`, `strata=`, `provenance=`."""
        return self.panel.build(**features)             # type: ignore[arg-type]


def _replicates(design: str, years: Sequence[int]) -> tuple:
    if design == SEASON:
        return panel.independent([TOTAL_REPLICATE])
    return panel.independent([year_replicate(y) for y in years])


def build_panel(cache: Cache, *, design: str = SEASON, years: Sequence[int] = (2024,),
                kinds: Sequence[str] = sources.DEFAULT_KINDS,
                districts: Iterable[str] | None = None,
                min_total: int = 100) -> DailyPanel:
    """The panel of one design.

    `years` are calendar years, `kinds` the kinds of mission (see `sources.KINDS`),
    `districts` selects districts (default: all twelve), `min_total` is the fewest missions a
    unit must hold.
    """
    if design not in DESIGNS:
        raise DataProblem([f"design {design!r} not in {DESIGNS}"])
    years = tuple(sorted({int(y) for y in years}))
    if not years:
        raise DataProblem(["no year given"])
    if design == YEARS and len(years) < 2:
        raise DataProblem([("the YEARS design needs at least two years, so that the same day "
                            "of the year is counted more than once")])
    kinds = tuple(dict.fromkeys(kinds))
    chosen = _select_districts(districts)
    report = BuildReport(design=design, years=years, kinds=kinds)
    board = panel.CountPanel(length=DAYS_OF_YEAR, replicates=_replicates(design, years))

    units: dict[str, DayUnit] = {}
    for year in years:
        read = sources.mission_days(cache, year, kinds=kinds)
        report.add(read)
        for district in chosen:
            for kind in kinds:
                profile = read.profile(district, kind)
                if design == SEASON:
                    unit = DayUnit(district=district, year=year, kind=kind)
                    board.declare(unit.id, district)
                    units[unit.id] = unit
                    board.add_profile(unit.id, TOTAL_REPLICATE, profile)
                else:
                    unit_id = f"{district}/{kind}"
                    board.declare(unit_id, district)
                    board.add_profile(unit_id, year_replicate(year), profile)

    keep = (board.complete_units(min_total) if design == YEARS
            else board.filled_units(min_total))
    board = board.keep(keep)
    report.units = len(keep)
    report.districts_used = len({board.group_of(u) for u in board.unit_ids})
    report.account = board.account
    units = {u: units[u] for u in board.unit_ids if u in units}
    if design == YEARS:
        report.notes.append(
            "Einheiten sind Bezirk x Einsatzart; jedes Jahr ist eine Wiederholung derselben "
            "365 Kalendertage, deshalb trägt keine Einheit ein Kalendermerkmal")
    else:
        report.notes.append(
            "Einheiten sind Bezirk x Jahr x Einsatzart; die Folds halten ganze Bezirke zurück")
    if report.leap_day:
        report.notes.append(
            f"{report.leap_day} Einsätze am 29. Februar sind nicht Teil der Achse, damit jedes "
            "Jahr dieselben 365 Positionen hat")
    return DailyPanel(panel=board, units=units, report=report)


def _select_districts(districts: Iterable[str] | None) -> tuple[str, ...]:
    if districts is None:
        return sources.DISTRICTS
    chosen = tuple(dict.fromkeys(districts))
    unknown = [d for d in chosen if d not in sources.DISTRICTS]
    if unknown:
        raise DataProblem([f"unknown district {d!r}" for d in unknown])
    if not chosen:
        raise DataProblem(["no district left to read"])
    return chosen

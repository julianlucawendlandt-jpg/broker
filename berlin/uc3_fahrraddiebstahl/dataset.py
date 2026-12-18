"""Part of use case 3: the thefts as a replicated counting panel on the clock hour.

The positional axis is the hour of the day, 0 … 23. A count is one reported theft, placed at
the **middle of its period**: for a period of at most two hours that is at most one hour away
from the truth, which is the whole reason `--max-hours` exists.

Two designs, for the same reason as in use cases 1 and 2
-------------------------------------------------------
A feature in the core belongs to a *unit*. Darkness at 07:00 is a property of a month -- in
December that hour is dark, in June it is not -- so a unit has to name a month:

* `MONTHS`: a unit is *district x calendar month*, one independent replicate, grouped by
  district (`evidence = GROUPS`). The held-out evidence is held-out districts.
* `YEARS`: a unit is *district x month number* and each year is a replicate of it. The two
  published years are then two measurements of the same twelve profiles, which is where the
  dispersion between repetitions and the resolution of the hour axis come from.

What is deliberately *not* done
-------------------------------
A theft with a wide period is not spread over its hours, and no hour is imputed for it. Either a
record pins the hour down well enough to be counted (`max_hours`) or it is counted as "too
vague" and reported as such. Spreading would manufacture exactly the night-time profile the
analysis is supposed to test.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from berlinlib import lor, numbers_de, panel
from berlinlib.cache import Cache
from berlinlib.errors import DataProblem
from berlinlib.timeaxis import HOURS_OF_DAY
from core.types import ReplicatedCounts

from . import sources

MONTHS = "MONTHS"
YEARS = "YEARS"
DESIGNS = (MONTHS, YEARS)
TOTAL_REPLICATE = "gesamt"

#: How sharply a record has to pin the hour down to be counted, in hours of period width.
MAX_HOURS = 2

#: How many days at the end of the file are left out, because a theft reported today may have
#: happened a week ago: the most recent days are still filling up.
CUTOFF_DAYS = 14


def year_replicate(year: int) -> str:
    return f"jahr_{year}"


@dataclass(frozen=True)
class MonthUnit:
    """One district in one calendar month: a 24-hour profile of reported thefts."""
    district: str
    year: int
    month: int

    @property
    def id(self) -> str:
        return f"{self.district}/{self.year}-{self.month:02d}"

    @property
    def label(self) -> str:
        return f"{self.district}, {self.month:02d}/{self.year}"

    def days(self) -> list[dt.date]:
        """Every calendar day of this month."""
        first = dt.date(self.year, self.month, 1)
        last = dt.date(self.year + (self.month == 12), self.month % 12 + 1, 1)
        return [first + dt.timedelta(days=offset) for offset in range((last - first).days)]

    def middle_day(self) -> dt.date:
        days = self.days()
        return days[len(days) // 2]


@dataclass
class BuildReport:
    """What was counted and what was left out, in numbers a report can print."""
    design: str
    max_hours: int
    cutoff_days: int
    thefts_read: int = 0
    counted: int = 0
    too_vague: int = 0
    too_recent: int = 0
    other_year: int = 0
    other_district: int = 0
    districts_used: int = 0
    units: int = 0
    cutoff: dt.date | None = None
    account: panel.PanelAccount = field(default_factory=panel.PanelAccount)
    notes: list = field(default_factory=list)

    @property
    def balanced(self) -> bool:
        return self.thefts_read == (self.counted + self.too_vague + self.too_recent
                                    + self.other_year + self.other_district)

    @property
    def sharp_share(self) -> float:
        """The share of thefts whose period is narrow enough to be counted."""
        return self.counted / self.thefts_read if self.thefts_read else 0.0

    def as_dict(self) -> dict:
        return {"entwurf": self.design, "max_stunden": self.max_hours,
                "karenztage": self.cutoff_days,
                "stichtag": self.cutoff.isoformat() if self.cutoff else None,
                "diebstaehle_gelesen": self.thefts_read, "gezaehlt": self.counted,
                "zu_unscharf": self.too_vague, "zu_frisch": self.too_recent,
                "anderes_jahr": self.other_year, "anderer_bezirk": self.other_district,
                "anteil_scharf": self.sharp_share, "bezirke": self.districts_used,
                "einheiten": self.units, "zuordnung": self.account.as_dict(),
                "hinweise": list(self.notes)}

    def summary(self) -> str:
        counted = numbers_de.thousands(self.counted)
        vague = numbers_de.thousands(self.too_vague)
        return (f"{self.design}: {self.units} Einheiten aus {self.districts_used} Bezirken, "
                f"{counted} Diebstähle mit Tatzeit bis {self.max_hours} h genau "
                f"({self.sharp_share:.1%}), {vague} zu unscharf")


@dataclass(frozen=True)
class HourPanel:
    """The panel of one design, with the units it was built from."""
    panel: panel.CountPanel
    units: Mapping[str, MonthUnit]        # unit id -> unit (MONTHS only; YEARS has no year)
    report: BuildReport

    @property
    def unit_ids(self) -> tuple[str, ...]:
        return self.panel.unit_ids

    def build(self, **features: object) -> ReplicatedCounts:
        """The core dataset: `covariates=`, `hypotheses=`, `strata=`, `provenance=`."""
        return self.panel.build(**features)             # type: ignore[arg-type]


def _replicates(design: str, years: Sequence[int]) -> tuple:
    if design == MONTHS:
        return panel.independent([TOTAL_REPLICATE])
    return panel.independent([year_replicate(y) for y in years])


def build_panel(cache: Cache, *, design: str = MONTHS, years: Sequence[int] | None = None,
                max_hours: int = MAX_HOURS, cutoff_days: int = CUTOFF_DAYS,
                districts: Iterable[str] | None = None, min_total: int = 1,
                reading: sources.Reading | None = None) -> HourPanel:
    """The panel of one design.

    `years` selects calendar years (default: every year in the file); `max_hours` is the widest
    period a record may have to be counted; `cutoff_days` drops the most recent days, whose
    thefts are still being reported; `districts` selects districts; `min_total` is the fewest
    thefts a unit must hold. `reading` reuses an already-read file.
    """
    if design not in DESIGNS:
        raise DataProblem([f"design {design!r} not in {DESIGNS}"])
    if max_hours < 0:
        raise DataProblem([f"max_hours {max_hours} is negative"])
    read = reading if reading is not None else sources.thefts(cache)
    chosen = _select_districts(districts)
    cutoff = _cutoff(read, cutoff_days)
    years = _select_years(read, years, max_hours, cutoff)
    if design == YEARS and len(years) < 2:
        raise DataProblem([("the YEARS design needs at least two years, so that the same hour "
                            "of the same month is counted twice")])
    report = BuildReport(design=design, max_hours=max_hours, cutoff_days=cutoff_days,
                         cutoff=cutoff)
    board = panel.CountPanel(length=HOURS_OF_DAY, replicates=_replicates(design, years))

    units: dict[str, MonthUnit] = {}
    for theft in read.thefts:
        report.thefts_read += 1
        if theft.hours > max_hours:
            report.too_vague += 1
            continue
        if cutoff is not None and theft.end.date() > cutoff:
            report.too_recent += 1
            continue
        moment = theft.midpoint
        district = theft.district
        if moment.year not in years:
            report.other_year += 1
            continue
        if district not in chosen:
            report.other_district += 1
            continue
        if design == MONTHS:
            unit = MonthUnit(district=district, year=moment.year, month=moment.month)
            board.declare(unit.id, district)
            units[unit.id] = unit
            board.add(unit.id, TOTAL_REPLICATE, moment.hour)
        else:
            unit_id = f"{district}/M{moment.month:02d}"
            board.declare(unit_id, district)
            board.add(unit_id, year_replicate(moment.year), moment.hour)
        report.counted += 1

    keep = (board.complete_units(min_total) if design == YEARS
            else board.filled_units(min_total))
    board = board.keep(keep)
    report.units = len(keep)
    report.districts_used = len({board.group_of(u) for u in board.unit_ids})
    report.account = board.account
    units = {u: units[u] for u in board.unit_ids if u in units}
    report.notes.append(
        f"Gezählt werden nur Diebstähle, deren Tatzeitraum höchstens {max_hours} Stunden breit "
        f"ist ({report.sharp_share:.1%} der Fälle); die übrigen werden gezählt und verworfen, "
        "nicht über ihren Zeitraum verteilt")
    if cutoff is not None:
        report.notes.append(
            f"Taten nach dem {cutoff.isoformat()} bleiben außen vor: die Datei ist tagesaktuell, "
            f"die letzten {cutoff_days} Tage füllen sich noch")
    if design == YEARS:
        report.notes.append(
            "Einheiten sind Bezirk x Monatsnummer; jedes Jahr ist eine Wiederholung desselben "
            "Monats, deshalb trägt keine Einheit ein Kalendermerkmal")
    return HourPanel(panel=board, units=units, report=report)


def _cutoff(read: sources.Reading, cutoff_days: int) -> dt.date | None:
    """The last day still counted, or None if nothing is cut off."""
    if cutoff_days <= 0 or read.reported_until is None:
        return None
    return read.reported_until - dt.timedelta(days=cutoff_days)


def _select_years(read: sources.Reading, years: Sequence[int] | None, max_hours: int,
                  cutoff: dt.date | None) -> tuple[int, ...]:
    """The years to build, defaulting to every year the file has usable thefts in."""
    if years is not None:
        chosen = tuple(sorted({int(y) for y in years}))
        if not chosen:
            raise DataProblem(["no year given"])
        return chosen
    found = {t.midpoint.year for t in read.thefts
             if t.hours <= max_hours and (cutoff is None or t.end.date() <= cutoff)}
    if not found:
        raise DataProblem([f"no theft with a period of at most {max_hours} h in the file"])
    return tuple(sorted(found))


def _select_districts(districts: Iterable[str] | None) -> tuple[str, ...]:
    if districts is None:
        return lor.NAMES
    chosen = tuple(dict.fromkeys(districts))
    unknown = [d for d in chosen if d not in lor.NAMES]
    if unknown:
        raise DataProblem([f"unknown district {d!r}" for d in unknown])
    if not chosen:
        raise DataProblem(["no district left to read"])
    return chosen

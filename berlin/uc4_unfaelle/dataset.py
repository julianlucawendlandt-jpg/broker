"""Part of use case 4: the accidents as a replicated counting panel on the clock hour.

The positional axis is the hour of the day, 0 … 23 -- the finest the Unfallatlas allows, since it
records no day of the month (`sources`). A count is one accident with personal injury.

Two designs, for the same reason as in the other use cases
---------------------------------------------------------
A feature in the core belongs to a *unit*, and darkness at 17:00 is a property of a month:

* `MONATE`: a unit is *district x calendar month*, one independent replicate, grouped by district
  (`evidence = GROUPS`). The held-out evidence is held-out districts.
* `JAHRE`: a unit is *district x month number* and each published year is a replicate of it. Eight
  years of the same twelve districts are then eight measurements of the same profiles, which is
  where the dispersion between repetitions and the resolution of the hour axis come from.

The group of accidents counted, and the one it is counted against
-----------------------------------------------------------------
`outcome` picks the accidents that are counted (`sources.GROUPS`): those with a bicycle, with a
pedestrian, with a motorbike, or the severe ones. Every accident that is *not* in that group forms
the comparison group, and its hour profile goes into the panel as well -- not as counts, but as the
exposure covariate `vergleichsprofil` (`features`). The question a verdict then answers is: does
darkness predict where in the day *these* accidents fall, beyond where all the others fall?

With `outcome = alle` there is no comparison group, the exposure covariate is absent, and the
analysis asks the plainer question about all accidents at once.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np

from berlinlib import lor, numbers_de, panel
from berlinlib.errors import DataProblem
from berlinlib.timeaxis import HOURS_OF_DAY
from core.types import ReplicatedCounts

from . import sources

MONATE = "MONATE"
JAHRE = "JAHRE"
DESIGNS = (MONATE, JAHRE)
TOTAL_REPLICATE = "gesamt"

#: The fewest accidents a unit must hold to be worth an hour profile.
MIN_TOTAL = 20


def year_replicate(year: int) -> str:
    return f"jahr_{year}"


@dataclass(frozen=True)
class MonthUnit:
    """One district in one calendar month: a 24-hour profile of accidents."""
    district: str
    year: int
    month: int

    @property
    def id(self) -> str:
        return f"{self.district}/{self.year}-{self.month:02d}"

    @property
    def label(self) -> str:
        return f"{self.district}, {self.month:02d}/{self.year}"


@dataclass
class BuildReport:
    """What was counted, what it was counted against, and what was left out."""
    design: str
    outcome: str
    years: tuple = ()
    min_total: int = MIN_TOTAL
    accidents_read: int = 0
    counted: int = 0
    comparison: int = 0
    other_year: int = 0
    other_district: int = 0
    dropped_units: int = 0
    units: int = 0
    districts_used: int = 0
    account: panel.PanelAccount = field(default_factory=panel.PanelAccount)
    notes: list = field(default_factory=list)

    @property
    def balanced(self) -> bool:
        return self.accidents_read == (self.counted + self.comparison + self.other_year
                                       + self.other_district)

    @property
    def share(self) -> float:
        """The share of the read accidents that belong to the counted group."""
        total = self.counted + self.comparison
        return self.counted / total if total else 0.0

    def as_dict(self) -> dict:
        return {"entwurf": self.design, "gruppe": self.outcome, "jahre": list(self.years),
                "min_gesamt": self.min_total, "unfaelle_gelesen": self.accidents_read,
                "gezaehlt": self.counted, "vergleichsgruppe": self.comparison,
                "anteil_gruppe": self.share, "anderes_jahr": self.other_year,
                "anderer_bezirk": self.other_district,
                "einheiten_zu_klein": self.dropped_units, "einheiten": self.units,
                "bezirke": self.districts_used, "zuordnung": self.account.as_dict(),
                "hinweise": list(self.notes)}

    def summary(self) -> str:
        label = sources.GROUPS[self.outcome][0]
        against = ("" if self.outcome == sources.WHOLE else
                   f", verglichen mit {numbers_de.thousands(self.comparison)} übrigen")
        return (f"{self.design} {'/'.join(str(y) for y in self.years)}: {self.units} Einheiten "
                f"aus {self.districts_used} Bezirken, {numbers_de.thousands(self.counted)} "
                f"{label} ({self.share:.1%}){against}")


@dataclass(frozen=True)
class HourPanel:
    """The panel of one design, with everything the features are built from."""
    panel: panel.CountPanel
    units: Mapping[str, MonthUnit]
    comparison: Mapping[str, np.ndarray]
    recorded_darkness: Mapping[tuple, float]
    report: BuildReport

    @property
    def unit_ids(self) -> tuple[str, ...]:
        return self.panel.unit_ids

    def build(self, **features: object) -> ReplicatedCounts:
        """The core dataset: `covariates=`, `hypotheses=`, `strata=`, `provenance=`."""
        return self.panel.build(**features)             # type: ignore[arg-type]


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


def recorded_darkness(accidents: Sequence[sources.Accident]) -> dict[tuple, float]:
    """Per (month, hour): the share of accidents the police recorded as darkness.

    Pooled over all twelve districts, because that is where the numbers are large enough for a
    share, and because the field describes the sky, which does not stop at a district border.
    """
    dark: dict[tuple, int] = {}
    total: dict[tuple, int] = {}
    for accident in accidents:
        key = (accident.month, accident.hour)
        total[key] = total.get(key, 0) + 1
        dark[key] = dark.get(key, 0) + int(accident.dark)
    return {key: dark[key] / count for key, count in total.items() if count}


def build_panel(read: sources.Reading, *, design: str = MONATE, outcome: str = sources.DEFAULT_GROUP,
                years: Sequence[int] | None = None, districts: Iterable[str] | None = None,
                min_total: int = MIN_TOTAL) -> HourPanel:
    """The panel of one design and one group of accidents.

    `years` selects published years (default: every year in `read`), `districts` selects
    districts, `min_total` is the fewest accidents a unit must hold.
    """
    if design not in DESIGNS:
        raise DataProblem([f"design {design!r} not in {DESIGNS}"])
    if outcome not in sources.GROUPS:
        raise DataProblem([f"group {outcome!r} not in {tuple(sources.GROUPS)}"])
    chosen_years = tuple(sorted({int(y) for y in (years if years is not None else read.years)}))
    if not chosen_years:
        raise DataProblem(["no year to build from"])
    if design == JAHRE and len(chosen_years) < 2:
        raise DataProblem([("the JAHRE design needs at least two published years, so that the "
                            "same month of the same district is counted twice")])
    chosen = _select_districts(districts)
    inside, outside = sources.counts_of(read, outcome)

    report = BuildReport(design=design, outcome=outcome, years=chosen_years, min_total=min_total)
    board = panel.CountPanel(length=HOURS_OF_DAY, replicates=(
        panel.independent([TOTAL_REPLICATE]) if design == MONATE
        else panel.independent([year_replicate(y) for y in chosen_years])))
    units: dict[str, MonthUnit] = {}
    comparison: dict[str, np.ndarray] = {}

    def unit_of(accident: sources.Accident) -> tuple[str, str]:
        """(unit id, replicate id) of one accident in this design."""
        if design == MONATE:
            unit = MonthUnit(district=accident.district, year=accident.year,
                             month=accident.month)
            units[unit.id] = unit
            return unit.id, TOTAL_REPLICATE
        return f"{accident.district}/M{accident.month:02d}", year_replicate(accident.year)

    for accident in inside:
        report.accidents_read += 1
        if accident.year not in chosen_years:
            report.other_year += 1
            continue
        if accident.district not in chosen:
            report.other_district += 1
            continue
        unit_id, replicate = unit_of(accident)
        board.declare(unit_id, accident.district)
        board.add(unit_id, replicate, accident.hour)
        report.counted += 1

    for accident in outside:
        report.accidents_read += 1
        if accident.year not in chosen_years:
            report.other_year += 1
            continue
        if accident.district not in chosen:
            report.other_district += 1
            continue
        unit_id, _replicate = unit_of(accident)
        profile = comparison.setdefault(unit_id, np.zeros(HOURS_OF_DAY, dtype=np.int64))
        profile[accident.hour] += 1
        report.comparison += 1

    keep = (board.complete_units(min_total) if design == JAHRE
            else board.filled_units(min_total))
    report.dropped_units = len(board.unit_ids) - len(keep)
    board = board.keep(keep)
    report.units = len(keep)
    report.districts_used = len({board.group_of(u) for u in board.unit_ids})
    report.account = board.account
    units = {u: units[u] for u in board.unit_ids if u in units}
    comparison = {u: comparison.get(u, np.zeros(HOURS_OF_DAY, dtype=np.int64))
                  for u in board.unit_ids}
    report.notes.append(
        "Der Unfallatlas enthält keinen Tag des Monats; Dunkelheit wird deshalb als Mittel über "
        "die Tage des Monats gerechnet, nicht für einen einzelnen Tag")
    if outcome != sources.WHOLE:
        report.notes.append(
            f"Gezählt werden {sources.GROUPS[outcome][0]} ({report.share:.1%} aller gelesenen "
            f"Unfälle); die übrigen {numbers_de.thousands(report.comparison)} gehen nicht als "
            "Zählung ein, sondern als Expositionskovariate vergleichsprofil")
    else:
        report.notes.append(
            "Gezählt werden alle Unfälle mit Personenschaden; es gibt damit keine "
            "Vergleichsgruppe und keine Expositionskovariate")
    if design == JAHRE:
        report.notes.append(
            "Einheiten sind Bezirk x Monatsnummer; jeder Jahrgang ist eine Wiederholung "
            "desselben Monats, deshalb trägt keine Einheit ein Jahresmerkmal")
    return HourPanel(panel=board, units=units, comparison=comparison,
                     recorded_darkness=recorded_darkness(outside if outside else inside),
                     report=report)

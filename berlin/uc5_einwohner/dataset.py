"""Part of use case 5: the residents as a replicated counting panel on the age axis.

The positional axis is **age**: one position per published fine band, 0 to under 1 up to 95 to
under 110, in that order. A count is one registered resident. Unlike every other use case here,
nothing has to be inferred to place a count: the publisher already counted people into the bands,
and the whole axis is published twice (`sources`), coarsely and finely.

Two designs, as everywhere in this folder
-----------------------------------------
* `RAEUME`: a unit is one **Planungsraum**, with one replicate, grouped by district. The
  held-out evidence is then held-out districts (`evidence = GROUPS`): can a hypothesis about the
  age profile of a planning room be confirmed in districts the fit never saw?
* `REGIONEN`: a unit is one **Bezirksregion**, and its planning rooms are split into two halves
  that act as two readings of the same region. This is the only design here that has a replicate
  pair, so the dispersion between repetitions (T3) and the resolution of the age axis (T8) come
  from it.

The halves are formed by sorting a region's rooms by population and dealing them alternately, so
both halves hold rooms of comparable size; a region with fewer than two counted rooms cannot be
split and is reported as dropped rather than halved into an empty profile.

The halves are declared as **independent** replicates, and what that means has to be said
plainly: no person is counted in both of them, so the counts do not share a single individual --
that is the independence the dispersion task needs. They are not two repetitions of one
measurement, though. The extra variation the core then reports (T3) is therefore not measurement
noise but the **heterogeneity inside a Bezirksregion**: the amount by which its planning rooms
disagree about the region's age profile. That is a useful number, and the report says which of
the two it is.

What is deliberately *not* done
-------------------------------
The two rooms the agency publishes as `NA` are not filled in, not with zeros and not with a
district average. They are counted as withheld and named in the report; a zero would be a claim
that nobody lives there, and an average would be a claim this file cannot support.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from berlinlib import lor, numbers_de, panel
from berlinlib.errors import DataProblem
from core.types import ReplicatedCounts

from . import sources

RAEUME = "RAEUME"
REGIONEN = "REGIONEN"
DESIGNS = (RAEUME, REGIONEN)

#: The single replicate of the `RAEUME` design.
TOTAL_REPLICATE = "gesamt"

#: The two halves a region is split into for the `REGIONEN` design.
HALVES = ("haelfte_1", "haelfte_2")

#: The levels of the LOR hierarchy a neighbourhood can be defined at: the key is cut to this
#: many digits, and units sharing the stump are neighbours.
LEVELS: Mapping[int, str] = {lor.REGION: "Bezirksregion",
                             lor.PROGNOSIS_SPACE: "Prognoseraum",
                             lor.DISTRICT: "Bezirk"}

#: The level a design uses unless another one is asked for: one step above the unit itself.
DEFAULT_LEVEL: Mapping[str, int] = {RAEUME: lor.REGION, REGIONEN: lor.PROGNOSIS_SPACE}

#: The fewest residents a unit must hold to be counted. A planning room with a handful of
#: residents carries no age profile, only noise; the smallest counted room in 2025 has 13.
MIN_TOTAL = 100


@dataclass(frozen=True)
class Unit:
    """One unit of a design: its id, where it sits in the LOR hierarchy, and its profile."""
    id: str
    district: str
    parent: str
    total: int
    profile: tuple[int, ...]

    @property
    def label(self) -> str:
        return f"{self.district}, {self.id}"


@dataclass
class BuildReport:
    """What was counted and what was left out, in numbers a report can print."""
    design: str
    level: int = lor.REGION
    rooms_read: int = 0
    counted: int = 0
    too_small: int = 0
    other_district: int = 0
    unsplittable: int = 0
    residents: int = 0
    districts_used: int = 0
    units: int = 0
    positions: int = 0
    account: panel.PanelAccount = field(default_factory=panel.PanelAccount)
    notes: list = field(default_factory=list)

    @property
    def balanced(self) -> bool:
        return self.rooms_read == (self.counted + self.too_small + self.other_district)

    def as_dict(self) -> dict:
        return {"entwurf": self.design, "nachbarschaft": LEVELS.get(self.level, self.level),
                "planungsraeume_gelesen": self.rooms_read,
                "gezaehlt": self.counted, "zu_klein": self.too_small,
                "anderer_bezirk": self.other_district,
                "nicht_teilbar": self.unsplittable, "einwohner": self.residents,
                "bezirke": self.districts_used, "einheiten": self.units,
                "altersklassen": self.positions, "zuordnung": self.account.as_dict(),
                "hinweise": list(self.notes)}

    def summary(self) -> str:
        return (f"{self.design}: {self.units} Einheiten aus {self.districts_used} Bezirken, "
                f"{numbers_de.thousands(self.residents)} Einwohner in {self.positions} "
                f"Altersklassen")


@dataclass
class AgePanel:
    """A built panel, the units it was built from, and the account of the build."""
    panel: panel.CountPanel
    units: Mapping[str, Unit]
    bands: tuple
    coarse: tuple
    index: tuple
    report: BuildReport

    @property
    def unit_ids(self) -> tuple[str, ...]:
        return self.panel.unit_ids

    def build(self, **features: object) -> ReplicatedCounts:
        """The core dataset: `covariates=`, `hypotheses=`, `strata=`, `provenance=`."""
        return self.panel.build(**features)             # type: ignore[arg-type]

    def siblings(self) -> dict[str, tuple[str, ...]]:
        """Per unit, the other units under the same parent (its neighbours in the hierarchy)."""
        by_parent: dict[str, list[str]] = {}
        for unit in self.units.values():
            by_parent.setdefault(unit.parent, []).append(unit.id)
        return {unit.id: tuple(u for u in sorted(by_parent[unit.parent]) if u != unit.id)
                for unit in self.units.values()}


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


def _halves(rooms: Sequence[sources.Room]) -> tuple[list[sources.Room], list[sources.Room]]:
    """A region's rooms dealt alternately by size, largest first, into two comparable halves."""
    ordered = sorted(rooms, key=lambda room: (-room.total, room.raumid))
    return list(ordered[0::2]), list(ordered[1::2])


def _summed(rooms: Sequence[sources.Room], positions: int) -> list[int]:
    out = [0] * positions
    for room in rooms:
        for position, value in enumerate(room.fine):
            out[position] += value
    return out


def parent_level_for(design: str, level: int | None) -> int:
    """The hierarchy level a neighbourhood is read at, checked against the design.

    A unit cannot be its own neighbourhood: the level has to cut the key shorter than the unit's
    own key, so a planning room (8 digits) can look at its Bezirksregion, Prognoseraum or
    district, and a Bezirksregion (6 digits) at the latter two.
    """
    chosen = DEFAULT_LEVEL[design] if level is None else int(level)
    own = lor.PLANNING_ROOM if design == RAEUME else lor.REGION
    if chosen not in LEVELS:
        raise DataProblem([f"level {chosen} not in {sorted(LEVELS)}"])
    if chosen >= own:
        raise DataProblem([(f"level {chosen} ({LEVELS[chosen]}) is not above a unit of "
                            f"design {design!r}")])
    return chosen


def build_panel(read: sources.Reading, *, design: str = RAEUME,
                districts: Iterable[str] | None = None, level: int | None = None,
                min_total: int = MIN_TOTAL) -> AgePanel:
    """The panel of one design, from a reading of the residents matrix.

    `districts` selects districts by name, `level` the hierarchy level a unit's neighbourhood is
    read at (`LEVELS`), `min_total` the fewest residents a unit must hold.
    """
    if design not in DESIGNS:
        raise DataProblem([f"design {design!r} not in {DESIGNS}"])
    parent_level = parent_level_for(design, level)
    wanted = set(_select_districts(districts))
    positions = len(read.fine)
    out = BuildReport(design=design, positions=positions, level=parent_level)
    replicates = (panel.independent([TOTAL_REPLICATE]) if design == RAEUME
                  else panel.independent(HALVES))
    counts = panel.CountPanel(length=positions, replicates=replicates)
    units: dict[str, Unit] = {}
    kept: list[sources.Room] = []
    for room in read.rooms:
        out.rooms_read += 1
        if room.district not in wanted:
            out.other_district += 1
            continue
        if room.total < min_total:
            out.too_small += 1
            continue
        kept.append(room)
        out.counted += 1
    if design == RAEUME:
        for room in kept:
            counts.declare(room.raumid, room.district)
            counts.add_profile(room.raumid, TOTAL_REPLICATE, room.fine)
            units[room.raumid] = Unit(id=room.raumid, district=room.district,
                                      parent=room.raumid[:parent_level], total=room.total,
                                      profile=tuple(room.fine))
    else:
        by_region: dict[str, list[sources.Room]] = {}
        for room in kept:
            by_region.setdefault(room.region_id, []).append(room)
        for region, rooms in sorted(by_region.items()):
            if len(rooms) < 2:
                out.unsplittable += 1
                continue
            first, second = _halves(rooms)
            district = rooms[0].district
            counts.declare(region, district)
            for replicate, half in zip(HALVES, (first, second), strict=True):
                counts.add_profile(region, replicate, _summed(half, positions))
            total = sum(room.total for room in rooms)
            units[region] = Unit(id=region, district=district,
                                 parent=region[:parent_level], total=total,
                                 profile=tuple(_summed(rooms, positions)))
    complete = [unit for unit in counts.complete_units(min_total) if unit in units]
    if not complete:
        raise DataProblem([(f"{design}: not one unit holds {min_total} residents in every "
                            "replicate")])
    final = counts.keep(complete)
    units = {unit: units[unit] for unit in final.unit_ids}
    out.account = final.account
    out.units = len(final.unit_ids)
    out.residents = sum(units[unit].total for unit in final.unit_ids)
    out.districts_used = len({units[unit].district for unit in final.unit_ids})
    if out.too_small:
        out.notes.append(
            f"{out.too_small} Planungsräume haben weniger als {min_total} Einwohner und sind "
            "nicht gezählt")
    if out.unsplittable:
        out.notes.append(
            f"{out.unsplittable} Bezirksregionen bestehen aus einem einzigen Planungsraum und "
            "lassen sich nicht in zwei Hälften teilen")
    if read.withheld:
        out.notes.append(
            f"{len(read.withheld)} Planungsräume sind ohne Zahlen veröffentlicht und bleiben "
            "leer – sie werden nicht mit Null und nicht mit einem Mittelwert gefüllt")
    return AgePanel(panel=final, units=units, bands=read.fine, coarse=read.coarse,
                    index=read.index, report=out)

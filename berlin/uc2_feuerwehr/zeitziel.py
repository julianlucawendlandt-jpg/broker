"""Part B: did the response-time goal really get better, and for whom is it worse?

The brigade publishes, per LOR planning room and year, how many critical EMS missions the
response-time goal (Hilfsfrist) was computed for and how many of them reached it. That is an
*evaluation* in the sense of `evalcore`:

| evalcore | here |
| --- | --- |
| case | one of the 542 planning rooms |
| version | one year |
| run | the year's pass over all rooms |
| record | one critical mission the goal was computed for |
| success | that mission reached the goal |
| slice | a property of the room: outer city, far from a station, large area |

The published counts are sufficient statistics for exactly that: `computed` records per room and
year, `reached` of them successful. Expanding them back into one record per mission is therefore
not an invention -- it restores the denominators the rates were computed from, which is what
decides how much a difference between two years can be trusted.

Two readings worth stating plainly
----------------------------------
* `flaky_share` here is not flakiness of a test: it is the share of rooms that *sometimes* reach
  the goal and sometimes do not -- which for a room with hundreds of missions a year is nearly
  all of them. The informative number next to it is `icc`: the share of the variance in "goal
  reached" that belongs to the room rather than to the single mission. A high value means where
  you live decides; a low value means the individual mission does.
* A change between two years is only a change in the *measured* share. The number of missions
  the goal was computed for fell by about a third from 2024 to 2025, so the 2025 rate is not
  measured on the same base -- `base_change` reports that, and the run states it next to the
  comparison instead of letting the reader take the jump for an improvement.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from statistics import median

import numpy as np

from berlinlib import numbers_de
from berlinlib.cache import Cache
from berlinlib.errors import DataProblem, SourceUnavailable
from evalcore.types import EvalData, EvalSpec

from . import sources

#: The two goals the brigade publishes a computed/reached pair for.
EMS = "ems"
FIRE = "brand"
GOALS = (EMS, FIRE)

#: A change of the measured base this large or larger is reported next to every rate.
BASE_CHANGE = 0.1

#: What a missed goal is recorded as (`evalcore` calls it the failure stage).
MISSED = "VERFEHLT"

#: The slices part B tests: properties of the room, not of the year.
OUTER = "aussenstadt"            # the room belongs to the "Äußere Stadt"
FAR = "weite_anfahrt"            # farther from the nearest fire station than the median room
LARGE = "grosse_flaeche"         # larger in area than the median room
ALL_SLICES = (OUTER, FAR, LARGE)

#: The value of `stadtraum_name` that marks the outer city.
OUTER_CITY = "Äußere Stadt"


def counts_of(room: sources.RoomYear, goal: str) -> tuple[int, int]:
    """(missions the goal was computed for, missions that reached it) for one goal."""
    if goal == EMS:
        return room.ems_computed, room.ems_reached
    if goal == FIRE:
        return room.fire_computed, room.fire_reached
    raise DataProblem([f"unknown goal {goal!r} (known: {', '.join(GOALS)})"])


@dataclass
class BuildReport:
    """What part B read, and everything it had to leave out or correct."""
    goal: str
    years: tuple
    rooms: int = 0
    records: int = 0
    reached: int = 0
    rooms_without_data: int = 0
    reached_above_computed: int = 0
    per_year: dict = field(default_factory=dict)     # year -> (computed, reached)
    slices: dict = field(default_factory=dict)       # slice name -> rooms inside it
    notes: list = field(default_factory=list)
    warnings: list = field(default_factory=list)     # printed next to the rates, not as a note

    def share(self, year: int) -> float | None:
        computed, reached = self.per_year.get(year, (0, 0))
        return reached / computed if computed else None

    def base_change(self) -> list[tuple[int, int, float]]:
        """Per consecutive pair of years: (earlier, later, relative change of the base)."""
        out = []
        for earlier, later in zip(self.years, self.years[1:], strict=False):
            before = self.per_year.get(earlier, (0, 0))[0]
            after = self.per_year.get(later, (0, 0))[0]
            if before:
                out.append((earlier, later, after / before - 1.0))
        return out

    def as_dict(self) -> dict:
        return {"ziel": self.goal, "jahre": list(self.years), "planungsraeume": self.rooms,
                "einsaetze": self.records, "ziel_erreicht": self.reached,
                "raeume_ohne_daten": self.rooms_without_data,
                "erreicht_groesser_als_gemessen": self.reached_above_computed,
                "je_jahr": {str(y): {"gemessen": c, "erreicht": r}
                            for y, (c, r) in sorted(self.per_year.items())},
                "schichten": dict(self.slices), "hinweise": list(self.notes),
                "warnungen": list(self.warnings)}

    def summary(self) -> str:
        records = numbers_de.thousands(self.records)
        return (f"{self.rooms} Planungsräume, {records} Einsätze mit gemessener Hilfsfrist in "
                f"{len(self.years)} Jahren")


def room_slices(cache: Cache, room_ids: Sequence[str],
                report: BuildReport | None = None) -> dict[str, np.ndarray]:
    """The per-room slices, from the LOR geometry and the fire-station locations.

    A slice a source cannot supply is simply not built, and the reason is noted: the analysis
    then tests the slices it has instead of failing.
    """
    out: dict[str, np.ndarray] = {}

    def note(text: str) -> None:
        if report is not None:
            report.notes.append(text)

    try:
        shapes = sources.planning_room_shapes(cache)
    except (SourceUnavailable, DataProblem) as err:
        note(f"LOR-Geometrie nicht verfügbar, Schichten entfallen: {err}")
        return out

    known = [r for r in room_ids if r in shapes]
    if len(known) < len(room_ids):
        note(f"{len(room_ids) - len(known)} von {len(room_ids)} Planungsräumen fehlen in der "
             "LOR-Geometrie; ihre Schichtzugehörigkeit ist FALSE")

    out[OUTER] = np.array([str(shapes[r].get("stadtraum_name", "")) == OUTER_CITY
                           if r in shapes else False for r in room_ids], dtype=bool)
    areas = {r: float(shapes[r].get("finhalt") or 0.0) for r in known}
    if areas:
        cut = median(areas.values())
        out[LARGE] = np.array([areas.get(r, 0.0) > cut for r in room_ids], dtype=bool)
        note(f"grosse_flaeche: über dem Median von {cut / 1e6:.2f} km²".replace(".", ","))

    try:
        stations = sources.fire_station_points(cache)
    except (SourceUnavailable, DataProblem) as err:
        note(f"Standorte der Feuerwehr nicht verfügbar, weite_anfahrt entfällt: {err}")
        return out
    distances = sources.nearest_station_metres({r: shapes[r] for r in known}, stations)
    if distances:
        cut = median(distances.values())
        out[FAR] = np.array([distances.get(r, 0.0) > cut for r in room_ids], dtype=bool)
        note(f"weite_anfahrt: weiter als {cut:.0f} m Luftlinie zur nächsten Wache "
             f"({len(stations)} Standorte)")
    return out


def build(cache: Cache, years: Sequence[int], *, goal: str = EMS,
          with_slices: bool = True) -> tuple[EvalData, BuildReport]:
    """One record per mission with a measured response time, in every year given.

    The record count is the real one -- about 300 000 to 400 000 critical EMS missions a year --
    because the strength of the evidence is exactly what part B is about.
    """
    years = tuple(sorted({int(y) for y in years}))
    if len(years) < 2:
        raise DataProblem(["part B compares years, so at least two are needed"])
    if goal not in GOALS:
        raise DataProblem([f"unknown goal {goal!r} (known: {', '.join(GOALS)})"])
    report = BuildReport(goal=goal, years=years)

    per_year: dict[int, list[sources.RoomYear]] = {}
    for year in years:
        per_year[year] = sources.planning_rooms(cache, year)
    room_ids = sorted({room.room_id for rooms in per_year.values() for room in rooms})
    index = {room_id: i for i, room_id in enumerate(room_ids)}
    report.rooms = len(room_ids)

    case_blocks, version_blocks, success_blocks = [], [], []
    for year in years:
        computed_total = reached_total = 0
        for room in per_year[year]:
            computed, reached = counts_of(room, goal)
            if computed <= 0:
                report.rooms_without_data += 1
                continue
            if reached > computed:
                report.reached_above_computed += 1
                reached = computed
            computed_total += computed
            reached_total += reached
            case_blocks.append(np.full(computed, index[room.room_id], dtype=np.int64))
            success = np.zeros(computed, dtype=bool)
            success[:reached] = True
            success_blocks.append(success)
        version_blocks.append(computed_total)
        report.per_year[year] = (computed_total, reached_total)

    if not case_blocks:
        raise DataProblem([f"no mission with a measured {goal} response time in {years}"])
    case = np.concatenate(case_blocks)
    success = np.concatenate(success_blocks)
    version = np.repeat(np.array([str(y) for y in years], dtype="<U4"),
                        np.array(version_blocks, dtype=np.int64))
    stage = np.where(success, "", MISSED).astype(f"<U{len(MISSED)}")
    report.records = len(case)
    report.reached = int(success.sum())

    slices = room_slices(cache, room_ids, report) if with_slices else {}
    report.slices = {name: int(values.sum()) for name, values in slices.items()}
    report.notes.append(
        "Ein Datensatz je Einsatz mit gemessener Hilfsfrist; die veröffentlichten Zahlen "
        "gemessen/erreicht sind genau die hinreichende Statistik dafür")
    for earlier, later, change in report.base_change():
        if abs(change) >= BASE_CHANGE:
            report.warnings.append(
                f"Die Zahl der gemessenen Einsätze ändert sich von {earlier} auf {later} um "
                f"{change:+.0%} – ein Vergleich der Anteile vergleicht damit keine gleiche "
                "Grundgesamtheit".replace("%", " %"))

    data = EvalData(
        cases=room_ids, slices=slices, case=case, version=version, run=version,
        success=success, stage=stage, versions=[str(y) for y in years],
        source={"datensatz": "BFw Planning Room Data", "ziel": goal,
                "jahre": ", ".join(str(y) for y in years),
                "quellenvermerk": sources.ATTRIBUTION},
    )
    return data, report


#: Defaults for the evaluation: `delta_star` is the smallest drop in the share that matters.
DEFAULTS: Mapping[str, object] = {
    "delta_star": 0.05,          # five percentage points of missions reaching the goal
    "alpha": 0.05,
    "power_target": 0.8,
    "n_folds": 5,
    "n_perm": 999,
    "n_boot": 500,
    "n_sim": 100,
    "min_cases": 10,
    "multiplicity": "HOLM",
    "seed": 20261215,
}

QUICK: Mapping[str, object] = {**DEFAULTS, "n_perm": 99, "n_boot": 100, "n_sim": 20}


def spec_for(settings: Mapping[str, object], *, hypotheses: Sequence[str] | None = None,
             baseline: Sequence[str] = ()) -> EvalSpec:
    """The `EvalSpec` of one evaluation."""
    return EvalSpec(
        hypotheses=tuple(hypotheses) if hypotheses is not None else None,
        baseline=tuple(baseline),
        delta_star=float(settings["delta_star"]),            # type: ignore[arg-type]
        alpha=float(settings["alpha"]),                      # type: ignore[arg-type]
        power_target=float(settings["power_target"]),        # type: ignore[arg-type]
        n_folds=int(settings["n_folds"]),                    # type: ignore[call-overload]
        n_perm=int(settings["n_perm"]),                      # type: ignore[call-overload]
        n_boot=int(settings["n_boot"]),                      # type: ignore[call-overload]
        n_sim=int(settings["n_sim"]),                        # type: ignore[call-overload]
        min_cases=int(settings["min_cases"]),                # type: ignore[call-overload]
        multiplicity=str(settings["multiplicity"]),
        seed=int(settings["seed"]),                          # type: ignore[call-overload]
    )

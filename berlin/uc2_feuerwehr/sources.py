"""The Berlin fire brigade's open data: missions per day and district, and planning rooms.

Two datasets are read here, both from the brigade's own repository:

* `Mission_Data/mission_data_set_open_data_<year>.csv` -- one row per mission, with the day
  (no clock time), the kind of mission and the district. Aggregated here into one count per
  day of the year, district and kind of mission: exactly the replicated counting panel the
  core expects.
* `Regional_Data/<year>/BFw_planning_room_data_<year>.csv` -- one row per LOR planning room
  and year, with how many critical EMS and fire missions the response-time goal was computed
  for and how many reached it. Part B turns those two counts into one record per mission.

The geometry of the planning rooms and the fire stations comes from Berlin's WFS services, so
part B can ask whether the misses sit in the outer city or far from a station.

Everything is read as data: the files are cached untouched (see `berlinlib.cache`) and parsed
with the CSV reader. The brigade's own citation format is used for the attribution.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np

from berlinlib import geo, lor, tables
from berlinlib.cache import Cache
from berlinlib.errors import DataProblem
from berlinlib.timeaxis import DAYS_OF_YEAR, DayOfYear

#: The repository the brigade publishes under (CC BY 4.0).
REPOSITORY = "https://github.com/Berliner-Feuerwehr/BF-Open-Data"
RAW = "https://raw.githubusercontent.com/Berliner-Feuerwehr/BF-Open-Data/main/Datasets"
CATALOGUE = "https://daten.berlin.de/datensaetze/open-data-der-berliner-feuerwehr"

ATTRIBUTION = (
    "Einsatzdaten: \"BFw Mission Data Set Open Data, Berliner Feuerwehr, Berlin\"; "
    "Planungsraumdaten: \"BFw Planning Room Data, Berliner Feuerwehr, Berlin\"; "
    f"Creative Commons Namensnennung 4.0 International (CC BY 4.0), {REPOSITORY}; "
    "Daten unverändert übernommen und für die Auswertung zu Tageszahlen je Bezirk "
    "zusammengefasst."
)
GEO_ATTRIBUTION = (
    "Lebensweltlich orientierte Räume (LOR 2021) und Standorte der Feuerwehr: Geoportal "
    "Berlin (gdi.berlin.de), Datenlizenz Deutschland – Namensnennung – Version 2.0."
)

#: The twelve districts. The mission data spells them exactly as Berlin's own LOR table does,
#: which a `network` test checks against the published file.
DISTRICTS = lor.NAMES

#: Short keys for the kinds of mission, and the labels the source uses for each. Rescue and
#: "rescue with technical assistance" are one demand (an ambulance is sent in both cases).
KINDS: Mapping[str, tuple[str, ...]] = {
    "rettungsdienst": ("Rettungsdienst", "Rettungsdienst mit Technischer Hilfeleistung"),
    "notverlegung": ("Notverlegung",),
    "brand": ("Brand",),
    "hilfeleistung": ("Technische Hilfeleistung",),
    "sonstige": ("Sonstige",),
}

#: The kinds a run looks at unless told otherwise: the three that carry a daily rhythm of their
#: own. `notverlegung` is transport between hospitals, which follows the clinics, not the city.
DEFAULT_KINDS = ("rettungsdienst", "brand", "hilfeleistung")

#: The source label -> short key, built once from KINDS.
KIND_OF = {label: key for key, labels in KINDS.items() for label in labels}

MISSION_COLUMNS = ("mission_date", "mission_type", "mission_location_district")
ROOM_COLUMNS = ("planning_room_id", "planning_room_name",
                "mission_count_ems_critical_timegoal_computed",
                "mission_count_ems_critical_timegoal_reached")

#: The WFS layers part B uses.
LOR_SERVICE, LOR_LAYER = "lor_2021", "a_lor_plr_2021"
STATION_SERVICE, STATION_LAYER = "us_feuerwehr", "GovernmentalService"


def mission_url(year: int) -> str:
    return f"{RAW}/Mission_Data/mission_data_set_open_data_{year}.csv"


def planning_room_url(year: int) -> str:
    return f"{RAW}/Regional_Data/{year}/BFw_planning_room_data_{year}.csv"


# --- missions per day --------------------------------------------------------------------

@dataclass
class MissionYear:
    """One year of missions, counted per day of the year, district and kind of mission.

    `counts[(district, kind)]` is a 365-long array: position 0 is 1 January, 29 February is
    dropped (see `berlinlib.timeaxis.DayOfYear`), so every year has the same axis. The tallies
    are the honest account of what was read: a run reports them instead of silently dropping
    rows.
    """
    year: int
    counts: dict[tuple[str, str], np.ndarray] = field(default_factory=dict)
    rows: int = 0
    counted: int = 0
    other_kind: int = 0
    unknown_kind: int = 0
    unknown_district: int = 0
    leap_day: int = 0
    other_year: int = 0
    no_date: int = 0

    def profile(self, district: str, kind: str) -> np.ndarray:
        """The 365 daily counts of one district and kind (zeros where nothing happened)."""
        got = self.counts.get((district, kind))
        return got if got is not None else np.zeros(DAYS_OF_YEAR, dtype=np.int64)

    def total(self) -> int:
        return int(sum(int(v.sum()) for v in self.counts.values()))

    def districts(self) -> list[str]:
        return sorted({district for district, _kind in self.counts})

    def as_dict(self) -> dict[str, int]:
        return {"jahr": self.year, "zeilen": self.rows, "gezaehlt": self.counted,
                "andere_einsatzart": self.other_kind,
                "unbekannte_einsatzart": self.unknown_kind,
                "unbekannter_bezirk": self.unknown_district, "schalttag": self.leap_day,
                "anderes_jahr": self.other_year, "ohne_datum": self.no_date}

    @property
    def balanced(self) -> bool:
        """Every row read is accounted for, as a count or as a stated reason."""
        return self.rows == (self.counted + self.other_kind + self.unknown_kind
                             + self.unknown_district + self.leap_day + self.other_year
                             + self.no_date)


def parse_date(text: str) -> dt.date | None:
    """The date of an ISO `YYYY-MM-DD` field, or None if the field is not one."""
    try:
        return dt.date.fromisoformat(text.strip()[:10])
    except ValueError:
        return None


def mission_days(cache: Cache, year: int, *,
                 kinds: Sequence[str] = DEFAULT_KINDS) -> MissionYear:
    """Every mission of `year` of the requested kinds, counted per day and district.

    The file is ~80 MB and holds roughly 600 000 rows; it is downloaded once and then read
    row by row, so nothing but the 365-long count arrays is held in memory.
    """
    unknown = [k for k in kinds if k not in KINDS]
    if unknown:
        raise DataProblem([f"unknown kind of mission {k!r} (known: {', '.join(KINDS)})"
                           for k in unknown])
    wanted = set(kinds)
    path = cache.fetch(mission_url(year), f"bf_mission_data_{year}.csv", expect="csv")
    out = MissionYear(year=year)
    districts = set(DISTRICTS)
    for row in tables.read_rows(path, required=MISSION_COLUMNS):
        out.rows += 1
        kind = KIND_OF.get(row["mission_type"])
        if kind is None:                                # a label this mapping does not know
            out.unknown_kind += 1
            continue
        if kind not in wanted:
            out.other_kind += 1
            continue
        district = row["mission_location_district"]
        if district not in districts:
            out.unknown_district += 1
            continue
        date = parse_date(row["mission_date"])
        if date is None:
            out.no_date += 1
            continue
        if date.year != year:
            out.other_year += 1
            continue
        index = DayOfYear.index(date)
        if index is None:                               # 29 February: not on the axis
            out.leap_day += 1
            continue
        key = (district, kind)
        profile = out.counts.get(key)
        if profile is None:
            profile = out.counts[key] = np.zeros(DAYS_OF_YEAR, dtype=np.int64)
        profile[index] += 1
        out.counted += 1
    if out.counted == 0:
        raise DataProblem([f"{path}: no mission of {sorted(wanted)} in {year}"])
    return out


# --- planning rooms ----------------------------------------------------------------------

@dataclass(frozen=True)
class RoomYear:
    """One planning room in one year: how often the response-time goal was measured and met.

    `ems_computed` is the number of critical EMS missions the brigade computed the goal for,
    `ems_reached` how many of them reached it. The fire columns are the same for fires. These
    are the published aggregates; part B expands them back into one record per mission.
    """
    room_id: str
    name: str
    year: int
    missions_all: int
    ems_critical: int
    ems_computed: int
    ems_reached: int
    fire_computed: int
    fire_reached: int
    response_median: float | None

    @property
    def district_id(self) -> str:
        """The two digits the planning-room id starts with: the district."""
        return self.room_id[:2]

    @property
    def share_reached(self) -> float | None:
        return self.ems_reached / self.ems_computed if self.ems_computed else None


def planning_rooms(cache: Cache, year: int) -> list[RoomYear]:
    """Every planning room of `year`, in the order the file lists them."""
    path = cache.fetch(planning_room_url(year), f"bf_planning_rooms_{year}.csv", expect="csv")
    out = []
    for row in tables.read_rows(path, required=ROOM_COLUMNS):
        room_id = row["planning_room_id"].strip()
        if not room_id:
            continue
        out.append(RoomYear(
            room_id=room_id,
            name=row["planning_room_name"],
            year=year,
            missions_all=tables.to_int(row.get("mission_count_all", ""), 0) or 0,
            ems_critical=tables.to_int(row.get("mission_count_ems_critical", ""), 0) or 0,
            ems_computed=tables.to_int(row["mission_count_ems_critical_timegoal_computed"],
                                       0) or 0,
            ems_reached=tables.to_int(row["mission_count_ems_critical_timegoal_reached"],
                                      0) or 0,
            fire_computed=tables.to_int(row.get("mission_count_fire_timegoal_computed", ""),
                                        0) or 0,
            fire_reached=tables.to_int(row.get("mission_count_fire_timegoal_reached", ""),
                                       0) or 0,
            response_median=tables.to_float(row.get("response_time_ems_critical_median", "")),
        ))
    if not out:
        raise DataProblem([f"{path}: no planning room in {year}"])
    return out


# --- geometry ------------------------------------------------------------------------------

def planning_room_shapes(cache: Cache) -> dict[str, geo.GeoFeature]:
    """The LOR planning rooms by id, with a representative point each (EPSG:25833)."""
    layer = geo.fetch_layer(cache, LOR_SERVICE, LOR_LAYER)
    out: dict[str, geo.GeoFeature] = {}
    for feature in layer.features:
        room_id = str(feature.get("plr_id", "")).strip()
        if room_id:
            out[room_id] = feature
    if not out:
        raise DataProblem([f"{layer.typename}: no feature carries a plr_id"])
    return out


def fire_station_points(cache: Cache) -> list[tuple[float, float]]:
    """The points of the fire-service locations (EPSG:25833)."""
    layer = geo.fetch_layer(cache, STATION_SERVICE, STATION_LAYER)
    points = [f.point for f in layer.features if f.point is not None]
    if not points:
        raise DataProblem([f"{layer.typename}: no feature carries a point"])
    return points


def nearest_station_metres(shapes: Mapping[str, geo.GeoFeature],
                           stations: Iterable[tuple[float, float]]) -> dict[str, float]:
    """Per planning room: the distance from its representative point to the nearest station."""
    others = list(stations)
    return {room_id: geo.nearest_distance(feature.point, others)
            for room_id, feature in shapes.items() if feature.point is not None}


def source_record(years: Sequence[int]) -> dict[str, str]:
    """The provenance entry for a report."""
    return {
        "datensatz": "Einsatzdaten und Planungsraumdaten der Berliner Feuerwehr",
        "katalog": CATALOGUE,
        "original": REPOSITORY,
        "jahre": ", ".join(str(y) for y in years),
        "lizenz": "CC BY 4.0",
        "quellenvermerk": ATTRIBUTION,
        "geodaten": GEO_ATTRIBUTION,
    }

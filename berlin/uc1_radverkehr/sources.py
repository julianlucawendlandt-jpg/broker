"""The permanent bicycle counting stations of Berlin: where they are and what they counted.

Source
------
Senatsverwaltung für Umwelt, Mobilität, Verbraucher- und Klimaschutz (SenUMVK) publishes the
hourly values of its Eco-Counter stations as one XLSX
(`gesamtdatei-stundenwerte.xlsx`, Datenlizenz Deutschland -- Namensnennung 2.0). The citizen
science project "Berlin zählt Mobilität" (ADFC Berlin, Telraam, DLR) republishes exactly that
series in long CSV form, one file per station, together with station metadata as GeoJSON. This
module reads the long form, because it is the same data in a shape that needs no spreadsheet
parser, and because the station metadata says which travel directions a station actually
counts -- which the XLSX does not.

Both sources are named in every output: the licence requires the provider's name, the licence
note and a reference to the dataset.

What the reader has to know about the data
------------------------------------------
- `date_local` is the local Berlin clock hour, which is the hour a counter experienced.
- An empty direction column means one of two different things, and the difference matters:
  at a station that counts only one direction it means "this direction does not exist", at a
  station that counts both it means "no measurement" (a device outage). The station metadata
  decides which, and `hourly_counts` reports the second as missing, never as zero.
- Hours are missing from the file entirely during longer outages. The caller sees the gap.
"""
from __future__ import annotations

import datetime as dt
import json
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass

from berlinlib import tables
from berlinlib.cache import Cache
from berlinlib.errors import DataProblem

BASE = "https://berlin-zaehlt.de/csv"
SEGMENTS_GEOJSON = f"{BASE}/bzm_ecocounter_segments.geojson"
ORIGINAL = ("https://www.berlin.de/sen/uvk/_assets/verkehr/verkehrsplanung/radverkehr/"
            "weitere-radinfrastruktur/zaehlstellen-und-fahrradbarometer/"
            "gesamtdatei-stundenwerte.xlsx")
CATALOGUE = "https://daten.berlin.de/datensaetze/radzahldaten-in-berlin"

#: Source notes required by the licences of both the data and its mirror.
ATTRIBUTION = (
    "Radzähldaten der Dauerzählstellen: Senatsverwaltung für Umwelt, Mobilität, Verbraucher- "
    "und Klimaschutz Berlin, Datenlizenz Deutschland – Namensnennung – Version 2.0 "
    f"(dl-de/by-2-0), {CATALOGUE}; abgerufen über die Spiegelung des Projekts "
    f"\"Berlin zählt Mobilität\" (ADFC Berlin / Telraam / DLR), {BASE}; Daten unverändert "
    "übernommen und für die Auswertung in Wochenprofile umgeformt."
)

#: The two travel directions a station can count, in the order the long CSV lists them.
DIRECTIONS = ("lft", "rgt")

#: The column each direction is published in.
COLUMN_OF = {"lft": "bike_lft", "rgt": "bike_rgt"}

#: Reported for an hour the station should have counted but did not.
MISSING = -1


@dataclass(frozen=True)
class Station:
    """One permanent counting station."""
    segment_id: str
    name: str
    district: str
    directions: tuple[str, ...]          # which of DIRECTIONS this station counts
    first_data: dt.date | None
    status: str
    lon: float | None = None
    lat: float | None = None

    @property
    def bidirectional(self) -> bool:
        return len(self.directions) == 2

    def label(self) -> str:
        return f"{self.name} ({self.district})"


def _direction_flags(counters: Sequence[Mapping]) -> tuple[str, ...]:
    found = []
    for counter in counters:
        if counter.get("bikes_left") and "lft" not in found:
            found.append("lft")
        if counter.get("bikes_right") and "rgt" not in found:
            found.append("rgt")
    return tuple(d for d in DIRECTIONS if d in found)


def _first_data(value: str | None) -> dt.date | None:
    if not value:
        return None
    try:
        return dt.datetime.fromisoformat(value).date()
    except ValueError:
        return None


def stations(cache: Cache) -> dict[str, Station]:
    """{segment id: Station} of every Eco-Counter station, from the metadata GeoJSON."""
    path = cache.fetch(SEGMENTS_GEOJSON, "radverkehr/ecocounter_segments.geojson", expect="json")
    payload = json.loads(path.read_text(encoding="utf-8"))
    features = payload.get("features") or []
    if not features:
        raise DataProblem([f"{SEGMENTS_GEOJSON}: the station metadata holds no station"])
    out: dict[str, Station] = {}
    problems = []
    for feature in features:
        props = feature.get("properties") or {}
        segment = str(props.get("segment_id") or props.get("siteID") or "")
        if not segment:
            problems.append("a station has no segment_id")
            continue
        counters = props.get("counter") or []
        directions = _direction_flags(counters)
        if not directions:
            problems.append(f"station {segment}: the metadata names no counted direction")
            continue
        point = (counters[0].get("coordinates") or [None, None]) if counters else [None, None]
        out[segment] = Station(
            segment_id=segment,
            name=str(props.get("siteName") or props.get("location") or segment),
            district=str(props.get("district") or "unbekannt"),
            directions=directions,
            first_data=_first_data(props.get("firstData")),
            status=str(props.get("status") or "unbekannt"),
            lon=point[0], lat=point[1])
    if problems:
        raise DataProblem(problems)
    return dict(sorted(out.items()))


@dataclass(frozen=True)
class HourlyCount:
    """One hour at one station: the count per counted direction, MISSING where the station
    should have counted but did not."""
    moment: dt.datetime                  # naive local Berlin clock hour
    per_direction: Mapping[str, int]

    @property
    def total(self) -> int:
        """The station's total for the hour, or MISSING if any counted direction is."""
        values = list(self.per_direction.values())
        return MISSING if any(v == MISSING for v in values) else sum(values)


def hourly_counts(cache: Cache, station: Station, *,
                  years: Sequence[int] | None = None) -> Iterator[HourlyCount]:
    """Every hour of one station's long CSV, oldest first.

    `years` keeps only those local calendar years. An empty cell in a direction the station
    counts becomes MISSING; a direction the station does not count is simply absent.
    """
    name = f"bzm_ecocounter_{station.segment_id}.csv.gz"
    path = cache.fetch(f"{BASE}/segments/{name}", f"radverkehr/{name}", expect="gz")
    wanted = set(years) if years is not None else None
    columns = [COLUMN_OF[d] for d in DIRECTIONS]
    for row in tables.read_rows(path, required=["segment_id", "date_local", *columns]):
        stamp = row["date_local"]
        if len(stamp) < 16:
            continue
        if wanted is not None and int(stamp[:4]) not in wanted:
            continue
        moment = dt.datetime.strptime(stamp[:16], "%Y-%m-%d %H:%M")
        yield HourlyCount(moment=moment,
                          per_direction={d: _count(row[COLUMN_OF[d]])
                                         for d in station.directions})


def _count(cell: str) -> int:
    """A direction's cell as a count; MISSING for an empty or unparsable one."""
    value = tables.to_int(cell, MISSING)
    return MISSING if value is None or value < 0 else value


def source_record() -> dict[str, str]:
    """The provenance entry for a report."""
    return {
        "datensatz": "Radzähldaten in Berlin (Dauerzählstellen, Stundenwerte)",
        "katalog": CATALOGUE,
        "original": ORIGINAL,
        "bezogen_ueber": f"{BASE}/segments/",
        "lizenz": "dl-de/by-2-0",
        "quellenvermerk": ATTRIBUTION,
    }

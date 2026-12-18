"""The Unfallatlas: one row per road accident with personal injury, for all of Germany.

    https://www.opengeodata.nrw.de/produkte/transport_verkehr/unfallatlas/Unfallorte<jahr>_EPSG25832_CSV.zip

Published by the statistical offices of the federation and the Länder; the ZIP holds one
semicolon-separated CSV. Berlin is `ULAND = 11`, and `UKREIS` 01 … 12 are its twelve districts in
the official order, which `berlinlib.lor` already carries (verified against the coordinates: 05
is the westernmost, 10 the easternmost, 12 the northernmost, 06 the southernmost).

What the file does **not** contain
---------------------------------
The day of the month. An accident is dated by year, month, weekday and hour, and nothing finer --
deliberately, because a date plus a street corner would often identify the people involved. Every
feature of this use case therefore lives on (month, hour) or (weekday, hour); a public holiday, a
school holiday or the rainfall of a particular day cannot be joined to it at all.

What it does contain, and what this use case checks rather than assumes
----------------------------------------------------------------------
`UKATEGORIE` (1 killed, 2 seriously injured, 3 slightly injured), `ULICHTVERH` (0 daylight,
1 twilight, 2 darkness), `IstStrassenzustand` (0 dry, 1 wet, 2 slippery with snow or ice) and one
flag per kind of participant. Those code lists are not taken on trust: `network` tests verify them
against the data itself -- code 2 of `ULICHTVERH` has to peak in the evening hours, code 2 of
`IstStrassenzustand` in December, and so on.

Two findings about the file itself
----------------------------------
**Berlin is in it from 2018 on.** The years 2016 and 2017 are published in the same place, in the
same format, and contain no Berlin accident at all -- the state joined the atlas later. A run that
is given those years therefore reads a quarter of a million rows and counts none; `accidents`
records that as a finding per year (`ohne_berlin`) instead of returning an empty result.

**The column names drift.** The road surface is `STRZUSTAND` up to 2020 and `IstStrassenzustand`
from 2021; the "other participant" flag is `IstSonstig` in 2018 and `IstSonstige` afterwards; 2017
even calls the lighting `LICHT`. Every field is therefore read through all the names it has had
(`FIELDS`), and a field that is missing in a year is counted and reported (`fehlende_felder`),
never silently read as a zero.

A note on the Berlin catalogue
------------------------------
Berlin's own accident dataset ("Verkehrsunfallsituation Berlin", Polizei Berlin, CC BY 4.0)
publishes a CSV at `www.berlin.de/polizei/_assets/...`. It is not used here, and the reason is
its **content**, not its availability: it holds one row per person involved in an accident of a
single year, with the person's mode of travel, age and injury -- but no lighting field, which is
what the hypothesis `polizei_dunkelheit` is about, and no accident-level participation flags. Its
availability is worth recording all the same: the same URL, fetched with the same generic client,
answered **HTTP 403** on 2026-12-15 and **HTTP 200** with 27 MB of `text/csv` on 2026-12-16. A
`network` test keeps both halves of that honest: what the file does not contain, and that its
reachability is not something to rely on.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from berlinlib import lor, numbers_de, tables
from berlinlib.cache import Cache
from berlinlib.errors import DataProblem

RAW = ("https://www.opengeodata.nrw.de/produkte/transport_verkehr/unfallatlas/"
       "Unfallorte{year}_EPSG25832_CSV.zip")
INDEX = "https://www.opengeodata.nrw.de/produkte/transport_verkehr/unfallatlas/"
PORTAL = "https://unfallatlas.statistikportal.de/"
DESCRIPTION = ("https://www.opengeodata.nrw.de/produkte/transport_verkehr/unfallatlas/"
               "DSB_Unfallatlas.pdf")

#: Berlin's own accident dataset, whose CSV link refuses automated clients (see the docstring).
BERLIN_CATALOGUE = "https://daten.berlin.de/datensaetze/verkehrsunfallsituation-berlin"
BERLIN_CSV = ("https://www.berlin.de/polizei/_assets/aufgaben/anlagen-verkehrssicherheit/"
              "verkehrsunfaelle-2025-csv.csv")

ATTRIBUTION = (
    "Unfallatlas (Punktgenaue Daten zu Straßenverkehrsunfällen in Deutschland): Statistische "
    "Ämter des Bundes und der Länder, Datenlizenz Deutschland – Namensnennung – Version 2.0 "
    f"(dl-de/by-2-0), {PORTAL}; Daten unverändert übernommen, auf Berlin (ULAND 11) gefiltert "
    "und zu Stundenprofilen je Bezirk und Monat zusammengefasst."
)

#: The state key of Berlin in the nationwide file.
BERLIN = "11"

#: Every field this use case reads, under all the names it has had (see the docstring). The file
#: has more columns -- coordinates, accident type, object id -- which this use case does not read.
FIELDS: Mapping[str, tuple[str, ...]] = {
    "state": ("ULAND",),
    "district": ("UKREIS",),
    "year": ("UJAHR",),
    "month": ("UMONAT",),
    "hour": ("USTUNDE",),
    "weekday": ("UWOCHENTAG",),
    "severity": ("UKATEGORIE",),
    "lighting": ("ULICHTVERH", "LICHT"),
    "road": ("IstStrassenzustand", "STRZUSTAND", "IstStrasse"),
    "bicycle": ("IstRad",),
    "car": ("IstPKW",),
    "pedestrian": ("IstFuss",),
    "motorbike": ("IstKrad",),
    "truck": ("IstGkfz",),
    "other": ("IstSonstige", "IstSonstig"),
}

#: The name each field carries in the youngest published year, in file order.
COLUMNS = tuple(names[0] for names in FIELDS.values())

#: The first year whose national file carries Berlin at all. 2016 and 2017 are published and do
#: not contain it; `accidents` reports that per year rather than counting nothing in silence.
FIRST_BERLIN_YEAR = 2018

#: `UKATEGORIE`: how the accident ended.
KILLED, SEVERE, SLIGHT = 1, 2, 3
SEVERITY: Mapping[int, str] = {KILLED: "mit Getöteten", SEVERE: "mit Schwerverletzten",
                               SLIGHT: "mit Leichtverletzten"}

#: `ULICHTVERH`: the lighting the police recorded.
DAYLIGHT, TWILIGHT, DARKNESS = 0, 1, 2
LIGHTING: Mapping[int, str] = {DAYLIGHT: "Tageslicht", TWILIGHT: "Dämmerung",
                               DARKNESS: "Dunkelheit"}

#: `IstStrassenzustand`: the road surface the police recorded.
DRY, WET, SLIPPERY = 0, 1, 2
ROAD: Mapping[int, str] = {DRY: "trocken", WET: "nass", SLIPPERY: "winterglatt"}


@dataclass(frozen=True)
class Accident:
    """One accident with personal injury: a district, a month, an hour, and who was involved."""
    district: str
    year: int
    month: int
    hour: int
    weekday: int
    severity: int
    lighting: int
    road: int
    bicycle: bool
    car: bool
    pedestrian: bool
    motorbike: bool
    truck: bool
    other: bool

    @property
    def dark(self) -> bool:
        """Whether the police recorded darkness (not twilight) for this accident."""
        return self.lighting == DARKNESS

    @property
    def hurt_badly(self) -> bool:
        return self.severity in (KILLED, SEVERE)


#: The groups one run can count, each against all the accidents that are *not* in it.
GROUPS: Mapping[str, tuple[str, Callable[[Accident], bool]]] = {
    "rad": ("Unfälle mit Fahrradbeteiligung", lambda a: a.bicycle),
    "fuss": ("Unfälle mit Fußgängerbeteiligung", lambda a: a.pedestrian),
    "krad": ("Unfälle mit Kraftradbeteiligung", lambda a: a.motorbike),
    "schwer": ("Unfälle mit Getöteten oder Schwerverletzten", lambda a: a.hurt_badly),
    "alle": ("alle Unfälle mit Personenschaden", lambda _a: True),
}

#: The group a run counts unless `--outcome` says otherwise.
DEFAULT_GROUP = "rad"

#: The group that has no comparison group, because it already holds every accident.
WHOLE = "alle"


@dataclass
class Reading:
    """Every Berlin accident of the years read, and what was skipped on the way."""
    accidents: tuple = ()
    years: tuple = ()
    rows_read: int = 0
    counted: int = 0
    other_state: int = 0
    unknown_district: int = 0
    unreadable: int = 0
    per_year: dict = field(default_factory=dict)
    without_berlin: tuple = ()
    missing_fields: dict = field(default_factory=dict)

    @property
    def balanced(self) -> bool:
        return self.rows_read == (self.counted + self.other_state + self.unknown_district
                                  + self.unreadable)

    def as_dict(self) -> dict[str, Any]:
        return {"jahre": list(self.years), "zeilen_gelesen": self.rows_read,
                "gezaehlt": self.counted, "anderes_bundesland": self.other_state,
                "unbekannter_bezirk": self.unknown_district, "unlesbar": self.unreadable,
                "je_jahr": dict(sorted(self.per_year.items())),
                "ohne_berlin": list(self.without_berlin),
                "fehlende_felder": {str(y): list(names)
                                    for y, names in sorted(self.missing_fields.items())}}

    def summary(self) -> str:
        years = "/".join(str(y) for y in self.years)
        return (f"{numbers_de.thousands(self.counted)} Berliner Unfälle mit Personenschaden "
                f"aus {numbers_de.thousands(self.rows_read)} Zeilen ({years})")


def value_of(row: Mapping[str, str], field_name: str) -> str:
    """The value of one field, under whichever of its names this year's file carries.

    An empty string means the field is absent or empty in this row; the caller decides what that
    is -- an unreadable row, or a flag that is simply not set.
    """
    for name in FIELDS[field_name]:
        value = str(row.get(name, "")).strip()
        if value:
            return value
    return ""


def missing_fields(columns: Iterable[str]) -> tuple[str, ...]:
    """The fields of `FIELDS` that none of `columns` provides, in file order."""
    present = {str(c).strip().lstrip("\ufeff") for c in columns}
    return tuple(name for name, candidates in FIELDS.items()
                 if not present.intersection(candidates))


def district_of(row: Mapping[str, str]) -> str | None:
    """The district of one row, or None if `UKREIS` names none of the twelve."""
    return lor.DISTRICTS.get(value_of(row, "district").zfill(2))


def _accident(row: Mapping[str, str], district: str) -> Accident | None:
    """One row as an `Accident`, or None if a field this use case needs is unreadable."""
    year = tables.to_int(value_of(row, "year"))
    month = tables.to_int(value_of(row, "month"))
    hour = tables.to_int(value_of(row, "hour"))
    weekday = tables.to_int(value_of(row, "weekday"))
    severity = tables.to_int(value_of(row, "severity"))
    if None in (year, month, hour, weekday, severity):
        return None
    if not (1 <= month <= 12 and 0 <= hour <= 23 and 1 <= weekday <= 7):
        return None
    def flag(name: str) -> bool:
        return value_of(row, name) == "1"

    return Accident(
        district=district, year=int(year), month=int(month), hour=int(hour),
        weekday=int(weekday), severity=int(severity),
        lighting=tables.to_int(value_of(row, "lighting"), DAYLIGHT) or DAYLIGHT,
        road=tables.to_int(value_of(row, "road"), DRY) or DRY,
        bicycle=flag("bicycle"), car=flag("car"), pedestrian=flag("pedestrian"),
        motorbike=flag("motorbike"), truck=flag("truck"), other=flag("other"))


def accidents(cache: Cache, years: Sequence[int], *, refresh: bool = False) -> Reading:
    """Every Berlin accident of `years`, read from the cached national files.

    The national file holds about 270 000 rows a year, of which some 12 000 are Berlin's. Rows are
    streamed and only Berlin's are kept, so the whole national file is never held in memory.

    A year without a single Berlin accident -- 2016 and 2017 are published and have none -- is
    recorded in `without_berlin`, and a run that finds Berlin in no year at all is an error that
    names those years. A field that this year's file does not carry under any of its names is
    recorded in `missing_fields`.
    """
    chosen = tuple(sorted({int(y) for y in years}))
    if not chosen:
        raise DataProblem(["no year given"])
    read = Reading(years=chosen)
    kept: list[Accident] = []
    for year in chosen:
        path = cache.fetch(RAW.format(year=year), f"unfallatlas_{year}.zip", expect="zip",
                           refresh=refresh,
                           remedy=f"open {PORTAL} and save the CSV archive of {year} as "
                                  f"unfallatlas_{year}.zip in the cache")
        members = _table_member(path, year)
        before = len(kept)
        seen_columns = False
        for row in tables.read_rows(path, delimiter=";", encoding="auto", member=members):
            if not seen_columns:
                absent = missing_fields(row.keys())
                if absent:
                    read.missing_fields[year] = absent
                seen_columns = True
            read.rows_read += 1
            if value_of(row, "state").zfill(2) != BERLIN:
                read.other_state += 1
                continue
            district = district_of(row)
            if district is None:
                read.unknown_district += 1
                continue
            accident = _accident(row, district)
            if accident is None or accident.year != year:
                read.unreadable += 1
                continue
            kept.append(accident)
            read.counted += 1
        read.per_year[year] = len(kept) - before
        if read.per_year[year] == 0:
            read.without_berlin += (year,)
    read.accidents = tuple(kept)
    if not kept:
        raise DataProblem([
            (f"the national files of {', '.join(str(y) for y in chosen)} hold no Berlin accident; "
             f"Berlin is in the Unfallatlas from {FIRST_BERLIN_YEAR} on")])
    return read


#: The archive member holding the table: a CSV in every year but 2016, which ships a .txt.
TABLE_SUFFIXES = (".csv", ".txt")


def _table_member(path: Any, year: int) -> str:
    """The name of the archive member that holds the table of `year`."""
    for suffix in TABLE_SUFFIXES:
        members = [m for m in tables.zip_members(path, suffix) if not m.endswith("/")]
        if members:
            return members[0]
    raise DataProblem([(f"the archive of {year} holds no table (looked for "
                        f"{' or '.join(TABLE_SUFFIXES)})")])


def counts_of(read: Reading, group: str) -> tuple:
    """(the accidents of `group`, the accidents of its comparison group)."""
    if group not in GROUPS:
        raise DataProblem([f"group {group!r} not in {tuple(GROUPS)}"])
    _label, belongs = GROUPS[group]
    inside = tuple(a for a in read.accidents if belongs(a))
    outside = () if group == WHOLE else tuple(a for a in read.accidents if not belongs(a))
    return inside, outside


def source_record(read: Reading) -> dict[str, Any]:
    """The provenance block of this source."""
    return {
        "unfallatlas": {
            "urls": [RAW.format(year=y) for y in read.years],
            "index": INDEX, "portal": PORTAL, "description": DESCRIPTION,
            "licence": "dl-de/by-2-0", "attribution": ATTRIBUTION,
            "reading": read.as_dict(),
            "finding_years": (
                "Die bundesweiten Dateien von "
                + ", ".join(str(y) for y in read.without_berlin)
                + " enthalten keinen einzigen Berliner Unfall; Berlin ist ab "
                + f"{FIRST_BERLIN_YEAR} im Unfallatlas enthalten"
            ) if read.without_berlin else None,
            "finding_columns": (
                "Die Spaltennamen wechseln zwischen den Jahrgängen (Straßenzustand bis 2020 "
                "STRZUSTAND, ab 2021 IstStrassenzustand; sonstige Beteiligte 2018 IstSonstig, "
                "danach IstSonstige); jedes Feld wird unter allen Namen gelesen, die es hatte"),
            "note": ("Der Unfallatlas enthält keinen Tag des Monats; jedes Merkmal dieses Use "
                     "Case lebt deshalb auf (Monat, Stunde) oder (Wochentag, Stunde)"),
        },
        "berliner_katalog": {
            "dataset": BERLIN_CATALOGUE, "csv": BERLIN_CSV,
            "finding": ("Die im Berliner Katalog verlinkte CSV der Polizei Berlin führt eine "
                        "Zeile je beteiligter Person eines einzelnen Jahres, ohne Lichtangabe "
                        "und ohne unfallbezogene Beteiligungskennzeichen; für diesen Use Case "
                        "ist deshalb der bundesweite Unfallatlas die Quelle. Abrufbarkeit "
                        "derselben URL mit derselben generischen Kennung: HTTP 403 am "
                        "15.12.2026, HTTP 200 (27 MB, text/csv) am 16.12.2026"),
        },
        "bezirke": {"source": "berlinlib.lor", "count": len(lor.NAMES)},
    }


def berlin_years(cache: Cache, *, refresh: bool = False) -> tuple[int, ...]:
    """The published years that can hold Berlin at all, youngest last (see `FIRST_BERLIN_YEAR`)."""
    return tuple(y for y in published_years(cache, refresh=refresh) if y >= FIRST_BERLIN_YEAR)


def published_years(cache: Cache, *, refresh: bool = False) -> tuple[int, ...]:
    """The years the product index lists, youngest last.

    The index is a small JSON document next to the archives; reading it keeps a run from guessing
    which years exist.
    """
    import json
    import re
    path = cache.fetch(INDEX, "unfallatlas_index.json", expect="json", refresh=refresh)
    payload = json.loads(path.read_text(encoding="utf-8"))
    found: set[int] = set()
    for entry in payload.get("datasets", []):
        match = re.search(r"(\d{4})", str(entry.get("name", "")))
        if match and any(str(f.get("name", "")).endswith("_CSV.zip")
                         for f in entry.get("files", [])):
            found.add(int(match.group(1)))
    if not found:
        raise DataProblem([f"the index at {INDEX} lists no CSV archive"])
    return tuple(sorted(found))


def group_labels(groups: Iterable[str]) -> dict[str, str]:
    return {key: GROUPS[key][0] for key in groups if key in GROUPS}

"""The residents matrix of the Amt für Statistik Berlin-Brandenburg, and the link that is dead.

The dataset is "Einwohnerinnen und Einwohner in Berlin in LOR-Planungsräumen", published once a
year with the reference date 31 December. Both catalogues -- Berlin's own and the federal one --
give the same resource URL for the CSV:

    https://www.statistik-berlin-brandenburg.de/opendata/EWR_L21_202512E_Matrix.csv

That URL answers **HTTP 200 with the agency's start page in HTML** (74 360 bytes, Content-Type
`text/html`, a Scrivito single-page application). It is not a 404, so a catalogue harvester sees
a live link; it is not a CSV either, so a reader gets a web page where a table was promised.
`check_link` measures exactly that, and `residents` reports it before falling back.

The file itself is served by the agency's own download host, under an opaque path that the
catalogue does not mention:

    https://download.statistik-berlin-brandenburg.de/c9771e49e9b212b3/f6a9c1df6163/EWR_L21_202512E_Matrix.csv

That path is recorded in `DIRECT`, one measured entry per reference date, because it cannot be
derived from anything: its two components are per-asset hashes (the same prefix with another
file name answers HTTP 403). For every other year the use case therefore asks the user for the
file by hand -- `Cache.adopt` takes it from there -- and says so with the URL, the measured
reason and the expected file name.

What the file contains
----------------------
One row per LOR planning room (542 rows for 31.12.2025, of which 2 carry `NA` in every count),
with the room's key, the district, and the residents counted twice over the age axis:

* 32 **fine** bands, `E_E00_01` … `E_E95_110`, each `lo` to under `hi` years;
* 9 **coarse** bands, `E_EU1` … `E_E80U110`, which tile the same axis.

Both tilings, the sex split and the total are consistent in every one of the 540 counted rows
(`Reading.checks`), which is worth measuring rather than assuming: the coarse bands are an
aggregate of the fine ones and could disagree with them.
"""
from __future__ import annotations

import csv
import itertools
import re
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from berlinlib import lor, numbers_de, tables
from berlinlib.cache import USER_AGENT, Cache, looks_like_html
from berlinlib.errors import DataProblem, SourceUnavailable

#: The reference date this use case is written against (year and month, as the file names it).
PERIOD = "202512"

CATALOGUE = ("https://daten.berlin.de/datensaetze/"
             "einwohnerinnen-und-einwohner-in-berlin-in-lor-planungsraumen-am-31-12-2025")
CKAN = ("https://datenregister.berlin.de/api/3/action/package_show"
        "?id=einwohnerinnen-und-einwohner-in-berlin-in-lor-planungsraumen-am-31-12-2025")
DESCRIPTION = ("https://www.statistik-berlin-brandenburg.de/opendata/"
               "Beschreibung_EWR_Datenpool_202311.pdf")

#: The resource URL both catalogues publish, as a template over the reference date.
CATALOGUE_CSV = "https://www.statistik-berlin-brandenburg.de/opendata/EWR_L21_{period}E_Matrix.csv"

#: Reference date -> the download URL that was measured to serve the file. Not derivable.
DIRECT: Mapping[str, str] = {
    "202512": ("https://download.statistik-berlin-brandenburg.de/"
               "c9771e49e9b212b3/f6a9c1df6163/EWR_L21_202512E_Matrix.csv"),
}

ATTRIBUTION = (
    "Einwohnerinnen und Einwohner in Berlin in LOR-Planungsräumen am 31.12.2025: Amt für "
    f"Statistik Berlin-Brandenburg, Creative Commons Namensnennung (CC BY), {CATALOGUE}; Daten "
    "unverändert übernommen und je Planungsraum zu Altersprofilen zusammengefasst."
)

#: The columns every row must carry, whatever else the file holds.
COLUMNS = ("ZEIT", "RAUMID", "BEZ", "PGR", "BZR", "PLR", "E_E", "E_EM", "E_EW")

#: What the agency writes where it publishes no number.
WITHHELD = "NA"

_FINE = re.compile(r"E_E(\d+)_(\d+)")
_COARSE = re.compile(r"E_E(?:U(\d+)|(\d+)U(\d+))")


def filename(period: str = PERIOD) -> str:
    """The name the file is cached under."""
    return f"afs_ewr_l21_{period}E_matrix.csv"


def catalogue_url(period: str = PERIOD) -> str:
    return CATALOGUE_CSV.format(period=period)


def reference_date(period: str) -> str:
    """The reference date a period stands for, as the report prints it."""
    if len(period) == 6 and period.isdigit():
        return f"31.{period[4:]}.{period[:4]}"
    return period


@dataclass(frozen=True, order=True)
class AgeBand:
    """One age band of the axis: `lo` years to under `hi` years, as one column of the file."""
    lo: int
    hi: int
    column: str

    @property
    def width(self) -> int:
        """How many years of life the band covers."""
        return self.hi - self.lo

    @property
    def label(self) -> str:
        return f"{self.lo} bis unter {self.hi}"


def _fine_bands(fieldnames: Sequence[str]) -> tuple[AgeBand, ...]:
    """The bands named `E_E<lo>_<hi>`, e.g. `E_E00_01` for the first year of life."""
    out = []
    for column in fieldnames:
        match = _FINE.fullmatch(column.strip())
        if match is not None:
            out.append(AgeBand(lo=int(match.group(1)), hi=int(match.group(2)),
                               column=column.strip()))
    return tuple(sorted(out))


def _coarse_bands(fieldnames: Sequence[str]) -> tuple[AgeBand, ...]:
    """The bands named `E_EU<hi>` (under `hi`) and `E_E<lo>U<hi>` (`lo` to under `hi`)."""
    out = []
    for column in fieldnames:
        match = _COARSE.fullmatch(column.strip())
        if match is None:
            continue
        under, lo, hi = match.groups()
        band = (AgeBand(lo=0, hi=int(under), column=column.strip()) if under is not None
                else AgeBand(lo=int(lo), hi=int(hi), column=column.strip()))
        out.append(band)
    return tuple(sorted(out))


def _tiles(bands: Sequence[AgeBand], what: str) -> list[str]:
    """Every way `bands` fails to tile the age axis from 0 upwards, as problems."""
    problems = []
    if not bands:
        return [f"{what}: the file has no age band column"]
    if bands[0].lo != 0:
        problems.append(f"{what}: the axis starts at {bands[0].lo}, not at 0")
    for earlier, later in itertools.pairwise(bands):
        if earlier.hi != later.lo:
            problems.append(f"{what}: {earlier.column} ends at {earlier.hi}, "
                            f"{later.column} starts at {later.lo}")
    if any(band.width <= 0 for band in bands):
        problems.append(f"{what}: a band ends before it starts")
    return problems


def parse_bands(fieldnames: Sequence[str]) -> tuple[tuple[AgeBand, ...], tuple[AgeBand, ...]]:
    """The fine and the coarse age tiling, read from the header and checked for gaps.

    Nothing about the tiling is hard-coded: a year that publishes other bands is read as it is,
    and a year whose bands leave a gap or overlap raises `DataProblem` instead of being summed
    into a wrong profile.
    """
    fine, coarse = _fine_bands(fieldnames), _coarse_bands(fieldnames)
    problems = _tiles(fine, "feine Altersklassen") + _tiles(coarse, "grobe Altersklassen")
    if fine and coarse and fine[-1].hi != coarse[-1].hi:
        problems.append(f"feine Klassen enden bei {fine[-1].hi}, grobe bei {coarse[-1].hi}")
    if problems:
        raise DataProblem(problems)
    return fine, coarse


def coarse_index(fine: Sequence[AgeBand], coarse: Sequence[AgeBand]) -> tuple[int, ...]:
    """For every fine band the coarse band that contains it.

    This is the publisher's own aggregation, read off the two tilings rather than assumed, and
    it is what the analysis uses as its baseline: the coarse class is what a hypothesis about
    the fine axis has to beat.
    """
    out, problems = [], []
    for band in fine:
        inside = [i for i, wide in enumerate(coarse) if wide.lo <= band.lo and band.hi <= wide.hi]
        if len(inside) != 1:
            problems.append(f"{band.column} liegt in {len(inside)} groben Klassen, nicht in einer")
            out.append(0)
            continue
        out.append(inside[0])
    if problems:
        raise DataProblem(problems)
    return tuple(out)


@dataclass(frozen=True)
class Room:
    """One LOR planning room: where it is, how many people live there, and their ages."""
    raumid: str
    district_id: str
    prognosis: str
    region: str
    plr: str
    total: int
    male: int
    female: int
    fine: tuple[int, ...]
    coarse: tuple[int, ...]

    @property
    def district(self) -> str:
        return lor.DISTRICTS[self.district_id]

    @property
    def region_id(self) -> str:
        """The six-digit key of the Bezirksregion this room belongs to."""
        return self.raumid[:6]

    @property
    def prognosis_id(self) -> str:
        """The four-digit key of the Prognoseraum this room belongs to."""
        return self.raumid[:4]


@dataclass
class Reading:
    """Every room read, the two tilings, and what the file says about itself."""
    period: str = PERIOD
    rooms: list = field(default_factory=list)
    fine: tuple = ()
    coarse: tuple = ()
    index: tuple = ()
    rows: int = 0
    withheld: list = field(default_factory=list)       # RAUMIDs published as NA
    unknown_district: int = 0
    served_by: str = ""
    catalogue_note: str | None = None
    checks: dict = field(default_factory=dict)         # check name -> rooms that fail it
    notes: list = field(default_factory=list)

    @property
    def residents(self) -> int:
        return sum(room.total for room in self.rooms)

    @property
    def balanced(self) -> bool:
        return self.rows == len(self.rooms) + len(self.withheld) + self.unknown_district

    @property
    def consistent(self) -> bool:
        """True when every published row agrees with itself (see `check`)."""
        return not any(self.checks.values())

    def districts(self) -> list[str]:
        return sorted({room.district for room in self.rooms})

    def as_dict(self) -> dict:
        return {"stichtag": reference_date(self.period), "zeilen": self.rows,
                "planungsraeume": len(self.rooms), "einwohner": self.residents,
                "ohne_angabe": list(self.withheld), "unbekannter_bezirk": self.unknown_district,
                "bezirke": len(self.districts()),
                "bezirksregionen": len({r.region_id for r in self.rooms}),
                "feine_altersklassen": len(self.fine), "grobe_altersklassen": len(self.coarse),
                "gelesen_von": self.served_by, "katalogbefund": self.catalogue_note,
                "pruefsummen_verletzt": {k: len(v) for k, v in self.checks.items()},
                "hinweise": list(self.notes)}

    def summary(self) -> str:
        return (f"{numbers_de.thousands(self.residents)} Einwohner in "
                f"{len(self.rooms)} Planungsräumen, {len(self.fine)} Altersklassen, "
                f"Stichtag {reference_date(self.period)}")


#: The row checks, each a reason the published numbers would contradict each other.
CHECKS = ("feine_klassen_gegen_summe", "grobe_klassen_gegen_summe", "geschlechter_gegen_summe",
          "grobe_gegen_feine_klassen")


def check(room: Room, index: Sequence[int], coarse: Sequence[AgeBand]) -> list[str]:
    """Every published identity this room violates, by name (empty for a consistent row)."""
    failed = []
    if sum(room.fine) != room.total:
        failed.append(CHECKS[0])
    if sum(room.coarse) != room.total:
        failed.append(CHECKS[1])
    if room.male + room.female != room.total:
        failed.append(CHECKS[2])
    rolled = [0] * len(coarse)
    for position, value in enumerate(room.fine):
        rolled[index[position]] += value
    if tuple(rolled) != tuple(room.coarse):
        failed.append(CHECKS[3])
    return failed


def _counts(row: Mapping[str, str], bands: Sequence[AgeBand]) -> tuple[int, ...] | None:
    """The counts of one row over `bands`, or None if any of them is withheld."""
    out = []
    for band in bands:
        value = tables.to_int(row.get(band.column, ""))
        if value is None:
            return None
        out.append(value)
    return tuple(out)


def _room(row: Mapping[str, str], fine: Sequence[AgeBand],
          coarse: Sequence[AgeBand]) -> Room | None:
    """One row as a `Room`, or None if it carries no numbers."""
    total = tables.to_int(row["E_E"])
    male, female = tables.to_int(row["E_EM"]), tables.to_int(row["E_EW"])
    fine_counts, coarse_counts = _counts(row, fine), _counts(row, coarse)
    if total is None or male is None or female is None:
        return None
    if fine_counts is None or coarse_counts is None:
        return None
    return Room(raumid=row["RAUMID"].strip(), district_id=row["BEZ"].strip(),
                prognosis=row["PGR"].strip(), region=row["BZR"].strip(), plr=row["PLR"].strip(),
                total=total, male=male, female=female, fine=fine_counts, coarse=coarse_counts)


def read_matrix(path: str | Path, *, period: str = PERIOD) -> Reading:
    """Read a residents matrix from a file, whatever served it."""
    encoding = tables.detect_encoding(path)
    with tables.open_text(path, encoding=encoding) as handle:
        reader = csv.DictReader(handle, delimiter=";")
        header = [name.strip() for name in (reader.fieldnames or [])]
        missing = [name for name in COLUMNS if name not in header]
        if missing:
            raise DataProblem([f"{path}: the file has no column {name!r}" for name in missing])
        fine, coarse = parse_bands(header)
        out = Reading(period=period, fine=fine, coarse=coarse,
                      index=coarse_index(fine, coarse))
        out.checks = {name: [] for name in CHECKS}
        for row in reader:
            out.rows += 1
            if lor.district_name(row["RAUMID"]) is None or row["BEZ"].strip() not in lor.DISTRICTS:
                out.unknown_district += 1
                continue
            room = _room(row, fine, coarse)
            if room is None:
                out.withheld.append(row["RAUMID"].strip())
                continue
            for failed in check(room, out.index, coarse):
                out.checks[failed].append(room.raumid)
            out.rooms.append(room)
    if not out.rooms:
        raise DataProblem([f"{path}: not one planning room carries a resident count"])
    if out.withheld:
        out.notes.append(
            f"{len(out.withheld)} Planungsräume sind mit '{WITHHELD}' veröffentlicht, also ohne "
            f"jede Zahl: {', '.join(sorted(out.withheld))}")
    return out


# --- what the catalogued link actually does ----------------------------------------------------

@dataclass(frozen=True)
class LinkCheck:
    """What a catalogued URL answered, measured rather than assumed."""
    url: str
    status: object
    content_type: str | None
    serves: str
    detail: str = ""

    def as_row(self) -> list[object]:
        return [self.url, self.status, self.content_type or "", self.serves, self.detail]


LINK_HEADER = ("url", "status", "content_type", "liefert", "befund")


def check_link(url: str, *, timeout: float = 60.0) -> LinkCheck:
    """Fetch the first bytes of `url` and report what came back.

    Only the first kilobyte is read: enough to tell a CSV from a web page, and no more traffic
    than a reader of the catalogue would cause anyway.
    """
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            head = response.read(1024)
            content_type = response.headers.get("Content-Type")
            if looks_like_html(head):
                return LinkCheck(url, response.status, content_type, "HTML",
                                 "der Link ist als CSV katalogisiert, liefert aber eine Webseite")
            return LinkCheck(url, response.status, content_type, "CSV",
                             "der Link liefert die Datei")
    except urllib.error.HTTPError as err:
        return LinkCheck(url, err.code, None, "Fehler", str(err.reason))
    except (urllib.error.URLError, TimeoutError, OSError) as err:
        return LinkCheck(url, "", None, "Fehler", str(err))


def links_of(period: str = PERIOD) -> tuple[str, ...]:
    """The URLs a run checks: the catalogued one, and the direct one if there is a measured one."""
    direct = DIRECT.get(period)
    return (catalogue_url(period),) if direct is None else (catalogue_url(period), direct)


# --- getting the file ---------------------------------------------------------------------------

def _recorded_url(cache: Cache, name: str) -> str:
    for entry in cache.manifest():
        if entry.name == name:
            return entry.url or str(cache.root / name)
    return str(cache.root / name)


def _remedy(period: str) -> str:
    return (f"die Datei {catalogue_url(period)} von Hand herunterladen (im Portal unter "
            f"'Open Data') und als {filename(period)} im Cache-Verzeichnis ablegen")


def fetch_matrix(cache: Cache, period: str = PERIOD, *,
                 refresh: bool = False) -> tuple[Path, str, str | None]:
    """The cached file, the URL that served it, and what the catalogued link did instead.

    The catalogued link is tried first -- it is the one a reader of the catalogue would use, and
    only trying it can measure what it does. If it serves a web page, the measured direct link
    of that reference date is used and the finding is passed on; if there is none, the user is
    told which file to place where.
    """
    name = filename(period)
    cached = cache.local(name)
    if cached is not None and not refresh:
        return cached, _recorded_url(cache, name), None
    try:
        return cache.fetch(catalogue_url(period), name, expect="csv", refresh=refresh,
                           remedy=_remedy(period)), catalogue_url(period), None
    except SourceUnavailable as broken:
        direct = DIRECT.get(period)
        if direct is None:
            raise
        note = f"{broken.url}: {broken.detail}"
        path = cache.fetch(direct, name, expect="csv", refresh=refresh, remedy=_remedy(period))
        return path, direct, note


def residents(cache: Cache, period: str = PERIOD, *, refresh: bool = False) -> Reading:
    """Every planning room's age profile at one reference date."""
    path, served, note = fetch_matrix(cache, period, refresh=refresh)
    out = read_matrix(path, period=period)
    out.served_by, out.catalogue_note = served, note
    if note is not None:
        out.notes.append(
            f"Der katalogisierte Link liefert keine CSV-Datei ({note}); gelesen wurde die "
            f"Datei vom Download-Server des Amtes: {served}")
    return out


def source_record(reading: Reading | None = None) -> dict[str, str]:
    """The provenance entry for a report."""
    period = reading.period if reading is not None else PERIOD
    return {
        "datensatz": ("Einwohnerinnen und Einwohner in Berlin in LOR-Planungsräumen am "
                      f"{reference_date(period)}"),
        "katalog": CATALOGUE,
        "katalog_api": CKAN,
        "katalogisierte_datei": catalogue_url(period),
        "tatsaechlich_gelesen": (reading.served_by if reading is not None
                                 else DIRECT.get(period, "")),
        "datensatzbeschreibung": DESCRIPTION,
        "stichtag": reference_date(period),
        "lizenz": "CC BY (Creative Commons Namensnennung, ohne Versionsangabe im Katalog)",
        "quellenvermerk": ATTRIBUTION,
    }

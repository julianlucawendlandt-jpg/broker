"""The police bicycle-theft file: one row per reported theft, with a period, not an hour.

    https://www.polizei-berlin.eu/Fahrraddiebstahl/Fahrraddiebstahl.csv

The file is a rolling window: the current year up to the day before the update, plus the whole
previous year "sofern sich die Tatzeit (bei Tatzeiträumen) auf maximal drei Tage eingrenzen
lässt" (the catalogue's own words). Measured on the file, **no** record of either year has a
period longer than 72 hours, so both years are under the same cap -- which is what makes the
two years comparable at all, and is checked by a `network` test rather than assumed.

Place is given as the eight-digit LOR key and nothing else (see `berlinlib.lor`); there is no
street, no coordinate. Time is given as two (date, hour) pairs: the start and the end of the
period in which the theft must have happened.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass, field

from berlinlib import lor, numbers_de, tables
from berlinlib.cache import Cache
from berlinlib.errors import DataProblem

URL = "https://www.polizei-berlin.eu/Fahrraddiebstahl/Fahrraddiebstahl.csv"
CATALOGUE = "https://daten.berlin.de/datensaetze/fahrraddiebstahl-in-berlin"
DESCRIPTION = "https://www.berlin.de/polizei/_assets/dienststellen/lka/datensatzbeschreibung.pdf"
FILENAME = "polizei_fahrraddiebstahl.csv"

ATTRIBUTION = (
    "Fahrraddiebstahl in Berlin: Polizei Berlin, Landeskriminalamt St 14, Creative Commons "
    f"Namensnennung 4.0 (CC BY), {CATALOGUE}; Daten unverändert übernommen und für die "
    "Auswertung zu Stundenprofilen je Bezirk und Monat zusammengefasst."
)

COLUMNS = ("ANGELEGT_AM", "TATZEIT_ANFANG_DATUM", "TATZEIT_ANFANG_STUNDE",
           "TATZEIT_ENDE_DATUM", "TATZEIT_ENDE_STUNDE", "LOR", "SCHADENSHOEHE", "VERSUCH",
           "ART_DES_FAHRRADS", "DELIKT", "ERFASSUNGSGRUND")

#: The two offences the file holds; the second is a theft from a cellar or attic, which happens
#: behind a door and says nothing about the hour a bicycle stood in the street.
THEFT = "Fahrraddiebstahl"
BURGLARY = "Keller- und Bodeneinbruch"

#: The longest period the published file contains, per the catalogue's own description.
CAP_HOURS = 72


@dataclass(frozen=True)
class Theft:
    """One reported theft: a place, a period and what was taken."""
    reported: dt.date
    start: dt.datetime
    end: dt.datetime
    lor: str
    damage: int | None
    attempt: bool
    kind: str
    offence: str

    @property
    def hours(self) -> int:
        """The width of the period in whole hours (0 when start and end are the same hour)."""
        return int((self.end - self.start).total_seconds() // 3600)

    @property
    def midpoint(self) -> dt.datetime:
        """The middle of the period, truncated to the hour: the single best guess there is."""
        return self.start + dt.timedelta(hours=self.hours // 2)

    @property
    def district(self) -> str | None:
        return lor.district_name(self.lor)

    @property
    def region(self) -> str | None:
        return lor.region_id(self.lor)


@dataclass
class Reading:
    """Every theft read, and every row that was not one, with its reason."""
    thefts: list = field(default_factory=list)
    rows: int = 0
    no_time: int = 0
    reversed_period: int = 0
    unknown_lor: int = 0
    other_offence: int = 0
    attempt: int = 0

    @property
    def balanced(self) -> bool:
        return self.rows == (len(self.thefts) + self.no_time + self.reversed_period
                             + self.unknown_lor + self.other_offence + self.attempt)

    @property
    def window(self) -> tuple[dt.date, dt.date] | None:
        if not self.thefts:
            return None
        return (min(t.start.date() for t in self.thefts),
                max(t.end.date() for t in self.thefts))

    @property
    def reported_until(self) -> dt.date | None:
        return max((t.reported for t in self.thefts), default=None)

    def as_dict(self) -> dict:
        window = self.window
        return {"zeilen": self.rows, "diebstaehle": len(self.thefts),
                "ohne_tatzeit": self.no_time, "tatzeit_verdreht": self.reversed_period,
                "unbekannter_lor": self.unknown_lor, "andere_tat": self.other_offence,
                "versuch": self.attempt,
                "tatzeit_von": window[0].isoformat() if window else None,
                "tatzeit_bis": window[1].isoformat() if window else None,
                "erfasst_bis": (self.reported_until.isoformat()
                                if self.reported_until else None)}

    def summary(self) -> str:
        window = self.window
        span = f"{window[0].isoformat()} bis {window[1].isoformat()}" if window else "leer"
        count = numbers_de.thousands(len(self.thefts))
        return f"{count} Diebstähle aus {self.rows} Zeilen, Tatzeit {span}"


def _date(text: str) -> dt.date | None:
    """A date in the file's German format, or None."""
    try:
        return dt.datetime.strptime(text.strip(), "%d.%m.%Y").date()
    except ValueError:
        return None


def _moment(date_text: str, hour_text: str) -> dt.datetime | None:
    """A (date, hour) pair as a local clock moment, or None if either field is not one."""
    day = _date(date_text)
    hour = tables.to_int(hour_text)
    if day is None or hour is None or not 0 <= hour <= 23:
        return None
    return dt.datetime.combine(day, dt.time(hour))


def thefts(cache: Cache, *, offences: Sequence[str] = (THEFT,), with_attempts: bool = False,
           refresh: bool = False) -> Reading:
    """Every theft in the published file, with the account of what was left out.

    `offences` selects the offence (by default only `Fahrraddiebstahl`, not thefts from a
    cellar); `with_attempts` keeps attempted thefts, which by default are left out because
    nothing was taken.
    """
    path = cache.fetch(URL, FILENAME, expect="csv", refresh=refresh)
    encoding = tables.detect_encoding(path)
    wanted = set(offences)
    out = Reading()
    for row in tables.read_rows(path, encoding=encoding, required=COLUMNS):
        out.rows += 1
        if row["DELIKT"] not in wanted:
            out.other_offence += 1
            continue
        if not with_attempts and row["VERSUCH"].strip().lower() == "ja":
            out.attempt += 1
            continue
        if lor.district_name(row["LOR"]) is None:
            out.unknown_lor += 1
            continue
        start = _moment(row["TATZEIT_ANFANG_DATUM"], row["TATZEIT_ANFANG_STUNDE"])
        end = _moment(row["TATZEIT_ENDE_DATUM"], row["TATZEIT_ENDE_STUNDE"])
        reported = _date(row["ANGELEGT_AM"])
        if start is None or end is None or reported is None:
            out.no_time += 1
            continue
        if end < start:
            out.reversed_period += 1
            continue
        out.thefts.append(Theft(reported=reported, start=start, end=end, lor=row["LOR"].strip(),
                                damage=tables.to_int(row["SCHADENSHOEHE"]),
                                attempt=row["VERSUCH"].strip().lower() == "ja",
                                kind=row["ART_DES_FAHRRADS"], offence=row["DELIKT"]))
    if not out.thefts:
        raise DataProblem([f"{path}: no theft of {sorted(wanted)} in the file"])
    return out


def source_record(reading: Reading | None = None) -> dict[str, str]:
    """The provenance entry for a report."""
    window = reading.window if reading is not None else None
    return {
        "datensatz": "Fahrraddiebstahl in Berlin (Planungsraumebene, tagesaktuell)",
        "katalog": CATALOGUE,
        "original": URL,
        "datensatzbeschreibung": DESCRIPTION,
        "zeitraum": (f"{window[0].isoformat()} bis {window[1].isoformat()}"
                     if window else "unbekannt"),
        "lizenz": "CC BY",
        "quellenvermerk": ATTRIBUTION,
    }

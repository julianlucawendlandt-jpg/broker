"""Layer 2: hourly rainfall and daily maximum temperature from the DWD open data server.

The weather is the one input the Berlin catalogue does not hold, so it is a named external
source under clause 3.1 of the competition terms: Deutscher Wetterdienst (DWD), Climate Data
Center, station Berlin-Tempelhof (00433), freely usable with attribution.

Two things this module gets right because the rest of the analysis depends on it:

- **Time zone.** DWD stamps *hourly* observations in UTC and *daily* ones in local time. An
  hourly series is converted to Berlin local clock hours here, once, so every use case that
  joins weather to a count hour joins the same hour the counter recorded.
- **Missing values.** DWD writes -999. Those become absent keys, never zeros: "no measurement"
  and "no rain" are different, and a zero would silently become a counted dry hour.

Each station series is assembled from the `historical` archive plus the `recent` file, which
overlap; the recent file wins where they do, because it carries the later quality check.
"""
from __future__ import annotations

import datetime as dt
import re
from collections.abc import Mapping
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from . import tables
from .cache import Cache
from .errors import SourceUnavailable

CDC = "https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate"
TEMPELHOF = "00433"
BERLIN_TZ = ZoneInfo("Europe/Berlin")

#: Source note required by the DWD terms of use.
ATTRIBUTION = ("Deutscher Wetterdienst (DWD), Climate Data Center, Station Berlin-Tempelhof "
               "(00433); frei nutzbar mit Quellenangabe")


@dataclass(frozen=True)
class Series:
    """One station series with the files it came from."""
    values: Mapping
    sources: tuple[str, ...]
    station: str
    quantity: str

    def __len__(self) -> int:
        return len(self.values)


def _index(cache: Cache, folder: str) -> str:
    """The directory listing of a CDC folder, cached."""
    name = f"dwd/index_{folder.replace('/', '_')}.html"
    path = cache.fetch(f"{CDC}/{folder}/", name, expect="any")
    return path.read_text(encoding="utf-8", errors="replace")


def _archive_name(cache: Cache, folder: str, pattern: str) -> str:
    """The single file in `folder` matching `pattern` (a regular expression)."""
    listing = _index(cache, folder)
    found = sorted(set(re.findall(pattern, listing)))
    if not found:
        raise SourceUnavailable(f"{CDC}/{folder}/",
                                f"no file matching {pattern!r} in the directory listing",
                                "check the station id and the folder on opendata.dwd.de")
    return found[-1]


def _product_member(path: str) -> str:
    """The `produkt_*.txt` member of a DWD station zip."""
    members = [m for m in tables.zip_members(path, ".txt") if "produkt" in m.lower()]
    if not members:
        raise SourceUnavailable(str(path), "the archive holds no produkt_*.txt member")
    return members[0]


def _read_product(path: str, column: str) -> list[tuple[str, float]]:
    """[(MESS_DATUM, value)] of one column, missing values (-999) left out."""
    rows = []
    for row in tables.read_rows(path, delimiter=";", encoding="auto",
                                member=_product_member(path),
                                required=["MESS_DATUM", column]):
        value = tables.to_float(row[column])
        if value is not None:
            rows.append((row["MESS_DATUM"], value))
    return rows


def hourly_precipitation(cache: Cache, station: str = TEMPELHOF) -> Series:
    """{(local date, local hour): millimetres} of rainfall at `station`.

    Column R1 of the DWD hourly precipitation product. MESS_DATUM is UTC and names the hour
    *ending* at that stamp, so the hour beginning at it is the one before; both the shift and
    the conversion to Berlin local time happen here.
    """
    files = [
        ("hourly/precipitation/historical",
         _archive_name(cache, "hourly/precipitation/historical",
                       rf"stundenwerte_RR_{station}_\d+_\d+_hist\.zip")),
        ("hourly/precipitation/recent", f"stundenwerte_RR_{station}_akt.zip"),
    ]
    values: dict[tuple[dt.date, int], float] = {}
    used = []
    for folder, name in files:
        path = cache.fetch(f"{CDC}/{folder}/{name}", f"dwd/{name}", expect="zip")
        used.append(name)
        for stamp, millimetres in _read_product(str(path), "R1"):
            end = dt.datetime.strptime(stamp, "%Y%m%d%H").replace(tzinfo=dt.UTC)
            local = (end - dt.timedelta(hours=1)).astimezone(BERLIN_TZ)
            values[(local.date(), local.hour)] = millimetres
    return Series(values=values, sources=tuple(used), station=station,
                  quantity="precipitation_mm_per_hour")


def daily_climate(cache: Cache, column: str, quantity: str,
                  station: str = TEMPELHOF) -> Series:
    """{local date: value} of one column of the DWD daily climate product at `station`.

    MESS_DATUM of that product is already the local day, so no conversion is needed. A missing
    measurement (-999 in the file) is simply absent from the mapping, never a zero.
    """
    files = [
        ("daily/kl/historical",
         _archive_name(cache, "daily/kl/historical",
                       rf"tageswerte_KL_{station}_\d+_\d+_hist\.zip")),
        ("daily/kl/recent", f"tageswerte_KL_{station}_akt.zip"),
    ]
    values: dict[dt.date, float] = {}
    used = []
    for folder, name in files:
        path = cache.fetch(f"{CDC}/{folder}/{name}", f"dwd/{name}", expect="zip")
        used.append(name)
        for stamp, value in _read_product(str(path), column):
            values[dt.datetime.strptime(stamp, "%Y%m%d").date()] = value
    return Series(values=values, sources=tuple(used), station=station, quantity=quantity)


def daily_max_temperature(cache: Cache, station: str = TEMPELHOF) -> Series:
    """{local date: maximum air temperature in degrees Celsius} at `station` (column TXK)."""
    return daily_climate(cache, "TXK", "max_air_temperature_celsius", station)


def daily_precipitation(cache: Cache, station: str = TEMPELHOF) -> Series:
    """{local date: millimetres of rainfall} at `station` (column RSK)."""
    return daily_climate(cache, "RSK", "precipitation_mm_per_day", station)

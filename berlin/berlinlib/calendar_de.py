"""Layer 1: Berlin's public holidays and school holidays as per-day indicators.

Two sources, and the use cases always know which one they got:

- computed: Berlin's public holidays follow fixed dates plus the Easter rule, so they are
  derived here exactly, without a network call. This is the default and the test oracle.
- OpenHolidays: the official open holiday calendar (openholidaysapi.org) also publishes the
  *school* holidays of every German Land, which no rule derives. They are fetched once per year
  into the cache, so a run is reproducible and the provenance is recorded.

Without the network, `school_holidays` reports that it has no data rather than guessing: a use
case that cannot get the school calendar drops that hypothesis and says so.
"""
from __future__ import annotations

import datetime as dt
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache

from .cache import Cache
from .errors import SourceUnavailable

OPEN_HOLIDAYS = "https://openholidaysapi.org"
BERLIN = "DE-BE"

#: Public holidays that fall on a fixed date, and the first year each has been one in Berlin.
_FIXED: tuple[tuple[int, int, str, int], ...] = (
    (1, 1, "Neujahr", 1900),
    (3, 8, "Internationaler Frauentag", 2019),
    (5, 1, "Tag der Arbeit", 1900),
    (10, 3, "Tag der Deutschen Einheit", 1990),
    (12, 25, "1. Weihnachtstag", 1900),
    (12, 26, "2. Weihnachtstag", 1900),
)

#: Holidays granted once, for an anniversary.
_ONE_OFF: Mapping[dt.date, str] = {
    dt.date(2017, 10, 31): "Reformationstag (500 Jahre, einmalig)",
    dt.date(2020, 5, 8): "Tag der Befreiung (75 Jahre, einmalig)",
    dt.date(2025, 5, 8): "Tag der Befreiung (80 Jahre, einmalig)",
}

#: Offsets from Easter Sunday of the movable public holidays in Berlin.
_MOVABLE: tuple[tuple[int, str], ...] = (
    (-2, "Karfreitag"), (1, "Ostermontag"), (39, "Christi Himmelfahrt"), (50, "Pfingstmontag"),
)


def easter_sunday(year: int) -> dt.date:
    """Easter Sunday of `year` in the Gregorian calendar (anonymous Gregorian algorithm)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    m = (a + 11 * h) // 319
    r = (2 * e + 2 * i - h + m - k + 32) % 7
    month = (h - m + r + 90) // 25
    day = (h - m + r + month + 19) % 32
    return dt.date(year, month, day)


@lru_cache(maxsize=64)
def public_holidays(year: int) -> Mapping[dt.date, str]:
    """{date: name} of Berlin's public holidays in `year`, computed from the rules."""
    out: dict[dt.date, str] = {}
    for month, day, name, since in _FIXED:
        if year >= since:
            out[dt.date(year, month, day)] = name
    easter = easter_sunday(year)
    for offset, name in _MOVABLE:
        out[easter + dt.timedelta(days=offset)] = name
    for date, name in _ONE_OFF.items():
        if date.year == year:
            out[date] = name
    return dict(sorted(out.items()))


def is_public_holiday(date: dt.date) -> bool:
    return date in public_holidays(date.year)


@dataclass(frozen=True)
class HolidayPeriod:
    """One school holiday period, both bounds inclusive."""
    start: dt.date
    end: dt.date
    name: str

    def contains(self, date: dt.date) -> bool:
        return self.start <= date <= self.end


def _parse_periods(payload: Iterable[Mapping]) -> list[HolidayPeriod]:
    out = []
    for item in payload:
        names = item.get("name") or []
        text = names[0].get("text", "Ferien") if names else "Ferien"
        out.append(HolidayPeriod(start=dt.date.fromisoformat(item["startDate"]),
                                 end=dt.date.fromisoformat(item["endDate"]), name=text))
    return sorted(out, key=lambda p: (p.start, p.end, p.name))


def school_holidays(year: int, cache: Cache) -> list[HolidayPeriod]:
    """Berlin's school holiday periods overlapping `year`, from OpenHolidays via the cache.

    Raises SourceUnavailable if neither the cache nor the network has them; the caller decides
    whether to drop the hypothesis that needs them.
    """
    name = f"openholidays/school_{BERLIN}_{year}.json"
    url = (f"{OPEN_HOLIDAYS}/SchoolHolidays?countryIsoCode=DE&subdivisionCode={BERLIN}"
           f"&languageIsoCode=DE&validFrom={year}-01-01&validTo={year}-12-31")
    path = cache.fetch(url, name, expect="json",
                       remedy="school holidays are optional: the use case drops the "
                              "school-holiday hypothesis and records that it did")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise SourceUnavailable(url, "the answer is not a list of holiday periods")
    return _parse_periods(payload)


def school_holiday_days(years: Iterable[int], cache: Cache) -> set[dt.date]:
    """Every date in `years` that is a Berlin school holiday (or a school-free day).

    A period reaching into the next year is counted in both, which is why Christmas holidays
    are returned for the year they start in and the year they end in.
    """
    days: set[dt.date] = set()
    for year in sorted(set(years)):
        for period in school_holidays(year, cache):
            day = period.start
            while day <= period.end:
                days.add(day)
                day += dt.timedelta(days=1)
    return days


def dates_of_year(year: int) -> list[dt.date]:
    """Every date of `year`, 1 January first."""
    start, end = dt.date(year, 1, 1), dt.date(year, 12, 31)
    return [start + dt.timedelta(days=k) for k in range((end - start).days + 1)]

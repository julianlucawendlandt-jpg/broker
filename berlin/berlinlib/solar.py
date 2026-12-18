"""Layer 1: sunrise and sunset over Berlin, and how much of a clock hour is dark.

The NOAA solar position algorithm, accurate to well under a minute at Berlin's latitude -- far
finer than the hourly grid the use cases work on. Nothing is downloaded, so darkness is a
hypothesis that needs no external data source and raises no licence question.

Why it matters to the framework: sunset walks across the clock over the year, so a darkness
feature is not collinear with a fixed hour-of-day baseline. The daylight-saving switch adds a
one-hour jump, a natural experiment inside the same data.
"""
from __future__ import annotations

import datetime as dt
import math
from functools import lru_cache
from zoneinfo import ZoneInfo

#: Berlin city centre; a few kilometres change sunrise by seconds, not minutes.
BERLIN_LAT = 52.520
BERLIN_LON = 13.405
BERLIN_TZ = ZoneInfo("Europe/Berlin")

#: Zenith of the sun's centre at sunrise/sunset, including refraction and the solar radius.
SUNRISE_ZENITH = 90.833

#: Returned when the sun does not rise or set on that date (never happens in Berlin).
POLAR = None


def _fractional_year(day_of_year: int, hour: float) -> float:
    return 2.0 * math.pi / 365.0 * (day_of_year - 1 + (hour - 12.0) / 24.0)


def equation_of_time(gamma: float) -> float:
    """The equation of time in minutes (NOAA)."""
    return 229.18 * (0.000075 + 0.001868 * math.cos(gamma) - 0.032077 * math.sin(gamma)
                     - 0.014615 * math.cos(2 * gamma) - 0.040849 * math.sin(2 * gamma))


def solar_declination(gamma: float) -> float:
    """The sun's declination in radians (NOAA)."""
    return (0.006918 - 0.399912 * math.cos(gamma) + 0.070257 * math.sin(gamma)
            - 0.006758 * math.cos(2 * gamma) + 0.000907 * math.sin(2 * gamma)
            - 0.002697 * math.cos(3 * gamma) + 0.00148 * math.sin(3 * gamma))


@lru_cache(maxsize=8192)
def sun_times(date: dt.date, lat: float = BERLIN_LAT,
              lon: float = BERLIN_LON) -> tuple[dt.datetime, dt.datetime] | None:
    """(sunrise, sunset) of `date` as local Berlin times, or None if the sun stays up or down.

    Both are the moments the sun's centre passes `SUNRISE_ZENITH`, computed in UTC and then
    converted, so the daylight-saving switch is handled by the time zone, not by this code.
    """
    gamma = _fractional_year(date.timetuple().tm_yday, 12.0)
    eqtime, decl = equation_of_time(gamma), solar_declination(gamma)
    phi, zenith = math.radians(lat), math.radians(SUNRISE_ZENITH)
    cos_ha = (math.cos(zenith) / (math.cos(phi) * math.cos(decl))) - math.tan(phi) * math.tan(decl)
    if not -1.0 <= cos_ha <= 1.0:
        return POLAR
    ha = math.degrees(math.acos(cos_ha))
    midnight = dt.datetime(date.year, date.month, date.day, tzinfo=dt.UTC)

    def at(minutes: float) -> dt.datetime:
        return (midnight + dt.timedelta(minutes=minutes)).astimezone(BERLIN_TZ)

    return at(720.0 - 4.0 * (lon + ha) - eqtime), at(720.0 - 4.0 * (lon - ha) - eqtime)


def dark_fraction(date: dt.date, hour: int, lat: float = BERLIN_LAT,
                  lon: float = BERLIN_LON) -> float:
    """The share of local clock hour [hour, hour + 1) of `date` in which the sun is below the
    horizon, between 0 and 1.

    The hour is taken on the local clock, so the 23-hour and 25-hour days of the daylight-saving
    switch are handled by whichever local hours exist; a non-existent hour counts as dark 0.
    """
    times = sun_times(date, lat, lon)
    try:
        start = dt.datetime(date.year, date.month, date.day, hour, tzinfo=BERLIN_TZ)
    except ValueError:                                     # pragma: no cover - hour in 0..23
        return 0.0
    end = start + dt.timedelta(hours=1)
    if times is None:                                      # pragma: no cover - never in Berlin
        return 0.0
    sunrise, sunset = times
    light = max(0.0, (min(end, sunset) - max(start, sunrise)).total_seconds())
    span = (end - start).total_seconds()
    return 0.0 if span <= 0 else max(0.0, min(1.0, 1.0 - light / span))


def is_dark(date: dt.date, hour: int, lat: float = BERLIN_LAT, lon: float = BERLIN_LON) -> bool:
    """Whether local clock hour `hour` of `date` is dark for more than half its length."""
    return dark_fraction(date, hour, lat, lon) > 0.5

"""Layer 1: the position axes the Berlin use cases read their counts out over.

A core `Unit` has a fixed length L and its positions are a grid; a time axis is therefore
defined once, here, and every use case states which one it uses:

- `HourOfWeek` (L = 168): Monday 00:00 to Sunday 23:00. Within one unit the clock hour and the
  weekday are both visible, which is what the baseline adjusts for and what the stratified null
  shuffles within.
- `HourOfDay` (L = 24): one clock hour each. Over a month or a year of units the sunset walks
  across this axis, which is what makes darkness identifiable.
- `DayOfYear` (L = 365): 1 January to 31 December, **29 February dropped**, so every year has
  the same length and the same index for the same calendar day. Core evidence from held-out
  groups requires equal lengths inside a group, and comparing 1 March across years requires
  equal indices; dropping one day of every fourth year buys both. Every use case that uses this
  axis reports how many counts the drop removed.

All of these are local Berlin clock positions: the hour a count carries is the hour the city
experienced, which is what a count station records and what a reader expects.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Iterator
from dataclasses import dataclass

HOURS_OF_WEEK = 168
HOURS_OF_DAY = 24
DAYS_OF_YEAR = 365

WEEKDAYS_DE = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
MONTHS_DE = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August",
             "September", "Oktober", "November", "Dezember")


@dataclass(frozen=True)
class HourOfWeek:
    """Position = weekday x 24 + hour, Monday 00:00 at index 0."""
    length: int = HOURS_OF_WEEK

    @staticmethod
    def index(moment: dt.datetime) -> int:
        return moment.weekday() * HOURS_OF_DAY + moment.hour

    @staticmethod
    def weekday_of(index: int) -> int:
        return index // HOURS_OF_DAY

    @staticmethod
    def hour_of(index: int) -> int:
        return index % HOURS_OF_DAY

    @staticmethod
    def label(index: int) -> str:
        return f"{WEEKDAYS_DE[index // HOURS_OF_DAY]} {index % HOURS_OF_DAY:02d}:00"


@dataclass(frozen=True)
class HourOfDay:
    """Position = the clock hour, 0 .. 23."""
    length: int = HOURS_OF_DAY

    @staticmethod
    def index(moment: dt.datetime) -> int:
        return moment.hour

    @staticmethod
    def label(index: int) -> str:
        return f"{index:02d}:00"


def is_leap_year(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def is_leap_day(date: dt.date) -> bool:
    return (date.month, date.day) == (2, 29)


@dataclass(frozen=True)
class DayOfYear:
    """Position = the calendar day, 29 February excluded, so 1 January is 0 and 31 December
    is 364 in every year."""
    length: int = DAYS_OF_YEAR

    @staticmethod
    def index(date: dt.date) -> int | None:
        """The position of `date`, or None for 29 February (which the axis drops)."""
        if is_leap_day(date):
            return None
        day = date.timetuple().tm_yday - 1
        return day - 1 if is_leap_year(date.year) and (date.month, date.day) > (2, 29) else day

    @staticmethod
    def date_of(year: int, index: int) -> dt.date:
        """The date at `index` of `year` (the inverse of `index`)."""
        if not 0 <= index < DAYS_OF_YEAR:
            raise ValueError(f"day-of-year index {index} outside 0 .. {DAYS_OF_YEAR - 1}")
        date = dt.date(year, 1, 1) + dt.timedelta(days=index)
        if is_leap_year(year) and (date.month, date.day) >= (2, 29):
            date += dt.timedelta(days=1)
        return date

    @staticmethod
    def label(index: int) -> str:
        date = DayOfYear.date_of(2023, index)             # a non-leap year: index == calendar
        return f"{date.day:02d}. {MONTHS_DE[date.month - 1]}"


def iso_week(date: dt.date) -> tuple[int, int]:
    """(ISO year, ISO week) of `date`. The ISO year is the one the week belongs to, which at
    the turn of the year is not always the calendar year."""
    calendar = date.isocalendar()
    return calendar.year, calendar.week


def week_id(date: dt.date) -> str:
    """The ISO week of `date` as "YYYY-Www", sortable and unambiguous."""
    year, week = iso_week(date)
    return f"{year}-W{week:02d}"


def hours_of_day(date: dt.date) -> Iterator[dt.datetime]:
    """The 24 naive local clock hours of `date` (the daylight-saving switch shortens or
    lengthens the real day; the clock positions stay 24)."""
    for hour in range(HOURS_OF_DAY):
        yield dt.datetime(date.year, date.month, date.day, hour)

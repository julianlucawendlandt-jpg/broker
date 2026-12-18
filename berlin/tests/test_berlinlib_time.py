"""The time axes, the Berlin calendar and the sun: all computed, none downloaded."""
from __future__ import annotations

import datetime as dt

import pytest

from berlinlib import calendar_de, solar
from berlinlib.timeaxis import DAYS_OF_YEAR, DayOfYear, HourOfDay, HourOfWeek, iso_week, week_id


class TestDayOfYear:
    @pytest.mark.parametrize("year", [1900, 2000, 2023, 2024, 2100])
    def test_index_and_date_are_inverse(self, year: int) -> None:
        for index in range(DAYS_OF_YEAR):
            assert DayOfYear.index(DayOfYear.date_of(year, index)) == index

    def test_the_leap_day_has_no_position(self) -> None:
        assert DayOfYear.index(dt.date(2024, 2, 29)) is None

    def test_the_same_calendar_day_has_the_same_index_in_every_year(self) -> None:
        for month, day in ((1, 1), (2, 28), (3, 1), (7, 4), (12, 31)):
            indices = {DayOfYear.index(dt.date(year, month, day)) for year in (2023, 2024, 2025)}
            assert len(indices) == 1

    def test_out_of_range_index_is_refused(self) -> None:
        with pytest.raises(ValueError, match="outside"):
            DayOfYear.date_of(2024, DAYS_OF_YEAR)

    def test_labels_are_german_calendar_days(self) -> None:
        assert DayOfYear.label(0) == "01. Januar"
        assert DayOfYear.label(59) == "01. März"
        assert DayOfYear.label(DAYS_OF_YEAR - 1) == "31. Dezember"


class TestHourAxes:
    def test_hour_of_week_spans_monday_to_sunday(self) -> None:
        monday = dt.datetime(2024, 1, 1)                     # a Monday
        assert HourOfWeek.index(monday) == 0
        assert HourOfWeek.index(monday.replace(day=7, hour=23)) == 167
        assert HourOfWeek.label(0) == "Montag 00:00"
        assert HourOfWeek.label(167) == "Sonntag 23:00"

    def test_hour_of_week_splits_into_weekday_and_hour(self) -> None:
        for index in range(168):
            assert HourOfWeek.weekday_of(index) * 24 + HourOfWeek.hour_of(index) == index

    def test_hour_of_day_is_the_clock_hour(self) -> None:
        assert HourOfDay.index(dt.datetime(2024, 5, 5, 17, 42)) == 17
        assert HourOfDay.label(7) == "07:00"

    def test_iso_week_crosses_the_year(self) -> None:
        assert iso_week(dt.date(2025, 12, 29)) == (2026, 1)
        assert week_id(dt.date(2025, 12, 29)) == "2026-W01"


class TestCalendar:
    @pytest.mark.parametrize(("year", "expected"), [
        (2018, dt.date(2018, 4, 1)), (2019, dt.date(2019, 4, 21)), (2024, dt.date(2024, 3, 31)),
        (2025, dt.date(2025, 4, 20)), (2026, dt.date(2026, 4, 5)),
    ])
    def test_easter_sunday(self, year: int, expected: dt.date) -> None:
        assert calendar_de.easter_sunday(year) == expected

    def test_movable_holidays_follow_easter(self) -> None:
        holidays = calendar_de.public_holidays(2024)
        assert holidays[dt.date(2024, 3, 29)] == "Karfreitag"
        assert holidays[dt.date(2024, 4, 1)] == "Ostermontag"
        assert holidays[dt.date(2024, 5, 9)] == "Christi Himmelfahrt"
        assert holidays[dt.date(2024, 5, 20)] == "Pfingstmontag"

    def test_womens_day_is_a_berlin_holiday_from_2019(self) -> None:
        assert not calendar_de.is_public_holiday(dt.date(2018, 3, 8))
        assert calendar_de.is_public_holiday(dt.date(2019, 3, 8))
        assert calendar_de.is_public_holiday(dt.date(2024, 3, 8))

    @pytest.mark.parametrize("date", [dt.date(2017, 10, 31), dt.date(2020, 5, 8),
                                      dt.date(2025, 5, 8)])
    def test_one_off_holidays(self, date: dt.date) -> None:
        assert calendar_de.is_public_holiday(date)
        assert not calendar_de.is_public_holiday(date.replace(year=date.year + 1))

    def test_a_year_has_the_expected_number_of_holidays(self) -> None:
        # 2024: six fixed (with Frauentag) plus four movable, none one-off.
        assert len(calendar_de.public_holidays(2024)) == 10

    def test_dates_of_year_covers_the_leap_day(self) -> None:
        assert len(calendar_de.dates_of_year(2024)) == 366
        assert len(calendar_de.dates_of_year(2023)) == 365


class TestSolar:
    @pytest.mark.parametrize(("date", "sunrise", "sunset"), [
        (dt.date(2024, 6, 21), "04:42", "21:33"),
        (dt.date(2024, 12, 21), "08:15", "15:54"),
        (dt.date(2024, 3, 20), "06:09", "18:19"),
    ])
    def test_sun_times_match_published_values(self, date: dt.date, sunrise: str,
                                              sunset: str) -> None:
        rise, set_ = solar.sun_times(date)
        assert rise.strftime("%H:%M") == sunrise
        assert set_.strftime("%H:%M") == sunset

    def test_sun_times_are_local_and_follow_daylight_saving(self) -> None:
        assert solar.sun_times(dt.date(2024, 6, 21))[0].tzname() == "CEST"
        assert solar.sun_times(dt.date(2024, 12, 21))[0].tzname() == "CET"

    def test_darkness_at_17_oclock_depends_on_the_season(self) -> None:
        assert solar.dark_fraction(dt.date(2024, 12, 21), 17) == 1.0
        assert solar.dark_fraction(dt.date(2024, 6, 21), 17) == 0.0

    def test_darkness_is_a_share_between_zero_and_one(self) -> None:
        for month in range(1, 13):
            for hour in range(24):
                value = solar.dark_fraction(dt.date(2024, month, 15), hour)
                assert 0.0 <= value <= 1.0

    def test_midnight_is_always_dark_and_noon_never(self) -> None:
        for month in range(1, 13):
            date = dt.date(2024, month, 15)
            assert solar.is_dark(date, 0)
            assert not solar.is_dark(date, 12)

    def test_the_dark_hours_of_a_day_match_the_sun_times(self) -> None:
        date = dt.date(2024, 10, 15)                         # sunrise ~07:30, sunset ~18:20
        rise, set_ = solar.sun_times(date)
        for hour in range(24):
            fully_light = rise.hour < hour < set_.hour
            if fully_light:
                assert solar.dark_fraction(date, hour) == 0.0
            elif hour < rise.hour or hour > set_.hour:
                assert solar.dark_fraction(date, hour) == 1.0

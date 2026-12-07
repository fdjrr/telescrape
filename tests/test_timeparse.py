from __future__ import annotations

from datetime import datetime, timezone

import pytest

from telescrape.timeparse import TimeParseError, format_datetime, parse_datetime


def test_parse_absolute_dates():
    assert parse_datetime("2024-01-31") == datetime(2024, 1, 31, tzinfo=timezone.utc)
    assert parse_datetime("2024-01-31", end_of_day=True).hour == 23
    assert parse_datetime("2024-01-31T10:30:00Z") == datetime(
        2024, 1, 31, 10, 30, tzinfo=timezone.utc
    )
    assert parse_datetime("2024-01-31T10:30:00+07:00") == datetime(
        2024, 1, 31, 3, 30, tzinfo=timezone.utc
    )


def test_parse_unix_and_relative():
    now = datetime(2024, 6, 1, 12, 0, tzinfo=timezone.utc)
    assert parse_datetime("7d", now=now) == datetime(2024, 5, 25, 12, 0, tzinfo=timezone.utc)
    assert parse_datetime("12h", now=now) == datetime(2024, 6, 1, 0, 0, tzinfo=timezone.utc)
    assert parse_datetime("1700000000") == datetime(2023, 11, 14, 22, 13, 20, tzinfo=timezone.utc)


def test_invalid_date_has_helpful_error():
    with pytest.raises(TimeParseError, match="relative"):
        parse_datetime("yesterday-ish")


def test_format_datetime_is_utc_z():
    value = datetime(2024, 1, 1, 7, 0, tzinfo=timezone.utc)
    assert format_datetime(value) == "2024-01-01T07:00:00Z"

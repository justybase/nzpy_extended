"""Unit coverage for TIMETZ conversion helpers."""

from __future__ import annotations

import datetime

import pytest

from nzpy_extended._serializers import timetz_in
from nzpy_extended.types import parse_timetz_text, timetz_out_timetzadt, timetz_to_time

pytestmark = pytest.mark.unit


def test_timetz_to_time_uses_east_offset() -> None:
    # Wire zone is seconds west of UTC: -3600 west == +01:00 east.
    value = timetz_to_time(12 * 3600_000_000 + 34 * 60_000_000 + 56_123_456, -3600)

    assert value == datetime.time(
        12, 34, 56, 123456,
        tzinfo=datetime.timezone(datetime.timedelta(hours=1)),
    )
    assert value.tzinfo is not None
    assert value.utcoffset() == datetime.timedelta(hours=1)


def test_parse_timetz_text_variants() -> None:
    assert parse_timetz_text("12:34:56+01") == datetime.time(
        12, 34, 56, tzinfo=datetime.timezone(datetime.timedelta(hours=1))
    )
    assert parse_timetz_text("12:34:56.5-05:30").microsecond == 500000
    assert parse_timetz_text("12:34:56.5-05:30").utcoffset() == datetime.timedelta(
        hours=-5, minutes=-30
    )
    assert parse_timetz_text("00:00:00+00").utcoffset() == datetime.timedelta(0)


def test_timetz_text_round_trip_through_wire_formatter() -> None:
    # Stored zone for +01:00 is -3600 (seconds west).
    wire_time = 14 * 3600_000_000 + 13 * 60_000_000 + 12_432_100
    text = timetz_out_timetzadt(wire_time, -40_500)
    parsed = parse_timetz_text(text)

    assert text == "14:13:12.4321+11:15"
    assert parsed.hour == 14
    assert parsed.utcoffset() == datetime.timedelta(hours=11, minutes=15)


def test_timetz_in_serializer() -> None:
    data = b"12:15:17+01"
    value = timetz_in(data, 0, len(data), encoding="utf-8")

    assert value == datetime.time(
        12, 15, 17, tzinfo=datetime.timezone(datetime.timedelta(hours=1))
    )

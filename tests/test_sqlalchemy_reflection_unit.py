"""Database-free coverage for the Netezza reflection helpers."""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("sqlalchemy")

from sqlalchemy import types as sqltypes
from sqlalchemy.exc import SAWarning

from nzpy_extended.sqlalchemy_dialect import (
    BYTEINT,
    INTERVAL,
    NCHAR,
    NVARCHAR,
    ST_GEOMETRY,
    TIMETZ,
    VARBINARY,
)
from nzpy_extended.sqlalchemy_dialect.dialect import _parse_format_type

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("format_type", "expected_type", "attributes"),
    [
        ("BOOLEAN", sqltypes.BOOLEAN, {}),
        ("BYTEINT", BYTEINT, {}),
        ("SMALLINT", sqltypes.SMALLINT, {}),
        ("INTEGER", sqltypes.INTEGER, {}),
        ("BIGINT", sqltypes.BIGINT, {}),
        ("NUMERIC(10,2)", sqltypes.NUMERIC, {"precision": 10, "scale": 2}),
        ("NUMERIC(38)", sqltypes.NUMERIC, {"precision": 38, "scale": None}),
        ("NUMERIC", sqltypes.NUMERIC, {"precision": None, "scale": None}),
        ("REAL", sqltypes.REAL, {}),
        ("DOUBLE PRECISION", sqltypes.DOUBLE, {}),
        ("DOUBLE", sqltypes.DOUBLE, {}),
        ("CHARACTER(10)", sqltypes.CHAR, {"length": 10}),
        ("CHARACTER(1)", sqltypes.CHAR, {"length": 1}),
        ("CHARACTER VARYING(100)", sqltypes.VARCHAR, {"length": 100}),
        ("NATIONAL CHARACTER(10)", NCHAR, {"length": 10}),
        ("NATIONAL CHARACTER VARYING(100)", NVARCHAR, {"length": 100}),
        ("DATE", sqltypes.DATE, {}),
        ("TIME", sqltypes.TIME, {}),
        ("TIME WITH TIME ZONE", TIMETZ, {}),
        ("TIMESTAMP", sqltypes.TIMESTAMP, {}),
        ("TIMESTAMP WITH TIME ZONE", sqltypes.TIMESTAMP, {}),
        ("INTERVAL", INTERVAL, {}),
        ("BINARY VARYING(100)", VARBINARY, {"length": 100}),
        ("ST_GEOMETRY(100)", ST_GEOMETRY, {"length": 100}),
        ("ST_GEOMETRY", ST_GEOMETRY, {"length": None}),
    ],
)
def test_parse_format_type(
    format_type: str,
    expected_type: type[Any],
    attributes: dict[str, Any],
) -> None:
    parsed = _parse_format_type(format_type)

    assert type(parsed) is expected_type
    for attribute, value in attributes.items():
        assert getattr(parsed, attribute) == value


def test_parse_unknown_format_type_returns_nulltype_and_warns() -> None:
    with pytest.warns(SAWarning, match="Did not recognize Netezza type"):
        parsed = _parse_format_type("GEOGRAPHY(4326)")

    assert parsed is sqltypes.NULLTYPE

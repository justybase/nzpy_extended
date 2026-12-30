"""Netezza-specific SQLAlchemy types.

The appliance has several types that have no exact generic SQLAlchemy
counterpart (``BYTEINT``, ``NCHAR``/``NVARCHAR``, ``TIMETZ``, ``VARBINARY``,
``INTERVAL``, ``ST_GEOMETRY``).  Each class here maps to the SQL spelling the
server accepts and, where relevant, normalizes the Python value the DB-API
returns.
"""

from __future__ import annotations

import datetime
from typing import Any, cast

from sqlalchemy import types as sqltypes
from sqlalchemy.engine import Dialect

# Server limits verified on NPS 11.2.2.1; see docs/sqlalchemy_dialect_phase0.md.
MAX_CHAR_LENGTH = 64_000
MAX_NCHAR_LENGTH = 16_000


class BYTEINT(sqltypes.Integer):
    """Netezza ``BYTEINT`` (signed 8-bit integer)."""

    __visit_name__ = "BYTEINT"


class NCHAR(sqltypes.CHAR):
    """Netezza ``NCHAR(n)`` (national character set)."""

    __visit_name__ = "NCHAR"

    def __init__(self, length: int | None = None, **kw: Any) -> None:
        if length is not None and length > MAX_NCHAR_LENGTH:
            raise ValueError(
                f"NCHAR length {length} exceeds the server maximum "
                f"of {MAX_NCHAR_LENGTH}"
            )
        super().__init__(length, **kw)


class NVARCHAR(sqltypes.VARCHAR):
    """Netezza ``NVARCHAR(n)`` (national character set)."""

    __visit_name__ = "NVARCHAR"

    def __init__(self, length: int | None = None, **kw: Any) -> None:
        if length is not None and length > MAX_NCHAR_LENGTH:
            raise ValueError(
                f"NVARCHAR length {length} exceeds the server maximum "
                f"of {MAX_NCHAR_LENGTH}"
            )
        super().__init__(length, **kw)


class VARBINARY(sqltypes.LargeBinary):
    """Netezza ``VARBINARY(n)``; the driver returns ``bytes``."""

    __visit_name__ = "VARBINARY"

    def __init__(self, length: int | None = None, **kw: Any) -> None:
        if length is not None and length > MAX_CHAR_LENGTH:
            raise ValueError(
                f"VARBINARY length {length} exceeds the server maximum "
                f"of {MAX_CHAR_LENGTH}"
            )
        super().__init__(length, **kw)


class ST_GEOMETRY(sqltypes.LargeBinary):
    """Netezza ``ST_GEOMETRY(n)``; the driver returns the raw ``bytes``."""

    __visit_name__ = "ST_GEOMETRY"


class TIMETZ(sqltypes.UserDefinedType[datetime.time]):
    """Netezza ``TIMETZ`` (``TIME WITH TIME ZONE``).

    Values are :class:`datetime.time` objects carrying a ``tzinfo`` offset.
    Older driver versions returned the server text form (for example
    ``'12:34:56+01'``); the result processor still parses that form so cached
    rows from older drivers keep working.
    """

    cache_ok = True

    def get_col_spec(self, **kw: Any) -> str:
        return "TIME WITH TIME ZONE"

    @property
    def python_type(self) -> type[datetime.time]:
        return datetime.time

    def bind_processor(self, dialect: Dialect) -> Any:  # noqa: ARG002
        def process(value: Any) -> Any:
            if value is None or isinstance(value, str):
                return value
            if isinstance(value, datetime.time):
                return value.isoformat()
            return value

        return process

    def result_processor(
        self, dialect: Dialect, coltype: Any
    ) -> Any:  # noqa: ARG002
        def process(value: Any) -> datetime.time | None:
            if value is None or isinstance(value, datetime.time):
                return value
            if isinstance(value, str):
                from nzpy_extended.types import parse_timetz_text

                return parse_timetz_text(value)
            return cast(datetime.time, value)

        return process


class INTERVAL(sqltypes.Interval):
    """Netezza ``INTERVAL``.

    Binds accept :class:`datetime.timedelta` (the driver serializes it) and the
    result is normalized from the driver's ``Interval`` object to
    ``timedelta``.  Netezza intervals can carry a month component, which
    ``timedelta`` cannot represent; months are converted at 30 days each.
    """

    __visit_name__ = "NETEZZA_INTERVAL"
    cache_ok = True

    def __init__(self) -> None:
        super().__init__(native=True)

    def bind_processor(
        self, dialect: Dialect
    ) -> Any:  # noqa: ARG002 - driver renders timedelta directly
        # SQLAlchemy's generic Interval converts timedelta to an epoch
        # DateTime. Netezza has a native INTERVAL and the driver serializes
        # timedelta directly, so pass values through unchanged.
        def process(value: datetime.timedelta | None) -> Any:
            return value

        return process

    def result_processor(
        self, dialect: Dialect, coltype: Any
    ) -> Any:  # noqa: ARG002
        def process(value: Any) -> datetime.timedelta | None:
            if value is None or isinstance(value, datetime.timedelta):
                return value
            months = getattr(value, "months", 0) or 0
            days = getattr(value, "days", 0) or 0
            microseconds = getattr(value, "microseconds", 0) or 0
            return datetime.timedelta(
                days=days + months * 30, microseconds=microseconds
            )

        return process


__all__ = [
    "BYTEINT",
    "NCHAR",
    "NVARCHAR",
    "VARBINARY",
    "ST_GEOMETRY",
    "TIMETZ",
    "INTERVAL",
    "MAX_CHAR_LENGTH",
    "MAX_NCHAR_LENGTH",
]

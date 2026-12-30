"""SQLAlchemy 2.0 support for ``nzpy_extended``.

Importing this package requires SQLAlchemy; the driver itself does not.  The
setuptools entry points in ``pyproject.toml`` expose:

* ``netezza+nzpy_extended://`` -- synchronous engine
* ``netezza://`` -- the same dialect under the short name
* ``netezza+nzpy_extended_async://`` -- native asyncio engine
* ``netezza+async://`` -- the async dialect under the short name
"""

from __future__ import annotations

from .async_dialect import NetezzaAsyncDialect
from .dialect import NetezzaDialect
from .types import (
    BYTEINT,
    INTERVAL,
    NCHAR,
    NVARCHAR,
    ST_GEOMETRY,
    TIMETZ,
    VARBINARY,
)

dialect = NetezzaDialect

__all__ = [
    "NetezzaDialect",
    "NetezzaAsyncDialect",
    "dialect",
    "BYTEINT",
    "NCHAR",
    "NVARCHAR",
    "VARBINARY",
    "ST_GEOMETRY",
    "TIMETZ",
    "INTERVAL",
]

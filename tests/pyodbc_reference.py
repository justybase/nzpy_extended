"""pyodbc reference driver used for differential integration tests.

The adapter exposes the same tiny surface as :class:`reference_driver.
ReferenceConnection` (``cursor()``, ``execute()``, ``fetchall()``,
``description``) so a test body can run the identical SQL through both
drivers and compare the decoded Python values cell by cell.

Unlike the JustyBase Node bridge, this adapter talks to the real appliance
through the vendor ODBC driver (``NetezzaSQL``). It is therefore the closest
proxy for "what a pyodbc user sees today" and the basis of the
pyodbc -> nzpy_extended migration guide in ``docs/pyodbc_migration.md``.

Known pyodbc limitations that this adapter surfaces (see the migration guide
for the full list and workarounds):

* ``BIGINT`` values are clamped to the 32-bit ``int`` range by the ODBC
  driver, so ``9223372036854775807`` reads back as ``2147483647``.
* ``DATE`` and ``TIME`` columns raise ``DataError`` from ``SQLGetData``
  unless they are cast to text in SQL.
* ``INTERVAL`` is rejected outright with ``HY106``.
* ``BYTEA`` decodes to ``str`` and renders ``bytes`` parameters as ``X'..'``.

Because of those defects the adapter is not used to assert nzpy_extended
parity for the affected types; ``tests/test_pyodbc_comparison.py`` documents
the exact expectations instead of treating pyodbc as ground truth.
"""

from __future__ import annotations

import os
from typing import Any

import pytest


DEFAULT_ODBC_DRIVER = "NetezzaSQL"

#: Connection-string keys mirrored from the ``NZ_DEV_*`` environment. pyodbc
#: builds the value for ``odbc_connect``; ``DRIVER`` is resolved separately
#: because it is expressed as ``{NetezzaSQL}`` in a DSN-style string.
_ODBC_CONNECT_KEYS = (
    ("SERVER", "NZ_DEV_HOST"),
    ("PORT", "NZ_DEV_PORT"),
    ("DATABASE", "NZ_DEV_DATABASE"),
    ("UID", "NZ_DEV_USER"),
    ("PWD", "NZ_DEV_PASSWORD"),
)


def _env(name: str, legacy: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value:
        return value
    if legacy:
        return os.environ.get(legacy) or None
    return None


def connection_string() -> str:
    """Build the ``NetezzaSQL`` ODBC connection string from ``NZ_DEV_*``.

    Returns an empty string when the live-database variables are missing, so
    callers can skip instead of guessing a host.
    """
    parts: list[str] = []
    for key, env_name in _ODBC_CONNECT_KEYS:
        if key == "DATABASE":
            value = _env("NZ_DEV_DATABASE", "NZ_DEV_DB")
        else:
            value = _env(env_name)
        if not value:
            continue
        parts.append(f"{key}={value}")
    if not parts:
        return ""
    driver = os.environ.get("NZ_ODBC_DRIVER", DEFAULT_ODBC_DRIVER)
    return f"DRIVER={{{driver}}};" + ";".join(parts) + ";"


def require_pyodbc() -> Any:
    """Import pyodbc or skip the calling test.

    A skip (rather than a failure) keeps the differential suite runnable on
    machines without the proprietary ODBC driver, matching how the Node
    reference bridge behaves.
    """
    try:
        import pyodbc
    except ImportError:
        pytest.skip(
            "pyodbc is not installed; run 'python -m pip install pyodbc' "
            "and install the Netezza ODBC driver to enable this comparison"
        )
    if connection_string() == "":
        pytest.skip(
            "pyodbc comparison requires NZ_DEV_HOST, NZ_DEV_USER, "
            "NZ_DEV_PASSWORD and NZ_DEV_DATABASE"
        )
    return pyodbc


class PyodbcCursor:
    """Cursor wrapper that presents the reference-driver surface."""

    def __init__(self, connection: "PyodbcConnection") -> None:
        self._connection = connection
        self._cursor = connection._cursor_factory()  # pyright: ignore[reportPrivateUsage]
        self._rows: list[list[Any]] = []

    def execute(self, sql: str, params: Any | None = None) -> "PyodbcCursor":
        if params is None:
            self._cursor.execute(sql)
        else:
            self._cursor.execute(sql, params)
        return self

    def fetchall(self) -> list[Any]:
        # Deliberately keeps pyodbc's native ``Row`` objects: this adapter is
        # a faithful reference of what a pyodbc caller actually receives.
        return list(self._cursor.fetchall())

    def fetchone(self) -> Any | None:
        return self._cursor.fetchone()

    def fetchmany(self, size: int | None = None) -> list[Any]:
        rows = self._cursor.fetchmany() if size is None else self._cursor.fetchmany(size)
        return list(rows)

    @property
    def description(self) -> list[tuple[Any, ...]] | None:
        raw = self._cursor.description
        return None if raw is None else [tuple(item) for item in raw]

    @property
    def arraysize(self) -> int:
        return int(self._cursor.arraysize)

    @arraysize.setter
    def arraysize(self, value: int) -> None:
        self._cursor.arraysize = value

    @property
    def rowcount(self) -> int:
        return int(self._cursor.rowcount)

    def close(self) -> None:
        try:
            self._cursor.close()
        except Exception:  # noqa: BLE001 - closing is best effort
            pass

    def __enter__(self) -> "PyodbcCursor":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()


class PyodbcConnection:
    """Thin pyodbc connection wrapper used as a differential reference."""

    def __init__(self, connection_string_value: str | None = None) -> None:
        pyodbc = require_pyodbc()
        self._pyodbc = pyodbc
        cs = connection_string_value or connection_string()
        if not cs:
            pytest.skip("pyodbc comparison requires a complete NZ_DEV_* environment")
        try:
            self._conn = pyodbc.connect(cs, timeout=0)
        except Exception as exc:  # noqa: BLE001 - surface as a skip
            pytest.skip(f"pyodbc could not connect ({type(exc).__name__}): {exc}")
        # Match nzpy_extended's autocommit default so transactions are
        # comparable; nzpy_extended defaults to True, pyodbc to False.
        self._conn.autocommit = True

    def _cursor_factory(self) -> Any:
        return self._conn.cursor()

    def cursor(self) -> PyodbcCursor:
        return PyodbcCursor(self)

    def execute(self, sql: str, params: Any | None = None) -> PyodbcCursor:
        cursor = self.cursor()
        cursor.execute(sql, params)
        return cursor

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:  # noqa: BLE001 - closing is best effort
            pass

    def __enter__(self) -> "PyodbcConnection":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()


def pyodbc_rows(sql: str) -> list[list[Any]]:
    """Run a single query through pyodbc and return the rows."""
    connection = PyodbcConnection()
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()

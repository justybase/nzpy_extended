"""Differential tests: pyodbc (NetezzaSQL ODBC) versus nzpy_extended.

These tests exist because pyodbc is the driver most Netezza users migrate
from, and the two stacks disagree in ways that are invisible until a value
silently changes type or loses digits.

Two kinds of test live here:

1. ``test_matches_pyodbc`` — values where both drivers are correct. A
   mismatch is a real nzpy_extended regression, because pyodbc is an
   independent implementation.
2. ``test_pyodbc_known_limitation`` — cases where the ODBC driver is
   demonstrably wrong or unable to return the value. Here pyodbc is *not*
   ground truth; the test pins the known defect so the migration guide
   cannot drift, and asserts that nzpy_extended returns the correct value.

Both groups are skipped, not failed, when pyodbc or the Netezza ODBC driver
is unavailable. See ``docs/pyodbc_migration.md`` for the human-readable
version of every expectation encoded here.
"""

from __future__ import annotations

import datetime
import decimal
import os

import pytest

import nzpy_extended.sync as nzpy
from pyodbc_reference import PyodbcConnection

pytestmark = pytest.mark.full


def _setting(name: str) -> str:
    """Read a live-database setting, falling back to the lab default."""
    return os.environ.get(name) or ""


def _nzpy_connect() -> nzpy.SyncConnection:
    return nzpy.connect(
        user=_setting("NZ_DEV_USER") or "admin",
        password=_setting("NZ_DEV_PASSWORD") or "password",
        host=_setting("NZ_DEV_HOST") or "127.0.0.1",
        port=int(os.environ.get("NZ_DEV_PORT") or 5480),
        database=os.environ.get("NZ_DEV_DATABASE") or os.environ.get("NZ_DEV_DB"),
    )

# Values where the two drivers are expected to agree exactly.
PARITY_QUERIES = [
    pytest.param("SELECT 1", id="int_literal"),
    pytest.param("SELECT 123::INTEGER", id="integer"),
    pytest.param("SELECT 15::BYTEINT", id="byteint"),
    pytest.param("SELECT 25000::SMALLINT", id="smallint"),
    pytest.param("SELECT 123.456::NUMERIC(10,3)", id="numeric_10_3"),
    pytest.param("SELECT 3.14::FLOAT", id="float"),
    pytest.param("SELECT 3.14::REAL", id="real"),
    pytest.param("SELECT 3.14::DOUBLE PRECISION", id="double"),
    pytest.param("SELECT true::BOOLEAN", id="boolean_true"),
    pytest.param("SELECT false::BOOLEAN", id="boolean_false"),
    pytest.param("SELECT 'abc'::VARCHAR(10)", id="varchar"),
    pytest.param("SELECT 'abc'::CHAR(10)", id="char_padded"),
    pytest.param("SELECT 'abc'::NVARCHAR(10)", id="nvarchar"),
    pytest.param("SELECT 'abc'::NCHAR(10)", id="nchar_padded"),
    pytest.param("SELECT ''::VARCHAR(10)", id="empty_varchar"),
    pytest.param("SELECT '2024-12-12 12:15:17'::TIMESTAMP", id="timestamp"),
    pytest.param("SELECT '12:15:17+01'::TIMETZ", id="timetz_text"),
    pytest.param("SELECT NULL::INTEGER", id="null_integer"),
    pytest.param("SELECT NULL::VARCHAR(10)", id="null_varchar"),
    pytest.param(
        "SELECT 1, 'a', 1.5::NUMERIC(5,2), true",
        id="mixed_row",
    ),
]

# (label, query, expected Python value from nzpy_extended)
PYODBC_DEFECT_QUERIES = [
    # SQLGetData for SQL_BIGINT goes through a 32-bit intermediate.
    pytest.param(
        "SELECT 9223372036854775807::BIGINT",
        2147483647,
        9223372036854775807,
        id="bigint_max_clamped",
    ),
    pytest.param(
        "SELECT -9223372036854775808::BIGINT",
        -2147483648,
        -9223372036854775808,
        id="bigint_min_clamped",
    ),
    pytest.param(
        "SELECT 2147483648::BIGINT",
        2147483647,
        2147483648,
        id="bigint_just_above_int32",
    ),
    # DATE/TIME are advertised by description but SQLGetData rejects them.
    pytest.param(
        "SELECT '2024-12-12'::DATE",
        None,
        datetime.date(2024, 12, 12),
        id="date_unreadable",
    ),
    pytest.param(
        "SELECT '12:15:17'::TIME",
        None,
        datetime.time(12, 15, 17),
        id="time_unreadable",
    ),
    # INTERVAL is not implemented in the ODBC driver at all.
    pytest.param(
        "SELECT '5 hours 41 minutes 15 sec'::INTERVAL",
        None,
        "INTERVAL",
        id="interval_unsupported",
    ),
    # BYTEA comes back as text instead of bytes.
    pytest.param(
        "SELECT BYTEA 'abc'",
        "abc",
        b"abc",
        id="bytea_text_not_bytes",
    ),
]


def _nzpy_value(sql: str) -> object:
    conn = _nzpy_connect()
    try:
        cur = conn.cursor()
        cur.execute(sql)
        row = cur.fetchone()
        assert row is not None, f"nzpy_extended returned no row for {sql!r}"
        return row[0]
    finally:
        conn.close()


def _pyodbc_value(sql: str) -> object:
    connection = PyodbcConnection()
    try:
        cursor = connection.cursor()
        cursor.execute(sql)
        row = cursor.fetchone()
        assert row is not None, f"pyodbc returned no row for {sql!r}"
        return row[0]
    finally:
        connection.close()


@pytest.mark.parametrize("sql", PARITY_QUERIES)
def test_matches_pyodbc(sql: str) -> None:
    """The same SQL must decode to the same Python value in both drivers."""
    expected = _pyodbc_value(sql)
    actual = _nzpy_value(sql)
    assert type(actual) is type(expected), (
        f"{sql!r}: pyodbc={type(expected).__name__} "
        f"nzpy_extended={type(actual).__name__}"
    )
    assert actual == expected, f"{sql!r}: pyodbc={expected!r} nzpy={actual!r}"


@pytest.mark.parametrize("sql, pyodbc_value, nzpy_value", PYODBC_DEFECT_QUERIES)
def test_pyodbc_known_limitation(sql: str, pyodbc_value: object, nzpy_value: object) -> None:
    """Pin a documented pyodbc/ODBC defect and prove nzpy_extended is correct.

    When the ODBC driver is fixed, this test fails on the ``pyodbc_value``
    assertion. That is the signal to update the migration guide and move the
    case into ``PARITY_QUERIES``.
    """
    try:
        actual_pyodbc = _pyodbc_value(sql)
    except Exception:  # noqa: BLE001 - unreadable types are the defect itself
        actual_pyodbc = None

    if pyodbc_value is None:
        assert actual_pyodbc is None, (
            f"{sql!r}: pyodbc unexpectedly returned {actual_pyodbc!r}; "
            "the documented ODBC limitation no longer holds"
        )
    else:
        assert actual_pyodbc == pyodbc_value, (
            f"{sql!r}: pyodbc now returns {actual_pyodbc!r}, expected "
            f"{pyodbc_value!r}; the documented ODBC defect changed"
        )

    actual_nzpy = _nzpy_value(sql)
    if nzpy_value == "INTERVAL":
        # INTERVAL is a custom type; assert its shape rather than equality.
        assert not isinstance(actual_nzpy, str)
        assert actual_nzpy is not None
    else:
        assert actual_nzpy == nzpy_value, (
            f"{sql!r}: nzpy_extended={actual_nzpy!r} expected {nzpy_value!r}"
        )


# ---------------------------------------------------------------------------
# Behavioural differences that are not about a single value
# ---------------------------------------------------------------------------

def _both_connections() -> tuple[PyodbcConnection, nzpy.SyncConnection]:
    return PyodbcConnection(), _nzpy_connect()


def test_autocommit_defaults_differ() -> None:
    """pyodbc defaults to manual commit; nzpy_extended keeps upstream autocommit.

    The adapter forces pyodbc to autocommit so parity tests are meaningful,
    but the raw defaults are a migration trap worth pinning.
    """
    from pyodbc_reference import connection_string, require_pyodbc

    pyodbc = require_pyodbc()
    cs = connection_string()
    if not cs:
        pytest.skip("pyodbc comparison requires a complete NZ_DEV_* environment")
    raw = pyodbc.connect(cs, timeout=0)
    try:
        assert raw.autocommit is False
    finally:
        raw.close()

    nzpy_conn = _nzpy_connect()
    try:
        assert nzpy_conn.autocommit is True
    finally:
        nzpy_conn.close()


def test_fetchmany_default_size_differs() -> None:
    """pyodbc honours arraysize=1; nzpy_extended defaults to 100 for speed."""
    pyodbc_conn, nzpy_conn = _both_connections()
    try:
        sql = "SELECT DATEKEY FROM JUST_DATA..DIMDATE LIMIT 150"

        pc = pyodbc_conn.cursor()
        pc.execute(sql)
        pyodbc_len = len(pc.fetchmany())

        nc = nzpy_conn.cursor()
        nc.execute(sql)
        nzpy_len = len(nc.fetchmany())

        assert pyodbc_len == 1
        assert nzpy_len == 100
    finally:
        pyodbc_conn.close()
        nzpy_conn.close()


def test_row_type_differs() -> None:
    """pyodbc yields ``pyodbc.Row``; nzpy_extended yields plain ``list``.

    Ordinal indexing is identical, so most code migrates unchanged, but
    ``isinstance(row, tuple)`` and attribute access are not portable.
    """
    pyodbc_conn, nzpy_conn = _both_connections()
    try:
        sql = "SELECT 1 AS i, 'x' AS s"

        pc = pyodbc_conn.cursor()
        pc.execute(sql)
        pyodbc_row = pc.fetchone()

        nc = nzpy_conn.cursor()
        nc.execute(sql)
        nzpy_row = nc.fetchone()

        assert type(pyodbc_row).__name__ == "Row"
        assert isinstance(nzpy_row, list)
        assert pyodbc_row is not None
        assert list(pyodbc_row) == nzpy_row
    finally:
        pyodbc_conn.close()
        nzpy_conn.close()


def test_description_shape_differs() -> None:
    """Column metadata uses different vocabularies in the two drivers.

    pyodbc reports Python types; nzpy_extended reports PostgreSQL OIDs (the
    Netezza wire protocol is PostgreSQL-derived). Column names and sizes
    still line up, which is what most code reads.
    """
    pyodbc_conn, nzpy_conn = _both_connections()
    try:
        sql = "SELECT 1::INTEGER AS a, 'x'::VARCHAR(5) AS b"

        pc = pyodbc_conn.cursor()
        pc.execute(sql)
        pyodbc_desc = pc.description

        nc = nzpy_conn.cursor()
        nc.execute(sql)
        nzpy_desc = nc.description

        assert pyodbc_desc is not None and nzpy_desc is not None
        assert [d[0] for d in pyodbc_desc] == [d[0] for d in nzpy_desc]
        # pyodbc: type is a Python class; nzpy: type is a numeric OID.
        assert pyodbc_desc[0][1] is int
        assert nzpy_desc[0][1] == 23
    finally:
        pyodbc_conn.close()
        nzpy_conn.close()


def test_select_rowcount_differs() -> None:
    """pyodbc reports rows for a SELECT; nzpy_extended returns -1."""
    pyodbc_conn, nzpy_conn = _both_connections()
    try:
        sql = "SELECT 1"

        pc = pyodbc_conn.cursor()
        pc.execute(sql)
        pc.fetchall()

        nc = nzpy_conn.cursor()
        nc.execute(sql)
        nc.fetchall()

        assert pc.rowcount == 1
        assert nc.rowcount == -1
    finally:
        pyodbc_conn.close()
        nzpy_conn.close()


def test_error_classification_differs() -> None:
    """The same server error maps to different PEP 249 classes.

    pyodbc forwards SQLSTATE and raises the base ``pyodbc.Error`` for
    ``Divide by 0``. nzpy_extended classifies it as ``DataError`` because
    Netezza does not send SQLSTATE for this path.
    """
    from nzpy_extended.exceptions import DataError, ProgrammingError

    pyodbc_conn, nzpy_conn = _both_connections()
    try:
        pc = pyodbc_conn.cursor()
        with pytest.raises(Exception) as pyodbc_exc:
            pc.execute("SELECT 1/0")
            pc.fetchall()
        assert type(pyodbc_exc.value).__name__ == "Error"

        nc = nzpy_conn.cursor()
        with pytest.raises(DataError):
            nc.execute("SELECT 1/0")
            nc.fetchall()

        with pytest.raises(ProgrammingError):
            nc.execute("SELECT * FROM NO_SUCH_TABLE_PYODBC_TEST")
    finally:
        pyodbc_conn.close()
        nzpy_conn.close()


def test_parameter_rendering_is_equivalent() -> None:
    """``?`` placeholders work in both drivers for common scalar types."""
    pyodbc_conn, nzpy_conn = _both_connections()
    try:
        params = (41,)
        sql = "SELECT ? + 1"

        pc = pyodbc_conn.cursor()
        pc.execute(sql, params)
        pyodbc_row = pc.fetchone()
        assert pyodbc_row is not None
        pyodbc_value = pyodbc_row[0]

        nc = nzpy_conn.cursor()
        nc.execute(sql, params)
        nzpy_row = nc.fetchone()
        assert nzpy_row is not None
        nzpy_value = nzpy_row[0]

        assert pyodbc_value == nzpy_value == 42
    finally:
        pyodbc_conn.close()
        nzpy_conn.close()


def test_decimal_param_renders_identically() -> None:
    """A Decimal parameter must not lose scale in either driver."""
    pyodbc_conn, nzpy_conn = _both_connections()
    try:
        value = decimal.Decimal("123.456")
        sql = "SELECT ?"

        pc = pyodbc_conn.cursor()
        pc.execute(sql, (value,))
        pyodbc_row = pc.fetchone()
        assert pyodbc_row is not None
        pyodbc_value = pyodbc_row[0]

        nc = nzpy_conn.cursor()
        nc.execute(sql, (value,))
        nzpy_row = nc.fetchone()
        assert nzpy_row is not None
        nzpy_value = nzpy_row[0]

        # Both render the literal into SQL text on this protocol path.
        assert str(pyodbc_value) == str(nzpy_value) == "123.456"
    finally:
        pyodbc_conn.close()
        nzpy_conn.close()

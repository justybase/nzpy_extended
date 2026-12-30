"""Database-free tests for pandas/numpy scalar support and helpers."""

from __future__ import annotations

import asyncio
import datetime
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("numpy")
pytest.importorskip("pandas")
pytest.importorskip("sqlalchemy")

import numpy as np
import pandas as pd
from sqlalchemy import Column, Integer, MetaData, Table

import nzpy_extended
import nzpy_extended.sync as nzpy_sync
from nzpy_extended import _bulk
from nzpy_extended.exceptions import ProgrammingError
from nzpy_extended.pandas_support import (
    load_dataframe_async,
    load_dataframe_sync,
    to_sql_method,
)
from nzpy_extended.sqlalchemy_dialect import NetezzaDialect
from nzpy_extended.utils import _sql_literal

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (np.int64(7), "7"),
        (np.int32(-2), "-2"),
        (np.uint64(42), "42"),
        (np.float64(1.5), "1.5"),
        (np.float32(1.5), "1.5"),
        (np.bool_(True), "TRUE"),
        (np.bool_(False), "FALSE"),
        (np.str_("abc"), "'abc'"),
        (np.datetime64("2024-01-02T03:04:05"), "'2024-01-02 03:04:05'"),
        (pd.Timestamp("2024-01-02 03:04:05"), "'2024-01-02 03:04:05'"),
        (np.datetime64("NaT"), "NULL"),
        (np.float64("nan"), "CAST('NaN' AS DOUBLE PRECISION)"),
        (pd.NA, "NULL"),
        (pd.NaT, "NULL"),
    ],
)
def test_sql_literal_normalizes_numpy_and_pandas_scalars(
    value: Any, expected: str
) -> None:
    assert _sql_literal(value) == expected


def test_bulk_inference_understands_numpy_and_pandas_values() -> None:
    rows = [
        {"id": np.int64(1), "amount": np.float32(1.5), "ts": pd.Timestamp("2024-01-01")},
        {"id": np.int64(2), "amount": pd.NA, "ts": pd.NaT},
    ]
    columns = _bulk.infer_columns(rows, None)
    by_name = {column.sql_name: column.ctype for column in columns}

    assert by_name["id"].kind == "int"
    assert by_name["amount"].kind == "float"
    assert by_name["ts"].kind == "timestamp"


def test_bulk_renderer_normalizes_numpy_and_pandas_values() -> None:
    columns = _bulk.explicit_columns(
        [
            ("id", "BIGINT"),
            ("flag", "BOOLEAN"),
            ("ts", "TIMESTAMP"),
            ("amount", "DOUBLE PRECISION"),
        ]
    )
    options = _bulk.build_options("|", "\\", None, ".")
    renderer = _bulk.RowRenderer(columns, options)

    rendered = renderer.render(
        [
            (
                np.int64(5),
                np.bool_(True),
                pd.Timestamp("2024-01-02T03:04:05"),
                np.float64(1.5),
            ),
            (pd.NA, pd.NA, pd.NaT, np.float32(2.5)),
        ]
    )

    assert rendered == (
        b"5|1|2024-01-02 03:04:05|1.5\n"
        b"\\N|\\N|\\N|2.5\n"
    )


class _FakeConnection:
    def __init__(self) -> None:
        self.kwargs: dict[str, Any] | None = None
        self.rows: list[tuple[Any, ...]] = []

    def load_data(self, **kwargs: Any) -> int:
        self.kwargs = kwargs
        self.rows = list(kwargs["rows"])
        return len(self.rows)


class _FakeAsyncConnection:
    def __init__(self) -> None:
        self.kwargs: dict[str, Any] | None = None
        self.rows: list[tuple[Any, ...]] = []

    async def load_data(self, **kwargs: Any) -> int:
        self.kwargs = kwargs
        self.rows = list(kwargs["rows"])
        return len(self.rows)


def _frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "id": pd.array([1, pd.NA], dtype="Int64"),
            "amount": [1.5, np.nan],
            "flag": pd.array([True, pd.NA], dtype="boolean"),
            "ts": pd.to_datetime(["2024-01-01 10:00:00", None]),
            "name": ["alpha", None],
        }
    )


def test_load_dataframe_sync_normalizes_values_and_missing_data() -> None:
    connection = _FakeConnection()
    frame = _frame()

    count = load_dataframe_sync(connection, frame, "DEMO")

    assert count == 2
    assert connection.kwargs is not None
    assert connection.kwargs["table_name"] == "DEMO"
    assert connection.kwargs["columns"] == [
        "id",
        "amount",
        "flag",
        "ts",
        "name",
    ]
    assert connection.kwargs["create_if_missing"] is True
    first, second = connection.rows
    assert first[0] == 1 and type(first[0]) is int
    assert first[1] == 1.5
    assert first[2] is True
    assert isinstance(first[3], datetime.datetime)
    assert first[4] == "alpha"
    assert second == (None, None, None, None, None)


def test_load_dataframe_sync_selects_requested_columns_in_order() -> None:
    connection = _FakeConnection()

    load_dataframe_sync(
        connection,
        _frame(),
        "DEMO",
        columns=[("name", "VARCHAR(10)"), ("id", "INTEGER")],
    )

    assert connection.kwargs is not None
    assert connection.kwargs["columns"] == [
        ("name", "VARCHAR(10)"),
        ("id", "INTEGER"),
    ]
    assert connection.rows[0] == ("alpha", 1)
    assert connection.rows[1] == (None, None)


def test_load_dataframe_sync_rejects_unknown_or_duplicate_columns() -> None:
    connection = _FakeConnection()
    with pytest.raises(ProgrammingError, match="not found in DataFrame"):
        load_dataframe_sync(connection, _frame(), "DEMO", columns=["missing"])
    with pytest.raises(ProgrammingError, match="duplicate column name"):
        load_dataframe_sync(connection, _frame(), "DEMO", columns=["id", "id"])
    with pytest.raises(ProgrammingError, match="must not be empty"):
        load_dataframe_sync(connection, _frame(), "DEMO", columns=[])

    duplicate_frame = pd.DataFrame([[1, 2]], columns=["a", "a"])
    with pytest.raises(ProgrammingError, match="duplicate column names"):
        load_dataframe_sync(connection, duplicate_frame, "DEMO")


def test_load_dataframe_async_normalizes_values() -> None:
    connection = _FakeAsyncConnection()

    count = asyncio.run(load_dataframe_async(connection, _frame(), "DEMO"))

    assert count == 2
    assert connection.kwargs is not None
    assert connection.kwargs["table_name"] == "DEMO"
    assert connection.rows[1] == (None, None, None, None, None)


def test_dataframe_helpers_are_exported() -> None:
    assert nzpy_extended.load_dataframe is load_dataframe_async
    assert nzpy_extended.to_sql_method is to_sql_method
    assert nzpy_sync.load_dataframe is load_dataframe_sync


def test_importing_driver_does_not_import_pandas_or_numpy() -> None:
    code = (
        "import sys, nzpy_extended; "
        "print(any(name in sys.modules for name in "
        "('pandas', 'numpy', 'sqlalchemy')))"
    )
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(Path(__file__).resolve().parents[1]),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "False"


class _FakeRawConnection:
    def __init__(self) -> None:
        self.kwargs: dict[str, Any] | None = None
        self.rows: list[tuple[Any, ...]] = []

    def load_data(self, **kwargs: Any) -> int:
        self.kwargs = kwargs
        self.rows = list(kwargs["rows"])
        return len(self.rows)


class _FakeProxy:
    def __init__(self, raw: Any) -> None:
        self.driver_connection = raw


class _FakeSQLAlchemyConnection:
    def __init__(self, raw: Any, dialect: Any = None) -> None:
        self.connection = _FakeProxy(raw)
        self.dialect = dialect or NetezzaDialect()


class _FakePandasTable:
    def __init__(self, table: Any) -> None:
        self.table = table


def test_to_sql_method_uses_existing_table_and_normalizes_rows() -> None:
    raw = _FakeRawConnection()
    connection = _FakeSQLAlchemyConnection(raw)
    table = Table("demo", MetaData(), Column("id", Integer))
    method = to_sql_method(encoding="UTF8", escape_char="\\")

    count = method(
        _FakePandasTable(table),
        connection,
        ["id"],
        [(np.int64(1),), (pd.NA,)],
    )

    assert count == 2
    assert raw.kwargs is not None
    assert raw.kwargs["table_name"] == "demo"
    assert raw.kwargs["columns"] == ["id"]
    assert raw.kwargs["create_if_missing"] is False
    assert raw.kwargs["encoding"] == "UTF8"
    assert raw.rows == [(1,), (None,)]


def test_to_sql_method_rejects_wrong_or_async_connection() -> None:
    table = _FakePandasTable(Table("demo", MetaData(), Column("id", Integer)))
    method = to_sql_method()

    class WrongDialect:
        name = "other"

    class OtherConnection:
        dialect = WrongDialect()
        connection = _FakeProxy(_FakeRawConnection())

    with pytest.raises(ProgrammingError, match="Netezza SQLAlchemy connection"):
        method(table, OtherConnection(), ["id"], [(1,)])

    class AsyncLikeConnection:
        dialect = NetezzaDialect()

        class connection:  # noqa: N801
            driver_connection = object()

    with pytest.raises(ProgrammingError, match="synchronous Netezza"):
        method(table, AsyncLikeConnection(), ["id"], [(1,)])

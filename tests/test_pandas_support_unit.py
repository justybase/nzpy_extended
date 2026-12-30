"""Database-free tests for pandas/numpy scalar support and helpers."""

from __future__ import annotations

import asyncio
import datetime
import os
import subprocess
import sys
from decimal import Decimal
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
from nzpy_extended.exceptions import DataError, ProgrammingError
from nzpy_extended.pandas_support import (
    load_dataframe_async,
    load_dataframe_sync,
    to_sql,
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


def _pyarrow() -> Any:
    return pytest.importorskip("pyarrow")


def test_sql_literal_normalizes_pyarrow_scalars() -> None:
    pa = _pyarrow()
    cases = [
        (pa.scalar(7), "7"),
        (pa.scalar(None, type=pa.int64()), "NULL"),
        (pa.scalar(Decimal("1.25"), type=pa.decimal128(5, 2)), "1.25"),
        (pa.scalar(datetime.date(2024, 1, 2), type=pa.date32()), "'2024-01-02'"),
        (
            pa.scalar(datetime.datetime(2024, 1, 2, 3, 4, 5), type=pa.timestamp("us")),
            "'2024-01-02 03:04:05'",
        ),
        (pa.scalar(b"ab", type=pa.binary()), "x'6162'"),
        (pa.scalar(True), "TRUE"),
        (pa.scalar("abc"), "'abc'"),
    ]
    for value, expected in cases:
        assert _sql_literal(value) == expected


def test_bulk_renderer_and_inference_normalize_pyarrow_values() -> None:
    pa = _pyarrow()
    columns = _bulk.explicit_columns(
        [("id", "BIGINT"), ("flag", "BOOLEAN"), ("name", "VARCHAR(10)")]
    )
    options = _bulk.build_options("|", "\\", None, ".")
    renderer = _bulk.RowRenderer(columns, options)

    rendered = renderer.render(
        [
            (pa.scalar(5), pa.scalar(True), pa.scalar("abc")),
            (
                pa.scalar(None, type=pa.int64()),
                pa.scalar(None, type=pa.bool_()),
                pa.scalar(None, type=pa.string()),
            ),
        ]
    )

    assert rendered == b"5|1|abc\n\\N|\\N|\\N\n"

    inferred = _bulk.infer_columns(
        [
            {"id": pa.scalar(1), "ts": pa.scalar(datetime.date(2024, 1, 2), type=pa.date32())},
        ],
        None,
    )
    by_name = {column.sql_name: column.ctype for column in inferred}
    assert by_name["id"].kind == "int"
    assert by_name["ts"].kind == "date"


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
        ("id", "BIGINT"),
        ("amount", "DOUBLE PRECISION"),
        ("flag", "BOOLEAN"),
        ("ts", "TIMESTAMP"),
        ("name", "VARCHAR(5)"),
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


def test_load_dataframe_infers_numpy_and_nullable_dtypes() -> None:
    connection = _FakeConnection()
    frame = pd.DataFrame(
        {
            "i8": pd.array([1, pd.NA], dtype="Int8"),
            "i16": pd.array([1, pd.NA], dtype="Int16"),
            "i32": pd.array([1, pd.NA], dtype="Int32"),
            "i64": pd.array([1, pd.NA], dtype="Int64"),
            "u8": pd.array([1, pd.NA], dtype="UInt8"),
            "u16": pd.array([1, pd.NA], dtype="UInt16"),
            "u32": pd.array([1, pd.NA], dtype="UInt32"),
            "u64": pd.array([1, pd.NA], dtype="UInt64"),
            "f32": pd.array([1.0, pd.NA], dtype="Float32"),
            "f64": pd.array([1.0, pd.NA], dtype="Float64"),
            "flag": pd.array([True, pd.NA], dtype="boolean"),
            "ts": pd.to_datetime(["2024-01-01", None]),
            "text": ["abc", None],
        }
    )

    load_dataframe_sync(connection, frame, "DEMO")

    assert connection.kwargs is not None
    assert connection.kwargs["columns"] == [
        ("i8", "BYTEINT"),
        ("i16", "SMALLINT"),
        ("i32", "INTEGER"),
        ("i64", "BIGINT"),
        ("u8", "SMALLINT"),
        ("u16", "INTEGER"),
        ("u32", "BIGINT"),
        ("u64", "NUMERIC(20,0)"),
        ("f32", "REAL"),
        ("f64", "DOUBLE PRECISION"),
        ("flag", "BOOLEAN"),
        ("ts", "TIMESTAMP"),
        ("text", "VARCHAR(3)"),
    ]


def test_load_dataframe_text_types_respect_unicode_and_encoding() -> None:
    connection = _FakeConnection()
    latin9 = pd.DataFrame({"ascii": ["abc"], "euro": ["€"]})
    load_dataframe_sync(connection, latin9, "DEMO")
    assert connection.kwargs is not None
    assert connection.kwargs["columns"] == [
        ("ascii", "VARCHAR(3)"),
        ("euro", "VARCHAR(1)"),
    ]

    mixed = pd.DataFrame(
        {"ascii": ["abc"], "euro": ["€"], "polish": ["żółw"]}
    )
    load_dataframe_sync(connection, mixed, "DEMO")
    assert connection.kwargs is not None
    assert connection.kwargs["columns"] == [
        ("ascii", "VARCHAR(3)"),
        ("euro", "VARCHAR(3)"),
        ("polish", "NVARCHAR(4)"),
    ]

    load_dataframe_sync(connection, latin9, "DEMO", encoding="INTERNAL")
    assert connection.kwargs is not None
    assert connection.kwargs["columns"] == [
        ("ascii", "VARCHAR(3)"),
        ("euro", "VARCHAR(3)"),
    ]

    load_dataframe_sync(
        connection, pd.DataFrame({"ascii": ["abc"], "polish": ["żółw"]}), "DEMO", encoding="UTF8"
    )
    assert connection.kwargs is not None
    assert connection.kwargs["columns"] == [
        ("ascii", "NVARCHAR(3)"),
        ("polish", "NVARCHAR(4)"),
    ]

    with pytest.raises(DataError, match="LATIN9"):
        load_dataframe_sync(
            connection, pd.DataFrame({"polish": ["żółw"]}), "DEMO", encoding="LATIN9"
        )


def test_load_dataframe_dtype_overrides_and_precedence() -> None:
    connection = _FakeConnection()
    frame = pd.DataFrame({"id": [1], "name": ["alpha"]})

    load_dataframe_sync(connection, frame, "DEMO", dtype={"id": "INTEGER"})
    assert connection.kwargs is not None
    assert connection.kwargs["columns"] == [
        ("id", "INTEGER"),
        ("name", "VARCHAR(5)"),
    ]

    load_dataframe_sync(connection, frame, "DEMO", dtype="VARCHAR(10)")
    assert connection.kwargs is not None
    assert connection.kwargs["columns"] == [
        ("id", "VARCHAR(10)"),
        ("name", "VARCHAR(10)"),
    ]

    load_dataframe_sync(
        connection,
        frame,
        "DEMO",
        columns=["name", "id"],
        dtype={"name": "VARCHAR(99)", "id": "SMALLINT"},
    )
    assert connection.kwargs is not None
    assert connection.kwargs["columns"] == [
        ("name", "VARCHAR(99)"),
        ("id", "SMALLINT"),
    ]

    load_dataframe_sync(
        connection,
        frame,
        "DEMO",
        columns=[("name", "VARCHAR(20)"), "id"],
        dtype={"name": "VARCHAR(99)"},
    )
    assert connection.kwargs is not None
    assert connection.kwargs["columns"] == [
        ("name", "VARCHAR(20)"),
        ("id", "BIGINT"),
    ]

    with pytest.raises(ProgrammingError, match="not in the selected columns"):
        load_dataframe_sync(connection, frame, "DEMO", dtype={"missing": "INT"})
    with pytest.raises(ProgrammingError, match="must be strings"):
        load_dataframe_sync(connection, frame, "DEMO", dtype={"id": 1})  # type: ignore[dict-item]
    with pytest.raises(ProgrammingError, match="type string or a mapping"):
        load_dataframe_sync(connection, frame, "DEMO", dtype=123)  # type: ignore[arg-type]


def test_load_dataframe_columns_names_only_infers_types() -> None:
    connection = _FakeConnection()

    load_dataframe_sync(connection, _frame(), "DEMO", columns=["name", "id"])

    assert connection.kwargs is not None
    assert connection.kwargs["columns"] == [
        ("name", "VARCHAR(5)"),
        ("id", "BIGINT"),
    ]
    assert connection.rows[0] == ("alpha", 1)


def test_load_dataframe_object_columns_infer_from_values() -> None:
    connection = _FakeConnection()
    frame = pd.DataFrame(
        {
            "decimal": [Decimal("1.25"), Decimal("-3.25")],
            "date_value": [datetime.date(2024, 1, 2), None],
            "date_text": ["2024-01-02", "2024-01-03"],
        }
    )

    load_dataframe_sync(connection, frame, "DEMO")

    assert connection.kwargs is not None
    columns = dict(connection.kwargs["columns"])
    assert columns["decimal"].startswith("NUMERIC(")
    assert columns["date_value"] == "DATE"
    assert columns["date_text"] == "VARCHAR(10)"


def test_load_dataframe_rejects_timezone_aware_and_timedelta() -> None:
    connection = _FakeConnection()
    tz_frame = pd.DataFrame(
        {"ts": pd.to_datetime(["2024-01-01"]).tz_localize("UTC")}
    )
    with pytest.raises(DataError, match="timezone-aware"):
        load_dataframe_sync(connection, tz_frame, "DEMO")

    object_tz_frame = pd.DataFrame(
        {"ts": [pd.Timestamp("2024-01-01", tz="UTC")]}
    )
    with pytest.raises(DataError, match="timezone-aware"):
        load_dataframe_sync(connection, object_tz_frame, "DEMO")

    delta_frame = pd.DataFrame({"delta": pd.to_timedelta(["1 day"])})
    with pytest.raises(DataError, match="timedelta"):
        load_dataframe_sync(connection, delta_frame, "DEMO")


def test_load_dataframe_rejects_oversized_text() -> None:
    connection = _FakeConnection()
    with pytest.raises(DataError, match="VARCHAR"):
        load_dataframe_sync(
            connection,
            pd.DataFrame({"text": ["a" * 64_001]}),
            "DEMO",
        )
    with pytest.raises(DataError, match="NVARCHAR"):
        load_dataframe_sync(
            connection,
            pd.DataFrame({"text": ["ż" * 16_001]}),
            "DEMO",
        )


def test_load_dataframe_pyarrow_dtype_backend() -> None:
    _pyarrow()
    connection = _FakeConnection()
    frame = pd.DataFrame(
        {
            "id": pd.array([1, pd.NA], dtype="Int64"),
            "text": ["abc", None],
            "ts": pd.to_datetime(["2024-01-01", None]),
        }
    ).convert_dtypes(dtype_backend="pyarrow")

    load_dataframe_sync(connection, frame, "DEMO")

    assert connection.kwargs is not None
    assert connection.kwargs["columns"] == [
        ("id", "BIGINT"),
        ("text", "VARCHAR(3)"),
        ("ts", "TIMESTAMP"),
    ]


def test_load_dataframe_maps_pyarrow_dtypes() -> None:
    pa = _pyarrow()
    connection = _FakeConnection()
    frame = pd.DataFrame(
        {
            "i8": pd.array([1], dtype=pd.ArrowDtype(pa.int8())),
            "u64": pd.array([1], dtype=pd.ArrowDtype(pa.uint64())),
            "f16": pd.array([1.5], dtype=pd.ArrowDtype(pa.float16())),
            "f32": pd.array([1.5], dtype=pd.ArrowDtype(pa.float32())),
            "dec": pd.array(
                [Decimal("1.250")],
                dtype=pd.ArrowDtype(pa.decimal128(18, 3)),
            ),
            "date": pd.array(
                [datetime.date(2024, 1, 2)],
                dtype=pd.ArrowDtype(pa.date32()),
            ),
            "time": pd.array(
                [datetime.time(12, 34)],
                dtype=pd.ArrowDtype(pa.time64("us")),
            ),
            "ts": pd.array(
                [pd.Timestamp("2024-01-02 03:04:05")],
                dtype=pd.ArrowDtype(pa.timestamp("us")),
            ),
            "text": pd.array(
                ["żółw"],
                dtype=pd.ArrowDtype(pa.string()),
            ),
            "dict_text": pd.array(
                ["a"],
                dtype=pd.ArrowDtype(
                    pa.dictionary(pa.int32(), pa.string())
                ),
            ),
            "null": pd.array(
                [None],
                dtype=pd.ArrowDtype(pa.null()),
            ),
        }
    )

    load_dataframe_sync(connection, frame, "DEMO")

    assert connection.kwargs is not None
    assert connection.kwargs["columns"] == [
        ("i8", "BYTEINT"),
        ("u64", "NUMERIC(20,0)"),
        ("f16", "REAL"),
        ("f32", "REAL"),
        ("dec", "NUMERIC(18,3)"),
        ("date", "DATE"),
        ("time", "TIME"),
        ("ts", "TIMESTAMP"),
        ("text", "NVARCHAR(4)"),
        ("dict_text", "VARCHAR(1)"),
        ("null", "VARCHAR(255)"),
    ]


def test_load_dataframe_rejects_unsupported_pyarrow_dtypes() -> None:
    pa = _pyarrow()
    connection = _FakeConnection()
    cases = [
        (
            pd.DataFrame(
                {
                    "ts": pd.array(
                        [pd.Timestamp("2024-01-01", tz="UTC")],
                        dtype=pd.ArrowDtype(
                            pa.timestamp("us", tz="UTC")
                        ),
                    )
                }
            ),
            "timezone-aware",
        ),
        (
            pd.DataFrame(
                {
                    "bin": pd.array(
                        [b"ab"],
                        dtype=pd.ArrowDtype(pa.binary()),
                    )
                }
            ),
            "binary",
        ),
        (
            pd.DataFrame(
                {
                    "dur": pd.array(
                        [pd.Timedelta("1 day")],
                        dtype=pd.ArrowDtype(pa.duration("us")),
                    )
                }
            ),
            "duration",
        ),
        (
            pd.DataFrame(
                {
                    "lst": pd.array(
                        [[1, 2]],
                        dtype=pd.ArrowDtype(pa.list_(pa.int64())),
                    )
                }
            ),
            "unsupported PyArrow dtype",
        ),
        (
            pd.DataFrame(
                {
                    "dec": pd.array(
                        [Decimal("1")],
                        dtype=pd.ArrowDtype(pa.decimal256(40, 2)),
                    )
                }
            ),
            "38 digits",
        ),
    ]
    for frame, message in cases:
        with pytest.raises(DataError, match=message):
            load_dataframe_sync(connection, frame, "DEMO")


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
    assert nzpy_extended.to_sql is to_sql
    assert nzpy_extended.to_sql_method is to_sql_method
    assert nzpy_sync.load_dataframe is load_dataframe_sync


class _FakePandasFrame:
    def __init__(self, result: int | None = 3) -> None:
        self.result = result
        self.calls: list[tuple[str, Any, dict[str, Any]]] = []

    def to_sql(self, table_name: str, engine: Any, **kwargs: Any) -> int | None:
        self.calls.append((table_name, engine, kwargs))
        return self.result


def test_to_sql_wrapper_sets_bulk_method_and_index_false() -> None:
    frame = _FakePandasFrame()
    engine = object()

    result = nzpy_extended.to_sql(frame, "ORDERS", engine)

    assert result == 3
    name, passed_engine, kwargs = frame.calls[0]
    assert name == "ORDERS"
    assert passed_engine is engine
    assert kwargs["index"] is False
    assert kwargs["if_exists"] == "fail"
    assert callable(kwargs["method"])


def test_to_sql_wrapper_forwards_overrides() -> None:
    frame = _FakePandasFrame(result=None)
    engine = object()
    custom_method = lambda *args: 0  # noqa: E731

    result = nzpy_extended.to_sql(
        frame,
        "ORDERS",
        engine,
        schema="ADMIN",
        if_exists="append",
        index=True,
        index_label="row_id",
        chunksize=10,
        dtype={"ID": "BIGINT"},
        method=custom_method,
    )

    assert result is None
    _, _, kwargs = frame.calls[0]
    assert kwargs == {
        "schema": "ADMIN",
        "if_exists": "append",
        "index": True,
        "index_label": "row_id",
        "chunksize": 10,
        "dtype": {"ID": "BIGINT"},
        "method": custom_method,
    }


def test_importing_driver_does_not_import_pandas_or_numpy() -> None:
    code = (
        "import sys, nzpy_extended; "
        "print(any(name in sys.modules for name in "
        "('pandas', 'numpy', 'pyarrow', 'sqlalchemy')))"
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

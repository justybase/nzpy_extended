"""Live pandas + SQLAlchemy coverage against a Netezza appliance."""

from __future__ import annotations

import datetime
import os
import warnings
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest

pytest.importorskip("numpy")
pd = pytest.importorskip("pandas")
pytest.importorskip("sqlalchemy")

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Integer,
    MetaData,
    Numeric,
    String,
    Table,
    create_engine,
    text,
)
from sqlalchemy.dialects import registry
from sqlalchemy.engine import Engine, URL
from sqlalchemy.exc import SAWarning

import nzpy_extended
import nzpy_extended.sync as nzpy_sync
from nzpy_extended.sqlalchemy_dialect import NetezzaDialect

registry.register(
    "netezza.nzpy_extended",
    "nzpy_extended.sqlalchemy_dialect",
    "NetezzaDialect",
)
registry.register(
    "netezza",
    "nzpy_extended.sqlalchemy_dialect",
    "NetezzaDialect",
)

pytestmark = [pytest.mark.smoke, pytest.mark.full]

TABLE_NAME = "NZPY_PANDAS_TEST"
LOAD_TABLE = "NZPY_PANDAS_LOAD"

_ENV_KEYS = (
    "NZ_DEV_HOST",
    "NZ_DEV_PORT",
    "NZ_DEV_DATABASE",
    "NZ_DEV_USER",
    "NZ_DEV_PASSWORD",
)


def _url() -> URL:
    missing = [key for key in _ENV_KEYS if not os.environ.get(key)]
    if missing:
        pytest.skip(f"live Netezza tests require {', '.join(missing)}")
    return URL.create(
        "netezza+nzpy_extended",
        username=os.environ["NZ_DEV_USER"],
        password=os.environ["NZ_DEV_PASSWORD"],
        host=os.environ["NZ_DEV_HOST"],
        port=int(os.environ["NZ_DEV_PORT"]),
        database=os.environ["NZ_DEV_DATABASE"],
    )


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    engine = create_engine(_url(), pool_pre_ping=True)
    try:
        yield engine
    finally:
        engine.dispose()


def _drop_table(engine: Engine, name: str) -> None:
    with engine.connect() as conn:
        if conn.dialect.has_table(conn, name):
            conn.exec_driver_sql(f'DROP TABLE "{name}"')
        conn.commit()


def _frame() -> Any:
    frame = pd.DataFrame(
        {
            "id": [1, 2, 3],
            "name": ["alpha", None, "gamma"],
            "amount": [Decimal("12.50"), None, Decimal("-3.25")],
            "flag": [True, None, False],
            "event_ts": pd.to_datetime(
                ["2024-01-01 10:00:00", None, "2024-03-04 05:06:07"]
            ),
        }
    )
    frame["flag"] = frame["flag"].astype("boolean")
    return frame


def test_to_sql_helper_and_read_sql_roundtrip(engine: Engine) -> None:
    _drop_table(engine, TABLE_NAME)
    frame = _frame()
    dtype = {
        "id": BigInteger(),
        "name": String(50),
        "amount": Numeric(12, 2),
        "flag": Boolean(),
        "event_ts": DateTime(),
    }
    try:
        written = nzpy_extended.to_sql(
            frame,
            TABLE_NAME,
            engine,
            if_exists="replace",
            dtype=dtype,
            chunksize=2,
        )
        assert written == 3

        result = pd.read_sql_query(
            f'SELECT "ID", "NAME", "AMOUNT", "FLAG", "EVENT_TS" '
            f'FROM "{TABLE_NAME}" ORDER BY "ID"',
            engine,
            coerce_float=False,
        )
        assert list(result.columns) == ["ID", "NAME", "AMOUNT", "FLAG", "EVENT_TS"]
        assert result["ID"].tolist() == [1, 2, 3]
        assert result["NAME"].iloc[0] == "alpha"
        assert pd.isna(result["NAME"].iloc[1])
        assert result["NAME"].iloc[2] == "gamma"
        assert result["AMOUNT"].iloc[0] == Decimal("12.50")
        assert pd.isna(result["AMOUNT"].iloc[1])
        assert result["AMOUNT"].iloc[2] == Decimal("-3.25")
        assert result["FLAG"].iloc[0] in (True, 1)
        assert pd.isna(result["FLAG"].iloc[1])
        assert result["EVENT_TS"].iloc[0] == pd.Timestamp("2024-01-01 10:00:00")
        assert pd.isna(result["EVENT_TS"].iloc[1])
    finally:
        _drop_table(engine, TABLE_NAME)


def test_to_sql_default_index_ddl_is_skipped(engine: Engine) -> None:
    _drop_table(engine, TABLE_NAME)
    frame = pd.DataFrame({"row_id": [1, 2], "value": ["a", "b"]}).set_index(
        "row_id"
    )
    try:
        with pytest.warns(SAWarning, match="Netezza does not support indexes"):
            written = frame.to_sql(
                TABLE_NAME,
                engine,
                if_exists="replace",
                index=True,
            )
        assert written == 2
        result = pd.read_sql_query(
            f'SELECT "ROW_ID", "VALUE" FROM "{TABLE_NAME}" ORDER BY "ROW_ID"',
            engine,
        )
        assert result["ROW_ID"].tolist() == [1, 2]
        assert result["VALUE"].tolist() == ["a", "b"]
    finally:
        _drop_table(engine, TABLE_NAME)


def test_read_sql_chunks_with_server_side_cursor(engine: Engine) -> None:
    _drop_table(engine, LOAD_TABLE)
    metadata = MetaData()
    Table(
        LOAD_TABLE,
        metadata,
        Column("id", Integer, primary_key=True),
        Column("name", String(20)),
    )
    metadata.create_all(engine)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(f'INSERT INTO "{LOAD_TABLE}" ("ID", "NAME") VALUES (:id, :name)'),
                [{"id": i, "name": f"row-{i:02d}"} for i in range(1, 26)],
            )
        chunks: list[Any] = []
        with engine.connect().execution_options(stream_results=True) as conn:
            for chunk in pd.read_sql_query(
                f'SELECT "ID", "NAME" FROM "{LOAD_TABLE}" ORDER BY "ID"',
                conn,
                chunksize=7,
            ):
                chunks.append(chunk)
        assert [len(chunk) for chunk in chunks] == [7, 7, 7, 4]
        ids = [int(value) for chunk in chunks for value in chunk["ID"]]
        assert ids == list(range(1, 26))
    finally:
        _drop_table(engine, LOAD_TABLE)


def test_to_sql_if_exists_modes_and_multiindex(engine: Engine) -> None:
    _drop_table(engine, TABLE_NAME)
    frame = pd.DataFrame(
        {"value": [1, 2]},
        index=pd.MultiIndex.from_tuples(
            [(1, "a"), (2, "b")], names=["k1", "k2"]
        ),
    )
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SAWarning)
            written = nzpy_extended.to_sql(
                frame,
                TABLE_NAME,
                engine,
                if_exists="replace",
                index=True,
            )
        assert written == 2
        result = pd.read_sql_query(
            f'SELECT "K1", "K2", "VALUE" FROM "{TABLE_NAME}" ORDER BY "K1"',
            engine,
        )
        assert result["K1"].tolist() == [1, 2]
        assert result["K2"].tolist() == ["a", "b"]

        extra = pd.DataFrame({"K1": [3], "K2": ["c"], "VALUE": [3]})
        assert nzpy_extended.to_sql(
            extra, TABLE_NAME, engine, if_exists="append", index=False
        ) == 1
        result = pd.read_sql_query(
            f'SELECT "K1", "VALUE" FROM "{TABLE_NAME}" ORDER BY "K1"',
            engine,
        )
        assert result["K1"].tolist() == [1, 2, 3]

        replacement = pd.DataFrame({"K1": [9], "K2": ["z"], "VALUE": [9]})
        assert nzpy_extended.to_sql(
            replacement,
            TABLE_NAME,
            engine,
            if_exists="delete_rows",
            index=False,
        ) == 1
        result = pd.read_sql_query(
            f'SELECT "K1", "VALUE" FROM "{TABLE_NAME}"',
            engine,
        )
        assert result["K1"].tolist() == [9]
        with pytest.raises(ValueError, match="already exists"):
            nzpy_extended.to_sql(
                replacement, TABLE_NAME, engine, if_exists="fail", index=False
            )
    finally:
        _drop_table(engine, TABLE_NAME)


def test_load_dataframe_sync_auto_types_unicode_and_existing_table(
    engine: Engine,
) -> None:
    _drop_table(engine, LOAD_TABLE)
    frame = pd.DataFrame(
        {
            "id": pd.array([1, pd.NA], dtype="Int64"),
            "amount": [1.5, float("nan")],
            "flag": pd.array([True, pd.NA], dtype="boolean"),
            "ts": pd.to_datetime(["2024-01-01 10:00:00", None]),
            "name": ["alpha", None],
            "unicode_name": ["żółw", None],
        }
    )
    connection = nzpy_sync.connect(
        user=os.environ["NZ_DEV_USER"],
        password=os.environ["NZ_DEV_PASSWORD"],
        host=os.environ["NZ_DEV_HOST"],
        port=int(os.environ["NZ_DEV_PORT"]),
        database=os.environ["NZ_DEV_DATABASE"],
    )
    try:
        count = nzpy_sync.load_dataframe(connection, frame, LOAD_TABLE)
        assert count == 2
        extra = pd.DataFrame(
            {
                "id": pd.array([3], dtype="Int64"),
                "amount": [3.5],
                "flag": pd.array([False], dtype="boolean"),
                "ts": pd.to_datetime(["2024-03-04 05:06:07"]),
                "name": ["gamma"],
                "unicode_name": ["żółć"],
            }
        )
        assert nzpy_sync.load_dataframe(connection, extra, LOAD_TABLE) == 1
    finally:
        connection.close()
    try:
        result = pd.read_sql_query(
            f'SELECT "ID", "AMOUNT", "FLAG", "TS", "NAME", "UNICODE_NAME" '
            f'FROM "{LOAD_TABLE}" ORDER BY "ID"',
            engine,
            coerce_float=False,
        )
        assert len(result) == 3
        assert result["ID"].isna().any()
        assert sorted(int(value) for value in result["ID"].dropna()) == [1, 3]
        row1 = result[result["ID"] == 1].iloc[0]
        row3 = result[result["ID"] == 3].iloc[0]
        assert row1["NAME"] == "alpha"
        assert row1["UNICODE_NAME"] == "żółw"
        assert row3["NAME"] == "gamma"
        assert row3["UNICODE_NAME"] == "żółć"
        assert not pd.isna(row1["AMOUNT"])
        assert float(row1["AMOUNT"]) == 1.5
        assert not pd.isna(row1["FLAG"])
        assert bool(row1["FLAG"]) is True
        assert pd.Timestamp(row1["TS"]) == pd.Timestamp("2024-01-01 10:00:00")
    finally:
        _drop_table(engine, LOAD_TABLE)


def test_load_dataframe_pyarrow_roundtrip(engine: Engine) -> None:
    pa = pytest.importorskip("pyarrow")
    _drop_table(engine, LOAD_TABLE)
    frame = pd.DataFrame(
        {
            "id": pd.array([1, pd.NA], dtype=pd.ArrowDtype(pa.int64())),
            "amount_value": pd.array(
                [Decimal("12.50"), None],
                dtype=pd.ArrowDtype(pa.decimal128(12, 2)),
            ),
            "flag": pd.array([True, None], dtype=pd.ArrowDtype(pa.bool_())),
            "date_value": pd.array(
                [datetime.date(2024, 1, 2), None],
                dtype=pd.ArrowDtype(pa.date32()),
            ),
            "time_value": pd.array(
                [datetime.time(12, 34, 56), None],
                dtype=pd.ArrowDtype(pa.time64("us")),
            ),
            "ts": pd.array(
                [pd.Timestamp("2024-01-02 03:04:05"), None],
                dtype=pd.ArrowDtype(pa.timestamp("us")),
            ),
            "name": pd.array(
                ["alpha", None], dtype=pd.ArrowDtype(pa.string())
            ),
            "unicode_name": pd.array(
                ["żółw", None], dtype=pd.ArrowDtype(pa.string())
            ),
        }
    )
    connection = nzpy_sync.connect(
        user=os.environ["NZ_DEV_USER"],
        password=os.environ["NZ_DEV_PASSWORD"],
        host=os.environ["NZ_DEV_HOST"],
        port=int(os.environ["NZ_DEV_PORT"]),
        database=os.environ["NZ_DEV_DATABASE"],
    )
    try:
        assert nzpy_sync.load_dataframe(connection, frame, LOAD_TABLE) == 2
    finally:
        connection.close()
    try:
        result = pd.read_sql_query(
            f'SELECT "ID", "AMOUNT_VALUE", "FLAG", "DATE_VALUE", "TIME_VALUE", '
            f'"TS", "NAME", "UNICODE_NAME" FROM "{LOAD_TABLE}" ORDER BY "ID"',
            engine,
            coerce_float=False,
            dtype_backend="pyarrow",
        )
        assert "pyarrow" in str(result["ID"].dtype)
        assert "pyarrow" in str(result["AMOUNT_VALUE"].dtype)
        assert "pyarrow" in str(result["NAME"].dtype)
        row = result[result["ID"] == 1].iloc[0]
        assert Decimal(str(row["AMOUNT_VALUE"])) == Decimal("12.50")
        assert bool(row["FLAG"]) is True
        assert (
            row["DATE_VALUE"] == datetime.date(2024, 1, 2)
            or str(row["DATE_VALUE"])[:10] == "2024-01-02"
        )
        assert (
            row["TIME_VALUE"] == datetime.time(12, 34, 56)
            or str(row["TIME_VALUE"]).startswith("12:34:56")
        )
        assert pd.Timestamp(row["TS"]) == pd.Timestamp("2024-01-02 03:04:05")
        assert row["NAME"] == "alpha"
        assert row["UNICODE_NAME"] == "żółw"
    finally:
        _drop_table(engine, LOAD_TABLE)


def test_to_sql_pyarrow_backed_frame(engine: Engine) -> None:
    pa = pytest.importorskip("pyarrow")
    _drop_table(engine, TABLE_NAME)
    frame = pd.DataFrame(
        {
            "id": pd.array([1, 2], dtype=pd.ArrowDtype(pa.int64())),
            "name": pd.array(
                ["alpha", "beta"], dtype=pd.ArrowDtype(pa.string())
            ),
            "amount": pd.array(
                [Decimal("1.25"), Decimal("2.50")],
                dtype=pd.ArrowDtype(pa.decimal128(10, 2)),
            ),
            "flag": pd.array(
                [True, False], dtype=pd.ArrowDtype(pa.bool_())
            ),
            "event_ts": pd.array(
                [
                    pd.Timestamp("2024-01-01 10:00:00"),
                    pd.Timestamp("2024-01-02 11:00:00"),
                ],
                dtype=pd.ArrowDtype(pa.timestamp("us")),
            ),
        }
    )
    try:
        written = nzpy_extended.to_sql(
            frame,
            TABLE_NAME,
            engine,
            if_exists="replace",
            dtype={
                "id": BigInteger(),
                "name": String(20),
                "amount": Numeric(10, 2),
                "flag": Boolean(),
                "event_ts": DateTime(),
            },
        )
        assert written == 2
        result = pd.read_sql_query(
            f'SELECT "ID", "NAME", "AMOUNT", "FLAG", "EVENT_TS" '
            f'FROM "{TABLE_NAME}" ORDER BY "ID"',
            engine,
            coerce_float=False,
            dtype_backend="pyarrow",
        )
        assert "pyarrow" in str(result["ID"].dtype)
        assert "pyarrow" in str(result["NAME"].dtype)
        assert result["ID"].tolist() == [1, 2]
        assert result["NAME"].tolist() == ["alpha", "beta"]
        assert Decimal(str(result["AMOUNT"].iloc[0])) == Decimal("1.25")
        assert bool(result["FLAG"].iloc[0]) is True
        assert pd.Timestamp(result["EVENT_TS"].iloc[0]) == pd.Timestamp(
            "2024-01-01 10:00:00"
        )
    finally:
        _drop_table(engine, TABLE_NAME)


def test_load_dataframe_sync_with_missing_values(engine: Engine) -> None:
    _drop_table(engine, LOAD_TABLE)
    frame = pd.DataFrame(
        {
            "id": pd.array([1, pd.NA], dtype="Int64"),
            "amount": [1.5, float("nan")],
            "flag": pd.array([True, pd.NA], dtype="boolean"),
            "ts": pd.to_datetime(["2024-01-01 10:00:00", None]),
            "name": ["alpha", None],
        }
    )
    connection = nzpy_sync.connect(
        user=os.environ["NZ_DEV_USER"],
        password=os.environ["NZ_DEV_PASSWORD"],
        host=os.environ["NZ_DEV_HOST"],
        port=int(os.environ["NZ_DEV_PORT"]),
        database=os.environ["NZ_DEV_DATABASE"],
    )
    try:
        count = nzpy_sync.load_dataframe(
            connection,
            frame,
            LOAD_TABLE,
            columns=[
                ("id", "INTEGER"),
                ("amount", "DOUBLE PRECISION"),
                ("flag", "BOOLEAN"),
                ("ts", "TIMESTAMP"),
                ("name", "VARCHAR(20)"),
            ],
        )
        assert count == 2
    finally:
        connection.close()
        _drop_table(engine, LOAD_TABLE)


@pytest.mark.asyncio
async def test_load_dataframe_async_with_missing_values(
    engine: Engine, con: Any
) -> None:
    _drop_table(engine, LOAD_TABLE)
    frame = pd.DataFrame(
        {
            "id": pd.array([7, pd.NA], dtype="Int64"),
            "ts": pd.to_datetime(["2024-02-03 04:05:06", None]),
        }
    )
    try:
        count = await nzpy_extended.load_dataframe(
            con,
            frame,
            LOAD_TABLE,
            columns=[("id", "INTEGER"), ("ts", "TIMESTAMP")],
        )
        assert count == 2
    finally:
        _drop_table(engine, LOAD_TABLE)

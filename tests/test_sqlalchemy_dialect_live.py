"""Live SQLAlchemy 2.0 Core coverage against a Netezza appliance."""

from __future__ import annotations

import datetime
import os
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest

pytest.importorskip("sqlalchemy")

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Integer,
    MetaData,
    Numeric,
    Sequence,
    String,
    Table,
    create_engine,
    func,
    select,
    text,
)
from sqlalchemy.dialects import registry
from sqlalchemy.engine import Engine, URL
from sqlalchemy.exc import InvalidRequestError, SQLAlchemyError

from nzpy_extended.sqlalchemy_dialect import TIMETZ

registry.register(
    "netezza.nzpy_extended",
    "nzpy_extended.sqlalchemy_dialect",
    "NetezzaDialect",
)

pytestmark = [pytest.mark.smoke, pytest.mark.full]

TABLE_NAME = "NZPY_SQLA_TEST"
SEQUENCE_NAME = "NZPY_SQLA_TEST_SEQ"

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


def _drop_objects(engine: Engine) -> None:
    with engine.connect() as conn:
        if conn.dialect.has_table(conn, TABLE_NAME):
            conn.exec_driver_sql(f'DROP TABLE "{TABLE_NAME}"')
        if conn.dialect.has_sequence(conn, SEQUENCE_NAME):
            conn.exec_driver_sql(f'DROP SEQUENCE "{SEQUENCE_NAME}"')
        conn.commit()


@pytest.fixture
def table(engine: Engine) -> Iterator[Table]:
    _drop_objects(engine)

    metadata = MetaData()
    sequence = Sequence(SEQUENCE_NAME)
    table = Table(
        TABLE_NAME,
        metadata,
        Column("id", BigInteger, sequence, primary_key=True),
        Column("name", String(20), nullable=False),
        Column("amount", Numeric(10, 2)),
        Column("flag", Boolean),
        Column("made_at", DateTime),
        netezza_distribute_on=["id"],
    )
    metadata.create_all(engine)
    try:
        yield table
    finally:
        try:
            _drop_objects(engine)
        except SQLAlchemyError:
            pass


def test_connection_reports_server_and_session_details(engine: Engine) -> None:
    with engine.connect() as conn:
        assert conn.execute(text("SELECT 1")).scalar() == 1
        assert engine.dialect.server_version_info is not None
        assert engine.dialect.server_version_info[0] >= 7
        assert engine.dialect.default_schema_name
        assert (
            conn.connection.driver_connection.autocommit  # type: ignore[union-attr]
            is False
        )


def test_text_sql_with_parameters(engine: Engine) -> None:
    with engine.connect() as conn:
        total = conn.execute(
            text("SELECT :left_value + :right_value AS total"),
            {"left_value": 19, "right_value": 23},
        ).scalar_one()

        assert total == 42


def test_core_insert_select_update_delete(table: Table, engine: Engine) -> None:
    with engine.begin() as conn:
        result = conn.execute(
            table.insert().values(
                name="alpha",
                amount=Decimal("12.34"),
                flag=True,
                made_at=datetime.datetime(2024, 1, 2, 3, 4, 5),
            )
        )
        assert result.rowcount == 1

    with engine.connect() as conn:
        row = conn.execute(
            select(
                table.c.id,
                table.c.name,
                table.c.amount,
                table.c.flag,
                table.c.made_at,
            )
        ).one()
        assert row.id == 1
        assert row.name == "alpha"
        assert row.amount == Decimal("12.34")
        assert row.flag is True
        assert row.made_at == datetime.datetime(2024, 1, 2, 3, 4, 5)

    with engine.begin() as conn:
        result = conn.execute(
            table.update()
            .where(table.c.name == "alpha")
            .values(name="beta", flag=False)
        )
        assert result.rowcount == 1

    with engine.connect() as conn:
        assert conn.execute(select(table.c.name)).scalar_one() == "beta"
        assert conn.execute(select(table.c.flag)).scalar_one() is False

    with engine.begin() as conn:
        result = conn.execute(
            table.delete().where(table.c.name == "beta")
        )
        assert result.rowcount == 1

    with engine.connect() as conn:
        assert (
            conn.execute(select(func.count()).select_from(table)).scalar_one()
            == 0
        )


def test_executemany_insert_sums_rowcount(table: Table, engine: Engine) -> None:
    with engine.begin() as conn:
        result = conn.execute(
            table.insert(),
            [
                {"name": "one"},
                {"name": "two"},
                {"name": "three"},
            ],
        )
        assert result.rowcount == 3

    with engine.connect() as conn:
        rows = conn.execute(
            select(table.c.name).order_by(table.c.name)
        ).all()

        assert [row.name for row in rows] == ["one", "three", "two"]


def test_sequence_default_populates_primary_key(
    table: Table, engine: Engine
) -> None:
    with engine.begin() as conn:
        conn.execute(table.insert().values(name="first"))
        conn.execute(table.insert().values(name="second"))

    with engine.connect() as conn:
        ids = conn.execute(select(table.c.id).order_by(table.c.id)).scalars().all()

        assert ids == [1, 2]


def test_transaction_rollback_discards_insert(table: Table, engine: Engine) -> None:
    with pytest.raises(RuntimeError, match="force rollback"):
        with engine.begin() as conn:
            conn.execute(table.insert().values(name="rolled back"))
            raise RuntimeError("force rollback")

    with engine.connect() as conn:
        assert (
            conn.execute(select(func.count()).select_from(table)).scalar_one()
            == 0
        )


def test_explicit_transaction_rollback(table: Table, engine: Engine) -> None:
    with engine.connect() as conn:
        transaction = conn.begin()
        conn.execute(table.insert().values(name="rolled back"))
        transaction.rollback()

    with engine.connect() as conn:
        assert (
            conn.execute(select(func.count()).select_from(table)).scalar_one()
            == 0
        )


def test_savepoints_are_rejected(engine: Engine) -> None:
    with engine.begin() as conn:
        with pytest.raises(InvalidRequestError, match="SAVEPOINT"):
            conn.begin_nested()


def test_char_columns_are_blank_padded(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TEMP TABLE SQLA_CHAR_TEST (C CHAR(5), N NCHAR(5))"
        )
        conn.exec_driver_sql(
            "INSERT INTO SQLA_CHAR_TEST VALUES ('a', 'b')"
        )
        row = conn.execute(
            text("SELECT C, N FROM SQLA_CHAR_TEST")
        ).one()
        conn.exec_driver_sql("DROP TABLE SQLA_CHAR_TEST")

    assert row[0] == "a    "
    assert row[1] == "b    "


def test_timetz_round_trip(engine: Engine) -> None:
    metadata = MetaData()
    table = Table(
        "NZPY_SQLA_TIMETZ",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("at", TIMETZ),
    )
    metadata.drop_all(engine, checkfirst=True)
    metadata.create_all(engine)
    expected = datetime.time(
        12, 34, 56, 123456,
        tzinfo=datetime.timezone(datetime.timedelta(hours=1)),
    )
    try:
        with engine.begin() as conn:
            conn.execute(
                table.insert().values(id=1, at=expected)
            )
        with engine.connect() as conn:
            value = conn.execute(select(table.c.at)).scalar_one()
        assert isinstance(value, datetime.time)
        assert value == expected
        assert value.tzinfo is not None
        assert value.utcoffset() == datetime.timedelta(hours=1)
    finally:
        metadata.drop_all(engine, checkfirst=True)


def test_national_text_unicode_round_trip(engine: Engine) -> None:
    # Default client encoding is UTF-8; national columns store full Unicode
    # even though the database charset (LATIN9) cannot hold it in VARCHAR.
    text_value = "zażółć gęślą jaźń €"
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TEMP TABLE SQLA_NATIONAL_TEST (N NVARCHAR(40))"
        )
        conn.execute(
            text("INSERT INTO SQLA_NATIONAL_TEST VALUES (:value)"),
            {"value": text_value},
        )
        value = conn.execute(
            text("SELECT N FROM SQLA_NATIONAL_TEST")
        ).scalar_one()
        conn.exec_driver_sql("DROP TABLE SQLA_NATIONAL_TEST")
    assert value == text_value


def test_has_sequence_finds_created_sequence(table: Table, engine: Engine) -> None:
    with engine.connect() as conn:
        assert conn.dialect.has_sequence(conn, SEQUENCE_NAME) is True
        assert conn.dialect.has_table(conn, TABLE_NAME) is True


def test_table_and_column_comments(engine: Engine) -> None:
    _drop_objects(engine)

    metadata = MetaData()
    commented = Table(
        TABLE_NAME,
        metadata,
        Column("id", Integer, primary_key=True, comment="identifier"),
        comment="comment probe",
    )
    try:
        metadata.create_all(engine)

        with engine.connect() as conn:
            table_comment = conn.execute(
                text(
                    "SELECT description FROM _v_table "
                    "WHERE schema = :schema AND tablename = :table"
                ),
                {"schema": "ADMIN", "table": TABLE_NAME},
            ).scalar_one()
            column_comment = conn.execute(
                text(
                    "SELECT c.description "
                    "FROM _v_relation_column c "
                    "JOIN _v_table t ON t.objid = c.objid "
                    "WHERE t.schema = :schema AND t.tablename = :table "
                    "AND c.attname = 'ID'"
                ),
                {"schema": "ADMIN", "table": TABLE_NAME},
            ).scalar_one()

        assert table_comment == "comment probe"
        assert column_comment == "identifier"
    finally:
        _drop_objects(engine)


def test_pool_reuses_connections(engine: Engine) -> None:
    with engine.connect() as first:
        first_driver = first.connection.driver_connection
        assert first.execute(text("SELECT 1")).scalar() == 1

    with engine.connect() as second:
        second_driver = second.connection.driver_connection

        assert second_driver is first_driver
        assert second.execute(text("SELECT 1")).scalar() == 1


def test_pool_pre_ping_replaces_a_closed_connection(engine: Engine) -> None:
    with engine.connect() as stale:
        stale.execute(text("SELECT 1"))
        stale_driver = stale.connection.driver_connection

    # Close the underlying DB-API connection while it sits idle in the pool.
    stale_driver.close()  # type: ignore[union-attr]

    with engine.connect() as fresh:
        assert fresh.execute(text("SELECT 1")).scalar() == 1
        assert fresh.connection.driver_connection is not stale_driver

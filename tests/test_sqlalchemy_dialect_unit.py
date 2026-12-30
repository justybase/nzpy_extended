"""Database-free coverage for the SQLAlchemy Netezza dialect."""

from __future__ import annotations

import datetime
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("sqlalchemy")

from sqlalchemy import (
    BINARY,
    BigInteger,
    Boolean,
    CHAR,
    Column,
    DateTime,
    Float,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    Sequence,
    String,
    Table,
    Text,
    Time,
    Unicode,
    UnicodeText,
    create_engine,
    select,
)
from sqlalchemy.dialects import registry
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, CompileError, SAWarning
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateIndex, CreateSequence, CreateTable, DropIndex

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

from nzpy_extended.sqlalchemy_dialect import (
    BYTEINT,
    INTERVAL,
    NCHAR,
    NVARCHAR,
    ST_GEOMETRY,
    TIMETZ,
    VARBINARY,
    NetezzaDialect,
)
from nzpy_extended.sqlalchemy_dialect.types import (
    MAX_CHAR_LENGTH,
    MAX_NCHAR_LENGTH,
)

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[1]
_DIALECT = NetezzaDialect()


def test_dialect_flags_match_phase0_findings() -> None:
    dialect = NetezzaDialect()

    assert dialect.name == "netezza"
    assert dialect.driver == "nzpy_extended"
    assert dialect.default_paramstyle == "qmark"
    assert dialect.supports_statement_cache is False
    assert dialect.supports_sequences is True
    assert dialect.supports_identity_columns is False
    assert dialect.supports_default_values is True
    assert dialect.supports_multivalues_insert is False
    assert dialect.use_insertmanyvalues is False
    assert dialect.postfetch_lastrowid is False
    assert dialect.supports_savepoints is False
    assert dialect.supports_server_side_cursors is True
    assert dialect.insert_returning is False
    assert dialect.update_returning is False
    assert dialect.delete_returning is False


def test_create_engine_uses_registered_dialect() -> None:
    engine = create_engine(
        "netezza+nzpy_extended://user:password@host:5480/database"
    )
    try:
        assert engine.dialect.name == "netezza"
        assert engine.dialect.driver == "nzpy_extended"
        assert engine.dialect.paramstyle == "qmark"
    finally:
        engine.dispose()


def test_create_connect_args_translates_url_and_options() -> None:
    url = make_url(
        "netezza+nzpy_extended://alice:secret@db.example:5490/analytics"
        "?application_name=demo&securitylevel=2&tcp_keepalive=false"
        "&timeout=30.5&connect_timeout=5"
    )

    args, kwargs = NetezzaDialect().create_connect_args(url)

    assert args == []
    assert kwargs == {
        "user": "alice",
        "password": "secret",
        "host": "db.example",
        "port": 5490,
        "database": "analytics",
        "application_name": "demo",
        "securityLevel": 2,
        "tcp_keepalive": False,
        "timeout": 30.5,
        "connect_timeout": 5.0,
    }


@pytest.mark.parametrize("value", ["1", "true", "YES", "on"])
def test_create_connect_args_accepts_true_booleans(value: str) -> None:
    url = make_url(
        f"netezza+nzpy_extended://user:pass@host/db?ssl_verify={value}"
    )

    _, kwargs = NetezzaDialect().create_connect_args(url)

    assert kwargs["ssl_verify"] is True


def test_create_connect_args_rejects_unknown_option() -> None:
    url = make_url("netezza+nzpy_extended://user:pass@host/db?bogus=1")

    with pytest.raises(ArgumentError, match="Unknown Netezza connection option"):
        NetezzaDialect().create_connect_args(url)


def test_create_connect_args_rejects_invalid_boolean() -> None:
    url = make_url("netezza+nzpy_extended://user:pass@host/db?ssl_verify=maybe")

    with pytest.raises(ArgumentError, match="Invalid value for 'ssl_verify'"):
        NetezzaDialect().create_connect_args(url)


def test_create_connect_args_rejects_repeated_option() -> None:
    url = make_url(
        "netezza+nzpy_extended://user:pass@host/db?timeout=1&timeout=2"
    )

    with pytest.raises(ArgumentError, match="supplied more than once"):
        NetezzaDialect().create_connect_args(url)


def test_sequence_compiles_to_next_value_for() -> None:
    sequence = Sequence("sq_test", schema="ADMIN")

    expression_sql = str(select(sequence.next_value()).compile(dialect=_DIALECT))
    ddl_sql = str(CreateSequence(sequence).compile(dialect=_DIALECT))

    assert expression_sql.startswith(
        'SELECT NEXT VALUE FOR "ADMIN".sq_test'
    )
    assert ddl_sql == 'CREATE SEQUENCE "ADMIN".sq_test'


def test_type_ddl_spellings_and_limits() -> None:
    metadata = MetaData()
    table = Table(
        "type_probe",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("text_value", Text),
        Column("blob_value", LargeBinary),
        Column("binary_value", BINARY(8)),
        Column("blob_sized", LargeBinary(16)),
        Column("float_value", Float),
        Column("char_value", CHAR),
        Column("varchar_value", String),
        Column("unicode_value", Unicode),
        Column("unicode_text", UnicodeText),
        Column("nchar_value", NCHAR),
        Column("nvarchar_value", NVARCHAR(42)),
        Column("byteint_value", BYTEINT),
        Column("varbinary_value", VARBINARY(16)),
        Column("geometry_value", ST_GEOMETRY(4269)),
        Column("timetz_value", TIMETZ),
        Column("interval_value", INTERVAL),
        Column("numeric_value", Numeric(10, 2)),
        Column("bool_value", Boolean),
        Column("time_value", Time),
        Column("datetime_value", DateTime),
    )

    ddl = str(CreateTable(table).compile(dialect=_DIALECT))

    assert "text_value VARCHAR(64000)" in ddl
    assert "blob_value BINARY VARYING(64000)" in ddl
    assert "binary_value BINARY VARYING(8)" in ddl
    assert "blob_sized BINARY VARYING(16)" in ddl
    assert "float_value DOUBLE PRECISION" in ddl
    assert "char_value CHAR(1)" in ddl
    assert "varchar_value VARCHAR(64000)" in ddl
    assert "unicode_value VARCHAR(64000)" in ddl
    assert "unicode_text VARCHAR(64000)" in ddl
    assert "nchar_value NATIONAL CHARACTER(1)" in ddl
    assert "nvarchar_value NATIONAL CHARACTER VARYING(42)" in ddl
    assert "byteint_value BYTEINT" in ddl
    assert "varbinary_value BINARY VARYING(16)" in ddl
    assert "geometry_value ST_GEOMETRY(4269)" in ddl
    assert "timetz_value TIME WITH TIME ZONE" in ddl
    assert "interval_value INTERVAL" in ddl
    assert "numeric_value NUMERIC(10, 2)" in ddl
    assert "bool_value BOOLEAN" in ddl
    assert "time_value TIME" in ddl
    assert "datetime_value TIMESTAMP" in ddl
    assert " TEXT" not in ddl
    assert " BLOB" not in ddl
    assert " FLOAT(" not in ddl


def test_type_length_limits_are_enforced() -> None:
    with pytest.raises(ValueError, match="exceeds the server maximum"):
        NCHAR(MAX_NCHAR_LENGTH + 1)
    with pytest.raises(ValueError, match="exceeds the server maximum"):
        NVARCHAR(MAX_NCHAR_LENGTH + 1)
    with pytest.raises(ValueError, match="exceeds the server maximum"):
        VARBINARY(MAX_CHAR_LENGTH + 1)

    table = Table("too_wide", MetaData(), Column("value", String(64001)))
    with pytest.raises(CompileError, match="exceeds the server maximum"):
        CreateTable(table).compile(dialect=_DIALECT)


def test_ddl_options_render_distribute_and_organize() -> None:
    metadata = MetaData()
    table = Table(
        "events",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("order", Integer),
        netezza_distribute_on=["id", "order"],
        netezza_organize_on="id",
    )

    ddl = str(CreateTable(table).compile(dialect=_DIALECT))

    assert 'DISTRIBUTE ON (id, "order")' in ddl
    assert 'ORGANIZE ON (id)' in ddl


def test_ddl_option_renders_random_distribution() -> None:
    table = Table(
        "random_events",
        MetaData(),
        Column("id", Integer, primary_key=True),
        netezza_distribute_on="RANDOM",
    )

    ddl = str(CreateTable(table).compile(dialect=_DIALECT))

    assert "DISTRIBUTE ON RANDOM" in ddl


def test_ddl_options_reject_empty_column_list() -> None:
    table = Table(
        "empty_options",
        MetaData(),
        Column("id", Integer, primary_key=True),
        netezza_distribute_on=[],
    )

    with pytest.raises(CompileError, match="requires at least one column"):
        CreateTable(table).compile(dialect=_DIALECT)


def test_index_ddl_is_skipped_with_warning() -> None:
    table = Table(
        "indexed",
        MetaData(),
        Column("value", Integer, index=True),
    )
    index = next(iter(table.indexes))

    with pytest.warns(SAWarning, match="Netezza does not support indexes"):
        assert str(CreateIndex(index).compile(dialect=_DIALECT)) == ""
    with pytest.warns(SAWarning, match="Netezza does not support indexes"):
        assert str(DropIndex(index).compile(dialect=_DIALECT)) == ""


def test_do_execute_skips_empty_statement() -> None:
    executed: list[tuple[str, Any]] = []

    class FakeCursor:
        def execute(self, statement: str, parameters: Any = None) -> None:
            executed.append((statement, parameters))

    cursor = FakeCursor()
    dialect = NetezzaDialect()
    dialect.do_execute(cursor, "   ", (), None)  # type: ignore[arg-type]
    assert executed == []

    dialect.do_execute(cursor, "SELECT 1", (), None)  # type: ignore[arg-type]
    assert executed == [("SELECT 1", ())]


def test_table_create_with_index_does_not_send_create_index() -> None:
    statements: list[str] = []

    def description(name: str) -> list[tuple[Any, ...]]:
        return [(name, 25, None, None, None, None, None)]

    class FakeCursor:
        def __init__(self) -> None:
            self.description: list[tuple[Any, ...]] | None = None
            self.rowcount = -1
            self._rows: list[tuple[Any, ...]] = []

        def execute(self, statement: str, parameters: Any = None) -> FakeCursor:
            statements.append(statement)
            self._rows = []
            self.description = None
            if "version()" in statement:
                self._rows = [("Netezza Release 11.2.2.1",)]
                self.description = description("version")
            elif "current_schema" in statement:
                self._rows = [("ADMIN",)]
                self.description = description("current_schema")
            return self

        def fetchone(self) -> tuple[Any, ...] | None:
            return self._rows.pop(0) if self._rows else None

        def fetchall(self) -> list[tuple[Any, ...]]:
            rows, self._rows = self._rows, []
            return rows

        def fetchmany(self, size: Any = None) -> list[tuple[Any, ...]]:
            return self.fetchall()

        def close(self) -> None:
            pass

    class FakeConnection:
        autocommit = False

        def cursor(self, server_side: bool = False) -> FakeCursor:
            return FakeCursor()

        def commit(self) -> None:
            pass

        def rollback(self) -> None:
            pass

        def close(self) -> None:
            pass

    engine = create_engine(
        "netezza+nzpy_extended://user:pass@host/db",
        creator=FakeConnection,  # type: ignore[arg-type]
        poolclass=NullPool,
    )
    try:
        table = Table(
            "has_idx",
            MetaData(),
            Column("id", Integer, index=True),
        )
        with pytest.warns(SAWarning, match="Netezza does not support indexes"):
            table.create(engine)
    finally:
        engine.dispose()

    assert any("CREATE TABLE" in statement for statement in statements)
    assert all(
        "CREATE INDEX" not in statement.upper() for statement in statements
    )


def test_reserved_identifiers_are_quoted() -> None:
    table = Table(
        "select",
        MetaData(),
        Column("from", Integer, primary_key=True),
    )

    ddl = str(CreateTable(table).compile(dialect=_DIALECT))

    assert 'CREATE TABLE "select"' in ddl
    assert '"from" INTEGER NOT NULL' in ddl


def test_interval_result_processor_converts_driver_interval() -> None:
    processor = INTERVAL().result_processor(_DIALECT, None)
    assert processor is not None

    value = SimpleNamespace(months=1, days=2, microseconds=3)

    assert processor(value) == datetime.timedelta(days=32, microseconds=3)
    assert processor(None) is None
    assert processor(datetime.timedelta(days=1)) == datetime.timedelta(days=1)


def test_timetz_python_type_is_time() -> None:
    import datetime

    assert TIMETZ().python_type is datetime.time
    processor = TIMETZ().result_processor(_DIALECT, None)
    assert processor is not None
    parsed = processor("12:34:56+01")
    assert parsed == datetime.time(
        12, 34, 56, tzinfo=datetime.timezone(datetime.timedelta(hours=1))
    )
    native = datetime.time(
        1, 2, 3, tzinfo=datetime.timezone(datetime.timedelta(hours=-5))
    )
    assert processor(native) is native


def test_name_normalization() -> None:
    dialect = NetezzaDialect()

    assert dialect.normalize_name("MixedCase") == "MIXEDCASE"
    assert dialect.denormalize_name("MIXEDCASE") == "MIXEDCASE"


def test_is_disconnect_classifies_driver_errors() -> None:
    import nzpy_extended.sync as dbapi

    dialect = NetezzaDialect()
    dialect.dbapi = dbapi

    assert dialect.is_disconnect(dbapi.ConnectionClosedError(), None, None)
    assert dialect.is_disconnect(
        dbapi.InterfaceError("connection is closed"), None, None
    )
    assert dialect.is_disconnect(
        dbapi.OperationalError("server closed the connection"), None, None
    )
    assert not dialect.is_disconnect(
        dbapi.ProgrammingError("syntax error"), None, None
    )
    assert not dialect.is_disconnect(RuntimeError("boom"), None, None)


def test_importing_driver_does_not_import_sqlalchemy() -> None:
    code = (
        "import sys, nzpy_extended; "
        "print('sqlalchemy' in sys.modules)"
    )
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)

    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(_REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "False"

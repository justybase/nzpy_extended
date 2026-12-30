"""Live Inspector and table-reflection coverage for the Netezza dialect."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

pytest.importorskip("sqlalchemy")

from sqlalchemy import (
    MetaData,
    Table,
    create_engine,
    inspect,
    types as sqltypes,
)
from sqlalchemy.dialects import registry
from sqlalchemy.engine import Engine, URL
from sqlalchemy.exc import NoSuchTableError, SQLAlchemyError

from nzpy_extended.sqlalchemy_dialect import (
    BYTEINT,
    INTERVAL,
    NCHAR,
    NVARCHAR,
    ST_GEOMETRY,
    TIMETZ,
    VARBINARY,
)

registry.register(
    "netezza.nzpy_extended",
    "nzpy_extended.sqlalchemy_dialect",
    "NetezzaDialect",
)

pytestmark = [pytest.mark.smoke, pytest.mark.full]

PARENT = "NZPY_SQLA_RFL_PARENT"
CHILD = "NZPY_SQLA_RFL_CHILD"
TYPES = "NZPY_SQLA_RFL_TYPES"
VIEW = "NZPY_SQLA_RFL_VIEW"
MATVIEW = "NZPY_SQLA_RFL_MATVIEW"
MV_SOURCE = "NZPY_SQLA_RFL_MV_SOURCE"
SEQUENCE = "NZPY_SQLA_RFL_SEQ"
TEMP = "NZPY_SQLA_RFL_TEMP"

PK_PARENT = "PK_NZPY_SQLA_RFL_PARENT"
UK_CODE = "UK_NZPY_SQLA_RFL_CODE"
FK_PARENT = "FK_NZPY_SQLA_RFL_PARENT"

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


def _ddl(engine: Engine, sql: str, ignore_errors: bool = False) -> None:
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql(sql)
    except SQLAlchemyError:
        if not ignore_errors:
            raise


def _drop_objects(engine: Engine) -> None:
    for statement in (
        # Netezza drops materialized views with DROP VIEW, not
        # DROP MATERIALIZED VIEW.
        f'DROP VIEW "{MATVIEW}"',
        f'DROP VIEW "{VIEW}"',
        f'DROP TABLE "{CHILD}"',
        f'DROP TABLE "{TYPES}"',
        f'DROP TABLE "{MV_SOURCE}"',
        f'DROP TABLE "{PARENT}"',
        f'DROP SEQUENCE "{SEQUENCE}"',
    ):
        _ddl(engine, statement, ignore_errors=True)


@pytest.fixture
def reflected(engine: Engine) -> Iterator[None]:
    _drop_objects(engine)

    # A materialized view cannot read a table created in the same transaction,
    # so commit the source first.
    with engine.begin() as conn:
        conn.exec_driver_sql(
            f'CREATE TABLE "{MV_SOURCE}" (ID INTEGER, CODE VARCHAR(10))'
        )

    with engine.begin() as conn:
        conn.exec_driver_sql(
            f'CREATE SEQUENCE "{SEQUENCE}" START WITH 10 INCREMENT BY 2'
        )
        conn.exec_driver_sql(
            f'CREATE TABLE "{PARENT}" ('
            "ID INTEGER NOT NULL, "
            "CODE VARCHAR(10) NOT NULL, "
            "AMOUNT NUMERIC(10,2) DEFAULT 1.5, "
            "NOTE VARCHAR(20), "
            "CREATED DATE DEFAULT CURRENT_DATE, "
            f"CONSTRAINT {PK_PARENT} PRIMARY KEY (ID), "
            f"CONSTRAINT {UK_CODE} UNIQUE (CODE)) "
            "DISTRIBUTE ON (ID) ORGANIZE ON (CODE)"
        )
        conn.exec_driver_sql(
            f'COMMENT ON TABLE "{PARENT}" IS \'parent comment\''
        )
        conn.exec_driver_sql(
            f'COMMENT ON COLUMN "{PARENT}".NOTE IS \'note column\''
        )
        conn.exec_driver_sql(
            f'CREATE TABLE "{CHILD}" ('
            "ID INTEGER NOT NULL, "
            "PARENT_ID INTEGER, "
            "CONSTRAINT PK_NZPY_SQLA_RFL_CHILD PRIMARY KEY (ID), "
            f"CONSTRAINT {FK_PARENT} FOREIGN KEY (PARENT_ID) "
            f'REFERENCES "{PARENT}" (ID))'
        )
        conn.exec_driver_sql(
            f'CREATE TABLE "{TYPES}" ('
            "C_BOOLEAN BOOLEAN, "
            "C_BYTEINT BYTEINT, "
            "C_SMALLINT SMALLINT, "
            "C_INTEGER INTEGER, "
            "C_BIGINT BIGINT, "
            "C_NUMERIC NUMERIC(10,2), "
            "C_REAL REAL, "
            "C_DOUBLE DOUBLE PRECISION, "
            "C_CHAR CHAR(10), "
            "C_VARCHAR VARCHAR(10), "
            "C_NCHAR NCHAR(10), "
            "C_NVARCHAR NVARCHAR(10), "
            "C_DATE DATE, "
            "C_TIME TIME, "
            "C_TIMETZ TIMETZ, "
            "C_TIMESTAMP TIMESTAMP, "
            "C_INTERVAL INTERVAL, "
            "C_VARBINARY VARBINARY(10), "
            "C_GEOM ST_GEOMETRY(10))"
        )
        conn.exec_driver_sql(
            f'CREATE VIEW "{VIEW}" AS '
            f'SELECT ID, CODE FROM "{PARENT}"'
        )
        conn.exec_driver_sql(
            f'COMMENT ON VIEW "{VIEW}" IS \'view comment\''
        )
        conn.exec_driver_sql(
            f'CREATE MATERIALIZED VIEW "{MATVIEW}" AS '
            f'SELECT ID, CODE FROM "{MV_SOURCE}"'
        )

    try:
        yield
    finally:
        _drop_objects(engine)


def test_schema_table_view_and_sequence_names(
    reflected: None, engine: Engine
) -> None:
    inspector = inspect(engine)

    schemas = inspector.get_schema_names()
    assert "ADMIN" in schemas
    assert "INFORMATION_SCHEMA" not in schemas
    assert "DEFINITION_SCHEMA" not in schemas

    tables = inspector.get_table_names()
    assert PARENT in tables
    assert CHILD in tables
    assert TYPES in tables
    assert MATVIEW not in tables

    views = inspector.get_view_names()
    assert VIEW in views
    assert MATVIEW not in views
    assert MATVIEW in inspector.get_materialized_view_names()
    assert [
        column["name"] for column in inspector.get_columns(MATVIEW)
    ] == ["ID", "CODE"]

    assert SEQUENCE in inspector.get_sequence_names()
    assert SEQUENCE in inspector.get_sequence_names(schema="ADMIN")


def test_temp_tables_are_reflected_on_the_same_connection(
    engine: Engine,
) -> None:
    with engine.connect() as conn:
        conn.exec_driver_sql(f'CREATE TEMP TABLE "{TEMP}" (ID INTEGER)')
        inspector = inspect(conn)
        try:
            assert TEMP in inspector.get_temp_table_names()
            assert TEMP not in inspector.get_table_names()
        finally:
            conn.exec_driver_sql(f'DROP TABLE "{TEMP}"')
            conn.commit()


def test_columns_reflect_catalog_types(reflected: None, engine: Engine) -> None:
    columns = {
        column["name"]: column
        for column in inspect(engine).get_columns(TYPES)
    }

    assert type(columns["C_BOOLEAN"]["type"]) is sqltypes.BOOLEAN
    assert type(columns["C_BYTEINT"]["type"]) is BYTEINT
    assert type(columns["C_SMALLINT"]["type"]) is sqltypes.SMALLINT
    assert type(columns["C_INTEGER"]["type"]) is sqltypes.INTEGER
    assert type(columns["C_BIGINT"]["type"]) is sqltypes.BIGINT
    assert type(columns["C_NUMERIC"]["type"]) is sqltypes.NUMERIC
    assert columns["C_NUMERIC"]["type"].precision == 10
    assert columns["C_NUMERIC"]["type"].scale == 2
    assert type(columns["C_REAL"]["type"]) is sqltypes.REAL
    assert type(columns["C_DOUBLE"]["type"]) is sqltypes.DOUBLE
    assert type(columns["C_CHAR"]["type"]) is sqltypes.CHAR
    assert columns["C_CHAR"]["type"].length == 10
    assert type(columns["C_VARCHAR"]["type"]) is sqltypes.VARCHAR
    assert columns["C_VARCHAR"]["type"].length == 10
    assert type(columns["C_NCHAR"]["type"]) is NCHAR
    assert columns["C_NCHAR"]["type"].length == 10
    assert type(columns["C_NVARCHAR"]["type"]) is NVARCHAR
    assert columns["C_NVARCHAR"]["type"].length == 10
    assert type(columns["C_DATE"]["type"]) is sqltypes.DATE
    assert type(columns["C_TIME"]["type"]) is sqltypes.TIME
    assert type(columns["C_TIMETZ"]["type"]) is TIMETZ
    assert type(columns["C_TIMESTAMP"]["type"]) is sqltypes.TIMESTAMP
    assert type(columns["C_INTERVAL"]["type"]) is INTERVAL
    assert type(columns["C_VARBINARY"]["type"]) is VARBINARY
    assert columns["C_VARBINARY"]["type"].length == 10
    assert type(columns["C_GEOM"]["type"]) is ST_GEOMETRY
    assert columns["C_GEOM"]["type"].length == 10

    for column in columns.values():
        assert column["nullable"] is True
        assert column["autoincrement"] is False


def test_columns_include_nullability_defaults_and_comments(
    reflected: None, engine: Engine
) -> None:
    columns = {
        column["name"]: column
        for column in inspect(engine).get_columns(PARENT)
    }

    assert columns["ID"]["nullable"] is False
    assert columns["CODE"]["nullable"] is False
    assert columns["AMOUNT"]["nullable"] is True
    assert columns["AMOUNT"]["default"] is not None
    assert "1.5" in columns["AMOUNT"]["default"]
    assert columns["CREATED"]["default"] is not None
    assert columns["CREATED"]["default"].startswith("DATE(")
    assert columns["NOTE"]["comment"] == "note column"
    assert columns["ID"]["comment"] is None


def test_primary_unique_and_foreign_keys(reflected: None, engine: Engine) -> None:
    inspector = inspect(engine)

    primary_key = inspector.get_pk_constraint(PARENT)
    assert primary_key["name"] == PK_PARENT
    assert primary_key["constrained_columns"] == ["ID"]

    unique = {
        constraint["name"]: constraint["column_names"]
        for constraint in inspector.get_unique_constraints(PARENT)
    }
    assert unique == {UK_CODE: ["CODE"]}

    foreign_keys = inspector.get_foreign_keys(CHILD)
    assert len(foreign_keys) == 1
    foreign_key = foreign_keys[0]
    assert foreign_key["name"] == FK_PARENT
    assert foreign_key["constrained_columns"] == ["PARENT_ID"]
    assert foreign_key["referred_schema"] == "ADMIN"
    assert foreign_key["referred_table"] == PARENT
    assert foreign_key["referred_columns"] == ["ID"]
    assert foreign_key["options"] == {}


def test_indexes_and_check_constraints_are_empty(
    reflected: None, engine: Engine
) -> None:
    inspector = inspect(engine)

    assert inspector.get_indexes(PARENT) == []
    assert inspector.get_check_constraints(CHILD) == []


def test_comments_and_table_options(reflected: None, engine: Engine) -> None:
    inspector = inspect(engine)

    assert inspector.get_table_comment(PARENT) == {"text": "parent comment"}
    assert inspector.get_table_comment(VIEW) == {"text": "view comment"}
    assert inspector.get_table_comment(CHILD) == {"text": None}

    options = inspector.get_table_options(PARENT)
    assert options["netezza_distribute_on"] == ["ID"]
    assert options["netezza_organize_on"] == ["CODE"]


def test_view_definition_and_missing_view(reflected: None, engine: Engine) -> None:
    inspector = inspect(engine)

    definition = inspector.get_view_definition(VIEW)
    assert "SELECT" in definition.upper()
    assert PARENT in definition

    with pytest.raises(NoSuchTableError):
        inspector.get_view_definition("NZPY_SQLA_RFL_MISSING")


def test_missing_table_raises(reflected: None, engine: Engine) -> None:
    with pytest.raises(NoSuchTableError):
        inspect(engine).get_columns("NZPY_SQLA_RFL_MISSING")


def test_table_autoload_reflects_columns_constraints_and_options(
    reflected: None, engine: Engine
) -> None:
    metadata = MetaData()
    parent = Table(PARENT, metadata, autoload_with=engine)

    assert [column.name for column in parent.columns] == [
        "ID",
        "CODE",
        "AMOUNT",
        "NOTE",
        "CREATED",
    ]
    assert parent.primary_key.name == PK_PARENT
    assert [column.name for column in parent.primary_key] == ["ID"]
    assert parent.columns["NOTE"].comment == "note column"

    options = dict(parent.dialect_options["netezza"])
    assert options["distribute_on"] == ["ID"]
    assert options["organize_on"] == ["CODE"]

    child = Table(CHILD, metadata, autoload_with=engine)
    foreign_key = next(iter(child.foreign_keys))
    assert foreign_key.target_fullname == f"ADMIN.{PARENT}.ID"


def test_multi_columns_reflection(reflected: None, engine: Engine) -> None:
    reflected_columns = inspect(engine).get_multi_columns(
        schema="ADMIN",
        filter_names=[PARENT],
    )

    columns = reflected_columns[("ADMIN", PARENT)]
    assert [column["name"] for column in columns] == [
        "ID",
        "CODE",
        "AMOUNT",
        "NOTE",
        "CREATED",
    ]


def test_multi_constraints_comments_and_options(
    reflected: None, engine: Engine
) -> None:
    inspector = inspect(engine)
    names = [PARENT, CHILD]

    pks = inspector.get_multi_pk_constraint(
        schema="ADMIN", filter_names=names
    )
    assert pks[("ADMIN", PARENT)]["name"] == PK_PARENT
    assert pks[("ADMIN", PARENT)]["constrained_columns"] == ["ID"]

    uniques = inspector.get_multi_unique_constraints(
        schema="ADMIN", filter_names=names
    )
    assert uniques[("ADMIN", PARENT)] == [
        {"name": UK_CODE, "column_names": ["CODE"]}
    ]
    assert uniques[("ADMIN", CHILD)] == []

    fks = inspector.get_multi_foreign_keys(
        schema="ADMIN", filter_names=names
    )
    assert fks[("ADMIN", PARENT)] == []
    assert fks[("ADMIN", CHILD)][0]["name"] == FK_PARENT
    assert fks[("ADMIN", CHILD)][0]["referred_columns"] == ["ID"]

    comments = inspector.get_multi_table_comment(
        schema="ADMIN", filter_names=names
    )
    assert comments[("ADMIN", PARENT)] == {"text": "parent comment"}
    assert comments[("ADMIN", CHILD)] == {"text": None}

    options = inspector.get_multi_table_options(
        schema="ADMIN", filter_names=[PARENT]
    )
    assert options[("ADMIN", PARENT)]["netezza_distribute_on"] == ["ID"]
    assert options[("ADMIN", PARENT)]["netezza_organize_on"] == ["CODE"]

    indexes = inspector.get_multi_indexes(
        schema="ADMIN", filter_names=names
    )
    assert indexes[("ADMIN", PARENT)] == []
    checks = inspector.get_multi_check_constraints(
        schema="ADMIN", filter_names=names
    )
    assert checks[("ADMIN", CHILD)] == []


def test_random_distribution_reflection_and_ddl(engine: Engine) -> None:
    name = "NZPY_SQLA_RFL_RANDOM"
    _ddl(engine, f'DROP TABLE "{name}"', ignore_errors=True)
    try:
        _ddl(
            engine,
            f'CREATE TABLE "{name}" (ID INTEGER, V VARCHAR(10)) '
            "DISTRIBUTE ON RANDOM",
        )
        inspector = inspect(engine)
        assert inspector.get_table_options(name)["netezza_distribute_on"] == "RANDOM"

        metadata = MetaData()
        reflected = Table(name, metadata, autoload_with=engine)
        from sqlalchemy.schema import CreateTable

        assert "DISTRIBUTE ON RANDOM" in str(
            CreateTable(reflected).compile(
                bind=engine, dialect=engine.dialect
            )
        )
    finally:
        _ddl(engine, f'DROP TABLE "{name}"', ignore_errors=True)


def test_external_table_reflection(engine: Engine) -> None:
    name = "NZPY_SQLA_RFL_EXT"
    _ddl(engine, f'DROP TABLE "{name}"', ignore_errors=True)
    try:
        _ddl(
            engine,
            f'CREATE EXTERNAL TABLE "{name}" (ID INTEGER, NAME VARCHAR(10)) '
            "USING (DATAOBJECT ('/tmp/nzpy_ext.csv') DELIMITER ',' "
            "QUOTEDVALUE 'DOUBLE' ESCAPECHAR '\\')",
        )
        inspector = inspect(engine)
        assert name in inspector.get_table_names()
        columns = inspector.get_columns(name)
        assert [column["name"] for column in columns] == ["ID", "NAME"]
    finally:
        _ddl(engine, f'DROP TABLE "{name}"', ignore_errors=True)


def test_reflection_round_trip_to_another_schema(engine: Engine) -> None:
    src_schema = "SQLA_RT_SRC"
    dst_schema = "SQLA_RT_DST"
    for schema in (dst_schema, src_schema):
        _ddl(engine, f"DROP SCHEMA {schema} CASCADE", ignore_errors=True)
        _ddl(engine, f"CREATE SCHEMA {schema}")
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql(
                f'CREATE TABLE {src_schema}."RT_PARENT" ('
                "ID INTEGER NOT NULL, CODE VARCHAR(10) NOT NULL, "
                "AMOUNT NUMERIC(10,2) DEFAULT 1.5, NOTE VARCHAR(20), "
                "CONSTRAINT PK_RT_PARENT PRIMARY KEY (ID), "
                "CONSTRAINT UK_RT_CODE UNIQUE (CODE)) "
                "DISTRIBUTE ON (ID) ORGANIZE ON (CODE)"
            )
            conn.exec_driver_sql(
                f"COMMENT ON TABLE {src_schema}.\"RT_PARENT\" IS 'round trip parent'"
            )
            conn.exec_driver_sql(
                f"COMMENT ON COLUMN {src_schema}.\"RT_PARENT\".NOTE IS 'round trip note'"
            )
            conn.exec_driver_sql(
                f'CREATE TABLE {src_schema}."RT_CHILD" ('
                "ID INTEGER NOT NULL, PARENT_ID INTEGER, "
                "CONSTRAINT PK_RT_CHILD PRIMARY KEY (ID), "
                "CONSTRAINT FK_RT_PARENT FOREIGN KEY (PARENT_ID) "
                f'REFERENCES {src_schema}."RT_PARENT" (ID))'
                " DISTRIBUTE ON RANDOM"
            )

        metadata = MetaData()
        metadata.reflect(bind=engine, schema=src_schema, views=False)
        for table in metadata.tables.values():
            table.schema = dst_schema
            for constraint in table.constraints:
                for element in getattr(constraint, "elements", []):
                    if hasattr(element, "referred_schema"):
                        element.referred_schema = dst_schema
        metadata.create_all(engine)

        inspector = inspect(engine)
        assert "RT_PARENT" in inspector.get_table_names(schema=dst_schema)
        assert "RT_CHILD" in inspector.get_table_names(schema=dst_schema)
        parent_columns = {
            column["name"]: column
            for column in inspector.get_columns("RT_PARENT", schema=dst_schema)
        }
        assert parent_columns["CODE"]["type"].length == 10
        assert parent_columns["NOTE"]["comment"] == "round trip note"
        assert inspector.get_pk_constraint(
            "RT_PARENT", schema=dst_schema
        )["constrained_columns"] == ["ID"]
        assert inspector.get_table_comment(
            "RT_PARENT", schema=dst_schema
        ) == {"text": "round trip parent"}
        assert inspector.get_table_options(
            "RT_PARENT", schema=dst_schema
        )["netezza_distribute_on"] == ["ID"]
        assert inspector.get_table_options(
            "RT_CHILD", schema=dst_schema
        )["netezza_distribute_on"] == "RANDOM"
        fks = inspector.get_foreign_keys("RT_CHILD", schema=dst_schema)
        assert fks[0]["referred_schema"] == dst_schema
        assert fks[0]["referred_table"] == "RT_PARENT"
    finally:
        _ddl(engine, f"DROP SCHEMA {dst_schema} CASCADE", ignore_errors=True)
        _ddl(engine, f"DROP SCHEMA {src_schema} CASCADE", ignore_errors=True)

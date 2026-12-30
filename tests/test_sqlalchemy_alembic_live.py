"""Live Alembic migration coverage for the Netezza dialect."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("alembic")

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.environment import EnvironmentContext
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import (
    BigInteger,
    Column,
    Integer,
    MetaData,
    Sequence,
    String,
    Table,
    create_engine,
    inspect,
)
from sqlalchemy.dialects import registry
from sqlalchemy.engine import Engine, URL
from sqlalchemy.exc import SQLAlchemyError

import nzpy_extended.sqlalchemy_dialect.alembic_impl  # noqa: F401 - registers impl

registry.register(
    "netezza.nzpy_extended",
    "nzpy_extended.sqlalchemy_dialect",
    "NetezzaDialect",
)

pytestmark = [pytest.mark.smoke, pytest.mark.full]

TABLE = "NZPY_ALB_TEST"
SEQUENCE = "NZPY_ALB_SEQ"
SCHEMA = "SQLA_ALB_SCHEMA"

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


@pytest.fixture
def engine() -> Engine:
    engine = create_engine(_url(), pool_pre_ping=True)
    try:
        yield engine
    finally:
        engine.dispose()


def _exec(engine: Engine, sql: str, ignore_errors: bool = False) -> None:
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql(sql)
    except SQLAlchemyError:
        if not ignore_errors:
            raise


def _drop_objects(engine: Engine) -> None:
    _exec(engine, f'DROP TABLE "{TABLE}"', ignore_errors=True)
    _exec(engine, f'DROP SEQUENCE "{SEQUENCE}"', ignore_errors=True)
    _exec(engine, "DROP TABLE alembic_version", ignore_errors=True)
    _exec(engine, f"DROP SCHEMA {SCHEMA} CASCADE", ignore_errors=True)


def _operations(conn) -> Operations:
    return Operations(MigrationContext.configure(conn))


def test_operations_create_alter_and_drop(engine: Engine) -> None:
    _drop_objects(engine)
    try:
        with engine.connect() as conn:
            op = _operations(conn)
            op.execute(f'CREATE SEQUENCE "{SEQUENCE}" START WITH 1 INCREMENT BY 1')
            op.create_table(
                TABLE,
                Column("id", BigInteger, Sequence(SEQUENCE), primary_key=True),
                Column("name", String(20), nullable=False, comment="the name"),
                netezza_distribute_on=["id"],
            )
            op.execute(f"COMMENT ON TABLE \"{TABLE}\" IS 'alembic test'")
            conn.commit()

        columns = {
            column["name"]: column
            for column in inspect(engine).get_columns(TABLE)
        }
        assert columns["NAME"]["type"].length == 20
        assert columns["NAME"]["comment"] == "the name"
        assert inspect(engine).get_table_options(TABLE)[
            "netezza_distribute_on"
        ] == ["ID"]
        assert inspect(engine).get_table_comment(TABLE) == {
            "text": "alembic test"
        }

        with engine.connect() as conn:
            op = _operations(conn)
            # ADD COLUMN runs outside a transaction block on Netezza; the
            # impl commits the open transaction and toggles AUTOCOMMIT.
            op.add_column(TABLE, Column("amount", Integer, server_default="7"))
            conn.commit()

        columns = {
            column["name"]: column
            for column in inspect(engine).get_columns(TABLE)
        }
        assert "AMOUNT" in columns

        with engine.connect() as conn:
            op = _operations(conn)
            op.alter_column(
                TABLE,
                "name",
                type_=String(30),
                existing_type=String(20),
                existing_nullable=False,
            )
            conn.commit()

        columns = {
            column["name"]: column
            for column in inspect(engine).get_columns(TABLE)
        }
        assert columns["NAME"]["type"].length == 30

        with engine.connect() as conn:
            op = _operations(conn)
            op.drop_column(TABLE, "amount")
            conn.commit()

        columns = {
            column["name"]: column
            for column in inspect(engine).get_columns(TABLE)
        }
        assert "AMOUNT" not in columns
    finally:
        _drop_objects(engine)


@pytest.mark.timeout(300)
def test_autogenerate_detects_model_drift(engine: Engine, tmp_path: Path) -> None:
    _drop_objects(engine)
    _exec(engine, f"CREATE SCHEMA {SCHEMA}")
    metadata = MetaData()
    Table(
        "WIDGETS",
        metadata,
        Column("ID", BigInteger, primary_key=True),
        Column("LABEL", String(20), nullable=False),
        schema=SCHEMA,
        netezza_distribute_on=["ID"],
    )
    metadata.create_all(engine)
    try:
        cfg = Config()
        script_dir = tmp_path / "alembic"
        (script_dir / "versions").mkdir(parents=True)
        cfg.set_main_option("script_location", str(script_dir))
        script = ScriptDirectory(str(script_dir))
        env = EnvironmentContext(cfg, script)
        with engine.connect() as conn:
            env.configure(
                connection=conn,
                target_metadata=metadata,
                include_schemas=True,
                transactional_ddl=False,
            )

            def own_diffs(diffs):
                own = []
                for diff in diffs:
                    for item in diff[1:]:
                        if getattr(item, "schema", None) == SCHEMA:
                            own.append(diff)
                            break
                return own

            diffs = compare_metadata(env.get_context(), metadata)
            assert own_diffs(diffs) == []

            # Add a table only to the model: autogenerate must see it.
            Table(
                "GADGETS",
                metadata,
                Column("ID", BigInteger, primary_key=True),
                schema=SCHEMA,
            )
            diffs = compare_metadata(env.get_context(), metadata)
            assert any(
                diff[0] == "add_table" and diff[1].name == "GADGETS"
                for diff in own_diffs(diffs)
                if len(diff) > 1
            )
    finally:
        _drop_objects(engine)


def test_script_upgrade_and_downgrade(engine: Engine, tmp_path: Path) -> None:
    _drop_objects(engine)
    script_dir = tmp_path / "alembic"
    versions = script_dir / "versions"
    versions.mkdir(parents=True)

    (script_dir / "env.py").write_text(
        "import nzpy_extended.sqlalchemy_dialect.alembic_impl  # noqa: F401\n"
        "from alembic import context\n"
        "from sqlalchemy import create_engine\n\n"
        "config = context.config\n"
        "connectable = create_engine(config.get_main_option('sqlalchemy.url'))\n\n"
        "with connectable.connect() as connection:\n"
        "    context.configure(connection=connection, transactional_ddl=False)\n"
        "    with context.begin_transaction():\n"
        "        context.run_migrations()\n",
        encoding="utf-8",
    )
    (versions / "0001_initial.py").write_text(
        "from alembic import op\n"
        "import sqlalchemy as sa\n\n"
        f"TABLE = '{TABLE}'\n"
        f"SEQUENCE = '{SEQUENCE}'\n\n"
        "revision = '0001'\n"
        "down_revision = None\n\n"
        "def upgrade():\n"
        "    op.execute(f'CREATE SEQUENCE \"{SEQUENCE}\" START WITH 1 INCREMENT BY 1')\n"
        "    op.create_table(TABLE, sa.Column('id', sa.BigInteger(), "
        "sa.Sequence(SEQUENCE), primary_key=True), "
        "sa.Column('label', sa.String(20), nullable=False), "
        "netezza_distribute_on=['id'])\n\n"
        "def downgrade():\n"
        "    op.drop_table(TABLE)\n"
        "    op.execute(f'DROP SEQUENCE \"{SEQUENCE}\"')\n",
        encoding="utf-8",
    )

    cfg = Config()
    cfg.set_main_option("script_location", str(script_dir))
    cfg.set_main_option(
        "sqlalchemy.url",
        _url().render_as_string(hide_password=False),
    )
    try:
        command.upgrade(cfg, "head")
        assert TABLE in inspect(engine).get_table_names()
        assert SEQUENCE in inspect(engine).get_sequence_names()

        command.downgrade(cfg, "base")
        assert TABLE not in inspect(engine).get_table_names()
        assert SEQUENCE not in inspect(engine).get_sequence_names()
    finally:
        _drop_objects(engine)

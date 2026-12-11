"""Netezza loading for the banking ETL example.

The loader uses ``nzpy_extended.sync`` and the driver's ``load_data`` external
table API. Each DataFrame is first loaded into a session-local staging table,
then published to the permanent tables in one transaction.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import nzpy_extended.sync as nzpy
import pandas as pd

from .config import NetezzaSettings, validate_identifier

DIM_TABLE = "DIM_BANK_PRODUCT"
FACT_TABLE = "FACT_BANK_TRANSACTION"
MART_TABLE = "MART_PRODUCT_DAILY"

STG_DIM_TABLE = "STG_BANK_PRODUCT"
STG_FACT_TABLE = "STG_BANK_TRANSACTION"
STG_MART_TABLE = "STG_PRODUCT_DAILY"

DIM_DB_COLUMNS: tuple[tuple[str, str], ...] = (
    ("product_code", "VARCHAR(20)"),
    ("product_name", "VARCHAR(120)"),
    ("segment", "VARCHAR(20)"),
    ("fee_bps", "INTEGER"),
    ("interest_rate_pct", "NUMERIC(7,3)"),
    ("is_active", "BOOLEAN"),
)

FACT_DB_COLUMNS: tuple[tuple[str, str], ...] = (
    ("transaction_id", "VARCHAR(40)"),
    ("booking_date", "DATE"),
    ("account_id", "VARCHAR(24)"),
    ("customer_id", "VARCHAR(24)"),
    ("product_code", "VARCHAR(20)"),
    ("channel", "VARCHAR(20)"),
    ("branch_id", "VARCHAR(12)"),
    ("currency", "CHAR(3)"),
    ("amount", "NUMERIC(18,2)"),
    ("amount_pln", "NUMERIC(18,2)"),
    ("signed_amount_pln", "NUMERIC(18,2)"),
    ("fee_pln", "NUMERIC(18,2)"),
    ("interest_pln", "NUMERIC(18,2)"),
    ("load_run_id", "VARCHAR(128)"),
)

MART_DB_COLUMNS: tuple[tuple[str, str], ...] = (
    ("booking_date", "DATE"),
    ("product_code", "VARCHAR(20)"),
    ("channel", "VARCHAR(20)"),
    ("transaction_count", "INTEGER"),
    ("volume_pln", "NUMERIC(18,2)"),
    ("net_volume_pln", "NUMERIC(18,2)"),
    ("fee_revenue_pln", "NUMERIC(18,2)"),
    ("interest_revenue_pln", "NUMERIC(18,2)"),
    ("load_run_id", "VARCHAR(128)"),
)

_DIM_NAMES = tuple(name for name, _ in DIM_DB_COLUMNS)
_FACT_NAMES = tuple(name for name, _ in FACT_DB_COLUMNS)
_MART_NAMES = tuple(name for name, _ in MART_DB_COLUMNS)


class LoadError(RuntimeError):
    """Raised when staging, publishing or verification fails."""


def connect(settings: NetezzaSettings) -> nzpy.SyncConnection:
    """Open a synchronous Netezza connection."""

    settings.validate()
    connection = nzpy.connect(
        user=settings.user,
        password=settings.password,
        host=settings.host,
        port=settings.port,
        database=settings.database,
        ssl=True if settings.ssl else None,
        connect_timeout=settings.connect_timeout,
        application_name=settings.application_name,
    )
    if settings.command_timeout is not None:
        connection.timeout = settings.command_timeout
    return connection


def load_netezza(
    settings: NetezzaSettings,
    dim: pd.DataFrame,
    fact: pd.DataFrame,
    mart: pd.DataFrame,
    *,
    load_run_id: str,
) -> dict[str, Any]:
    """Stage three DataFrames and atomically publish them to Netezza."""

    connection = connect(settings)
    try:
        ensure_schema(connection, settings.schema)
        ensure_target_tables(connection, settings.schema)
        _drop_staging_tables(connection)

        staged = {
            STG_DIM_TABLE: _load_frame(
                connection, STG_DIM_TABLE, dim, DIM_DB_COLUMNS
            ),
            STG_FACT_TABLE: _load_frame(
                connection, STG_FACT_TABLE, fact, FACT_DB_COLUMNS
            ),
            STG_MART_TABLE: _load_frame(
                connection, STG_MART_TABLE, mart, MART_DB_COLUMNS
            ),
        }
        _publish(connection, settings.schema)

        return {
            "load_run_id": load_run_id,
            "schema": settings.schema,
            "dim_rows": staged[STG_DIM_TABLE],
            "fact_rows": staged[STG_FACT_TABLE],
            "mart_rows": staged[STG_MART_TABLE],
        }
    finally:
        connection.close()


def verify_load(
    settings: NetezzaSettings,
    summary: dict[str, Any],
) -> dict[str, Any]:
    """Read the published aggregates back and compare them with pandas."""

    load_run_id = str(summary["load_run_id"])
    connection = connect(settings)
    try:
        fact_row = _fetch_one(
            connection,
            f"""
            SELECT COUNT(*),
                   COALESCE(SUM(amount_pln), 0),
                   COALESCE(SUM(signed_amount_pln), 0),
                   COALESCE(SUM(fee_pln), 0),
                   COALESCE(SUM(interest_pln), 0)
            FROM {settings.schema}.{FACT_TABLE}
            WHERE load_run_id = ?
            """,
            (load_run_id,),
        )
        dim_row = _fetch_one(
            connection,
            f"SELECT COUNT(*) FROM {settings.schema}.{DIM_TABLE}",
        )
        mart_row = _fetch_one(
            connection,
            f"""
            SELECT COUNT(*)
            FROM {settings.schema}.{MART_TABLE}
            WHERE load_run_id = ?
            """,
            (load_run_id,),
        )
    finally:
        connection.close()

    actual = {
        "fact_rows": int(fact_row[0]),
        "volume_pln": round(float(fact_row[1]), 2),
        "net_volume_pln": round(float(fact_row[2]), 2),
        "fee_revenue_pln": round(float(fact_row[3]), 2),
        "interest_revenue_pln": round(float(fact_row[4]), 2),
        "dim_product_rows": int(dim_row[0]),
        "mart_rows": int(mart_row[0]),
    }
    expected = {
        "fact_rows": int(summary["fact_rows"]),
        "volume_pln": round(float(summary["volume_pln"]), 2),
        "net_volume_pln": round(float(summary["net_volume_pln"]), 2),
        "fee_revenue_pln": round(float(summary["fee_revenue_pln"]), 2),
        "interest_revenue_pln": round(float(summary["interest_revenue_pln"]), 2),
        "dim_product_rows": int(summary["dim_product_rows"]),
        "mart_rows": int(summary["mart_rows"]),
    }

    mismatches: list[str] = []
    for key, expected_value in expected.items():
        actual_value = actual[key]
        if key.endswith("_rows"):
            if actual_value != expected_value:
                mismatches.append(f"{key}: expected {expected_value}, got {actual_value}")
        elif abs(float(actual_value) - float(expected_value)) > 0.01:
            mismatches.append(f"{key}: expected {expected_value}, got {actual_value}")

    if mismatches:
        raise LoadError("Netezza verification failed: " + "; ".join(mismatches))

    return {
        "status": "ok",
        "checked_at": datetime.now(UTC).isoformat(),
        "expected": expected,
        "actual": actual,
    }


def ensure_schema(connection: nzpy.SyncConnection, schema: str) -> None:
    """Create the target schema when it does not exist."""

    validate_identifier(schema, "NZ_SCHEMA")
    row = _fetch_one(
        connection,
        "SELECT COUNT(*) FROM _v_schema WHERE UPPER(schema) = UPPER(?)",
        (schema,),
    )
    if int(row[0]) == 0:
        connection.execute(f"CREATE SCHEMA {schema}")


def ensure_target_tables(connection: nzpy.SyncConnection, schema: str) -> None:
    """Create the three permanent target tables if they are missing."""

    if not _table_exists(connection, schema, DIM_TABLE):
        connection.execute(_dim_ddl(schema))
    if not _table_exists(connection, schema, FACT_TABLE):
        connection.execute(_fact_ddl(schema))
    if not _table_exists(connection, schema, MART_TABLE):
        connection.execute(_mart_ddl(schema))


def _table_exists(
    connection: nzpy.SyncConnection,
    schema: str,
    table: str,
) -> bool:
    row = _fetch_one(
        connection,
        """
        SELECT COUNT(*)
        FROM _v_table
        WHERE UPPER(schema) = UPPER(?)
          AND UPPER(tablename) = UPPER(?)
        """,
        (schema, table),
    )
    return int(row[0]) > 0


def _drop_staging_tables(connection: nzpy.SyncConnection) -> None:
    for table in (STG_DIM_TABLE, STG_FACT_TABLE, STG_MART_TABLE):
        # Netezza puts IF EXISTS after the table name.
        connection.execute(f"DROP TABLE {table} IF EXISTS")


def _load_frame(
    connection: nzpy.SyncConnection,
    table: str,
    frame: pd.DataFrame,
    columns: tuple[tuple[str, str], ...],
) -> int:
    if frame.empty:
        raise LoadError(f"Refusing to load an empty frame into {table}")

    prepared = frame.copy()
    if "booking_date" in prepared.columns:
        prepared["booking_date"] = pd.to_datetime(
            prepared["booking_date"], errors="raise"
        ).dt.date
    prepared = prepared.astype(object).where(pd.notna(prepared), None)
    prepared = prepared[[name for name, _ in columns]]

    rows = prepared.to_dict(orient="records")
    count = connection.load_data(
        table,
        rows,
        columns=columns,
        create_if_missing=True,
        temporary=True,
        distribute_on_random=True,
    )
    if int(count) != len(prepared):
        raise LoadError(
            f"{table}: driver reported {count} rows, expected {len(prepared)}"
        )
    return int(count)


def _publish(connection: nzpy.SyncConnection, schema: str) -> None:
    """Publish all staging tables in one transaction."""

    with connection.transaction(), connection.cursor() as cursor:
        cursor.execute(f"DELETE FROM {schema}.{DIM_TABLE}")
        cursor.execute(
            f"""
                INSERT INTO {schema}.{DIM_TABLE}
                    ({", ".join(_DIM_NAMES)}, loaded_at)
                SELECT {", ".join(_DIM_NAMES)}, CURRENT_TIMESTAMP
                FROM {STG_DIM_TABLE}
                """
        )
        cursor.execute(f"DELETE FROM {schema}.{FACT_TABLE}")
        cursor.execute(
            f"""
                INSERT INTO {schema}.{FACT_TABLE}
                    ({", ".join(_FACT_NAMES)}, loaded_at)
                SELECT {", ".join(_FACT_NAMES)}, CURRENT_TIMESTAMP
                FROM {STG_FACT_TABLE}
                """
        )
        cursor.execute(f"DELETE FROM {schema}.{MART_TABLE}")
        cursor.execute(
            f"""
                INSERT INTO {schema}.{MART_TABLE}
                    ({", ".join(_MART_NAMES)}, loaded_at)
                SELECT {", ".join(_MART_NAMES)}, CURRENT_TIMESTAMP
                FROM {STG_MART_TABLE}
                """
        )


def _dim_ddl(schema: str) -> str:
    return f"""
        CREATE TABLE {schema}.{DIM_TABLE} (
            product_code VARCHAR(20) NOT NULL,
            product_name VARCHAR(120) NOT NULL,
            segment VARCHAR(20) NOT NULL,
            fee_bps INTEGER NOT NULL,
            interest_rate_pct NUMERIC(7,3) NOT NULL,
            is_active BOOLEAN NOT NULL,
            loaded_at TIMESTAMP NOT NULL
        )
        DISTRIBUTE ON RANDOM
    """


def _fact_ddl(schema: str) -> str:
    return f"""
        CREATE TABLE {schema}.{FACT_TABLE} (
            transaction_id VARCHAR(40) NOT NULL,
            booking_date DATE NOT NULL,
            account_id VARCHAR(24) NOT NULL,
            customer_id VARCHAR(24) NOT NULL,
            product_code VARCHAR(20) NOT NULL,
            channel VARCHAR(20) NOT NULL,
            branch_id VARCHAR(12),
            currency CHAR(3) NOT NULL,
            amount NUMERIC(18,2) NOT NULL,
            amount_pln NUMERIC(18,2) NOT NULL,
            signed_amount_pln NUMERIC(18,2) NOT NULL,
            fee_pln NUMERIC(18,2) NOT NULL,
            interest_pln NUMERIC(18,2) NOT NULL,
            load_run_id VARCHAR(128) NOT NULL,
            loaded_at TIMESTAMP NOT NULL
        )
        DISTRIBUTE ON (transaction_id)
    """


def _mart_ddl(schema: str) -> str:
    return f"""
        CREATE TABLE {schema}.{MART_TABLE} (
            booking_date DATE NOT NULL,
            product_code VARCHAR(20) NOT NULL,
            channel VARCHAR(20) NOT NULL,
            transaction_count INTEGER NOT NULL,
            volume_pln NUMERIC(18,2) NOT NULL,
            net_volume_pln NUMERIC(18,2) NOT NULL,
            fee_revenue_pln NUMERIC(18,2) NOT NULL,
            interest_revenue_pln NUMERIC(18,2) NOT NULL,
            load_run_id VARCHAR(128) NOT NULL,
            loaded_at TIMESTAMP NOT NULL
        )
        DISTRIBUTE ON (booking_date)
    """


def _fetch_one(
    connection: nzpy.SyncConnection,
    sql: str,
    params: tuple[Any, ...] | None = None,
) -> tuple[Any, ...]:
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        row = cursor.fetchone()
        if row is None:
            raise LoadError(f"Query returned no rows: {sql.strip()[:120]}")
        return tuple(row)

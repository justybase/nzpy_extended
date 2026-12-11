"""Tiny pandas and Netezza helpers used by the simple Airflow example."""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

import nzpy_extended.sync as nzpy
import pandas as pd

LOGGER = logging.getLogger(__name__)

SOURCE_COLUMNS = ("sale_id", "sale_date", "product", "quantity", "unit_price")
OUTPUT_COLUMNS = (
    "sale_id",
    "sale_date",
    "product",
    "quantity",
    "unit_price",
    "amount_pln",
)
TABLE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("sale_id", "VARCHAR(20)"),
    ("sale_date", "DATE"),
    ("product", "VARCHAR(80)"),
    ("quantity", "SMALLINT"),
    ("unit_price", "NUMERIC(12,2)"),
    ("amount_pln", "NUMERIC(14,2)"),
)
TABLE_NAME = "SIMPLE_SALES"

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")
_TABLE_RE = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_$]*(\.[A-Za-z_][A-Za-z0-9_$]*)?$"
)


def extract(source_csv: Path, work_dir: Path) -> Path:
    """Read the source CSV and write a normalised copy for the next task."""

    frame = pd.read_csv(
        source_csv,
        dtype={"sale_id": "string", "product": "string"},
        encoding="utf-8-sig",
    )
    frame = frame.rename(columns=lambda column: str(column).strip().lower())
    missing = [column for column in SOURCE_COLUMNS if column not in frame.columns]
    if missing:
        raise ValueError(f"{source_csv} is missing column(s): {', '.join(missing)}")

    work_dir.mkdir(parents=True, exist_ok=True)
    output = work_dir / "sales_extracted.csv"
    frame.to_csv(output, index=False, encoding="utf-8")
    LOGGER.info("Extracted %s rows from %s", len(frame), source_csv)
    return output


def transform(extracted_csv: Path, work_dir: Path) -> Path:
    """Clean the extract, remove duplicate/invalid rows and calculate revenue."""

    frame = pd.read_csv(
        extracted_csv,
        dtype={"sale_id": "string", "product": "string"},
    )
    source_rows = len(frame)

    frame["sale_id"] = frame["sale_id"].astype("string").str.strip()
    frame["product"] = frame["product"].astype("string").str.strip()
    frame["sale_date"] = pd.to_datetime(frame["sale_date"], errors="coerce")
    frame["quantity"] = pd.to_numeric(frame["quantity"], errors="coerce")
    frame["unit_price"] = pd.to_numeric(frame["unit_price"], errors="coerce")
    frame["_row"] = range(1, source_rows + 1)

    frame = frame.dropna(
        subset=["sale_id", "sale_date", "product", "quantity", "unit_price"]
    )
    frame = frame.loc[
        frame["sale_id"].ne("")
        & frame["product"].ne("")
        & (frame["quantity"] > 0)
        & (frame["unit_price"] > 0)
        & (frame["quantity"] % 1 == 0)
    ].copy()
    frame = frame.sort_values(
        ["sale_id", "sale_date", "_row"], kind="stable"
    ).drop_duplicates("sale_id", keep="last")
    frame = frame.drop(columns=["_row"])

    frame["quantity"] = frame["quantity"].astype(int)
    frame["unit_price"] = frame["unit_price"].astype(float).round(2)
    frame["amount_pln"] = (frame["quantity"] * frame["unit_price"]).round(2)
    frame["sale_date"] = frame["sale_date"].dt.date

    if frame.empty:
        raise ValueError("No valid rows remain after cleaning")

    clean = frame[list(OUTPUT_COLUMNS)].sort_values(
        ["sale_date", "sale_id"]
    ).reset_index(drop=True)
    output = work_dir / "sales_clean.csv"
    clean.to_csv(output, index=False, encoding="utf-8", date_format="%Y-%m-%d")
    LOGGER.info(
        "Transformed %s rows into %s rows; dropped %s duplicate/invalid rows",
        source_rows,
        len(clean),
        source_rows - len(clean),
    )
    return output


def load_sales(clean_csv: Path) -> int:
    """Replace the target table with the cleaned rows."""

    schema = os.getenv("NZ_SCHEMA", "PUBLIC").strip() or "PUBLIC"
    if not _IDENTIFIER_RE.match(schema):
        raise ValueError(f"Invalid NZ_SCHEMA: {schema!r}")
    table = f"{schema}.{TABLE_NAME}"
    if not _TABLE_RE.match(table):
        raise ValueError(f"Invalid target table name: {table!r}")

    frame = pd.read_csv(
        clean_csv,
        dtype={"sale_id": "string", "product": "string"},
        parse_dates=["sale_date"],
    )
    frame["sale_date"] = frame["sale_date"].dt.date
    frame["quantity"] = frame["quantity"].astype(int)
    frame["unit_price"] = pd.to_numeric(frame["unit_price"], errors="raise").astype(float)
    frame["amount_pln"] = pd.to_numeric(frame["amount_pln"], errors="raise").astype(float)
    rows = frame[list(OUTPUT_COLUMNS)].to_dict(orient="records")

    connection = nzpy.connect(
        user=_required_env("NZ_USER"),
        password=_required_env("NZ_PASSWORD"),
        host=_required_env("NZ_HOST"),
        port=int(os.getenv("NZ_PORT", "5480")),
        database=_required_env("NZ_DATABASE"),
        ssl=True if _env_bool("NZ_SSL", False) else None,
        connect_timeout=15.0,
        application_name="simple-sales-etl",
    )
    try:
        # Deliberate full refresh so rerunning the DAG does not append duplicates.
        connection.execute(f"DROP TABLE {table} IF EXISTS")
        count = connection.load_data(
            table,
            rows,
            columns=TABLE_COLUMNS,
            create_if_missing=True,
        )
    finally:
        connection.close()

    LOGGER.info("Loaded %s rows into %s", count, table)
    return int(count)


def _required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Set the {name} environment variable")
    return value


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}

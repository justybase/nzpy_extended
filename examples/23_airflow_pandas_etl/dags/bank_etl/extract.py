"""Extract source artefacts for the banking ETL.

The extract layer is intentionally thin:

* the XLSX workbook is read with :mod:`xlspy` (multi-sheet reference data);
* the transaction file is read with pandas;
* both are written to the run work directory as CSV files.

Keeping the extract output on disk gives Airflow a clean, replayable boundary:
downstream tasks read files instead of passing DataFrames through XCom.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
import xlspy

PRODUCTS_SHEET = "PRODUCTS"
FX_RATES_SHEET = "FX_RATES"

PRODUCT_COLUMNS = (
    "product_code",
    "product_name",
    "segment",
    "fee_bps",
    "interest_rate_pct",
    "is_active",
)
FX_COLUMNS = ("currency", "rate_to_pln")
TRANSACTION_COLUMNS = (
    "transaction_id",
    "booking_date",
    "account_id",
    "customer_id",
    "product_code",
    "amount",
    "currency",
    "dr_cr",
    "channel",
    "branch_id",
)

TRANSACTION_DTYPES: dict[str, str] = {
    "transaction_id": "string",
    "account_id": "string",
    "customer_id": "string",
    "product_code": "string",
    "currency": "string",
    "dr_cr": "string",
    "channel": "string",
    "branch_id": "string",
}


class SourceError(ValueError):
    """Raised when an input file is missing or has an unexpected shape."""


def read_reference_workbook(path: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Read the two reference sheets from the XLSX workbook."""

    if not path.exists():
        raise FileNotFoundError(f"Reference workbook not found: {path}")

    sheets = xlspy.read_dataframe(path, sheet_name=None)
    if not isinstance(sheets, dict):
        raise SourceError(
            "Expected an XLSX workbook with named sheets; xlspy returned a single frame"
        )

    by_name = {str(name).strip().upper(): frame for name, frame in sheets.items()}
    missing = {PRODUCTS_SHEET, FX_RATES_SHEET} - set(by_name)
    if missing:
        raise SourceError(
            f"Workbook {path} is missing sheet(s): {', '.join(sorted(missing))}"
        )

    products = _normalize_columns(by_name[PRODUCTS_SHEET])
    fx_rates = _normalize_columns(by_name[FX_RATES_SHEET])
    _require_columns(products, PRODUCT_COLUMNS, f"{path} / {PRODUCTS_SHEET}")
    _require_columns(fx_rates, FX_COLUMNS, f"{path} / {FX_RATES_SHEET}")
    return products, fx_rates


def read_transactions_csv(path: Path) -> pd.DataFrame:
    """Read the transaction CSV with identifiers kept as text."""

    if not path.exists():
        raise FileNotFoundError(f"Transaction file not found: {path}")

    frame = pd.read_csv(
        path,
        dtype=TRANSACTION_DTYPES,
        encoding="utf-8-sig",
        keep_default_na=True,
    )
    frame = _normalize_columns(frame)
    _require_columns(frame, TRANSACTION_COLUMNS, str(path))
    return frame


def find_latest_transactions_csv(directory: Path) -> Path:
    """Return the newest ``transactions_*.csv`` file in *directory*."""

    if not directory.exists():
        raise FileNotFoundError(
            f"Transaction directory not found: {directory}. "
            "Run scripts/generate_sample_data.py first."
        )
    candidates = sorted(directory.glob("transactions_*.csv"))
    if not candidates:
        raise FileNotFoundError(
            f"No transactions_*.csv files in {directory}. "
            "Run scripts/generate_sample_data.py first."
        )
    return max(candidates, key=lambda item: (item.stat().st_mtime, item.name))


def extract_reference(path: Path, output_dir: Path) -> dict[str, Any]:
    """Read the workbook and write normalised CSV artefacts."""

    products, fx_rates = read_reference_workbook(path)
    output_dir.mkdir(parents=True, exist_ok=True)
    products_path = output_dir / "products.csv"
    fx_path = output_dir / "fx_rates.csv"
    products.to_csv(products_path, index=False, encoding="utf-8")
    fx_rates.to_csv(fx_path, index=False, encoding="utf-8")

    return {
        "source": str(path),
        "products_csv": str(products_path),
        "fx_csv": str(fx_path),
        "product_rows": len(products),
        "fx_rows": len(fx_rates),
        "sheets": sorted(str(name) for name in (PRODUCTS_SHEET, FX_RATES_SHEET)),
    }


def extract_transactions(path: Path, output_dir: Path) -> dict[str, Any]:
    """Read the transaction CSV and write a normalised artefact."""

    transactions = read_transactions_csv(path)
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / "transactions.csv"
    transactions.to_csv(output_path, index=False, encoding="utf-8")

    return {
        "source": str(path),
        "transactions_csv": str(output_path),
        "transaction_rows": len(transactions),
        "columns": list(transactions.columns),
    }


def _normalize_columns(frame: pd.DataFrame) -> pd.DataFrame:
    return frame.rename(columns=lambda column: str(column).strip().lower())


def _require_columns(
    frame: pd.DataFrame,
    required: tuple[str, ...],
    label: str,
) -> None:
    missing = [column for column in required if column not in frame.columns]
    if missing:
        raise SourceError(f"{label} is missing column(s): {', '.join(missing)}")

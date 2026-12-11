"""High-level ETL functions shared by the Airflow DAG and the local runner.

Every step reads its inputs from the run work directory and returns only small,
JSON-serialisable metadata. This keeps Airflow XCom payloads small and makes
each task independently retryable.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from . import extract, load, transform
from .config import load_settings, sanitize_run_id


def new_run_id(prefix: str = "manual") -> str:
    """Generate a unique run ID for a local, non-Airflow execution."""

    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{prefix}_{timestamp}_{uuid.uuid4().hex[:8]}"


def extract_reference(run_id: str | None = None) -> dict[str, Any]:
    """Read the XLSX workbook and store normalised CSV artefacts."""

    settings = load_settings()
    normalized = sanitize_run_id(run_id or new_run_id())
    work_dir = settings.ensure_work_dir(normalized)
    result = extract.extract_reference(settings.reference_xlsx, work_dir)
    result.update(
        {
            "run_id": normalized,
            "work_dir": str(work_dir),
        }
    )
    return result


def extract_transactions(
    run_id: str | None = None,
    source_csv: str | Path | None = None,
) -> dict[str, Any]:
    """Read the transaction CSV and store a normalised CSV artefact."""

    settings = load_settings()
    normalized = sanitize_run_id(run_id or new_run_id())
    work_dir = settings.ensure_work_dir(normalized)
    if source_csv is not None:
        source = Path(source_csv).expanduser().resolve()
    elif settings.transactions_csv_override is not None:
        source = settings.transactions_csv_override
    else:
        source = extract.find_latest_transactions_csv(settings.transactions_dir)

    result = extract.extract_transactions(source, work_dir)
    result.update(
        {
            "run_id": normalized,
            "work_dir": str(work_dir),
        }
    )
    return result


def transform_data(run_id: str | None = None) -> dict[str, Any]:
    """Clean, enrich and aggregate the extracted artefacts."""

    settings = load_settings()
    normalized = sanitize_run_id(run_id or new_run_id())
    work_dir = settings.work_dir(normalized)
    if not work_dir.exists():
        raise FileNotFoundError(
            f"Work directory does not exist: {work_dir}. Run the extract tasks first."
        )

    products = pd.read_csv(work_dir / "products.csv")
    fx_rates = pd.read_csv(work_dir / "fx_rates.csv")
    transactions = pd.read_csv(
        work_dir / "transactions.csv",
        dtype=extract.TRANSACTION_DTYPES,
        encoding="utf-8-sig",
    )

    result = transform.transform_banking_data(
        products,
        fx_rates,
        transactions,
        load_run_id=normalized,
        max_reject_rate=settings.max_reject_rate,
    )
    manifest = transform.write_outputs(result, work_dir)
    manifest.update(
        {
            "run_id": normalized,
            "load_run_id": normalized,
            "work_dir": str(work_dir),
        }
    )
    return manifest


def load_netezza(run_id: str | None = None) -> dict[str, Any]:
    """Load the curated artefacts into Netezza."""

    settings = load_settings(require_database=True)
    normalized = sanitize_run_id(run_id or new_run_id())
    work_dir = settings.work_dir(normalized)
    dim, fact, mart = _read_curated_frames(work_dir)

    return load.load_netezza(
        settings.netezza_or_raise(),
        dim,
        fact,
        mart,
        load_run_id=normalized,
    )


def verify_netezza(
    run_id: str | None = None,
    metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare the published Netezza aggregates with pandas metrics."""

    settings = load_settings(require_database=True)
    normalized = sanitize_run_id(run_id or new_run_id())
    if metrics is None:
        metrics_path = settings.work_dir(normalized) / "metrics.json"
        if not metrics_path.exists():
            raise FileNotFoundError(f"Metrics file not found: {metrics_path}")
        metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
    if str(metrics.get("load_run_id")) != normalized:
        raise ValueError(
            f"Metrics belong to run {metrics.get('load_run_id')!r}, expected {normalized!r}"
        )
    return load.verify_load(settings.netezza_or_raise(), metrics)


def run_all(
    *,
    source_csv: str | Path | None = None,
    run_id: str | None = None,
    do_load: bool = False,
) -> dict[str, Any]:
    """Run the complete pipeline locally, optionally loading Netezza."""

    normalized = sanitize_run_id(run_id or new_run_id())
    reference = extract_reference(normalized)
    transactions = extract_transactions(normalized, source_csv=source_csv)
    summary = transform_data(normalized)

    loaded: dict[str, Any] | None = None
    verified: dict[str, Any] | None = None
    if do_load:
        loaded = load_netezza(normalized)
        verified = verify_netezza(normalized, summary["metrics"])

    return {
        "run_id": normalized,
        "reference": reference,
        "transactions": transactions,
        "transform": summary,
        "load": loaded,
        "verify": verified,
    }


def _read_curated_frames(work_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    dim_path = work_dir / "dim_bank_product.csv"
    fact_path = work_dir / "fact_bank_transaction.csv"
    mart_path = work_dir / "mart_product_daily.csv"
    for path in (dim_path, fact_path, mart_path):
        if not path.exists():
            raise FileNotFoundError(
                f"Curated file not found: {path}. Run the transform task first."
            )

    dim = pd.read_csv(
        dim_path,
        dtype={
            "product_code": "string",
            "product_name": "string",
            "segment": "string",
        },
    )
    dim["fee_bps"] = pd.to_numeric(dim["fee_bps"], errors="raise").astype(int)
    dim["interest_rate_pct"] = pd.to_numeric(
        dim["interest_rate_pct"], errors="raise"
    ).astype(float)
    dim["is_active"] = (
        dim["is_active"].astype("string").str.lower().map(
            {"true": True, "false": False}
        )
    )
    if dim["is_active"].isna().any():
        raise ValueError("is_active contains a value that is not true/false")
    dim["is_active"] = dim["is_active"].astype(bool)

    fact = pd.read_csv(
        fact_path,
        dtype={
            "transaction_id": "string",
            "account_id": "string",
            "customer_id": "string",
            "product_code": "string",
            "channel": "string",
            "branch_id": "string",
            "currency": "string",
            "load_run_id": "string",
        },
        parse_dates=["booking_date"],
    )
    for column in (
        "amount",
        "amount_pln",
        "signed_amount_pln",
        "fee_pln",
        "interest_pln",
    ):
        fact[column] = pd.to_numeric(fact[column], errors="raise").astype(float)
    fact["booking_date"] = fact["booking_date"].dt.date

    mart = pd.read_csv(
        mart_path,
        dtype={"product_code": "string", "channel": "string", "load_run_id": "string"},
        parse_dates=["booking_date"],
    )
    mart["transaction_count"] = pd.to_numeric(
        mart["transaction_count"], errors="raise"
    ).astype(int)
    for column in (
        "volume_pln",
        "net_volume_pln",
        "fee_revenue_pln",
        "interest_revenue_pln",
    ):
        mart[column] = pd.to_numeric(mart[column], errors="raise").astype(float)
    mart["booking_date"] = mart["booking_date"].dt.date

    return dim, fact, mart


__all__ = [
    "extract_reference",
    "extract_transactions",
    "load_netezza",
    "new_run_id",
    "run_all",
    "transform_data",
    "verify_netezza",
]

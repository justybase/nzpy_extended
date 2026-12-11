"""Pandas transformation and data-quality rules for the banking ETL.

The transform layer is deliberately independent from Airflow and Netezza. It
accepts three DataFrames, returns three curated DataFrames plus a quarantine
frame, and raises :class:`DataQualityError` when the batch is not trustworthy.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

ALLOWED_CHANNELS = frozenset(
    {"ONLINE", "MOBILE", "BRANCH", "ATM", "CALL_CENTER"}
)
ALLOWED_DR_CR = frozenset({"D", "C"})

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

FACT_COLUMNS = (
    "transaction_id",
    "booking_date",
    "account_id",
    "customer_id",
    "product_code",
    "channel",
    "branch_id",
    "currency",
    "amount",
    "amount_pln",
    "signed_amount_pln",
    "fee_pln",
    "interest_pln",
    "load_run_id",
)
DIM_COLUMNS = (
    "product_code",
    "product_name",
    "segment",
    "fee_bps",
    "interest_rate_pct",
    "is_active",
)
MART_COLUMNS = (
    "booking_date",
    "product_code",
    "channel",
    "transaction_count",
    "volume_pln",
    "net_volume_pln",
    "fee_revenue_pln",
    "interest_revenue_pln",
    "load_run_id",
)

_BOOL_VALUES = {
    "true": True,
    "1": True,
    "yes": True,
    "y": True,
    "false": False,
    "0": False,
    "no": False,
    "n": False,
}


class DataQualityError(ValueError):
    """Raised when too many rows fail validation or no valid rows remain."""


@dataclass
class TransformResult:
    """Curated frames and metrics produced by one transform run."""

    dim_product: pd.DataFrame
    fact_transaction: pd.DataFrame
    mart_product_daily: pd.DataFrame
    rejected_transactions: pd.DataFrame
    metrics: dict[str, Any]


def transform_banking_data(
    products: pd.DataFrame,
    fx_rates: pd.DataFrame,
    transactions: pd.DataFrame,
    *,
    load_run_id: str,
    max_reject_rate: float = 0.05,
) -> TransformResult:
    """Clean, validate, enrich and aggregate one banking transaction batch."""

    if not 0 <= max_reject_rate <= 1:
        raise ValueError("max_reject_rate must be between 0 and 1")

    prepared_products = _prepare_products(products)
    prepared_fx = _prepare_fx_rates(fx_rates)
    prepared_transactions = _prepare_transactions(transactions)

    rejected, valid = _split_rejected(
        prepared_transactions,
        prepared_products,
        prepared_fx,
        max_reject_rate=max_reject_rate,
    )

    if valid.empty:
        raise DataQualityError("No valid transactions remain after data-quality checks")

    enriched = _enrich(valid, prepared_products, prepared_fx)
    fact = _build_fact(enriched, load_run_id)
    dim = _build_dim(prepared_products)
    mart = _build_mart(fact)
    metrics = _build_metrics(
        source_rows=len(prepared_transactions),
        fact=fact,
        dim=dim,
        mart=mart,
        rejected=rejected,
        load_run_id=load_run_id,
        max_reject_rate=max_reject_rate,
    )

    return TransformResult(
        dim_product=dim,
        fact_transaction=fact,
        mart_product_daily=mart,
        rejected_transactions=rejected,
        metrics=metrics,
    )


def write_outputs(result: TransformResult, output_dir: Path) -> dict[str, Any]:
    """Persist curated frames and metrics under *output_dir*."""

    output_dir.mkdir(parents=True, exist_ok=True)
    dim_path = output_dir / "dim_bank_product.csv"
    fact_path = output_dir / "fact_bank_transaction.csv"
    mart_path = output_dir / "mart_product_daily.csv"
    rejected_path = output_dir / "rejected_transactions.csv"
    metrics_path = output_dir / "metrics.json"

    result.dim_product.to_csv(dim_path, index=False, encoding="utf-8")
    result.fact_transaction.to_csv(
        fact_path, index=False, encoding="utf-8", date_format="%Y-%m-%d"
    )
    result.mart_product_daily.to_csv(
        mart_path, index=False, encoding="utf-8", date_format="%Y-%m-%d"
    )
    result.rejected_transactions.to_csv(
        rejected_path, index=False, encoding="utf-8", date_format="%Y-%m-%d"
    )
    metrics_path.write_text(
        json.dumps(result.metrics, indent=2, sort_keys=True),
        encoding="utf-8",
    )

    return {
        "dim_csv": str(dim_path),
        "fact_csv": str(fact_path),
        "mart_csv": str(mart_path),
        "rejected_csv": str(rejected_path),
        "metrics_json": str(metrics_path),
        "metrics": result.metrics,
    }


def _prepare_products(products: pd.DataFrame) -> pd.DataFrame:
    frame = _normalize_columns(products).copy()
    _require_columns(frame, PRODUCT_COLUMNS, "products")

    for column in ("product_code", "product_name", "segment"):
        frame[column] = frame[column].astype("string").str.strip()
    frame["product_code"] = frame["product_code"].str.upper()
    frame["segment"] = frame["segment"].str.upper()
    frame["fee_bps"] = pd.to_numeric(frame["fee_bps"], errors="coerce")
    frame["interest_rate_pct"] = pd.to_numeric(
        frame["interest_rate_pct"], errors="coerce"
    )
    frame["is_active"] = _coerce_bool(frame["is_active"])

    invalid = frame[list(PRODUCT_COLUMNS)].isna().any(axis=1)
    if invalid.any():
        rows = ", ".join(str(index) for index in frame.index[invalid][:5])
        raise ValueError(f"Reference products contain invalid rows (indexes: {rows})")
    duplicates = frame["product_code"].duplicated(keep=False)
    if duplicates.any():
        values = ", ".join(sorted(frame.loc[duplicates, "product_code"].tolist()))
        raise ValueError(f"Duplicate product_code values: {values}")
    if not frame["fee_bps"].between(0, 10_000).all():
        raise ValueError("fee_bps must be between 0 and 10000")
    if not frame["interest_rate_pct"].between(0, 100).all():
        raise ValueError("interest_rate_pct must be between 0 and 100")

    frame["fee_bps"] = frame["fee_bps"].astype(int)
    frame["interest_rate_pct"] = frame["interest_rate_pct"].astype(float)
    frame["is_active"] = frame["is_active"].astype(bool)
    return frame.reset_index(drop=True)


def _prepare_fx_rates(fx_rates: pd.DataFrame) -> pd.DataFrame:
    frame = _normalize_columns(fx_rates).copy()
    _require_columns(frame, FX_COLUMNS, "fx_rates")

    frame["currency"] = frame["currency"].astype("string").str.strip().str.upper()
    frame["rate_to_pln"] = pd.to_numeric(frame["rate_to_pln"], errors="coerce")
    invalid = frame[list(FX_COLUMNS)].isna().any(axis=1)
    if invalid.any():
        raise ValueError("Reference FX rates contain invalid rows")
    duplicates = frame["currency"].duplicated(keep=False)
    if duplicates.any():
        values = ", ".join(sorted(frame.loc[duplicates, "currency"].tolist()))
        raise ValueError(f"Duplicate FX currency values: {values}")
    if (frame["rate_to_pln"] <= 0).any():
        raise ValueError("rate_to_pln must be greater than zero")

    pln = frame.loc[frame["currency"] == "PLN", "rate_to_pln"]
    if pln.empty:
        raise ValueError("FX_RATES must contain PLN")
    if abs(float(pln.iloc[0]) - 1.0) > 1e-9:
        raise ValueError("PLN rate_to_pln must be 1.0 because PLN is the base currency")

    frame["rate_to_pln"] = frame["rate_to_pln"].astype(float)
    return frame.reset_index(drop=True)


def _prepare_transactions(transactions: pd.DataFrame) -> pd.DataFrame:
    frame = _normalize_columns(transactions).copy()
    _require_columns(frame, TRANSACTION_COLUMNS, "transactions")

    for column in (
        "transaction_id",
        "account_id",
        "customer_id",
        "product_code",
        "currency",
        "dr_cr",
        "channel",
        "branch_id",
    ):
        frame[column] = frame[column].astype("string").str.strip()

    for column in ("product_code", "currency", "dr_cr", "channel"):
        frame[column] = frame[column].str.upper()

    frame["booking_date"] = pd.to_datetime(frame["booking_date"], errors="coerce")
    if isinstance(frame["booking_date"].dtype, pd.DatetimeTZDtype):
        frame["booking_date"] = frame["booking_date"].dt.tz_localize(None)
    frame["amount"] = pd.to_numeric(frame["amount"], errors="coerce")
    frame["_row_number"] = range(1, len(frame) + 1)
    return frame


def _split_rejected(
    transactions: pd.DataFrame,
    products: pd.DataFrame,
    fx_rates: pd.DataFrame,
    *,
    max_reject_rate: float,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    reasons = pd.Series("", index=transactions.index, dtype="object")
    known_products = set(products["product_code"])
    active_products = set(products.loc[products["is_active"], "product_code"])
    supported_currencies = set(fx_rates["currency"])

    _append_reason(reasons, _blank(transactions["transaction_id"]), "missing transaction_id")
    _append_reason(reasons, _blank(transactions["account_id"]), "missing account_id")
    _append_reason(reasons, _blank(transactions["customer_id"]), "missing customer_id")
    _append_reason(reasons, transactions["booking_date"].isna(), "invalid booking_date")
    _append_reason(reasons, transactions["amount"].isna(), "invalid amount")
    _append_reason(
        reasons,
        transactions["amount"].notna() & (transactions["amount"] <= 0),
        "amount must be positive",
    )
    _append_reason(
        reasons,
        ~transactions["dr_cr"].isin(ALLOWED_DR_CR),
        "dr_cr must be D or C",
    )

    product_present = ~_blank(transactions["product_code"])
    _append_reason(
        reasons,
        product_present & ~transactions["product_code"].isin(known_products),
        "unknown product",
    )
    _append_reason(
        reasons,
        product_present
        & transactions["product_code"].isin(known_products)
        & ~transactions["product_code"].isin(active_products),
        "inactive product",
    )

    currency_present = ~_blank(transactions["currency"])
    _append_reason(
        reasons,
        currency_present & ~transactions["currency"].isin(supported_currencies),
        "unsupported currency",
    )
    _append_reason(
        reasons,
        _blank(transactions["channel"]),
        "missing channel",
    )
    _append_reason(
        reasons,
        ~_blank(transactions["channel"])
        & ~transactions["channel"].isin(ALLOWED_CHANNELS),
        "unsupported channel",
    )

    duplicate_mask = _duplicate_mask(transactions)
    _append_reason(
        reasons,
        duplicate_mask,
        "duplicate transaction_id (kept latest)",
    )

    rejected = transactions.loc[reasons != ""].copy()
    rejected["rejection_reason"] = reasons.loc[rejected.index]
    valid = transactions.loc[reasons == ""].copy()

    reject_rate = len(rejected) / len(transactions) if len(transactions) else 1.0
    if reject_rate > max_reject_rate:
        sample = (
            rejected["rejection_reason"].head(3).tolist()
            if not rejected.empty
            else []
        )
        raise DataQualityError(
            f"Rejected {len(rejected)} of {len(transactions)} rows "
            f"({reject_rate:.1%}), above the {max_reject_rate:.1%} threshold. "
            f"Examples: {sample}"
        )

    return rejected, valid


def _duplicate_mask(transactions: pd.DataFrame) -> pd.Series:
    ordered = transactions.sort_values(
        ["transaction_id", "booking_date", "_row_number"],
        na_position="first",
    )
    duplicated = ordered["transaction_id"].duplicated(keep="last")
    mask = pd.Series(False, index=transactions.index)
    mask.loc[ordered.index[duplicated]] = True
    return mask


def _enrich(
    valid: pd.DataFrame,
    products: pd.DataFrame,
    fx_rates: pd.DataFrame,
) -> pd.DataFrame:
    product_columns = [
        "product_code",
        "product_name",
        "segment",
        "fee_bps",
        "interest_rate_pct",
    ]
    fx_columns = ["currency", "rate_to_pln"]

    enriched = valid.merge(
        products[product_columns],
        on="product_code",
        how="left",
        validate="many_to_one",
    )
    enriched = enriched.merge(
        fx_rates[fx_columns],
        on="currency",
        how="left",
        validate="many_to_one",
    )

    missing = enriched[["product_name", "rate_to_pln"]].isna().any(axis=1)
    if missing.any():
        raise DataQualityError("Product or FX enrichment produced missing values")

    amount = enriched["amount"].astype(float)
    rate = enriched["rate_to_pln"].astype(float)
    enriched["amount_pln"] = (amount * rate).round(2)
    sign = enriched["dr_cr"].map({"C": 1, "D": -1}).astype(int)
    enriched["signed_amount_pln"] = (enriched["amount_pln"] * sign).round(2)
    enriched["fee_pln"] = (
        enriched["amount_pln"] * enriched["fee_bps"].astype(float) / 10_000
    ).round(2)
    enriched["interest_pln"] = (
        enriched["amount_pln"]
        * enriched["interest_rate_pct"].astype(float)
        / 100
        / 365
    ).round(2)
    return enriched


def _build_fact(enriched: pd.DataFrame, load_run_id: str) -> pd.DataFrame:
    fact = pd.DataFrame(
        {
            "transaction_id": _as_object(enriched["transaction_id"]),
            "booking_date": enriched["booking_date"].dt.date,
            "account_id": _as_object(enriched["account_id"]),
            "customer_id": _as_object(enriched["customer_id"]),
            "product_code": _as_object(enriched["product_code"]),
            "channel": _as_object(enriched["channel"]),
            "branch_id": _as_object(enriched["branch_id"]),
            "currency": _as_object(enriched["currency"]),
            "amount": enriched["amount"].astype(float).round(2),
            "amount_pln": enriched["amount_pln"].astype(float),
            "signed_amount_pln": enriched["signed_amount_pln"].astype(float),
            "fee_pln": enriched["fee_pln"].astype(float),
            "interest_pln": enriched["interest_pln"].astype(float),
            "load_run_id": load_run_id,
        }
    )
    return fact[list(FACT_COLUMNS)].sort_values(
        ["booking_date", "transaction_id"]
    ).reset_index(drop=True)


def _build_dim(products: pd.DataFrame) -> pd.DataFrame:
    dim = pd.DataFrame(
        {
            "product_code": _as_object(products["product_code"]),
            "product_name": _as_object(products["product_name"]),
            "segment": _as_object(products["segment"]),
            "fee_bps": products["fee_bps"].astype(int),
            "interest_rate_pct": products["interest_rate_pct"].astype(float),
            "is_active": products["is_active"].astype(bool),
        }
    )
    return dim[list(DIM_COLUMNS)].sort_values("product_code").reset_index(drop=True)


def _build_mart(fact: pd.DataFrame) -> pd.DataFrame:
    mart = (
        fact.groupby(["booking_date", "product_code", "channel"], as_index=False)
        .agg(
            transaction_count=("transaction_id", "count"),
            volume_pln=("amount_pln", "sum"),
            net_volume_pln=("signed_amount_pln", "sum"),
            fee_revenue_pln=("fee_pln", "sum"),
            interest_revenue_pln=("interest_pln", "sum"),
        )
        .copy()
    )
    for column in (
        "volume_pln",
        "net_volume_pln",
        "fee_revenue_pln",
        "interest_revenue_pln",
    ):
        mart[column] = mart[column].astype(float).round(2)
    mart["transaction_count"] = mart["transaction_count"].astype(int)
    mart["load_run_id"] = fact["load_run_id"].iloc[0]
    return mart[list(MART_COLUMNS)].sort_values(
        ["booking_date", "product_code", "channel"]
    ).reset_index(drop=True)


def _build_metrics(
    *,
    source_rows: int,
    fact: pd.DataFrame,
    dim: pd.DataFrame,
    mart: pd.DataFrame,
    rejected: pd.DataFrame,
    load_run_id: str,
    max_reject_rate: float,
) -> dict[str, Any]:
    dates = fact["booking_date"]
    rejected_rows = len(rejected)
    return {
        "load_run_id": load_run_id,
        "source_rows": int(source_rows),
        "valid_rows": len(fact),
        "rejected_rows": int(rejected_rows),
        "reject_rate": round(rejected_rows / source_rows, 6) if source_rows else 1.0,
        "reject_threshold": float(max_reject_rate),
        "dim_product_rows": len(dim),
        "fact_rows": len(fact),
        "mart_rows": len(mart),
        "volume_pln": round(float(fact["amount_pln"].sum()), 2),
        "net_volume_pln": round(float(fact["signed_amount_pln"].sum()), 2),
        "fee_revenue_pln": round(float(fact["fee_pln"].sum()), 2),
        "interest_revenue_pln": round(float(fact["interest_pln"].sum()), 2),
        "min_booking_date": str(dates.min()) if not fact.empty else None,
        "max_booking_date": str(dates.max()) if not fact.empty else None,
        "rejected_by_reason": _reason_counts(rejected),
    }


def _reason_counts(rejected: pd.DataFrame) -> dict[str, int]:
    if rejected.empty:
        return {}
    reasons = rejected["rejection_reason"].astype(str).str.split("; ").explode()
    counts = reasons.value_counts().sort_index()
    return {str(reason): int(count) for reason, count in counts.items()}


def _normalize_columns(frame: pd.DataFrame) -> pd.DataFrame:
    return frame.rename(columns=lambda column: str(column).strip().lower())


def _require_columns(
    frame: pd.DataFrame,
    required: tuple[str, ...],
    label: str,
) -> None:
    missing = [column for column in required if column not in frame.columns]
    if missing:
        raise ValueError(f"{label} is missing column(s): {', '.join(missing)}")


def _blank(series: pd.Series) -> pd.Series:
    return series.isna() | series.astype("string").str.strip().eq("")


def _coerce_bool(series: pd.Series) -> pd.Series:
    normalized = series.astype("string").str.strip().str.lower().map(_BOOL_VALUES)
    return normalized.astype("boolean")


def _as_object(series: pd.Series) -> pd.Series:
    return series.astype(object).where(series.notna(), None)


def _append_reason(reasons: pd.Series, mask: pd.Series, text: str) -> None:
    selected = mask.fillna(False).astype(bool)
    if not selected.any():
        return
    current = reasons.loc[selected].fillna("").astype(str)
    reasons.loc[selected] = current.map(
        lambda value: f"{value}; {text}" if value else text
    )

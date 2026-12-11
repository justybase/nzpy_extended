"""Deterministic sample data for the banking ETL example.

The generator creates a small two-sheet XLSX reference workbook and a
transaction CSV containing a realistic mix of valid and deliberately invalid
records. The invalid records exercise the transform's quarantine path.
"""

from __future__ import annotations

import random
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
from xlspy import XlsxWriter

SOURCE_COLUMNS = (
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

PRODUCT_COLUMNS = (
    "product_code",
    "product_name",
    "segment",
    "fee_bps",
    "interest_rate_pct",
    "is_active",
)

FX_COLUMNS = ("currency", "rate_to_pln")

# Amount ranges are only used by the generator, not by the ETL.
_PRODUCT_SPECS: tuple[dict[str, Any], ...] = (
    {
        "product_code": "ACC_STD",
        "product_name": "Personal Current Account",
        "segment": "RETAIL",
        "fee_bps": 0,
        "interest_rate_pct": 0.0,
        "is_active": True,
        "amount_min": 50.0,
        "amount_max": 5_000.0,
        "weight": 24.0,
    },
    {
        "product_code": "CARD_DEBIT",
        "product_name": "Debit Card",
        "segment": "RETAIL",
        "fee_bps": 25,
        "interest_rate_pct": 0.0,
        "is_active": True,
        "amount_min": 5.0,
        "amount_max": 800.0,
        "weight": 28.0,
    },
    {
        "product_code": "CARD_CREDIT",
        "product_name": "Credit Card",
        "segment": "RETAIL",
        "fee_bps": 35,
        "interest_rate_pct": 19.9,
        "is_active": True,
        "amount_min": 20.0,
        "amount_max": 5_000.0,
        "weight": 16.0,
    },
    {
        "product_code": "LOAN_CASH",
        "product_name": "Cash Loan",
        "segment": "RETAIL",
        "fee_bps": 120,
        "interest_rate_pct": 8.9,
        "is_active": True,
        "amount_min": 1_000.0,
        "amount_max": 80_000.0,
        "weight": 10.0,
    },
    {
        "product_code": "LOAN_MORTGAGE",
        "product_name": "Mortgage",
        "segment": "RETAIL",
        "fee_bps": 80,
        "interest_rate_pct": 6.5,
        "is_active": True,
        "amount_min": 50_000.0,
        "amount_max": 800_000.0,
        "weight": 4.0,
    },
    {
        "product_code": "DEPOSIT_12M",
        "product_name": "12-Month Deposit",
        "segment": "RETAIL",
        "fee_bps": 0,
        "interest_rate_pct": 3.2,
        "is_active": True,
        "amount_min": 1_000.0,
        "amount_max": 200_000.0,
        "weight": 8.0,
    },
    {
        "product_code": "ACC_SME",
        "product_name": "Business Current Account",
        "segment": "SME",
        "fee_bps": 10,
        "interest_rate_pct": 0.0,
        "is_active": True,
        "amount_min": 500.0,
        "amount_max": 50_000.0,
        "weight": 6.0,
    },
    {
        "product_code": "LOAN_SME",
        "product_name": "SME Working Capital Loan",
        "segment": "SME",
        "fee_bps": 150,
        "interest_rate_pct": 9.5,
        "is_active": True,
        "amount_min": 5_000.0,
        "amount_max": 300_000.0,
        "weight": 3.0,
    },
    {
        "product_code": "LEGACY_LOAN",
        "product_name": "Legacy Personal Loan",
        "segment": "RETAIL",
        "fee_bps": 50,
        "interest_rate_pct": 7.0,
        "is_active": False,
        "amount_min": 1_000.0,
        "amount_max": 20_000.0,
        "weight": 0.0,
    },
)

_FX_RATES: tuple[dict[str, Any], ...] = (
    {"currency": "PLN", "rate_to_pln": 1.0},
    {"currency": "EUR", "rate_to_pln": 4.30},
    {"currency": "USD", "rate_to_pln": 4.05},
    {"currency": "GBP", "rate_to_pln": 4.65},
)

_CHANNELS: tuple[tuple[str, float], ...] = (
    ("ONLINE", 38.0),
    ("MOBILE", 27.0),
    ("BRANCH", 18.0),
    ("ATM", 12.0),
    ("CALL_CENTER", 5.0),
)

_CURRENCIES: tuple[tuple[str, float], ...] = (
    ("PLN", 80.0),
    ("EUR", 10.0),
    ("USD", 7.0),
    ("GBP", 3.0),
)

ANOMALY_COUNT = 14


def build_products() -> pd.DataFrame:
    """Return the reference product catalog."""

    return pd.DataFrame(
        [
            {column: spec[column] for column in PRODUCT_COLUMNS}
            for spec in _PRODUCT_SPECS
        ],
        columns=list(PRODUCT_COLUMNS),
    )


def build_fx_rates() -> pd.DataFrame:
    """Return the reference FX rates."""

    return pd.DataFrame(list(_FX_RATES), columns=list(FX_COLUMNS))


def build_transactions(
    *,
    rows: int = 2_400,
    seed: int = 42,
    start_date: date = date(2026, 11, 1),
    days: int = 30,
) -> pd.DataFrame:
    """Build valid transactions plus a fixed set of deliberately invalid rows."""

    if rows < 4:
        raise ValueError("rows must be at least 4 so the duplicate anomalies can be generated")
    if days <= 0:
        raise ValueError("days must be greater than zero")

    rng = random.Random(seed)
    active_specs = [spec for spec in _PRODUCT_SPECS if spec["is_active"]]
    weights = [float(spec["weight"]) for spec in active_specs]
    channels = [name for name, _ in _CHANNELS]
    channel_weights = [weight for _, weight in _CHANNELS]
    currencies = [name for name, _ in _CURRENCIES]
    currency_weights = [weight for _, weight in _CURRENCIES]

    valid_rows: list[dict[str, Any]] = []
    for index in range(rows):
        product = rng.choices(active_specs, weights=weights, k=1)[0]
        channel = rng.choices(channels, weights=channel_weights, k=1)[0]
        amount = round(
            rng.uniform(float(product["amount_min"]), float(product["amount_max"])),
            2,
        )
        branch = (
            f"B{rng.randrange(1, 13):03d}"
            if channel in {"BRANCH", "ATM"}
            else None
        )
        valid_rows.append(
            {
                "transaction_id": f"TXN{start_date:%Y%m}{index + 1:07d}",
                "booking_date": start_date + timedelta(days=rng.randrange(days)),
                "account_id": f"ACC{rng.randrange(1, 801):06d}",
                "customer_id": f"CUST{rng.randrange(1, 501):05d}",
                "product_code": product["product_code"],
                "amount": amount,
                "currency": rng.choices(
                    currencies, weights=currency_weights, k=1
                )[0],
                "dr_cr": rng.choices(["D", "C"], weights=[62.0, 38.0], k=1)[0],
                "channel": channel,
                "branch_id": branch,
            }
        )

    base = pd.DataFrame(valid_rows, columns=list(SOURCE_COLUMNS))
    anomalies = _build_anomalies(base, rng)
    combined = pd.concat([base, anomalies], ignore_index=True)
    return combined[list(SOURCE_COLUMNS)]


def write_sample_data(
    output_dir: Path,
    *,
    rows: int = 2_400,
    seed: int = 42,
    start_date: date = date(2026, 11, 1),
    days: int = 30,
) -> dict[str, Any]:
    """Write the XLSX workbook and transaction CSV under *output_dir*."""

    reference_dir = output_dir / "raw" / "reference"
    transactions_dir = output_dir / "raw" / "transactions"
    reference_dir.mkdir(parents=True, exist_ok=True)
    transactions_dir.mkdir(parents=True, exist_ok=True)

    products = build_products()
    fx_rates = build_fx_rates()
    transactions = build_transactions(
        rows=rows, seed=seed, start_date=start_date, days=days
    )

    reference_path = reference_dir / "bank_reference.xlsx"
    with XlsxWriter(reference_path) as workbook:
        workbook.add_sheet("PRODUCTS")
        workbook.write_dataframe(products, freeze_panes="A2", auto_filter=True)
        workbook.add_sheet("FX_RATES")
        workbook.write_dataframe(fx_rates, freeze_panes="A2", auto_filter=True)

    transactions_path = transactions_dir / f"transactions_{start_date:%Y-%m}.csv"
    transactions.to_csv(
        transactions_path,
        index=False,
        encoding="utf-8",
        date_format="%Y-%m-%d",
    )

    return {
        "reference_xlsx": str(reference_path),
        "transactions_csv": str(transactions_path),
        "product_rows": len(products),
        "fx_rows": len(fx_rates),
        "valid_transaction_rows": int(rows),
        "anomaly_rows": ANOMALY_COUNT,
        "transaction_rows": len(transactions),
        "seed": seed,
    }


def _build_anomalies(
    base: pd.DataFrame,
    rng: random.Random,
) -> pd.DataFrame:
    anomalies: list[dict[str, Any]] = []
    indexes = list(range(len(base)))

    # 4 older duplicate versions of existing transaction IDs.
    for dup_index, source_index in enumerate(rng.sample(indexes, k=4), start=1):
        row = base.iloc[source_index].to_dict()
        row["amount"] = round(float(row["amount"]) * (1.05 + dup_index / 100), 2)
        anomalies.append(row)

    def clone(source_index: int, suffix: str) -> dict[str, Any]:
        row = base.iloc[source_index].to_dict()
        row["transaction_id"] = f"{row['transaction_id']}{suffix}"
        return row

    # 2 product reference failures: one unknown and one inactive product.
    row = clone(rng.randrange(len(base)), "U")
    row["product_code"] = "PROD_UNKNOWN"
    anomalies.append(row)

    row = clone(rng.randrange(len(base)), "I")
    row["product_code"] = "LEGACY_LOAN"
    anomalies.append(row)

    # 2 negative amounts.
    for suffix in ("N1", "N2"):
        row = clone(rng.randrange(len(base)), suffix)
        row["amount"] = -abs(float(row["amount"]))
        anomalies.append(row)

    # 2 currencies that are not in FX_RATES.
    for suffix, currency in (("C1", "JPY"), ("C2", "SEK")):
        row = clone(rng.randrange(len(base)), suffix)
        row["currency"] = currency
        anomalies.append(row)

    # Missing channel, invalid date, missing transaction ID, missing customer ID.
    row = clone(rng.randrange(len(base)), "M1")
    row["channel"] = None
    anomalies.append(row)

    row = clone(rng.randrange(len(base)), "M2")
    row["booking_date"] = "not-a-date"
    anomalies.append(row)

    row = clone(rng.randrange(len(base)), "M3")
    row["transaction_id"] = None
    anomalies.append(row)

    row = clone(rng.randrange(len(base)), "M4")
    row["customer_id"] = None
    anomalies.append(row)

    if len(anomalies) != ANOMALY_COUNT:
        raise AssertionError(
            f"Internal error: generated {len(anomalies)} anomalies, "
            f"expected {ANOMALY_COUNT}"
        )
    return pd.DataFrame(anomalies, columns=list(SOURCE_COLUMNS))

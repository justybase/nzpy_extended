from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest
from bank_etl import transform


def _products() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "product_code": "ACC_STD",
                "product_name": "Personal Current Account",
                "segment": "RETAIL",
                "fee_bps": 100,
                "interest_rate_pct": 10.0,
                "is_active": True,
            },
            {
                "product_code": "LEGACY",
                "product_name": "Legacy Product",
                "segment": "RETAIL",
                "fee_bps": 50,
                "interest_rate_pct": 5.0,
                "is_active": False,
            },
        ]
    )


def _fx_rates() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"currency": "PLN", "rate_to_pln": 1.0},
            {"currency": "EUR", "rate_to_pln": 4.0},
        ]
    )


def _transaction(
    transaction_id: str | None,
    *,
    booking_date: object = "2026-11-01",
    account_id: str | None = "ACC1",
    customer_id: str | None = "CUST1",
    product_code: str | None = "ACC_STD",
    amount: object = 100.0,
    currency: str | None = "PLN",
    dr_cr: str | None = "D",
    channel: str | None = "ONLINE",
    branch_id: str | None = None,
) -> dict[str, object]:
    return {
        "transaction_id": transaction_id,
        "booking_date": booking_date,
        "account_id": account_id,
        "customer_id": customer_id,
        "product_code": product_code,
        "amount": amount,
        "currency": currency,
        "dr_cr": dr_cr,
        "channel": channel,
        "branch_id": branch_id,
    }


def _transactions() -> pd.DataFrame:
    rows = [
        _transaction("T1", amount=100.0, currency="EUR", dr_cr="C"),
        _transaction("T2", amount=50.0, dr_cr="D"),
        _transaction("T1", booking_date="2026-11-02", amount=200.0, currency="EUR", dr_cr="C"),
        _transaction("T3", product_code="UNKNOWN"),
        _transaction("T4", product_code="LEGACY"),
        _transaction("T5", currency="JPY"),
        _transaction("T6", amount=-10.0),
        _transaction("T7", channel=None),
        _transaction("T8", booking_date="not-a-date"),
        _transaction(None),
    ]
    return pd.DataFrame(rows)


def test_transform_enriches_and_aggregates() -> None:
    result = transform.transform_banking_data(
        _products(),
        _fx_rates(),
        _transactions(),
        load_run_id="run-1",
        max_reject_rate=1.0,
    )

    assert len(result.fact_transaction) == 2
    assert len(result.rejected_transactions) == 8
    assert result.metrics["source_rows"] == 10
    assert result.metrics["valid_rows"] == 2
    assert result.metrics["rejected_rows"] == 8

    latest = result.fact_transaction.loc[
        result.fact_transaction["transaction_id"] == "T1"
    ].iloc[0]
    assert latest["booking_date"].isoformat() == "2026-11-02"
    assert latest["amount"] == 200.0
    assert latest["amount_pln"] == 800.0
    assert latest["signed_amount_pln"] == 800.0
    assert latest["fee_pln"] == 8.0
    assert latest["interest_pln"] == 0.22
    assert latest["load_run_id"] == "run-1"

    debit = result.fact_transaction.loc[
        result.fact_transaction["transaction_id"] == "T2"
    ].iloc[0]
    assert debit["amount_pln"] == 50.0
    assert debit["signed_amount_pln"] == -50.0
    assert debit["fee_pln"] == 0.5
    assert debit["interest_pln"] == 0.01

    assert len(result.mart_product_daily) == 2
    assert result.metrics["mart_rows"] == 2
    assert result.metrics["volume_pln"] == 850.0
    assert result.metrics["net_volume_pln"] == 750.0


def test_rejected_rows_carry_reasons() -> None:
    result = transform.transform_banking_data(
        _products(),
        _fx_rates(),
        _transactions(),
        load_run_id="run-2",
        max_reject_rate=1.0,
    )
    rejected = result.rejected_transactions.assign(
        transaction_id=result.rejected_transactions["transaction_id"].fillna(
            "<missing>"
        )
    )
    reasons = dict(
        zip(
            rejected["transaction_id"].astype(str),
            rejected["rejection_reason"],
            strict=True,
        )
    )
    assert "duplicate transaction_id" in reasons["T1"]
    assert reasons["T3"] == "unknown product"
    assert reasons["T4"] == "inactive product"
    assert reasons["T5"] == "unsupported currency"
    assert reasons["T6"] == "amount must be positive"
    assert reasons["T7"] == "missing channel"
    assert reasons["T8"] == "invalid booking_date"
    assert reasons["<missing>"] == "missing transaction_id"


def test_quality_gate_rejects_bad_batch() -> None:
    transactions = pd.DataFrame([_transaction("T1", product_code="UNKNOWN")])
    with pytest.raises(transform.DataQualityError, match="above the 5.0% threshold"):
        transform.transform_banking_data(
            _products(),
            _fx_rates(),
            transactions,
            load_run_id="run-3",
            max_reject_rate=0.05,
        )


def test_reference_validation_rejects_duplicate_products() -> None:
    products = pd.concat([_products(), _products().iloc[[0]]], ignore_index=True)
    with pytest.raises(ValueError, match="Duplicate product_code"):
        transform.transform_banking_data(
            products,
            _fx_rates(),
            pd.DataFrame([_transaction("T1")]),
            load_run_id="run-4",
            max_reject_rate=1.0,
        )


def test_write_outputs(tmp_path: Path) -> None:
    result = transform.transform_banking_data(
        _products(),
        _fx_rates(),
        pd.DataFrame([_transaction("T1", amount=100.0)]),
        load_run_id="run-5",
        max_reject_rate=1.0,
    )
    manifest = transform.write_outputs(result, tmp_path)

    assert Path(manifest["fact_csv"]).exists()
    assert Path(manifest["rejected_csv"]).exists()
    metrics = json.loads(Path(manifest["metrics_json"]).read_text(encoding="utf-8"))
    assert metrics["fact_rows"] == 1
    written = pd.read_csv(manifest["fact_csv"])
    assert written.loc[0, "booking_date"] == "2026-11-01"
    assert written.loc[0, "amount_pln"] == 100.0

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import xlspy
from bank_etl import sample_data


def test_build_transactions_is_deterministic() -> None:
    first = sample_data.build_transactions(rows=40, seed=7)
    second = sample_data.build_transactions(rows=40, seed=7)
    assert first.equals(second)
    assert len(first) == 40 + sample_data.ANOMALY_COUNT


def test_build_transactions_contains_expected_anomalies() -> None:
    frame = sample_data.build_transactions(rows=120, seed=7)

    non_null_ids = frame["transaction_id"].dropna()
    assert int(non_null_ids.duplicated().sum()) == 4
    assert int(pd.to_numeric(frame["amount"], errors="coerce").lt(0).sum()) == 2
    assert int(frame["currency"].isin(["JPY", "SEK"]).sum()) == 2
    assert int(frame["channel"].isna().sum()) == 1
    assert int(frame["booking_date"].astype(str).eq("not-a-date").sum()) == 1
    assert int(frame["transaction_id"].isna().sum()) == 1
    assert int(frame["customer_id"].isna().sum()) == 1
    assert int(frame["product_code"].eq("PROD_UNKNOWN").sum()) == 1
    assert int(frame["product_code"].eq("LEGACY_LOAN").sum()) == 1


def test_write_sample_data_round_trips(tmp_path: Path) -> None:
    info = sample_data.write_sample_data(
        tmp_path,
        rows=25,
        seed=3,
        start_date=date(2026, 11, 1),
        days=5,
    )

    assert Path(info["reference_xlsx"]).exists()
    assert Path(info["transactions_csv"]).exists()

    sheets = xlspy.read_dataframe(info["reference_xlsx"], sheet_name=None)
    assert set(sheets) == {"PRODUCTS", "FX_RATES"}
    assert list(sheets["PRODUCTS"].columns) == list(sample_data.PRODUCT_COLUMNS)
    assert list(sheets["FX_RATES"].columns) == list(sample_data.FX_COLUMNS)
    assert len(sheets["PRODUCTS"]) == 9
    assert len(sheets["FX_RATES"]) == 4

    transactions = pd.read_csv(info["transactions_csv"])
    assert len(transactions) == 25 + sample_data.ANOMALY_COUNT
    assert list(transactions.columns) == list(sample_data.SOURCE_COLUMNS)
    assert transactions["booking_date"].min() == "2026-11-01"
    assert info["transaction_rows"] == 25 + sample_data.ANOMALY_COUNT

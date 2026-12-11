from __future__ import annotations

from typing import Any

import pytest
from bank_etl import load
from bank_etl.config import NetezzaSettings


class _FakeConnection:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


def _settings() -> NetezzaSettings:
    return NetezzaSettings(
        host="127.0.0.1",
        port=5480,
        database="JUST_DATA",
        user="admin",
        password="secret",
        schema="PUBLIC",
    )


def _summary() -> dict[str, Any]:
    return {
        "load_run_id": "run-1",
        "fact_rows": 2,
        "volume_pln": 100.0,
        "net_volume_pln": 80.0,
        "fee_revenue_pln": 1.0,
        "interest_revenue_pln": 0.5,
        "dim_product_rows": 9,
        "mart_rows": 4,
    }


def test_verify_load_compares_expected_and_actual(monkeypatch) -> None:
    connection = _FakeConnection()
    monkeypatch.setattr(load, "connect", lambda settings: connection)
    rows = iter(
        [
            (2, 100.0, 80.0, 1.0, 0.5),
            (9,),
            (4,),
        ]
    )
    monkeypatch.setattr(load, "_fetch_one", lambda connection, sql, params=None: next(rows))

    result = load.verify_load(_settings(), _summary())

    assert result["status"] == "ok"
    assert result["actual"]["fact_rows"] == 2
    assert result["actual"]["volume_pln"] == 100.0
    assert connection.closed


def test_verify_load_rejects_mismatch(monkeypatch) -> None:
    connection = _FakeConnection()
    monkeypatch.setattr(load, "connect", lambda settings: connection)
    rows = iter(
        [
            (2, 99.0, 80.0, 1.0, 0.5),
            (9,),
            (4,),
        ]
    )
    monkeypatch.setattr(load, "_fetch_one", lambda connection, sql, params=None: next(rows))

    with pytest.raises(load.LoadError, match="volume_pln"):
        load.verify_load(_settings(), _summary())
    assert connection.closed

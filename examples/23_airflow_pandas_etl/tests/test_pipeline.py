from __future__ import annotations

from datetime import date
from pathlib import Path

from bank_etl import pipeline, sample_data
from bank_etl.config import sanitize_run_id


def test_run_id_sanitisation_is_idempotent() -> None:
    run_id = sanitize_run_id("scheduled__2026-12-01T00:00:00+00:00")
    assert run_id == sanitize_run_id(run_id)
    assert run_id.startswith("scheduled__2026-12-01T00_00_00_00_00")


def test_run_all_dry_run(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ETL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ETL_MAX_REJECT_RATE", "0.05")

    info = sample_data.write_sample_data(
        tmp_path,
        rows=500,
        seed=11,
        start_date=date(2026, 11, 1),
        days=5,
    )

    outcome = pipeline.run_all(
        source_csv=info["transactions_csv"],
        run_id="pytest-run",
        do_load=False,
    )

    metrics = outcome["transform"]["metrics"]
    assert outcome["run_id"] == "pytest-run"
    assert metrics["source_rows"] == 500 + sample_data.ANOMALY_COUNT
    assert metrics["valid_rows"] == 500
    assert metrics["rejected_rows"] == sample_data.ANOMALY_COUNT
    assert metrics["fact_rows"] == 500
    assert metrics["load_run_id"] == "pytest-run"
    assert Path(outcome["transform"]["fact_csv"]).exists()
    assert Path(outcome["transform"]["rejected_csv"]).exists()
    assert outcome["load"] is None
    assert outcome["verify"] is None

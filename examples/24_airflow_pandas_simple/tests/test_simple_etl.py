from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
from simple_etl_lib import extract, transform

EXAMPLE_ROOT = Path(__file__).resolve().parents[1]


def test_extract_and_transform_sample(tmp_path: Path) -> None:
    extracted = extract(EXAMPLE_ROOT / "data" / "sales.csv", tmp_path)
    clean = transform(extracted, tmp_path)

    assert len(pd.read_csv(extracted)) == 12

    frame = pd.read_csv(clean)
    assert len(frame) == 10
    assert frame["sale_id"].is_unique
    assert (frame["quantity"] > 0).all()
    assert (frame["unit_price"] > 0).all()
    assert (frame["amount_pln"] == (frame["quantity"] * frame["unit_price"]).round(2)).all()

    latest_duplicate = frame.loc[frame["sale_id"] == "S001"].iloc[0]
    assert latest_duplicate["amount_pln"] == 43.98


def test_missing_column_fails(tmp_path: Path) -> None:
    source = tmp_path / "broken.csv"
    source.write_text("sale_id,sale_date,product\nS1,2026-11-01,Widget\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing column"):
        extract(source, tmp_path)

#!/usr/bin/env python
"""Run the simple ETL without Airflow; add --load to write to Netezza."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

EXAMPLE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EXAMPLE_ROOT / "dags"))

from simple_etl_lib import extract, load_sales, transform


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--csv",
        type=Path,
        default=EXAMPLE_ROOT / "data" / "sales.csv",
        help="Source CSV (defaults to the bundled sample).",
    )
    parser.add_argument(
        "--load",
        action="store_true",
        help="Replace the Netezza SIMPLE_SALES table with the cleaned rows.",
    )
    args = parser.parse_args()

    work_dir = EXAMPLE_ROOT / "data" / "work"
    extracted = extract(args.csv, work_dir)
    clean = transform(extracted, work_dir)

    print(f"Extracted: {extracted}")
    print(f"Cleaned:   {clean}")
    print(f"Rows in:   {len(pd.read_csv(extracted))}")
    print(f"Rows out:  {len(pd.read_csv(clean))}")

    if args.load:
        try:
            count = load_sales(clean)
        except Exception as exc:  # noqa: BLE001 - CLI should present a clean failure
            print(f"Load failed: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        print(f"Loaded:    {count} rows into SIMPLE_SALES")
    else:
        print("Dry run only; pass --load to write to Netezza.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

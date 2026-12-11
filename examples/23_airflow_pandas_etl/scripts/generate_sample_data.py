#!/usr/bin/env python
"""Generate deterministic XLSX and CSV inputs for the banking ETL example."""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

EXAMPLE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EXAMPLE_ROOT / "dags"))

from bank_etl.sample_data import write_sample_data


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=EXAMPLE_ROOT / "data",
        help="Directory that will contain raw/reference and raw/transactions.",
    )
    parser.add_argument(
        "--rows",
        type=int,
        default=2_400,
        help="Number of valid transactions before anomalies are appended.",
    )
    parser.add_argument("--seed", type=int, default=42, help="Random seed.")
    parser.add_argument(
        "--start-date",
        type=_parse_date,
        default=date(2026, 11, 1),
        help="First booking date (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=30,
        help="Number of days covered by the generated transactions.",
    )
    args = parser.parse_args()

    info = write_sample_data(
        args.output_dir,
        rows=args.rows,
        seed=args.seed,
        start_date=args.start_date,
        days=args.days,
    )
    print("Generated banking ETL sample data")
    for key, value in info.items():
        print(f"  {key}: {value}")
    return 0


def _parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"expected YYYY-MM-DD, got {value!r}"
        ) from exc


if __name__ == "__main__":
    raise SystemExit(main())

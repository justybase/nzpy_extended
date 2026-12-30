"""Benchmark pandas write paths against a Netezza appliance.

Compares ``DataFrame.to_sql`` (row-by-row ``executemany``), the driver's
``to_sql`` wrapper (external-table bulk insert), and ``load_dataframe``.
Requires the ``NZ_DEV_*`` environment variables and creates/drops its own
``NZPY_BENCH_PANDAS_*`` tables.

    python tools/pandas_benchmark.py [--rows 2000] [--iterations 5]
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import time
from typing import Any

import pandas as pd
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    MetaData,
    Numeric,
    String,
    Table,
    create_engine,
)
from sqlalchemy.dialects import registry
from sqlalchemy.engine import URL

import nzpy_extended
import nzpy_extended.sync as nzpy_sync

registry.register(
    "netezza.nzpy_extended",
    "nzpy_extended.sqlalchemy_dialect",
    "NetezzaDialect",
)

TABLES = (
    "NZPY_BENCH_PANDAS_EXEC",
    "NZPY_BENCH_PANDAS_BULK",
    "NZPY_BENCH_PANDAS_DF",
)


def _url() -> URL:
    required = (
        "NZ_DEV_HOST",
        "NZ_DEV_PORT",
        "NZ_DEV_DATABASE",
        "NZ_DEV_USER",
        "NZ_DEV_PASSWORD",
    )
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise SystemExit(f"missing environment variables: {', '.join(missing)}")
    return URL.create(
        "netezza+nzpy_extended",
        username=os.environ["NZ_DEV_USER"],
        password=os.environ["NZ_DEV_PASSWORD"],
        host=os.environ["NZ_DEV_HOST"],
        port=int(os.environ["NZ_DEV_PORT"]),
        database=os.environ["NZ_DEV_DATABASE"],
    )


def _frame(rows: int) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "id": list(range(1, rows + 1)),
            "name": [f"row-{value:08d}" for value in range(rows)],
            "amount": [value * 0.25 for value in range(rows)],
            "flag": [value % 2 == 0 for value in range(rows)],
            "event_ts": pd.date_range("2024-01-01", periods=rows, freq="min"),
        }
    )


def _table(name: str) -> Table:
    return Table(
        name,
        MetaData(),
        Column("id", BigInteger, primary_key=True),
        Column("name", String(100)),
        Column("amount", Numeric(18, 2)),
        Column("flag", Boolean),
        Column("event_ts", DateTime),
    )


def _prepare(engine: Any, frame: pd.DataFrame) -> None:
    with engine.begin() as conn:
        for name in TABLES:
            conn.exec_driver_sql(f'DROP TABLE "{name}" IF EXISTS')
            _table(name).create(conn)
        for name in TABLES:
            conn.exec_driver_sql(f'DELETE FROM "{name}"')


def _clear(engine: Any) -> None:
    with engine.begin() as conn:
        for name in TABLES:
            conn.exec_driver_sql(f'DELETE FROM "{name}"')


def _timeit(label: str, fn: Any, iterations: int) -> dict[str, Any]:
    samples: list[float] = []
    for _ in range(iterations):
        start = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - start) * 1000)
    return {
        "median_ms": round(statistics.median(samples), 3),
        "min_ms": round(min(samples), 3),
        "samples_ms": [round(sample, 3) for sample in samples],
        "label": label,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=2000)
    parser.add_argument("--iterations", type=int, default=5)
    args = parser.parse_args()
    if args.rows < 1 or args.iterations < 1:
        raise SystemExit("--rows and --iterations must be positive")

    engine = create_engine(_url(), pool_pre_ping=True)
    sync_connection = nzpy_sync.connect(
        user=os.environ["NZ_DEV_USER"],
        password=os.environ["NZ_DEV_PASSWORD"],
        host=os.environ["NZ_DEV_HOST"],
        port=int(os.environ["NZ_DEV_PORT"]),
        database=os.environ["NZ_DEV_DATABASE"],
    )
    frame = _frame(args.rows)
    try:
        _prepare(engine, frame)

        def run_executemany() -> None:
            _clear(engine)
            frame.to_sql(
                TABLES[0], engine, if_exists="append", index=False
            )

        def run_bulk_to_sql() -> None:
            _clear(engine)
            nzpy_extended.to_sql(
                frame, TABLES[1], engine, if_exists="append"
            )

        def run_load_dataframe() -> None:
            _clear(engine)
            nzpy_sync.load_dataframe(sync_connection, frame, TABLES[2])

        results = {
            "rows": args.rows,
            "iterations": args.iterations,
            "to_sql_executemany": _timeit(
                "DataFrame.to_sql (executemany)",
                run_executemany,
                args.iterations,
            ),
            "to_sql_bulk": _timeit(
                "nzpy_extended.to_sql (external table)",
                run_bulk_to_sql,
                args.iterations,
            ),
            "load_dataframe": _timeit(
                "nzpy_extended.sync.load_dataframe",
                run_load_dataframe,
                args.iterations,
            ),
        }
        print(json.dumps(results, indent=2))
        print()
        print(f"{'method':42} {'median ms':>12} {'min ms':>12}")
        for key in ("to_sql_executemany", "to_sql_bulk", "load_dataframe"):
            item = results[key]
            print(
                f"{item['label']:42} {item['median_ms']:12.2f} "
                f"{item['min_ms']:12.2f}"
            )
    finally:
        sync_connection.close()
        with engine.begin() as conn:
            for name in TABLES:
                conn.exec_driver_sql(f'DROP TABLE "{name}" IF EXISTS')
        engine.dispose()


if __name__ == "__main__":
    main()

"""Micro-benchmarks for the SQLAlchemy Netezza dialects (sync, ORM, async).

Creates its own NZPY_BENCH table/sequence, measures a handful of operations,
drops the objects, and prints JSON (plus a human-readable table).  Requires
the NZ_DEV_* variables; sizes are intentionally small by default.

    python tools/sqlalchemy_benchmark.py [--rows 200] [--iterations 5]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy import (
    BigInteger,
    Column,
    Integer,
    MetaData,
    Sequence,
    String,
    Table,
    create_engine,
    func,
    inspect,
    select,
    text,
)
from sqlalchemy.dialects import registry
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import Session

registry.register(
    "netezza.nzpy_extended",
    "nzpy_extended.sqlalchemy_dialect",
    "NetezzaDialect",
)
registry.register(
    "netezza.nzpy_extended_async",
    "nzpy_extended.sqlalchemy_dialect",
    "NetezzaAsyncDialect",
)

TABLE = "NZPY_BENCH"
SEQ = "NZPY_BENCH_SEQ"


def _base_url(driver: str) -> str:
    return (
        f"netezza+{driver}://{os.environ['NZ_DEV_USER']}:{os.environ['NZ_DEV_PASSWORD']}"
        f"@{os.environ['NZ_DEV_HOST']}:{os.environ['NZ_DEV_PORT']}"
        f"/{os.environ['NZ_DEV_DATABASE']}"
    )


def _timeit(label: str, fn: Callable[[], Any], iterations: int, results: dict[str, Any]) -> None:
    samples: list[float] = []
    for _ in range(iterations):
        start = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - start) * 1000)
    results[label] = {
        "median_ms": round(statistics.median(samples), 3),
        "min_ms": round(min(samples), 3),
        "samples_ms": [round(s, 3) for s in samples],
    }


async def _atimeit(label: str, coro_fn: Callable[[], Any], iterations: int, results: dict[str, Any]) -> None:
    samples: list[float] = []
    for _ in range(iterations):
        start = time.perf_counter()
        await coro_fn()
        samples.append((time.perf_counter() - start) * 1000)
    results[label] = {
        "median_ms": round(statistics.median(samples), 3),
        "min_ms": round(min(samples), 3),
        "samples_ms": [round(s, 3) for s in samples],
    }


def _setup_sync(engine, rows: int) -> Table:
    metadata = MetaData()
    table = Table(
        TABLE,
        metadata,
        Column("id", BigInteger, Sequence(SEQ), primary_key=True),
        Column("name", String(50), nullable=False),
        netezza_distribute_on=["id"],
    )
    for stmt in (f'DROP TABLE "{TABLE}"', f'DROP SEQUENCE "{SEQ}"'):
        try:
            with engine.begin() as conn:
                conn.exec_driver_sql(stmt)
        except Exception:
            pass
    metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(
            table.insert(),
            [{"name": f"row-{i}"} for i in range(rows)],
        )
    return table


def _teardown_sync(engine) -> None:
    for stmt in (f'DROP TABLE "{TABLE}"', f'DROP SEQUENCE "{SEQ}"'):
        try:
            with engine.begin() as conn:
                conn.exec_driver_sql(stmt)
        except Exception:
            pass


def bench_sync(rows: int, iterations: int, teardown: bool = True) -> dict[str, Any]:
    engine = create_engine(_base_url("nzpy_extended"), pool_pre_ping=True)
    results: dict[str, Any] = {}
    try:
        table = _setup_sync(engine, rows)

        def core_select() -> None:
            with engine.connect() as conn:
                conn.execute(select(func.count()).select_from(table)).scalar_one()

        def core_select_all() -> None:
            with engine.connect() as conn:
                conn.execute(select(table.c.id, table.c.name)).all()

        def orm_query() -> None:
            with Session(engine) as session:
                session.scalars(select(table.c.name)).all()

        def reflection() -> None:
            insp = inspect(engine)
            insp.get_columns(TABLE)
            insp.get_table_options(TABLE)

        def pool_checkout() -> None:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1")).scalar_one()

        _timeit("sync_core_count", core_select, iterations, results)
        _timeit("sync_core_select_all", core_select_all, iterations, results)
        _timeit("sync_orm_select_names", orm_query, iterations, results)
        _timeit("sync_reflection_columns_options", reflection, iterations, results)
        _timeit("sync_pool_checkout_select1", pool_checkout, iterations, results)
        return results
    finally:
        if teardown:
            _teardown_sync(engine)
        engine.dispose()


async def bench_async(rows: int, iterations: int) -> dict[str, Any]:
    engine = create_async_engine(_base_url("nzpy_extended_async"), pool_pre_ping=True)
    results: dict[str, Any] = {}
    try:
        async with engine.begin() as conn:
            await conn.exec_driver_sql("SELECT 1")
        async with engine.connect() as conn:
            count = (
                await conn.execute(text(f'SELECT COUNT(*) FROM "{TABLE}"'))
            ).scalar_one()
        assert count == rows, count

        async def core_count() -> None:
            async with engine.connect() as conn:
                await conn.execute(
                    text(f'SELECT COUNT(*) FROM "{TABLE}"')
                )

        async def core_select_all() -> None:
            async with engine.connect() as conn:
                await conn.execute(
                    text(f'SELECT id, name FROM "{TABLE}"')
                )

        async def reflection() -> None:
            async with engine.connect() as conn:
                await conn.run_sync(
                    lambda sync_conn: inspect(sync_conn).get_columns(TABLE)
                )

        await _atimeit("async_core_count", core_count, iterations, results)
        await _atimeit("async_core_select_all", core_select_all, iterations, results)
        await _atimeit("async_reflection_columns", reflection, iterations, results)
        return results
    finally:
        await engine.dispose()


async def amain(rows: int, iterations: int) -> dict[str, Any]:
    combined = bench_sync(rows, iterations, teardown=False)
    try:
        combined.update(await bench_async(rows, iterations))
        return combined
    finally:
        engine = create_engine(_base_url("nzpy_extended"))
        try:
            _teardown_sync(engine)
        finally:
            engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=200)
    parser.add_argument("--iterations", type=int, default=5)
    parser.add_argument("--json", dest="json_path", default=None)
    args = parser.parse_args()

    report = {
        "rows": args.rows,
        "iterations": args.iterations,
        "results": asyncio.run(amain(args.rows, args.iterations)),
    }
    print(f"{'operation':<38} {'median_ms':>10} {'min_ms':>10}")
    for label, data in report["results"].items():
        print(f"{label:<38} {data['median_ms']:>10} {data['min_ms']:>10}")
    if args.json_path:
        with open(args.json_path, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2)
        print(f"report written to {args.json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

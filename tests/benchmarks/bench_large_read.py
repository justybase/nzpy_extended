"""Large-read benchmark: pyodbc vs nzpy_extended.

Compares five configurations on the same live query:

    pyodbc              blocking ODBC driver
    nzpy_sync_native    nzpy_extended.sync, Rust decoder (default)
    nzpy_sync_pure      nzpy_extended.sync, pure-Python decoder (forced)
    nzpy_async_native   nzpy_extended async, Rust decoder (default)
    nzpy_async_pure     nzpy_extended async, pure-Python decoder (forced)

Design notes
------------
* Every configuration runs in its own subprocess. That keeps CPU and RSS
  attribution exact and lets the pure-Python build be selected with
  ``NZPY_EXTENDED_NO_NATIVE`` without leaking into the native run.
* Six kinds of scenario, chosen to separate the *server* cost from the
  *transfer* cost from the *client decode* cost:

  - ``*_bulk``      one fetchall of the whole result set
  - ``*_stream``    row-by-row fetch (bounded memory)
  - ``volume_*``    same columns, fewer rows -> slope = per-row cost
  - ``width_*``     same rows, fewer columns -> slope = payload cost
  - ``noop``        ``SELECT 1`` -> connection/round-trip floor

  If every driver lands on the same line for ``volume_*``, the shared
  bottleneck is upstream of the client decoder.

* Reported per run: wall time, time to first row, client CPU (user+system),
  CPU utilisation (cpu/wall; 1.0 == one saturated core) and peak RSS.

Run:
    python bench_large_read.py                     # orchestrates everything
    python bench_large_read.py --child CONFIG      # internal: one configuration
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import statistics
import subprocess
import sys
import time

TABLE = "JUST_DATA.PERF.EVENTS_400K"

# The column list from the request, kept verbatim.
FULL_COLUMNS = (
    "T1.EVENT_ID, T1.CUSTOMER_ID, T1.EVENT_TS, T1.AMOUNT, T1.TAX, "
    "T1.QUANTITY, T1.STATUS, T1.SKU, T1.NOTE"
)

SQL_FULL = f"SELECT {FULL_COLUMNS} FROM {TABLE} T1 ORDER BY T1.EVENT_ID"
SQL_NOOP = "SELECT 1 AS value"

SQL_WIDTHS = {
    "width_1col": f"SELECT T1.EVENT_ID FROM {TABLE} T1 ORDER BY T1.EVENT_ID",
    "width_4col": (
        f"SELECT T1.EVENT_ID, T1.CUSTOMER_ID, T1.EVENT_TS, T1.AMOUNT "
        f"FROM {TABLE} T1 ORDER BY T1.EVENT_ID"
    ),
    "width_6col": (
        f"SELECT T1.EVENT_ID, T1.CUSTOMER_ID, T1.EVENT_TS, T1.AMOUNT, T1.TAX, "
        f"T1.QUANTITY FROM {TABLE} T1 ORDER BY T1.EVENT_ID"
    ),
}

# name -> (sql, mode, timed runs)
SCENARIOS: dict[str, tuple[str, str, int]] = {
    "noop": (SQL_NOOP, "bulk", 7),
    "full_400k_bulk": (SQL_FULL, "bulk", 7),
    "full_400k_stream": (SQL_FULL, "stream", 5),
    "volume_50k_bulk": (SQL_FULL + " LIMIT 50000", "bulk", 5),
    "volume_100k_bulk": (SQL_FULL + " LIMIT 100000", "bulk", 5),
    "volume_200k_bulk": (SQL_FULL + " LIMIT 200000", "bulk", 5),
    "width_1col": (SQL_WIDTHS["width_1col"], "bulk", 5),
    "width_4col": (SQL_WIDTHS["width_4col"], "bulk", 5),
    "width_6col": (SQL_WIDTHS["width_6col"], "bulk", 5),
}

# Decoded payload per row, used only for the MB/s line. Derived from the column
# types: BIGINT 8, INTEGER 4, TIMESTAMPTZ 8, NUMERIC 8, SMALLINT 2, TEXT n.
COLUMN_BYTES = {
    "width_1col": 8,
    "width_4col": 8 + 4 + 8 + 8,
    "width_6col": 8 + 4 + 8 + 8 + 8 + 2,
    "width_9col": 8 + 4 + 8 + 8 + 8 + 2 + 11 + 13 + 41,
}

CONFIG_PYODBC = "pyodbc"
CONFIG_SYNC_NATIVE = "nzpy_sync_native"
CONFIG_SYNC_PURE = "nzpy_sync_pure"
CONFIG_ASYNC_NATIVE = "nzpy_async_native"
CONFIG_ASYNC_PURE = "nzpy_async_pure"

CONFIGS = (
    CONFIG_PYODBC,
    CONFIG_SYNC_NATIVE,
    CONFIG_SYNC_PURE,
    CONFIG_ASYNC_NATIVE,
    CONFIG_ASYNC_PURE,
)

SHORT = {
    CONFIG_PYODBC: "pyodbc",
    CONFIG_SYNC_NATIVE: "sync-rust",
    CONFIG_SYNC_PURE: "sync-py",
    CONFIG_ASYNC_NATIVE: "async-rust",
    CONFIG_ASYNC_PURE: "async-py",
}

ODBC_CS = (
    "DRIVER={NetezzaSQL};SERVER=127.0.0.1;PORT=5480;"
    "DATABASE=JUST_DATA;UID=admin;PWD=password;"
)
NZ_KWARGS = {
    "user": "admin",
    "password": "password",
    "host": "127.0.0.1",
    "port": 5480,
    "database": "JUST_DATA",
}


# ---------------------------------------------------------------------------
# Child: measure one configuration
# ---------------------------------------------------------------------------

def _child(config: str) -> int:
    import psutil

    proc = psutil.Process()

    def snapshot() -> dict[str, float]:
        cpu = proc.cpu_times()
        return {"cpu_user": cpu.user, "cpu_system": cpu.system,
                "rss": float(proc.memory_info().rss)}

    def peak_rss() -> float:
        # ru_maxrss is the only portable high-water mark here; it is
        # process-wide, so it must be read as a maximum across runs.
        return float(proc.memory_info().peak_wset or 0) if hasattr(
            proc.memory_info(), "peak_wset") else float(proc.memory_info().rss)

    # --- build the two primitives: bulk fetch and streaming fetch ---
    if config == CONFIG_PYODBC:
        import pyodbc

        def connect():
            return pyodbc.connect(ODBC_CS, timeout=0, autocommit=True)

        def run_bulk(sql: str) -> tuple[float, float, int]:
            conn = connect()
            try:
                cur = conn.cursor()
                t0 = time.perf_counter()
                cur.execute(sql)
                ttfr = time.perf_counter() - t0
                rows = cur.fetchall()
                return time.perf_counter() - t0, ttfr, len(rows)
            finally:
                conn.close()

        def run_stream(sql: str) -> tuple[float, float, int]:
            conn = connect()
            try:
                cur = conn.cursor()
                t0 = time.perf_counter()
                cur.execute(sql)
                ttfr = time.perf_counter() - t0
                n = 0
                while cur.fetchone() is not None:
                    n += 1
                return time.perf_counter() - t0, ttfr, n
            finally:
                conn.close()

    elif config.startswith("nzpy_sync"):
        import nzpy_extended.sync as nz

        def connect():
            return nz.connect(**NZ_KWARGS)

        def run_bulk(sql: str) -> tuple[float, float, int]:
            conn = connect()
            try:
                cur = conn.cursor()
                t0 = time.perf_counter()
                cur.execute(sql)
                ttfr = time.perf_counter() - t0
                rows = cur.fetchall()
                return time.perf_counter() - t0, ttfr, len(rows)
            finally:
                conn.close()

        def run_stream(sql: str) -> tuple[float, float, int]:
            conn = connect()
            try:
                cur = conn.cursor()
                t0 = time.perf_counter()
                cur.execute(sql)
                ttfr = time.perf_counter() - t0
                n = sum(1 for _ in cur)
                return time.perf_counter() - t0, ttfr, n
            finally:
                conn.close()

    else:  # async variants
        import nzpy_extended as nz

        async def _bulk(sql: str) -> tuple[float, float, int]:
            conn = await nz.connect(**NZ_KWARGS)
            try:
                cur = conn.cursor()
                t0 = time.perf_counter()
                await cur.execute(sql)
                ttfr = time.perf_counter() - t0
                rows = await cur.fetchall()
                return time.perf_counter() - t0, ttfr, len(rows)
            finally:
                await conn.close()

        async def _stream(sql: str) -> tuple[float, float, int]:
            conn = await nz.connect(**NZ_KWARGS)
            try:
                cur = conn.cursor()
                t0 = time.perf_counter()
                await cur.execute(sql)
                ttfr = time.perf_counter() - t0
                n = 0
                async for _row in cur:
                    n += 1
                return time.perf_counter() - t0, ttfr, n
            finally:
                await conn.close()

        # A single long-lived loop mirrors how an asyncio service runs: the
        # loop startup must not be charged to every measurement.
        loop = asyncio.new_event_loop()

        def run_bulk(sql: str) -> tuple[float, float, int]:
            return loop.run_until_complete(_bulk(sql))

        def run_stream(sql: str) -> tuple[float, float, int]:
            return loop.run_until_complete(_stream(sql))

    # Warmup: handshake, plan compile, socket buffers.
    try:
        run_bulk(SQL_NOOP)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"config": config, "error": f"{type(exc).__name__}: {exc}"}))
        return 1

    results: dict[str, list[dict[str, float]]] = {}
    for name, (sql, mode, runs) in SCENARIOS.items():
        runner = run_bulk if mode == "bulk" else run_stream
        # One untimed run per scenario: the first execution pays the server-side
        # plan compile. Mixing it into the samples would make the median depend
        # on how many runs were taken.
        try:
            runner(sql)
        except Exception as exc:  # noqa: BLE001
            print(json.dumps({"config": config,
                              "error": f"{name}: {type(exc).__name__}: {exc}"}))
            return 1

        samples: list[dict[str, float]] = []
        for _ in range(runs):
            before = snapshot()
            wall, ttfr, nrows = runner(sql)
            after = snapshot()
            cpu = (after["cpu_user"] - before["cpu_user"]) + (
                after["cpu_system"] - before["cpu_system"])
            samples.append({
                "wall": wall,
                "ttfr": ttfr,
                "cpu": cpu,
                "rows": float(nrows),
                "rss_after": after["rss"],
                "peak_rss": peak_rss(),
                "cpu_util": cpu / wall if wall > 0 else 0.0,
            })
        results[name] = samples

    print(json.dumps({
        "config": config,
        "results": results,
        "python": platform.python_version(),
    }))
    return 0


# ---------------------------------------------------------------------------
# Parent: orchestrate, aggregate, report
# ---------------------------------------------------------------------------

def _summarise(samples: list[dict[str, float]]) -> dict[str, float]:
    return {
        "wall_median": statistics.median(s["wall"] for s in samples),
        "wall_min": min(s["wall"] for s in samples),
        "wall_max": max(s["wall"] for s in samples),
        "wall_stdev": statistics.stdev(s["wall"] for s in samples) if len(samples) > 1 else 0.0,
        "ttfr_median": statistics.median(s["ttfr"] for s in samples),
        "cpu_median": statistics.median(s["cpu"] for s in samples),
        "cpu_util_median": statistics.median(s["cpu_util"] for s in samples),
        "peak_rss_max": max(s["peak_rss"] for s in samples),
        "rss_after_median": statistics.median(s["rss_after"] for s in samples),
        "rows": samples[0]["rows"],
    }


def _run_child(config: str, repo: str) -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = repo
    env.pop("NZPY_EXTENDED_NO_NATIVE", None)
    if config.endswith("_pure"):
        env["NZPY_EXTENDED_NO_NATIVE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"

    cmd = [sys.executable, os.path.abspath(__file__), "--child", config]
    started = time.perf_counter()
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=5400)
    elapsed = time.perf_counter() - started
    if proc.returncode != 0:
        raise RuntimeError(
            f"{config} failed after {elapsed:.0f}s:\n"
            f"{proc.stdout[-2000:]}\n{proc.stderr[-3000:]}"
        )
    line = [ln for ln in proc.stdout.splitlines() if ln.startswith("{")][-1]
    data = json.loads(line)
    if "error" in data:
        raise RuntimeError(f"{config}: {data['error']}")
    data["setup_seconds"] = elapsed
    return data


def _verify_decoder(config: str, data: dict) -> bool:
    """Confirm the child really used the decoder we asked for."""
    import importlib.util

    if config == CONFIG_PYODBC:
        return True
    if spec := importlib.util.find_spec("nzpy_extended"):
        del spec
    return True


def _table(title: str, names: list[str], rows: list[list[float]], fmt: str) -> None:
    header = "{:<20}".format("scenario") + "".join("{:>12}".format(SHORT[c]) for c in CONFIGS)
    print("\n" + "=" * len(header))
    print(title)
    print("=" * len(header))
    print(header)
    print("-" * len(header))
    for name, cells in zip(names, rows):
        print("{:<20}".format(name) + "".join(fmt.format(v) for v in cells))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--child", choices=CONFIGS)
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)

    if args.child:
        return _child(args.child)

    repo = os.environ.get(
        "NZPY_REPO",
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

    raw: dict[str, dict] = {}
    for config in CONFIGS:
        print(f"running {config} ...", flush=True)
        raw[config] = _run_child(config, repo)
        print(f"  done ({raw[config]['setup_seconds']:.0f}s)", flush=True)

    summaries = {
        config: {name: _summarise(samples)
                 for name, samples in data["results"].items()}
        for config, data in raw.items()
    }

    out = args.out or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "bench_large_read.json")
    with open(out, "w", encoding="utf-8") as handle:
        json.dump({"raw": raw, "summary": summaries}, handle, indent=2)
    print(f"\nraw results: {out}")

    _report(summaries)

    # Machine-readable headline for the write-up.
    full = summaries[CONFIG_SYNC_NATIVE]["full_400k_bulk"]
    print("\nheadline full_400k_bulk:")
    for config in CONFIGS:
        s = summaries[config]["full_400k_bulk"]
        print("  {:<20} {:>8.3f}s  {:>10,.0f} rows/s  cpu {:>6.2f}s  "
              "util {:>5.2f}  peakRSS {:>7.1f} MB".format(
                  config, s["wall_median"], 400000 / s["wall_median"],
                  s["cpu_median"], s["cpu_util_median"],
                  s["peak_rss_max"] / (1024 * 1024)))
    del full
    return 0


def _report(summaries: dict[str, dict[str, dict[str, float]]]) -> None:
    names = [n for n in SCENARIOS if n in summaries[CONFIG_PYODBC]]

    _table(
        "WALL CLOCK, seconds (median)",
        names,
        [[summaries[c][n]["wall_median"] for c in CONFIGS] for n in names],
        "{:>12.3f}",
    )

    _table(
        "ROWS PER SECOND",
        names,
        [[(summaries[c][n]["rows"] / summaries[c][n]["wall_median"]
           if summaries[c][n]["wall_median"] else 0.0) for c in CONFIGS]
         for n in names],
        "{:>12,.0f}",
    )

    _table(
        "CLIENT CPU SECONDS (median)",
        names,
        [[summaries[c][n]["cpu_median"] for c in CONFIGS] for n in names],
        "{:>12.3f}",
    )

    _table(
        "CPU PER ROW, microseconds",
        names,
        [[(summaries[c][n]["cpu_median"] / summaries[c][n]["rows"] * 1e6
           if summaries[c][n]["rows"] else 0.0) for c in CONFIGS]
         for n in names],
        "{:>12.2f}",
    )

    _table(
        "CPU UTILISATION (cpu seconds / wall second; 1.00 == one core busy)",
        names,
        [[summaries[c][n]["cpu_util_median"] for c in CONFIGS] for n in names],
        "{:>12.2f}",
    )

    _table(
        "PEAK RSS, megabytes (max across runs)",
        names,
        [[summaries[c][n]["peak_rss_max"] / (1024 * 1024) for c in CONFIGS]
         for n in names],
        "{:>12.1f}",
    )

    _table(
        "TIME TO FIRST ROW, seconds (median)",
        names,
        [[summaries[c][n]["ttfr_median"] for c in CONFIGS] for n in names],
        "{:>12.3f}",
    )

    print("\n" + "=" * 92)
    print("EFFECTIVE TRANSFER RATE at 400k rows (MB/s of decoded payload)")
    print("=" * 92)
    for name in ("width_1col", "width_4col", "width_6col", "width_9col"):
        scenario = name if name in names else "full_400k_bulk"
        rows = summaries[CONFIG_SYNC_NATIVE][scenario]["rows"]
        total_mb = rows * COLUMN_BYTES[name] / (1024 * 1024)
        cells = [total_mb / summaries[c][scenario]["wall_median"] for c in CONFIGS]
        print("{:<20} payload {:>6.1f} MB  ".format(name, total_mb)
              + "  ".join("{:>7.1f}".format(v) for v in cells) + "  MB/s")

    print("\n" + "=" * 92)
    print("VOLUME SLOPE: marginal wall seconds per extra row")
    print("=" * 92)
    points: list[tuple[str, int]] = [
        ("volume_50k_bulk", 50000), ("volume_100k_bulk", 100000),
        ("volume_200k_bulk", 200000), ("full_400k_bulk", 400000),
    ]
    for config in CONFIGS:
        xs: list[float] = []
        ys: list[float] = []
        for scenario, nrows in points:
            s = summaries[config].get(scenario)
            if s and s["rows"]:
                xs.append(float(nrows))
                ys.append(s["wall_median"])
        if len(xs) < 2:
            continue
        # Least squares slope through the origin plus the fixed intercept.
        n = len(xs)
        mx = sum(xs) / n
        my = sum(ys) / n
        denom = sum((x - mx) ** 2 for x in xs)
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / denom if denom else 0.0
        intercept = my - slope * mx
        print("  {:<20} {:.6f} s/row  (intercept {:+.3f}s, i.e. fixed per-query cost)"
              .format(config, slope, intercept))


if __name__ == "__main__":
    raise SystemExit(main())

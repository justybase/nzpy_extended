"""Is the client the bottleneck, or the wire?

Two probes, both on the same 400 000 rows:

1. Same bytes, different cell count.
   ``packed`` returns one VARCHAR per row that concatenates the same values the
   nine-column query returns. Identical payload, one Python object instead of
   nine. If ``packed`` is much faster, per-cell Python work dominates and the
   socket is not the limit.

2. Concurrency scaling.
   Run N independent connections in threads. If throughput grows with N, the
   single connection was bottlenecked by the client, not the server or the
   relay. Decoding in CPython holds the GIL, so the expected result for the
   one-thread-per-connection case is little or no gain; processes are the way
   out.

Run:  python bench_network_or_cpu.py [--config nzpy_native|pyodbc]
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time

TABLE = "JUST_DATA.PERF.EVENTS_400K"
ROWS = 400_000

SQL_NINE = (
    "SELECT T1.EVENT_ID, T1.CUSTOMER_ID, T1.EVENT_TS, T1.AMOUNT, T1.TAX, "
    f"T1.QUANTITY, T1.STATUS, T1.SKU, T1.NOTE FROM {TABLE} T1 ORDER BY T1.EVENT_ID"
)

# One VARCHAR cell per row carrying the same information.
SQL_PACKED = (
    "SELECT T1.EVENT_ID::VARCHAR(20) || '|' || T1.CUSTOMER_ID::VARCHAR(12) || '|' || "
    "CAST(T1.EVENT_TS AS VARCHAR(40)) || '|' || T1.AMOUNT::VARCHAR(24) || '|' || "
    "T1.TAX::VARCHAR(24) || '|' || T1.QUANTITY::VARCHAR(12) || '|' || "
    "T1.STATUS || '|' || T1.SKU || '|' || T1.NOTE AS VALUE "
    f"FROM {TABLE} T1 ORDER BY T1.EVENT_ID"
)

# Only the integer column: cheapest decode that still moves 3.2 MB of data.
SQL_INT_ONLY = f"SELECT T1.EVENT_ID FROM {TABLE} T1 ORDER BY T1.EVENT_ID"

ODBC_CS = (
    "DRIVER={NetezzaSQL};SERVER=127.0.0.1;PORT=5480;"
    "DATABASE=JUST_DATA;UID=admin;PWD=password;"
)
NZ_KWARGS = dict(user="admin", password="password", host="127.0.0.1",
                 port=5480, database="JUST_DATA")


def _run_child(config: str, probe: str) -> int:
    import psutil

    proc = psutil.Process()

    def cpu_now() -> float:
        t = proc.cpu_times()
        return t.user + t.system

    def timeit(sql: str, runs: int = 5) -> dict:
        if config == "pyodbc":
            import pyodbc

            def go() -> int:
                conn = pyodbc.connect(ODBC_CS, timeout=0, autocommit=True)
                try:
                    cur = conn.cursor()
                    cur.execute(sql)
                    return len(cur.fetchall())
                finally:
                    conn.close()
        else:
            import nzpy_extended.sync as nz

            def go() -> int:
                conn = nz.connect(**NZ_KWARGS)
                try:
                    cur = conn.cursor()
                    cur.execute(sql)
                    return len(cur.fetchall())
                finally:
                    conn.close()

        go()  # warmup
        walls: list[float] = []
        cpus: list[float] = []
        for _ in range(runs):
            c0 = cpu_now()
            t0 = time.perf_counter()
            n = go()
            wall = time.perf_counter() - t0
            cpu = cpu_now() - c0
            walls.append(wall)
            cpus.append(cpu)
        return {
            "rows": n,
            "wall": statistics.median(walls),
            "wall_min": min(walls),
            "cpu": statistics.median(cpus),
            "samples": [round(w, 3) for w in walls],
        }

    if probe == "cells":
        payload = {
            "nine_columns": timeit(SQL_NINE),
            "packed_one_column": timeit(SQL_PACKED),
            "int_only": timeit(SQL_INT_ONLY),
        }
    else:  # concurrency
        import threading

        def worker(barrier: threading.Barrier, out: list[float]) -> None:
            if config == "pyodbc":
                import pyodbc

                def go() -> None:
                    conn = pyodbc.connect(ODBC_CS, timeout=0, autocommit=True)
                    try:
                        cur = conn.cursor()
                        cur.execute(SQL_NINE)
                        cur.fetchall()
                    finally:
                        conn.close()
            else:
                import nzpy_extended.sync as nz

                def go() -> None:
                    conn = nz.connect(**NZ_KWARGS)
                    try:
                        cur = conn.cursor()
                        cur.execute(SQL_NINE)
                        cur.fetchall()
                    finally:
                        conn.close()

            go()  # warmup outside the barrier
            barrier.wait()
            t0 = time.perf_counter()
            go()
            out.append(time.perf_counter() - t0)

        scaling = {}
        for nthreads in (1, 2, 4):
            out: list[float] = []
            barrier = threading.Barrier(nthreads)
            threads = [threading.Thread(target=worker, args=(barrier, out))
                       for _ in range(nthreads)]
            c0 = cpu_now()
            t0 = time.perf_counter()
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            wall = time.perf_counter() - t0
            cpu = cpu_now() - c0
            per_conn = statistics.median(out)
            scaling[str(nthreads)] = {
                "wall": round(wall, 3),
                "cpu": round(cpu, 3),
                "cpu_util": round(cpu / wall, 2),
                "rows_per_s": round(ROWS * nthreads / wall),
                "median_connection_wall": round(per_conn, 3),
            }
        payload = {"scaling_threads": scaling}

    print(json.dumps({"config": config, "probe": probe, "data": payload}))
    return 0


def _child_invocation(config: str, probe: str, repo: str) -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = repo
    env.pop("NZPY_EXTENDED_NO_NATIVE", None)
    if config.endswith("_pure"):
        env["NZPY_EXTENDED_NO_NATIVE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    cmd = [sys.executable, os.path.abspath(__file__), "--child", config, "--probe", probe]
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=3600)
    if proc.returncode != 0:
        raise RuntimeError(f"{config}/{probe}:\n{proc.stdout[-1500:]}\n{proc.stderr[-3000:]}")
    line = [ln for ln in proc.stdout.splitlines() if ln.startswith("{")][-1]
    return json.loads(line)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--child", choices=("pyodbc", "nzpy_native", "nzpy_pure"))
    ap.add_argument("--probe", choices=("cells", "concurrency"))
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    if args.child:
        return _run_child(args.child, args.probe)

    repo = os.environ.get(
        "NZPY_REPO",
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    out: dict[str, dict] = {}
    for config in ("pyodbc", "nzpy_native", "nzpy_pure"):
        for probe in ("cells", "concurrency"):
            print(f"  {config:<12} {probe} ...", flush=True)
            out[f"{config}/{probe}"] = _child_invocation(config, probe, repo)

    path = args.out or os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "bench_network_or_cpu.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print(f"\nwrote {path}")

    # ---- report: cells ----
    print("\n" + "=" * 78)
    print("SAME PAYLOAD, DIFFERENT CELL COUNT (400 000 rows)")
    print("=" * 78)
    print("{:<20} {:>10} {:>10} {:>10} {:>10} {:>12}".format(
        "driver", "9 cols", "packed", "int only", "cpu(9col)", "packed/9col"))
    for config in ("pyodbc", "nzpy_native", "nzpy_pure"):
        d = out[f"{config}/cells"]["data"]
        nine = d["nine_columns"]["wall"]
        packed = d["packed_one_column"]["wall"]
        int_only = d["int_only"]["wall"]
        print("{:<20} {:>10.3f} {:>10.3f} {:>10.3f} {:>10.3f} {:>11.2f}x".format(
            config, nine, packed, int_only, d["nine_columns"]["cpu"], nine / packed))

    print("\n" + "=" * 78)
    print("THREAD SCALING (one connection per thread, same query)")
    print("=" * 78)
    for config in ("pyodbc", "nzpy_native", "nzpy_pure"):
        d = out[f"{config}/concurrency"]["data"]["scaling_threads"]
        print(f"\n{config}:")
        print("  {:<8} {:>8} {:>8} {:>8} {:>12} {:>10}".format(
            "threads", "wall s", "cpu s", "cpu util", "rows/s", "1-conn wall"))
        for nthreads, row in d.items():
            print("  {:<8} {:>8.2f} {:>8.2f} {:>8.2f} {:>12,} {:>10.2f}".format(
                nthreads, row["wall"], row["cpu"], row["cpu_util"],
                row["rows_per_s"], row["median_connection_wall"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

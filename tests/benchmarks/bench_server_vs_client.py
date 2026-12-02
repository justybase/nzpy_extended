"""How much of the wall time is the appliance itself?

Three measurements on PERF.EVENTS_400K:

  server_scan_sort   the exact query wrapped in an aggregate, so the server
                     does the full scan and the ORDER BY but returns one row
  server_scan_only   the same aggregate without ORDER BY
  client_full_nine   the real query, 400k rows, decoded by the client

server_* is the appliance's own work. The difference between client_full_nine
and server_scan_sort is what the client and the wire add.
"""

from __future__ import annotations

import os
import statistics
import subprocess
import sys
import time

TABLE = "JUST_DATA.PERF.EVENTS_400K"
FULL = (
    "EVENT_ID, CUSTOMER_ID, EVENT_TS, AMOUNT, TAX, "
    "QUANTITY, STATUS, SKU, NOTE"
)

SQL_SERVER_SORT = (
    "SELECT COUNT(*), SUM(EVENT_ID) FROM ("
    f"SELECT {FULL} FROM {TABLE} ORDER BY EVENT_ID) x"
)
SQL_SERVER_NOSORT = (
    "SELECT COUNT(*), SUM(EVENT_ID) FROM ("
    f"SELECT {FULL} FROM {TABLE}) x"
)
SQL_CLIENT_FULL = f"SELECT {FULL} FROM {TABLE} T1 ORDER BY T1.EVENT_ID"

ODBC_CS = (
    "DRIVER={NetezzaSQL};SERVER=127.0.0.1;PORT=5480;"
    "DATABASE=JUST_DATA;UID=admin;PWD=password;"
)
NZ_KWARGS = dict(user="admin", password="password", host="127.0.0.1",
                 port=5480, database="JUST_DATA")


def _child(config: str) -> int:
    import json

    if config == "pyodbc":
        import pyodbc

        def run(sql: str, bulk: bool) -> tuple[float, int]:
            conn = pyodbc.connect(ODBC_CS, timeout=0, autocommit=True)
            try:
                cur = conn.cursor()
                t0 = time.perf_counter()
                cur.execute(sql)
                rows = cur.fetchall() if bulk else [cur.fetchone()]
                return time.perf_counter() - t0, len(rows)
            finally:
                conn.close()
    else:
        import nzpy_extended.sync as nz

        def run(sql: str, bulk: bool) -> tuple[float, int]:
            conn = nz.connect(**NZ_KWARGS)
            try:
                cur = conn.cursor()
                t0 = time.perf_counter()
                cur.execute(sql)
                rows = cur.fetchall() if bulk else [cur.fetchone()]
                return time.perf_counter() - t0, len(rows)
            finally:
                conn.close()

    def timed(sql: str, bulk: bool, runs: int = 5) -> dict:
        run(sql, bulk)  # warmup / plan cache
        walls = []
        for _ in range(runs):
            wall, n = run(sql, bulk)
            walls.append(wall)
        return {"wall": statistics.median(walls),
                "wall_min": min(walls),
                "samples": [round(w, 3) for w in walls],
                "rows": n}

    data = {
        "server_scan_sort": timed(SQL_SERVER_SORT, bulk=False),
        "server_scan_only": timed(SQL_SERVER_NOSORT, bulk=False),
        "client_full_nine": timed(SQL_CLIENT_FULL, bulk=True),
    }
    print(json.dumps({"config": config, "data": data}))
    return 0


def _call(config: str, repo: str) -> dict:
    import json

    env = os.environ.copy()
    env["PYTHONPATH"] = repo
    env.pop("NZPY_EXTENDED_NO_NATIVE", None)
    if config.endswith("_pure"):
        env["NZPY_EXTENDED_NO_NATIVE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, os.path.abspath(__file__), "--child", config],
        capture_output=True, text=True, env=env, timeout=3600)
    if proc.returncode != 0:
        raise RuntimeError(f"{config}:\n{proc.stdout[-1500:]}\n{proc.stderr[-2500:]}")
    return json.loads([ln for ln in proc.stdout.splitlines() if ln.startswith("{")][-1])


def main() -> int:
    if "--child" in sys.argv:
        return _child(sys.argv[sys.argv.index("--child") + 1])

    repo = os.environ.get(
        "NZPY_REPO",
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    results = {}
    for config in ("pyodbc", "nzpy_native", "nzpy_pure"):
        print(f"  {config} ...", flush=True)
        results[config] = _call(config, repo)["data"]

    srv = results["pyodbc"]["server_scan_sort"]["wall"]
    srv_nosort = results["pyodbc"]["server_scan_only"]["wall"]

    print("\n" + "=" * 78)
    print("APPLIANCE VS CLIENT (400 000 rows, 9 columns)")
    print("=" * 78)
    print("  server: full scan + ORDER BY, 1 row returned   {:>7.3f} s".format(srv))
    print("  server: full scan, no ORDER BY, 1 row returned {:>7.3f} s".format(srv_nosort))
    print("  server: ORDER BY cost                          {:>7.3f} s".format(srv - srv_nosort))
    print()
    print("  {:<14} {:>10} {:>10} {:>10} {:>10}".format(
        "client", "total s", "server s", "client s", "client %"))
    for config in ("pyodbc", "nzpy_native", "nzpy_pure"):
        total = results[config]["client_full_nine"]["wall"]
        client_part = total - srv
        print("  {:<14} {:>10.3f} {:>10.3f} {:>10.3f} {:>9.0f}%".format(
            config, total, srv, client_part, 100 * client_part / total))

    print("\n  Raw per configuration:")
    for config in ("pyodbc", "nzpy_native", "nzpy_pure"):
        d = results[config]
        print("   ", config,
              "| server_sort", d["server_scan_sort"]["samples"],
              "| server_nosort", d["server_scan_only"]["samples"],
              "| client_full", d["client_full_nine"]["samples"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

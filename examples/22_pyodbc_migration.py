"""Side-by-side pyodbc -> nzpy_extended migration example.

Runs the same queries through both drivers (when pyodbc and the Netezza ODBC
driver are available) and prints what changes. The point is to show that the
call site is nearly identical while the returned values are better.

Run:

    python examples/22_pyodbc_migration.py

The pyodbc half is skipped automatically when pyodbc or the ODBC driver is
missing; the nzpy_extended half always runs if the NZ_DEV_* variables are set.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, ".")

import nzpy_extended.sync as nzpy


def nzpy_kwargs() -> dict[str, object]:
    return {
        "user": os.environ.get("NZ_DEV_USER", "admin"),
        "password": os.environ.get("NZ_DEV_PASSWORD", "password"),
        "host": os.environ.get("NZ_DEV_HOST", "127.0.0.1"),
        "port": int(os.environ.get("NZ_DEV_PORT", "5480")),
        "database": os.environ.get("NZ_DEV_DATABASE") or os.environ.get("NZ_DEV_DB", "JUST_DATA"),
    }


QUERIES = [
    ("BIGINT at the 32-bit boundary", "SELECT 2147483648::BIGINT"),
    ("BIGINT max", "SELECT 9223372036854775807::BIGINT"),
    ("DATE", "SELECT '2024-12-12'::DATE"),
    ("TIME", "SELECT '12:15:17'::TIME"),
    ("INTERVAL", "SELECT '5 hours 41 minutes 15 sec'::INTERVAL"),
    ("BYTEA", "SELECT BYTEA 'abc'"),
    ("NUMERIC (exact)", "SELECT 123.456::NUMERIC(10,3)"),
]


def run_nzpy() -> None:
    print("=" * 78)
    print("nzpy_extended.sync")
    print("=" * 78)
    conn = nzpy.connect(**nzpy_kwargs())
    try:
        cur = conn.cursor()
        for label, sql in QUERIES:
            try:
                cur.execute(sql)
                value = cur.fetchone()[0]
                print(f"  {label:<32} -> {value!r} ({type(value).__name__})")
            except Exception as exc:  # noqa: BLE001
                print(f"  {label:<32} -> {type(exc).__name__}: {exc}")
    finally:
        conn.close()


def run_pyodbc() -> None:
    try:
        import pyodbc
    except ImportError:
        print("\npyodbc is not installed; skipping the comparison half.")
        return

    cfg = nzpy_kwargs()
    conn_str = (
        "DRIVER={NetezzaSQL};"
        f"SERVER={cfg['host']};PORT={cfg['port']};DATABASE={cfg['database']};"
        f"UID={cfg['user']};PWD={cfg['password']};"
    )

    print()
    print("=" * 78)
    print("pyodbc (NetezzaSQL ODBC)")
    print("=" * 78)
    try:
        conn = pyodbc.connect(conn_str, timeout=10, autocommit=True)
    except Exception as exc:  # noqa: BLE001
        print(f"  Could not connect through ODBC: {type(exc).__name__}: {exc}")
        return

    try:
        cur = conn.cursor()
        for label, sql in QUERIES:
            try:
                cur.execute(sql)
                value = cur.fetchone()[0]
                print(f"  {label:<32} -> {value!r} ({type(value).__name__})")
            except Exception as exc:  # noqa: BLE001
                print(f"  {label:<32} -> {type(exc).__name__}: {exc}")
    finally:
        conn.close()


def show_transaction_and_metadata() -> None:
    print()
    print("=" * 78)
    print("The two behavioural changes to remember")
    print("=" * 78)
    conn = nzpy.connect(**nzpy_kwargs())
    try:
        print(f"  autocommit default      : {conn.autocommit}  (pyodbc: False)")

        cur = conn.cursor()
        cur.execute("SELECT 1::INTEGER AS id, 'abc'::VARCHAR(5) AS name")
        cur.fetchall()
        print(f"  rowcount after SELECT   : {cur.rowcount}  (pyodbc: number of rows)")
        print(f"  row type                : list  (pyodbc: pyodbc.Row)")
        type_map = {c["ColumnName"]: c["DataType"] for c in cur.get_schema_table()}
        print(f"  get_schema_table types  : {type_map}")
        print("  description type field  : OID, e.g. 23 (pyodbc: <class 'int'>)")
    finally:
        conn.close()


def main() -> None:
    run_nzpy()
    run_pyodbc()
    show_transaction_and_metadata()


if __name__ == "__main__":
    main()

"""SQLAlchemy dialect Phase 0 probes against a live Netezza appliance.

The script creates its own schema (default ``SQLA_PROBE``), runs every probe
SQLAlchemy support depends on, prints a readable report, and drops the schema
unless ``--keep`` is passed.

Run it with the same ``NZ_DEV_*`` variables the integration tests use::

    python tools/sqlalchemy_probe.py
    python tools/sqlalchemy_probe.py --schema SQLA_PROBE --keep
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import nzpy_extended.sync as nzpy


def _connect() -> nzpy.SyncConnection:
    return nzpy.connect(
        user=os.environ["NZ_DEV_USER"],
        password=os.environ["NZ_DEV_PASSWORD"],
        host=os.environ["NZ_DEV_HOST"],
        port=int(os.environ["NZ_DEV_PORT"]),
        database=os.environ.get("NZ_DEV_DATABASE") or os.environ["NZ_DEV_DB"],
        connect_timeout=15,
    )


class Probe:
    def __init__(self, conn: nzpy.SyncConnection) -> None:
        self.conn = conn
        self.results: dict[str, Any] = {}

    def execute(self, sql: str, args: Any = None) -> tuple[list[tuple[Any, ...]], Any]:
        cur = self.conn.cursor()
        try:
            cur.execute(sql, args)
            rows = cur.fetchall()
            return rows, cur.description
        finally:
            cur.close()

    def record(self, name: str, value: Any) -> None:
        self.results[name] = value
        print(f"{name} = {value!r}")


def _server_info(probe: Probe) -> None:
    rows, _ = probe.execute("SELECT version()")
    probe.record("server_version", rows[0][0])


CANDIDATE_TYPES: dict[str, str] = {
    "C_BOOLEAN": "BOOLEAN",
    "C_BYTEINT": "BYTEINT",
    "C_SMALLINT": "SMALLINT",
    "C_INTEGER": "INTEGER",
    "C_BIGINT": "BIGINT",
    "C_NUMERIC": "NUMERIC(10,2)",
    "C_NUMERIC_WIDE": "NUMERIC(38,10)",
    "C_REAL": "REAL",
    "C_DOUBLE": "DOUBLE PRECISION",
    "C_CHAR": "CHAR(10)",
    "C_VARCHAR": "VARCHAR(100)",
    "C_NCHAR": "NCHAR(10)",
    "C_NVARCHAR": "NVARCHAR(100)",
    "C_DATE": "DATE",
    "C_TIME": "TIME",
    "C_TIMETZ": "TIMETZ",
    "C_TIMESTAMP": "TIMESTAMP",
    "C_TIMESTAMPTZ": "TIMESTAMPTZ",
    "C_INTERVAL": "INTERVAL",
    "C_VARBINARY": "VARBINARY(100)",
    "C_ST_GEOMETRY": "ST_GEOMETRY(100)",
}


def _read_single_format_type(probe: Probe, schema: str, table: str) -> Any:
    rows, _ = probe.execute(
        "SELECT attname, format_type, attnotnull, coldefault "
        f"FROM _v_relation_column WHERE schema = '{schema}' "
        f"AND name = '{table}' ORDER BY attnum"
    )
    return [list(r) for r in rows]


def _format_types(probe: Probe, schema: str) -> None:
    """Probe each candidate type separately, then build one combined table."""
    accepted: dict[str, str] = {}
    rejected: dict[str, str] = {}
    per_type: dict[str, Any] = {}
    oid_per_type: dict[str, Any] = {}

    for column, type_sql in CANDIDATE_TYPES.items():
        table = "TYPE_PROBE_ONE"
        probe.execute(f"DROP TABLE {schema}.{table} IF EXISTS")
        try:
            probe.execute(
                f"CREATE TABLE {schema}.{table} ({column} {type_sql})"
            )
            per_type[type_sql] = _read_single_format_type(probe, schema, table)
            _, desc = probe.execute(f"SELECT {column} FROM {schema}.{table} WHERE 1=0")
            oid_per_type[type_sql] = [
                {"name": d[0], "type_code": d[1], "display_size": d[2],
                 "internal_size": d[3], "precision": d[4], "scale": d[5],
                 "null_ok": d[6]}
                for d in (desc or [])
            ]
            accepted[column] = type_sql
        except Exception as exc:  # noqa: BLE001 - probe reports server text
            rejected[type_sql] = str(exc)
        finally:
            probe.execute(f"DROP TABLE {schema}.{table} IF EXISTS")

    probe.record("accepted_types", accepted)
    probe.record("rejected_types", rejected)
    probe.record("format_type_per_type", per_type)
    probe.record("oid_per_type", oid_per_type)

    if accepted:
        columns = ", ".join(f"{name} {type_sql}" for name, type_sql in accepted.items())
        probe.execute(f"DROP TABLE {schema}.TYPE_PROBE IF EXISTS")
        probe.execute(f"CREATE TABLE {schema}.TYPE_PROBE ({columns})")
        rows = _read_single_format_type(probe, schema, "TYPE_PROBE")
        probe.record("format_type_rows", rows)
        _, desc = probe.execute(
            f"SELECT * FROM {schema}.TYPE_PROBE WHERE 1=0"
        )
        probe.record("description_columns", [d[0] for d in (desc or [])])


def _type_length_limits(probe: Probe, schema: str) -> None:
    limits: dict[str, Any] = {}
    for type_name, sizes in {
        "VARCHAR": (64000, 65533, 65534, 100000),
        "CHAR": (64000, 65533, 65534, 100000),
        "NVARCHAR": (16000, 32000, 64000, 100000),
        "NCHAR": (16000, 32000, 64000),
    }.items():
        ok: list[int] = []
        errors: dict[int, str] = {}
        for size in sizes:
            try:
                probe.execute(f"DROP TABLE {schema}.LEN_PROBE IF EXISTS")
                probe.execute(
                    f"CREATE TABLE {schema}.LEN_PROBE (C {type_name}({size}))"
                )
                ok.append(size)
            except Exception as exc:  # noqa: BLE001 - probe reports server text
                errors[size] = str(exc)
        limits[type_name] = {"accepted": ok, "rejected": errors}
    probe.execute(f"DROP TABLE {schema}.LEN_PROBE IF EXISTS")
    probe.record("type_length_limits", limits)


def _identity_and_sequences(probe: Probe, schema: str) -> None:
    attempts: dict[str, Any] = {}

    probe.execute(f"DROP TABLE {schema}.IDENTITY_PROBE IF EXISTS")
    try:
        probe.execute(
            f"CREATE TABLE {schema}.IDENTITY_PROBE ("
            "ID BIGINT GENERATED BY DEFAULT AS IDENTITY (START WITH 100),"
            " V VARCHAR(10))"
        )
        rows, _ = probe.execute(
            f"INSERT INTO {schema}.IDENTITY_PROBE (V) VALUES ('a') RETURNING ID"
        )
        probe.record("identity_returning_rows", [list(r) for r in rows])
        probe.execute(f"DROP TABLE {schema}.IDENTITY_PROBE")
        attempts["generated_by_default_identity"] = "ok"
    except Exception as exc:  # noqa: BLE001
        attempts["generated_by_default_identity"] = str(exc)

    probe.execute(f"DROP TABLE {schema}.IDENTITY_PROBE2 IF EXISTS")
    try:
        probe.execute(
            f"CREATE TABLE {schema}.IDENTITY_PROBE2 ("
            "ID BIGINT IDENTITY(100, 1), V VARCHAR(10))"
        )
        rows, _ = probe.execute(
            f"INSERT INTO {schema}.IDENTITY_PROBE2 (V) VALUES ('a') RETURNING ID"
        )
        probe.record("identity_legacy_returning_rows", [list(r) for r in rows])
        probe.execute(f"DROP TABLE {schema}.IDENTITY_PROBE2")
        attempts["identity_nps_style"] = "ok"
    except Exception as exc:  # noqa: BLE001
        attempts["identity_nps_style"] = str(exc)

    attempts["sequence_create"] = _attempt(
        probe, f"CREATE SEQUENCE {schema}.SEQ_PROBE START WITH 1 INCREMENT BY 1"
    )
    if attempts["sequence_create"] == "ok":
        for label, sql in {
            "next_value_for": f"SELECT NEXT VALUE FOR {schema}.SEQ_PROBE",
            "nextval": f"SELECT nextval('{schema}.SEQ_PROBE')",
        }.items():
            try:
                rows, _ = probe.execute(sql)
                attempts[label] = {"ok": True, "value": rows[0][0]}
            except Exception as exc:  # noqa: BLE001
                attempts[label] = {"ok": False, "error": str(exc)}
        probe.execute(f"DROP SEQUENCE {schema}.SEQ_PROBE")

    probe.record("identity_and_sequences", attempts)


def _attempt(probe: Probe, sql: str) -> str:
    try:
        probe.execute(sql)
        return "ok"
    except Exception as exc:  # noqa: BLE001
        return str(exc)


def _constraints(probe: Probe, schema: str) -> None:
    probe.execute(f"DROP TABLE {schema}.FK_CHILD IF EXISTS")
    probe.execute(f"DROP TABLE {schema}.FK_PARENT IF EXISTS")
    probe.execute(
        f"CREATE TABLE {schema}.FK_PARENT ("
        "ID INTEGER NOT NULL, CODE VARCHAR(10) NOT NULL,"
        " CONSTRAINT PK_FK_PARENT PRIMARY KEY (ID),"
        " CONSTRAINT UK_FK_PARENT UNIQUE (CODE))"
    )
    probe.execute(
        f"CREATE TABLE {schema}.FK_CHILD ("
        "ID INTEGER NOT NULL, PARENT_ID INTEGER,"
        " CONSTRAINT PK_FK_CHILD PRIMARY KEY (ID),"
        " CONSTRAINT FK_CHILD_PARENT FOREIGN KEY (PARENT_ID)"
        f" REFERENCES {schema}.FK_PARENT (ID))"
    )
    rows, _ = probe.execute(
        "SELECT relation, constraintname, contype, attname, conseq, "
        "pkdatabase, pkschema, pkrelation, pkattname, updt_type, del_type "
        f"FROM _v_relation_keydata WHERE schema = '{schema}' "
        "AND relation IN ('FK_PARENT', 'FK_CHILD') "
        "ORDER BY relation, constraintname, conseq"
    )
    probe.record("relation_keydata_rows", [list(r) for r in rows])
    probe.execute(f"DROP TABLE {schema}.FK_CHILD")
    probe.execute(f"DROP TABLE {schema}.FK_PARENT")


def _description_after_execute(probe: Probe, schema: str) -> None:
    probe.execute(f"DROP TABLE {schema}.DESC_PROBE IF EXISTS")
    probe.execute(
        f"CREATE TABLE {schema}.DESC_PROBE ("
        "C_BYTEINT BYTEINT, C_NUMERIC NUMERIC(10,2), C_NVARCHAR NVARCHAR(20),"
        "C_TIMETZ TIMETZ, C_INTERVAL INTERVAL, C_VARBINARY VARBINARY(20))"
    )
    probe.execute(
        f"INSERT INTO {schema}.DESC_PROBE VALUES "
        "(1, 12.34, 'zażółć', '12:34:56+01', '1 day 02:03:04', "
        "x'0102030405')"
    )
    rows, desc = probe.execute(f"SELECT * FROM {schema}.DESC_PROBE")
    probe.record("description_after_execute", [
        {
            "name": d[0],
            "provider_type": d[1],
            "display_size": d[2],
            "internal_size": d[3],
            "precision": d[4],
            "scale": d[5],
            "null_ok": d[6],
        }
        for d in (desc or [])
    ])
    probe.record("sample_row_repr", [(type(v).__name__, repr(v)) for v in rows[0]])


def _bind_values(probe: Probe) -> None:
    cases: dict[str, tuple[str, tuple[Any, ...]]] = {
        "decimal": ("SELECT CAST(? AS NUMERIC(10,2))", (Decimal("12.34"),)),
        "date": ("SELECT CAST(? AS DATE)", (date(2026, 1, 2),)),
        "time": ("SELECT CAST(? AS TIME)", (time(12, 34, 56),)),
        "timestamp": ("SELECT CAST(? AS TIMESTAMP)", (datetime(2026, 1, 2, 3, 4, 5),)),
        "interval": ("SELECT CAST(? AS INTERVAL)", (timedelta(days=1, seconds=2),)),
        "uuid": ("SELECT ?", (UUID("12345678-1234-5678-1234-567812345678"),)),
        "bytes": ("SELECT CAST(? AS VARBINARY(4))", (b"\x01\x02",)),
        "bool": ("SELECT ?", (True,)),
        "nan": ("SELECT ?", (float("nan"),)),
        "nul_char": ("SELECT ?", ("a\x00b",)),
        "dict": ("SELECT ?", ({"a": 1},)),
    }
    out: dict[str, Any] = {}
    for label, (sql, args) in cases.items():
        try:
            rows, desc = probe.execute(sql, args)
            out[label] = {
                "ok": True,
                "value": repr(rows[0][0]) if rows else None,
                "type": type(rows[0][0]).__name__ if rows else None,
                "description": desc[0][1] if desc else None,
            }
        except Exception as exc:  # noqa: BLE001
            out[label] = {"ok": False, "error": str(exc)}
    probe.record("bind_values", out)


def _system_catalog_shapes(probe: Probe, schema: str) -> None:
    queries = {
        "table_comment": (
            "SELECT description FROM _v_object_data WHERE objname = 'TYPE_PROBE' "
            f"AND schema = '{schema}'"
        ),
        "distribution_key": (
            "SELECT attname FROM _v_table_dist_map WHERE tablename = 'TYPE_PROBE' "
            f"AND schema = '{schema}'"
        ),
        "has_indexes_view": (
            "SELECT table_name FROM _v_table WHERE 1=0"
        ),
        "current_schema": "SELECT current_schema",
        "current_catalog": "SELECT current_catalog",
    }
    out: dict[str, Any] = {}
    for label, sql in queries.items():
        try:
            rows, _ = probe.execute(sql)
            out[label] = {"ok": True, "rows": [list(r) for r in rows]}
        except Exception as exc:  # noqa: BLE001
            out[label] = {"ok": False, "error": str(exc)}
    probe.record("catalog_shapes", out)


def _multi_row_insert(probe: Probe, schema: str) -> None:
    probe.execute(f"DROP TABLE {schema}.MULTI_PROBE IF EXISTS")
    probe.execute(f"CREATE TABLE {schema}.MULTI_PROBE (A INTEGER, B VARCHAR(10))")
    try:
        rows, _ = probe.execute(
            f"INSERT INTO {schema}.MULTI_PROBE VALUES (1, 'a'), (2, 'b')"
        )
        probe.record("multi_row_values", {"ok": True, "rowcount": len(rows)})
    except Exception as exc:  # noqa: BLE001
        probe.record("multi_row_values", {"ok": False, "error": str(exc)})
    probe.execute(f"DROP TABLE {schema}.MULTI_PROBE")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema", default="SQLA_PROBE")
    parser.add_argument("--keep", action="store_true", help="keep probe schema")
    parser.add_argument("--json", dest="json_path", default=None)
    args = parser.parse_args()

    schema = args.schema.upper()
    conn = _connect()
    try:
        probe = Probe(conn)
        probe.execute(f"CREATE SCHEMA {schema}")
        try:
            _server_info(probe)
            _format_types(probe, schema)
            _type_length_limits(probe, schema)
            _identity_and_sequences(probe, schema)
            _constraints(probe, schema)
            _description_after_execute(probe, schema)
            _bind_values(probe)
            _system_catalog_shapes(probe, schema)
            _multi_row_insert(probe, schema)
        finally:
            if not args.keep:
                probe.execute(f"DROP SCHEMA {schema} CASCADE")
        if args.json_path:
            with open(args.json_path, "w", encoding="utf-8") as handle:
                json.dump(probe.results, handle, indent=2, default=str)
            print(f"report written to {args.json_path}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())

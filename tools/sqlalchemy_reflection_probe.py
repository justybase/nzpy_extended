"""SQLAlchemy dialect Phase 2 reflection probes against a live Netezza.

The script creates its own schema (default ``SQLA_RFL_PROBE``), builds tables,
views, a materialized view, constraints, comments, and a sequence, then dumps
the catalog facts SQLAlchemy reflection depends on. It drops the schema unless
``--keep`` is passed.

Run it with the same ``NZ_DEV_*`` variables the integration tests use::

    python tools/sqlalchemy_reflection_probe.py
    python tools/sqlalchemy_reflection_probe.py --schema SQLA_RFL_PROBE --keep
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Any

import nzpy_extended.sync as nzpy

TYPES = {
    "C_BOOLEAN": "BOOLEAN",
    "C_BYTEINT": "BYTEINT",
    "C_SMALLINT": "SMALLINT",
    "C_INTEGER": "INTEGER",
    "C_BIGINT": "BIGINT",
    "C_NUMERIC": "NUMERIC(10,2)",
    "C_REAL": "REAL",
    "C_DOUBLE": "DOUBLE PRECISION",
    "C_CHAR": "CHAR(10)",
    "C_VARCHAR": "VARCHAR(10)",
    "C_NCHAR": "NCHAR(10)",
    "C_NVARCHAR": "NVARCHAR(10)",
    "C_DATE": "DATE",
    "C_TIME": "TIME",
    "C_TIMETZ": "TIMETZ",
    "C_TIMESTAMP": "TIMESTAMP",
    "C_INTERVAL": "INTERVAL",
    "C_VARBINARY": "VARBINARY(10)",
    "C_GEOMETRY": "ST_GEOMETRY(10)",
}


def _connect() -> nzpy.SyncConnection:
    return nzpy.connect(
        user=os.environ["NZ_DEV_USER"],
        password=os.environ["NZ_DEV_PASSWORD"],
        host=os.environ["NZ_DEV_HOST"],
        port=int(os.environ["NZ_DEV_PORT"]),
        database=os.environ.get("NZ_DEV_DATABASE") or os.environ["NZ_DEV_DB"],
        connect_timeout=15,
    )


def _schema_identifier(value: str) -> str:
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value) is None:
        raise argparse.ArgumentTypeError(
            "schema must be a simple SQL identifier"
        )
    return value.upper()


class Probe:
    def __init__(self, conn: nzpy.SyncConnection) -> None:
        self.conn = conn
        self.results: dict[str, Any] = {}

    def execute(
        self, sql: str, args: Any = None
    ) -> tuple[list[tuple[Any, ...]], Any]:
        cur = self.conn.cursor()
        try:
            cur.execute(sql, args)
            return cur.fetchall(), cur.description
        finally:
            cur.close()

    def record(self, name: str, value: Any) -> None:
        self.results[name] = value
        print(f"{name} = {value!r}")

    def record_rows(self, name: str, sql: str, args: Any = None) -> None:
        rows, description = self.execute(sql, args)
        self.record(
            name,
            {
                "columns": [d[0] for d in (description or [])],
                "rows": [list(row) for row in rows],
            },
        )


def _create_objects(probe: Probe, schema: str) -> None:
    try:
        probe.execute(f"DROP SCHEMA {schema} CASCADE")
    except Exception:
        pass
    probe.execute(f"CREATE SCHEMA {schema}")
    probe.execute(
        f"CREATE TABLE {schema}.PARENT ("
        "ID INTEGER NOT NULL, CODE VARCHAR(10) NOT NULL, "
        "AMOUNT NUMERIC(10,2) DEFAULT 1.5, NOTE VARCHAR(20), "
        "CREATED DATE DEFAULT CURRENT_DATE, "
        "CONSTRAINT PK_PARENT PRIMARY KEY (ID), "
        "CONSTRAINT UK_PARENT_CODE UNIQUE (CODE)) "
        "DISTRIBUTE ON (ID) ORGANIZE ON (CODE)"
    )
    probe.execute(
        f"COMMENT ON TABLE {schema}.PARENT IS 'parent table comment'"
    )
    probe.execute(
        f"COMMENT ON COLUMN {schema}.PARENT.NOTE IS 'note column comment'"
    )
    probe.execute(
        f"CREATE TABLE {schema}.CHILD ("
        "ID INTEGER NOT NULL, PARENT_ID INTEGER, QTY INTEGER, "
        "CONSTRAINT PK_CHILD PRIMARY KEY (ID), "
        "CONSTRAINT FK_CHILD_PARENT FOREIGN KEY (PARENT_ID) "
        f"REFERENCES {schema}.PARENT (ID))"
    )
    try:
        probe.execute(
            f"ALTER TABLE {schema}.CHILD "
            "ADD CONSTRAINT CK_CHILD_QTY CHECK (QTY > 0)"
        )
    except Exception as exc:  # noqa: BLE001 - probe records server text
        probe.record("check_constraint_create_error", str(exc))

    columns = ", ".join(
        f"{name} {type_sql}" for name, type_sql in TYPES.items()
    )
    probe.execute(f"CREATE TABLE {schema}.TYPE_PROBE ({columns})")
    probe.execute(
        f"CREATE VIEW {schema}.PARENT_VIEW AS "
        f"SELECT ID, CODE FROM {schema}.PARENT"
    )
    probe.execute(
        f"COMMENT ON VIEW {schema}.PARENT_VIEW IS 'parent view comment'"
    )
    probe.execute(
        f"CREATE TABLE {schema}.MV_SOURCE (ID INTEGER, CODE VARCHAR(10))"
    )
    probe.execute(
        f"CREATE MATERIALIZED VIEW {schema}.PARENT_MV AS "
        f"SELECT ID, CODE FROM {schema}.MV_SOURCE"
    )
    probe.execute(
        f"CREATE SEQUENCE {schema}.PARENT_SEQ START WITH 5 INCREMENT BY 2"
    )
    probe.execute("CREATE TEMP TABLE SQLA_RFL_TEMP (ID INTEGER)")


def _catalog_facts(probe: Probe, schema: str) -> None:
    probe.record_rows(
        "schemas", "SELECT schema FROM _v_schema ORDER BY schema"
    )
    probe.record_rows(
        "table_objtypes",
        "SELECT DISTINCT objtype FROM _v_table ORDER BY objtype",
    )
    probe.record_rows(
        "view_objtypes",
        "SELECT DISTINCT objtype FROM _v_view ORDER BY objtype",
    )
    probe.record_rows(
        "format_types",
        "SELECT attname, format_type FROM _v_relation_column "
        "WHERE schema = ? AND name = 'TYPE_PROBE' ORDER BY attnum",
        (schema,),
    )
    probe.record_rows(
        "column_defaults",
        "SELECT attname, coldefault FROM _v_relation_column "
        "WHERE schema = ? AND name = 'PARENT' ORDER BY attnum",
        (schema,),
    )
    probe.record_rows(
        "keydata",
        "SELECT relation, constraintname, contype, attname, conseq, "
        "pkschema, pkrelation, pkattname, updt_type, del_type "
        "FROM _v_relation_keydata WHERE schema = ? "
        "ORDER BY relation, constraintname, conseq",
        (schema,),
    )
    probe.record_rows(
        "object_data",
        "SELECT objname, objtype, description FROM _v_object_data "
        "WHERE schema = ? ORDER BY objtype, objname",
        (schema,),
    )
    probe.record_rows(
        "distribution",
        "SELECT tablename, attname, distseqno FROM _v_table_dist_map "
        "WHERE schema = ? ORDER BY tablename, distseqno",
        (schema,),
    )
    probe.record_rows(
        "organize",
        "SELECT tablename, attname, orgseqno FROM _v_table_organize_column "
        "WHERE schema = ? ORDER BY tablename, orgseqno",
        (schema,),
    )
    probe.record_rows(
        "sequences",
        "SELECT schema, seqname, owner FROM _v_sequence WHERE schema = ?",
        (schema,),
    )
    probe.record_rows(
        "views",
        "SELECT viewname, objtype, definition FROM _v_view WHERE schema = ? "
        "ORDER BY viewname",
        (schema,),
    )
    probe.record_rows(
        "indexes",
        "SELECT indexname, tablename, objtype FROM _v_index WHERE schema = ?",
        (schema,),
    )
    probe.record_rows(
        "temp_table",
        "SELECT tablename, objtype, schema FROM _v_table "
        "WHERE tablename = 'SQLA_RFL_TEMP'",
    )


def _catalog_index_support(probe: Probe, schema: str) -> None:
    try:
        probe.execute(f"CREATE INDEX IX_PARENT_CODE ON {schema}.PARENT (CODE)")
        probe.record("create_index", "ok")
    except Exception as exc:  # noqa: BLE001 - probe records server text
        probe.record("create_index_error", str(exc))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--schema",
        default="SQLA_RFL_PROBE",
        type=_schema_identifier,
    )
    parser.add_argument("--keep", action="store_true", help="keep probe schema")
    parser.add_argument("--json", dest="json_path", default=None)
    args = parser.parse_args()

    schema = args.schema
    conn = _connect()
    try:
        conn.autocommit = True
        probe = Probe(conn)
        probe.record_rows("server_version", "SELECT version()")
        try:
            _create_objects(probe, schema)
            _catalog_facts(probe, schema)
            _catalog_index_support(probe, schema)
        finally:
            try:
                probe.execute("DROP TABLE SQLA_RFL_TEMP")
            except Exception:
                pass
            if not args.keep:
                try:
                    probe.execute(f"DROP SCHEMA {schema} CASCADE")
                except Exception:
                    pass
        if args.json_path:
            with open(args.json_path, "w", encoding="utf-8") as handle:
                json.dump(probe.results, handle, indent=2, default=str)
            print(f"report written to {args.json_path}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())

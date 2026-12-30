"""SQLAlchemy 2.0 dialect for IBM Netezza via ``nzpy_extended.sync``.

Register the dialect through its setuptools entry point and use it in URLs::

    create_engine("netezza+nzpy_extended://user:password@host:5480/db")

The driver renders bound values as SQL literals (Netezza has no server-side
parameter binding), which is why the dialect disables the compiled-statement
cache and multi-row ``VALUES`` inserts.
"""

from __future__ import annotations

import re
from collections.abc import Generator, Iterator, Sequence
from typing import Any, Callable, cast

from sqlalchemy import Table, quoted_name, types as sqltypes, util
from sqlalchemy.engine import default, reflection
from sqlalchemy.engine.interfaces import (
    DBAPIConnection,
    IsolationLevel,
    ReflectedCheckConstraint,
    ReflectedColumn,
    ReflectedForeignKeyConstraint,
    ReflectedIndex,
    ReflectedPrimaryKeyConstraint,
    ReflectedTableComment,
    ReflectedUniqueConstraint,
    TableKey,
)
from sqlalchemy.exc import ArgumentError, InvalidRequestError, NoSuchTableError

from . import types as nztypes
from .compiler import (
    NetezzaDDLCompiler,
    NetezzaExecutionContext,
    NetezzaIdentifierPreparer,
    NetezzaSQLCompiler,
    NetezzaTypeCompiler,
)

def _as_bool(value: str) -> bool:
    normalized = value.strip().lower()
    if normalized in ("1", "true", "yes", "on"):
        return True
    if normalized in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"expected a boolean, got {value!r}")


_QUERY_PARAMS: dict[str, tuple[str, Callable[[str], Any]]] = {
    "application_name": ("application_name", str),
    "char_varchar_encoding": ("char_varchar_encoding", str),
    "client_encoding": ("client_encoding", str),
    "connect_timeout": ("connect_timeout", float),
    "datestyle": ("datestyle", str),
    "loglevel": ("logLevel", int),
    "max_prepared_statements": ("max_prepared_statements", int),
    "pgoptions": ("pgOptions", str),
    "securitylevel": ("securityLevel", int),
    "send_client_os_user": ("send_client_os_user", _as_bool),
    "ssl_target_host": ("ssl_target_host", str),
    "ssl_verify": ("ssl_verify", _as_bool),
    "tcp_keepalive": ("tcp_keepalive", _as_bool),
    "timeout": ("timeout", float),
    "unix_sock": ("unix_sock", str),
}

# Netezza reports these alongside user schemas but they only contain system
# catalog objects.  SQLAlchemy inspectors conventionally hide them.
_SYSTEM_SCHEMAS = frozenset(
    {
        "DEFINITION_SCHEMA",
        "INFORMATION_SCHEMA",
        "INZA",
        "NZ_QUERY_HISTORY",
    }
)

_NUMERIC_RE = re.compile(r"^(?:NUMERIC|DECIMAL)(?:\(([^)]*)\))?$")
_FORMAT_TYPE_RE = re.compile(r"^(.*?)(?:\(([^)]*)\))?$")

# _v_table.RELDISTMETHOD codes verified on NPS 11.2.2.1.
_RELDISTMETHOD_HASH = 6004
_RELDISTMETHOD_RANDOM = 6005
_MULTI_CHUNK_SIZE = 200


def _parse_format_type(format_type: str) -> Any:
    """Convert a ``_v_relation_column.format_type`` value to a SQLAlchemy type.

    Netezza reports PostgreSQL-style names such as
    ``CHARACTER VARYING(10)`` and ``NATIONAL CHARACTER(1)``, so the catalog
    spelling, not the short alias, is the authoritative input.
    """
    normalized = format_type.strip().upper()
    match = _FORMAT_TYPE_RE.match(normalized)
    if match is None:
        util.warn(f"Did not recognize Netezza type {format_type!r}")
        return sqltypes.NULLTYPE

    base = match.group(1).strip()
    args = match.group(2)

    def length() -> int | None:
        return int(args) if args else None

    if base in ("NATIONAL CHARACTER VARYING", "NVARCHAR"):
        return nztypes.NVARCHAR(length())
    if base in ("NATIONAL CHARACTER", "NCHAR"):
        return nztypes.NCHAR(length())
    if base in ("CHARACTER VARYING", "VARCHAR"):
        return sqltypes.VARCHAR(length())
    if base in ("CHARACTER", "CHAR", "BPCHAR"):
        return sqltypes.CHAR(length())
    if base in ("BINARY VARYING", "VARBINARY"):
        return nztypes.VARBINARY(length())
    if base == "ST_GEOMETRY":
        return nztypes.ST_GEOMETRY(length())
    if _NUMERIC_RE.match(normalized):
        if not args:
            return cast(Any, sqltypes.NUMERIC())
        parts = [part.strip() for part in args.split(",")]
        precision = int(parts[0])
        scale = int(parts[1]) if len(parts) > 1 and parts[1] else None
        return cast(Any, sqltypes.NUMERIC(precision, scale))
    if base in ("TIME WITH TIME ZONE", "TIMETZ"):
        return nztypes.TIMETZ()
    if base in ("TIME", "TIME WITHOUT TIME ZONE"):
        return sqltypes.TIME()
    if base in (
        "TIMESTAMP",
        "TIMESTAMP WITHOUT TIME ZONE",
        "TIMESTAMP WITH TIME ZONE",
        "TIMESTAMPTZ",
    ):
        # NPS 11.2 reports OID 1184 for plain TIMESTAMP and rejects
        # TIMESTAMPTZ as a column type, so timezone variants map to TIMESTAMP.
        return sqltypes.TIMESTAMP()
    if base == "DATE":
        return sqltypes.DATE()
    if base == "INTERVAL" or base.startswith("INTERVAL "):
        return nztypes.INTERVAL()
    if base in ("BOOLEAN", "BOOL"):
        return sqltypes.BOOLEAN()
    if base == "BYTEINT":
        return nztypes.BYTEINT()
    if base in ("SMALLINT", "INT2"):
        return sqltypes.SMALLINT()
    if base in ("INTEGER", "INT", "INT4"):
        return sqltypes.INTEGER()
    if base in ("BIGINT", "INT8"):
        return sqltypes.BIGINT()
    if base in ("REAL", "FLOAT4"):
        return cast(Any, sqltypes.REAL())
    if base in ("DOUBLE PRECISION", "DOUBLE", "FLOAT", "FLOAT8"):
        return cast(Any, sqltypes.DOUBLE())

    util.warn(f"Did not recognize Netezza type {format_type!r}")
    return sqltypes.NULLTYPE


class NetezzaDialect(default.DefaultDialect):
    """Synchronous SQLAlchemy dialect backed by ``nzpy_extended.sync``."""

    name = "netezza"
    driver = "nzpy_extended"
    default_paramstyle = "qmark"

    # The driver inlines values into the SQL text instead of preparing
    # server-side statements, so compiled statement caching buys nothing and
    # hides that fact.
    supports_statement_cache = False

    supports_native_boolean = True
    supports_native_decimal = True
    supports_sequences = True
    sequence_style = "SEQUENCE"
    supports_identity_columns = False
    supports_default_values = True
    supports_sane_rowcount = True
    supports_sane_multi_rowcount = True
    supports_savepoints = False
    supports_server_side_cursors = True

    # Verified on NPS 11.2.2.1: no RETURNING, no identity, no multi-row VALUES.
    insert_returning = False
    update_returning = False
    delete_returning = False
    supports_multivalues_insert = False
    use_insertmanyvalues = False
    postfetch_lastrowid = False

    supports_comments = True
    inline_comments = False

    statement_compiler = NetezzaSQLCompiler
    ddl_compiler = NetezzaDDLCompiler
    type_compiler_cls = NetezzaTypeCompiler
    preparer = NetezzaIdentifierPreparer
    execution_ctx_cls = NetezzaExecutionContext

    construct_arguments = [
        (Table, {"distribute_on": None, "organize_on": None}),
    ]

    ischema_names: dict[str, Any] = {
        "BOOLEAN": sqltypes.BOOLEAN,
        "BYTEINT": nztypes.BYTEINT,
        "SMALLINT": sqltypes.SMALLINT,
        "INTEGER": sqltypes.INTEGER,
        "BIGINT": sqltypes.BIGINT,
        "NUMERIC": sqltypes.NUMERIC,
        "DECIMAL": sqltypes.DECIMAL,
        "REAL": sqltypes.REAL,
        "DOUBLE PRECISION": sqltypes.DOUBLE,
        "FLOAT": sqltypes.FLOAT,
        "CHARACTER": sqltypes.CHAR,
        "CHAR": sqltypes.CHAR,
        "CHARACTER VARYING": sqltypes.VARCHAR,
        "VARCHAR": sqltypes.VARCHAR,
        "NATIONAL CHARACTER": nztypes.NCHAR,
        "NCHAR": nztypes.NCHAR,
        "NATIONAL CHARACTER VARYING": nztypes.NVARCHAR,
        "NVARCHAR": nztypes.NVARCHAR,
        "DATE": sqltypes.DATE,
        "TIME": sqltypes.TIME,
        "TIME WITH TIME ZONE": nztypes.TIMETZ,
        "TIMETZ": nztypes.TIMETZ,
        "TIMESTAMP": sqltypes.TIMESTAMP,
        "INTERVAL": nztypes.INTERVAL,
        "BINARY VARYING": nztypes.VARBINARY,
        "VARBINARY": nztypes.VARBINARY,
        "ST_GEOMETRY": nztypes.ST_GEOMETRY,
    }

    @classmethod
    def import_dbapi(cls) -> Any:
        from nzpy_extended import sync

        return sync

    def create_connect_args(self, url: Any) -> tuple[list[Any], dict[str, Any]]:
        opts = {
            key: value
            for key, value in url.translate_connect_args(
                username="user"
            ).items()
            if value is not None
        }
        for raw_key, raw_value in url.query.items():
            key = raw_key.replace("-", "_").lower()
            entry = _QUERY_PARAMS.get(key)
            if entry is None:
                raise ArgumentError(
                    f"Unknown Netezza connection option {raw_key!r}; "
                    f"supported options are: "
                    f"{', '.join(sorted(_QUERY_PARAMS))}"
                )
            if not isinstance(raw_value, str):
                raise ArgumentError(
                    f"Connection option {raw_key!r} was supplied more than once"
                )
            canonical, converter = entry
            try:
                opts[canonical] = converter(raw_value)
            except ValueError as exc:
                raise ArgumentError(
                    f"Invalid value for {raw_key!r}: {raw_value!r}"
                ) from exc
        return [], opts

    def connect(self, *cargs: Any, **cparams: Any) -> Any:
        dbapi = self.dbapi
        if dbapi is None:
            raise RuntimeError("DB-API module is not loaded")
        connection = dbapi.connect(*cargs, **cparams)
        # SQLAlchemy owns transaction boundaries; the driver defaults to
        # autocommit for compatibility with its own API.
        try:
            connection.autocommit = False
        except Exception:
            connection.close()
            raise
        return connection

    # -- transaction hooks ---------------------------------------------------

    def do_begin(self, dbapi_connection: Any) -> None:
        # The driver starts a transaction lazily on the first statement when
        # autocommit is off.  Sending BEGIN here would make it send a second
        # BEGIN through its own auto-start path.
        return None

    def do_commit(self, dbapi_connection: Any) -> None:
        dbapi_connection.commit()

    def do_rollback(self, dbapi_connection: Any) -> None:
        dbapi_connection.rollback()

    def _no_savepoints(self) -> None:
        raise InvalidRequestError(
            "Netezza does not support SAVEPOINT; nested transactions are "
            "not available"
        )

    def do_savepoint(self, connection: Any, name: str) -> None:
        self._no_savepoints()

    def do_rollback_to_savepoint(
        self, connection: Any, name: str
    ) -> None:
        self._no_savepoints()

    def do_release_savepoint(
        self, connection: Any, name: str
    ) -> None:
        self._no_savepoints()

    def do_ping(self, dbapi_connection: Any) -> bool:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        finally:
            cursor.close()
        # With autocommit off, the ping's SELECT lazily began a driver
        # transaction that SQLAlchemy does not know about.  Roll it back so
        # the pooled connection is returned in a clean state; otherwise the
        # next checkout inherits an invisible open transaction (which, for
        # example, makes Netezza reject ADD COLUMN inside Alembic).
        # SyncConnection does not expose in_transaction directly; its core
        # connection lives at ``_conn``.
        native = getattr(dbapi_connection, "_conn", dbapi_connection)
        if not getattr(dbapi_connection, "autocommit", False) and getattr(
            native, "in_transaction", False
        ):
            dbapi_connection.rollback()
        return True

    def do_terminate(self, dbapi_connection: Any) -> None:
        dbapi_connection.close()

    # -- execution hooks ------------------------------------------------------

    def do_execute(
        self,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any = None,
    ) -> None:
        # Unsupported ``CREATE INDEX`` / ``DROP INDEX`` DDL compiles to an empty
        # statement so callers such as DataFrame.to_sql(index=True) keep
        # working; there is nothing to send to the server.
        if not statement.strip():
            return
        cursor.execute(statement, parameters)

    def do_execute_no_params(
        self,
        cursor: Any,
        statement: str,
        context: Any = None,
    ) -> None:
        if not statement.strip():
            return
        cursor.execute(statement)

    # -- isolation levels ------------------------------------------------------
    #
    # Netezza exposes no SET TRANSACTION ISOLATION LEVEL through this driver;
    # the only meaningful distinction is autocommit on/off, which maps to
    # SQLAlchemy's AUTOCOMMIT / READ COMMITTED levels.  Alembic's
    # autocommit blocks (needed for ADD COLUMN, which Netezza forbids inside
    # a transaction) rely on this.

    def get_isolation_level_values(
        self, dbapi_conn: DBAPIConnection
    ) -> Sequence[IsolationLevel]:
        return cast(
            Sequence[IsolationLevel], ["AUTOCOMMIT", "READ COMMITTED"]
        )

    def get_isolation_level(self, dbapi_connection: DBAPIConnection) -> IsolationLevel:
        level: IsolationLevel = (
            "AUTOCOMMIT"
            if bool(getattr(dbapi_connection, "autocommit", False))
            else "READ COMMITTED"
        )
        return level

    def set_isolation_level(
        self, dbapi_connection: DBAPIConnection, level: IsolationLevel
    ) -> None:
        normalized = str(level).upper()
        if normalized == "AUTOCOMMIT":
            dbapi_connection.autocommit = True
        elif normalized == "READ COMMITTED":
            dbapi_connection.autocommit = False
        else:
            raise ArgumentError(
                f"Unsupported isolation level {level!r}; "
                "supported levels are AUTOCOMMIT and READ COMMITTED"
            )

    def detect_autocommit_setting(self, dbapi_conn: Any) -> bool:
        return bool(getattr(dbapi_conn, "autocommit", False))

    def is_disconnect(
        self,
        e: Any,
        connection: Any,
        cursor: Any,
    ) -> bool:
        dbapi = self.dbapi
        if dbapi is None:
            return False
        if isinstance(e, dbapi.ConnectionClosedError):
            return True
        if not isinstance(e, dbapi.Error):
            return False
        text = str(e).lower()
        if isinstance(e, dbapi.InterfaceError):
            return any(
                token in text
                for token in (
                    "closed",
                    "connection",
                    "broken pipe",
                    "reset by peer",
                    "unexpected eof",
                )
            )
        if isinstance(e, dbapi.OperationalError):
            return any(
                token in text
                for token in (
                    "connection reset",
                    "broken pipe",
                    "server closed",
                    "connection closed",
                    "unexpected eof",
                )
            )
        return False

    # -- server information --------------------------------------------------

    def _get_server_version_info(self, connection: Any) -> tuple[int, ...]:
        row = connection.exec_driver_sql("SELECT version()").first()
        if row is None or row[0] is None:
            return (0,)
        text = str(row[0])
        match = re.search(r"Release\s+(\d+(?:\.\d+)*)", text, re.IGNORECASE)
        if match is None:
            match = re.search(r"(\d+(?:\.\d+)+)", text)
        if match is None:
            return (0,)
        return tuple(int(part) for part in match.group(1).split("."))

    def _get_default_schema_name(self, connection: Any) -> str:
        row = connection.exec_driver_sql("SELECT current_schema").first()
        if row is None or row[0] is None:
            raise NotImplementedError("current_schema is not available")
        return str(row[0])

    # -- identifiers ---------------------------------------------------------

    def normalize_name(self, name: str) -> str:
        if isinstance(name, quoted_name) and name.quote:
            return str(name)
        return name.upper()

    def denormalize_name(self, name: str) -> str:
        return name

    # -- existence -----------------------------------------------------------

    def _reflection_schema(self, connection: Any, schema: str | None) -> str:
        schema_name = schema or self.default_schema_name
        if schema_name is None:
            schema_name = self._get_default_schema_name(connection)
        return self.normalize_name(schema_name)

    @reflection.cache
    def has_sequence(
        self,
        connection: Any,
        sequence_name: str,
        schema: str | None = None,
        **kw: Any,
    ) -> bool:
        schema_name = self._reflection_schema(connection, schema)
        row = connection.exec_driver_sql(
            "SELECT 1 FROM _v_sequence WHERE schema = ? AND seqname = ?",
            (
                schema_name,
                self.normalize_name(sequence_name),
            ),
        ).first()
        return row is not None

    @reflection.cache
    def has_table(
        self,
        connection: Any,
        table_name: str,
        schema: str | None = None,
        **kw: Any,
    ) -> bool:
        normalized_schema = self._reflection_schema(connection, schema)
        normalized_table = self.normalize_name(table_name)
        sql = (
            "SELECT 1 FROM _v_table WHERE schema = ? AND tablename = ? "
            "UNION ALL "
            "SELECT 1 FROM _v_view WHERE schema = ? AND viewname = ?"
        )
        row = connection.exec_driver_sql(
            sql,
            (
                normalized_schema,
                normalized_table,
                normalized_schema,
                normalized_table,
            ),
        ).first()
        return row is not None

    # -- reflection ----------------------------------------------------------

    @reflection.cache
    def get_schema_names(self, connection: Any, **kw: Any) -> list[str]:
        rows = connection.exec_driver_sql(
            "SELECT schema FROM _v_schema ORDER BY schema"
        )
        return [
            str(row[0])
            for row in rows
            if str(row[0]) not in _SYSTEM_SCHEMAS
        ]

    @reflection.cache
    def get_table_names(
        self,
        connection: Any,
        schema: str | None = None,
        **kw: Any,
    ) -> list[str]:
        schema_name = self._reflection_schema(connection, schema)
        rows = connection.exec_driver_sql(
            "SELECT tablename FROM _v_table "
            "WHERE schema = ? AND objtype IN ('TABLE', 'EXTERNAL TABLE') "
            "ORDER BY tablename",
            (schema_name,),
        )
        return [str(row[0]) for row in rows]

    @reflection.cache
    def get_temp_table_names(
        self,
        connection: Any,
        schema: str | None = None,
        **kw: Any,
    ) -> list[str]:
        schema_name = self._reflection_schema(connection, schema)
        rows = connection.exec_driver_sql(
            "SELECT tablename FROM _v_table "
            "WHERE schema = ? AND objtype = 'TEMP TABLE' "
            "ORDER BY tablename",
            (schema_name,),
        )
        return [str(row[0]) for row in rows]

    @reflection.cache
    def get_view_names(
        self,
        connection: Any,
        schema: str | None = None,
        **kw: Any,
    ) -> list[str]:
        schema_name = self._reflection_schema(connection, schema)
        rows = connection.exec_driver_sql(
            "SELECT viewname FROM _v_view "
            "WHERE schema = ? AND objtype = 'VIEW' "
            "ORDER BY viewname",
            (schema_name,),
        )
        return [str(row[0]) for row in rows]

    @reflection.cache
    def get_materialized_view_names(
        self,
        connection: Any,
        schema: str | None = None,
        **kw: Any,
    ) -> list[str]:
        schema_name = self._reflection_schema(connection, schema)
        rows = connection.exec_driver_sql(
            "SELECT viewname FROM _v_view "
            "WHERE schema = ? AND objtype = 'MATERIALIZED VIEW' "
            "ORDER BY viewname",
            (schema_name,),
        )
        return [str(row[0]) for row in rows]

    @reflection.cache
    def get_temp_view_names(
        self,
        connection: Any,
        schema: str | None = None,
        **kw: Any,
    ) -> list[str]:
        # Netezza accepts only CREATE TEMP TABLE, not CREATE TEMP VIEW.
        return []

    @reflection.cache
    def get_sequence_names(
        self,
        connection: Any,
        schema: str | None = None,
        **kw: Any,
    ) -> list[str]:
        schema_name = self._reflection_schema(connection, schema)
        rows = connection.exec_driver_sql(
            "SELECT seqname FROM _v_sequence "
            "WHERE schema = ? ORDER BY seqname",
            (schema_name,),
        )
        return [str(row[0]) for row in rows]

    # -- batched-reflection helpers -------------------------------------------

    @staticmethod
    def _chunks(names: list[str]) -> Iterator[list[str]]:
        for start in range(0, len(names), _MULTI_CHUNK_SIZE):
            yield names[start : start + _MULTI_CHUNK_SIZE]

    @staticmethod
    def _in_placeholders(count: int) -> str:
        return ", ".join("?" for _ in range(count))

    @staticmethod
    def _columns_from_rows(rows: Any) -> list[ReflectedColumn]:
        columns: list[ReflectedColumn] = []
        for row in rows:
            columns.append(
                {
                    "name": str(row[1]),
                    "type": _parse_format_type(str(row[2])),
                    "nullable": not bool(row[3]),
                    "default": None if row[4] is None else str(row[4]),
                    "autoincrement": False,
                    "comment": None if row[5] is None else str(row[5]),
                }
            )
        return columns

    @staticmethod
    def _pk_from_rows(rows: Any) -> ReflectedPrimaryKeyConstraint:
        rows = list(rows)
        if not rows:
            return {"constrained_columns": [], "name": None}
        name = rows[0][1]
        return {
            "constrained_columns": [str(row[2]) for row in rows],
            "name": None if name is None else str(name),
        }

    @staticmethod
    def _unique_from_rows(rows: Any) -> list[ReflectedUniqueConstraint]:
        constraints: dict[str | None, list[str]] = {}
        for row in rows:
            name = None if row[1] is None else str(row[1])
            constraints.setdefault(name, []).append(str(row[2]))
        return [
            {"name": name, "column_names": columns}
            for name, columns in constraints.items()
        ]

    def _fk_from_rows(
        self, connection: Any, schema: str | None, rows: Any
    ) -> list[ReflectedForeignKeyConstraint]:
        constraints: dict[str | None, list[Any]] = {}
        for row in rows:
            name = None if row[1] is None else str(row[1])
            constraints.setdefault(name, []).append(row)

        keys: list[ReflectedForeignKeyConstraint] = []
        for name, items in constraints.items():
            first = items[0]
            options: dict[str, str] = {}
            on_update = first[7]
            on_delete = first[8]
            if on_update and str(on_update).upper() != "NO ACTION":
                options["onupdate"] = str(on_update)
            if on_delete and str(on_delete).upper() != "NO ACTION":
                options["ondelete"] = str(on_delete)
            keys.append(
                {
                    "name": name,
                    "constrained_columns": [str(row[2]) for row in items],
                    "referred_schema": (
                        str(first[4])
                        if first[4] is not None
                        else self._reflection_schema(connection, schema)
                    ),
                    "referred_table": str(first[5]),
                    "referred_columns": [str(row[6]) for row in items],
                    "options": options,
                }
            )
        return keys

    @staticmethod
    def _is_random_distribution(objtype: Any, distmethod: Any) -> bool:
        if objtype is not None and str(objtype).upper() != "TABLE":
            return False
        return (
            distmethod == _RELDISTMETHOD_RANDOM
            or str(distmethod).strip() == str(_RELDISTMETHOD_RANDOM)
            or str(distmethod).strip().upper() == "RANDOM"
        )

    def _options_from_parts(
        self,
        distribute_on: list[str],
        organize_on: list[str],
        *,
        objtype: Any = None,
        distmethod: Any = None,
    ) -> dict[str, Any]:
        options: dict[str, Any] = {}
        if distribute_on:
            options["netezza_distribute_on"] = distribute_on
        elif self._is_random_distribution(objtype, distmethod):
            options["netezza_distribute_on"] = "RANDOM"
        if organize_on:
            options["netezza_organize_on"] = organize_on
        return options

    def _multi_candidates(
        self,
        connection: Any,
        *,
        schema: str | None,
        filter_names: Any,
        scope: Any,
        kind: Any,
        kw: dict[str, Any],
    ) -> list[str]:
        if (
            filter_names
            and scope is reflection.ObjectScope.ANY
            and kind is reflection.ObjectKind.ANY
        ):
            return [str(name) for name in filter_names]

        names_kw: dict[str, Any] = {"schema": schema}

        # Mirror DefaultDialect._default_multi_reflect: DEFAULT scope uses
        # the regular name functions, TEMPORARY scope adds the temp ones.
        regular_fns: list[Callable[..., Any]] = []
        temp_fns: list[Callable[..., Any]] = []
        if reflection.ObjectKind.TABLE in kind:
            regular_fns.append(self.get_table_names)
            temp_fns.append(self.get_temp_table_names)
        if reflection.ObjectKind.VIEW in kind:
            regular_fns.append(self.get_view_names)
            temp_fns.append(self.get_temp_view_names)
        if reflection.ObjectKind.MATERIALIZED_VIEW in kind:
            regular_fns.append(self.get_materialized_view_names)

        fns: list[Callable[..., Any]] = []
        if reflection.ObjectScope.DEFAULT in scope:
            fns.extend(regular_fns)
        if reflection.ObjectScope.TEMPORARY in scope:
            fns.extend(temp_fns)

        names: list[str] = []
        for fn in fns:
            try:
                names.extend(str(name) for name in fn(connection, **names_kw))
            except NotImplementedError:
                pass

        if filter_names:
            wanted = {self.normalize_name(str(name)) for name in filter_names}
            names = [
                name for name in names if self.normalize_name(name) in wanted
            ]
        return names

    def _multi_keydata(
        self,
        connection: Any,
        schema_name: str,
        candidates: list[str],
        contype: str,
    ) -> dict[str, list[Any]]:
        grouped: dict[str, list[Any]] = {}
        normalized = [self.normalize_name(name) for name in candidates]
        for chunk in self._chunks(normalized):
            rows = connection.exec_driver_sql(
                "SELECT relation, constraintname, attname, conseq, pkschema, "
                "pkrelation, pkattname, updt_type, del_type "
                "FROM _v_relation_keydata "
                f"WHERE schema = ? AND relation IN ({self._in_placeholders(len(chunk))}) "
                "AND contype = ? ORDER BY relation, constraintname, conseq",
                (schema_name, *chunk, contype),
            ).fetchall()
            for row in rows:
                grouped.setdefault(str(row[0]), []).append(row)
        return grouped

    @reflection.cache
    def get_columns(
        self,
        connection: Any,
        table_name: str,
        schema: str | None = None,
        **kw: Any,
    ) -> list[ReflectedColumn]:
        schema_name = self._reflection_schema(connection, schema)
        normalized_table = self.normalize_name(table_name)
        rows = connection.exec_driver_sql(
            "SELECT name, attname, format_type, attnotnull, coldefault, description "
            "FROM _v_relation_column "
            "WHERE schema = ? AND name = ? ORDER BY attnum",
            (schema_name, normalized_table),
        ).fetchall()
        if not rows:
            if self.has_table(connection, table_name, schema=schema):
                return []
            raise NoSuchTableError(table_name)

        return self._columns_from_rows(rows)

    def _keydata_rows(
        self,
        connection: Any,
        table_name: str,
        schema: str | None,
        contype: str,
    ) -> list[Any]:
        schema_name = self._reflection_schema(connection, schema)
        rows: list[Any] = connection.exec_driver_sql(
            "SELECT relation, constraintname, attname, conseq, pkschema, "
            "pkrelation, pkattname, updt_type, del_type "
            "FROM _v_relation_keydata "
            "WHERE schema = ? AND relation = ? AND contype = ? "
            "ORDER BY constraintname, conseq",
            (
                schema_name,
                self.normalize_name(table_name),
                contype,
            ),
        ).fetchall()
        return rows

    @reflection.cache
    def get_pk_constraint(
        self,
        connection: Any,
        table_name: str,
        schema: str | None = None,
        **kw: Any,
    ) -> ReflectedPrimaryKeyConstraint:
        rows = self._keydata_rows(connection, table_name, schema, "p")
        return self._pk_from_rows(rows)

    @reflection.cache
    def get_unique_constraints(
        self,
        connection: Any,
        table_name: str,
        schema: str | None = None,
        **kw: Any,
    ) -> list[ReflectedUniqueConstraint]:
        rows = self._keydata_rows(connection, table_name, schema, "u")
        return self._unique_from_rows(rows)

    @reflection.cache
    def get_foreign_keys(
        self,
        connection: Any,
        table_name: str,
        schema: str | None = None,
        **kw: Any,
    ) -> list[ReflectedForeignKeyConstraint]:
        rows = self._keydata_rows(connection, table_name, schema, "f")
        return self._fk_from_rows(connection, schema, rows)

    @reflection.cache
    def get_indexes(
        self,
        connection: Any,
        table_name: str,
        schema: str | None = None,
        **kw: Any,
    ) -> list[ReflectedIndex]:
        # Netezza rejects CREATE INDEX; zone maps are physical metadata, not
        # SQL indexes.  Unique constraints are reported separately.
        return []

    @reflection.cache
    def get_check_constraints(
        self,
        connection: Any,
        table_name: str,
        schema: str | None = None,
        **kw: Any,
    ) -> list[ReflectedCheckConstraint]:
        # CHECK constraints are parsed by the server but not exposed in
        # _v_relation_keydata (verified on NPS 11.2.2.1).
        return []

    @reflection.cache
    def get_table_comment(
        self,
        connection: Any,
        table_name: str,
        schema: str | None = None,
        **kw: Any,
    ) -> ReflectedTableComment:
        schema_name = self._reflection_schema(connection, schema)
        normalized_table = self.normalize_name(table_name)
        row = connection.exec_driver_sql(
            "SELECT description FROM _v_table "
            "WHERE schema = ? AND tablename = ? "
            "UNION ALL "
            "SELECT description FROM _v_view "
            "WHERE schema = ? AND viewname = ?",
            (
                schema_name,
                normalized_table,
                schema_name,
                normalized_table,
            ),
        ).first()
        comment: ReflectedTableComment = {
            "text": None if row is None or row[0] is None else str(row[0])
        }
        return comment

    @reflection.cache
    def get_table_options(
        self,
        connection: Any,
        table_name: str,
        schema: str | None = None,
        **kw: Any,
    ) -> dict[str, Any]:
        schema_name = self._reflection_schema(connection, schema)
        normalized_table = self.normalize_name(table_name)
        distribute_on = [
            str(row[0])
            for row in connection.exec_driver_sql(
                "SELECT attname FROM _v_table_dist_map "
                "WHERE schema = ? AND tablename = ? ORDER BY distseqno",
                (schema_name, normalized_table),
            )
        ]
        organize_on = [
            str(row[0])
            for row in connection.exec_driver_sql(
                "SELECT attname FROM _v_table_organize_column "
                "WHERE schema = ? AND tablename = ? ORDER BY orgseqno",
                (schema_name, normalized_table),
            )
        ]
        dist_row = connection.exec_driver_sql(
            "SELECT objtype, reldistmethod FROM _v_table "
            "WHERE schema = ? AND tablename = ?",
            (schema_name, normalized_table),
        ).first()
        return self._options_from_parts(
            distribute_on,
            organize_on,
            objtype=None if dist_row is None else dist_row[0],
            distmethod=None if dist_row is None else dist_row[1],
        )

    @reflection.cache
    def get_view_definition(
        self,
        connection: Any,
        view_name: str,
        schema: str | None = None,
        **kw: Any,
    ) -> str:
        schema_name = self._reflection_schema(connection, schema)
        row = connection.exec_driver_sql(
            "SELECT definition FROM _v_view "
            "WHERE schema = ? AND viewname = ?",
            (schema_name, self.normalize_name(view_name)),
        ).first()
        if row is None or row[0] is None:
            raise NoSuchTableError(view_name)
        return str(row[0])

    # -- batched (multi-object) reflection -----------------------------------
    #
    # These override DefaultDialect's one-query-per-table reflection with
    # chunked IN (...) queries, so reflecting a whole schema (or the bulk of
    # a metadata) stays O(chunks) round trips instead of O(tables).

    def get_multi_columns(
        self,
        connection: Any,
        *,
        schema: str | None = None,
        filter_names: Any = None,
        scope: Any = reflection.ObjectScope.DEFAULT,
        kind: Any = reflection.ObjectKind.ANY,
        **kw: Any,
    ) -> Generator[tuple[TableKey, Any], Any, None]:
        candidates = self._multi_candidates(
            connection,
            schema=schema,
            filter_names=filter_names,
            scope=scope,
            kind=kind,
            kw=kw,
        )
        if not candidates:
            return
        schema_name = self._reflection_schema(connection, schema)
        grouped: dict[str, list[Any]] = {}
        normalized = [self.normalize_name(name) for name in candidates]
        for chunk in self._chunks(normalized):
            rows = connection.exec_driver_sql(
                "SELECT name, attname, format_type, attnotnull, coldefault, "
                "description FROM _v_relation_column "
                f"WHERE schema = ? AND name IN ({self._in_placeholders(len(chunk))}) "
                "ORDER BY name, attnum",
                (schema_name, *chunk),
            ).fetchall()
            for row in rows:
                grouped.setdefault(str(row[0]), []).append(row)
        for candidate in candidates:
            rows = grouped.get(self.normalize_name(candidate))
            if rows is None:
                continue
            yield (schema, candidate), self._columns_from_rows(rows)

    def get_multi_pk_constraint(
        self,
        connection: Any,
        *,
        schema: str | None = None,
        filter_names: Any = None,
        scope: Any = reflection.ObjectScope.DEFAULT,
        kind: Any = reflection.ObjectKind.ANY,
        **kw: Any,
    ) -> Generator[tuple[TableKey, Any], Any, None]:
        candidates = self._multi_candidates(
            connection,
            schema=schema,
            filter_names=filter_names,
            scope=scope,
            kind=kind,
            kw=kw,
        )
        if not candidates:
            return
        schema_name = self._reflection_schema(connection, schema)
        grouped = self._multi_keydata(connection, schema_name, candidates, "p")
        for candidate in candidates:
            yield (schema, candidate), self._pk_from_rows(
                grouped.get(self.normalize_name(candidate), [])
            )

    def get_multi_unique_constraints(
        self,
        connection: Any,
        *,
        schema: str | None = None,
        filter_names: Any = None,
        scope: Any = reflection.ObjectScope.DEFAULT,
        kind: Any = reflection.ObjectKind.ANY,
        **kw: Any,
    ) -> Generator[tuple[TableKey, Any], Any, None]:
        candidates = self._multi_candidates(
            connection,
            schema=schema,
            filter_names=filter_names,
            scope=scope,
            kind=kind,
            kw=kw,
        )
        if not candidates:
            return
        schema_name = self._reflection_schema(connection, schema)
        grouped = self._multi_keydata(connection, schema_name, candidates, "u")
        for candidate in candidates:
            yield (schema, candidate), self._unique_from_rows(
                grouped.get(self.normalize_name(candidate), [])
            )

    def get_multi_foreign_keys(
        self,
        connection: Any,
        *,
        schema: str | None = None,
        filter_names: Any = None,
        scope: Any = reflection.ObjectScope.DEFAULT,
        kind: Any = reflection.ObjectKind.ANY,
        **kw: Any,
    ) -> Generator[tuple[TableKey, Any], Any, None]:
        candidates = self._multi_candidates(
            connection,
            schema=schema,
            filter_names=filter_names,
            scope=scope,
            kind=kind,
            kw=kw,
        )
        if not candidates:
            return
        schema_name = self._reflection_schema(connection, schema)
        grouped = self._multi_keydata(connection, schema_name, candidates, "f")
        for candidate in candidates:
            yield (schema, candidate), self._fk_from_rows(
                connection,
                schema,
                grouped.get(self.normalize_name(candidate), []),
            )

    def get_multi_indexes(
        self,
        connection: Any,
        *,
        schema: str | None = None,
        filter_names: Any = None,
        scope: Any = reflection.ObjectScope.DEFAULT,
        kind: Any = reflection.ObjectKind.ANY,
        **kw: Any,
    ) -> Generator[tuple[TableKey, Any], Any, None]:
        candidates = self._multi_candidates(
            connection,
            schema=schema,
            filter_names=filter_names,
            scope=scope,
            kind=kind,
            kw=kw,
        )
        for candidate in candidates:
            yield (schema, candidate), []

    def get_multi_check_constraints(
        self,
        connection: Any,
        *,
        schema: str | None = None,
        filter_names: Any = None,
        scope: Any = reflection.ObjectScope.DEFAULT,
        kind: Any = reflection.ObjectKind.ANY,
        **kw: Any,
    ) -> Generator[tuple[TableKey, Any], Any, None]:
        candidates = self._multi_candidates(
            connection,
            schema=schema,
            filter_names=filter_names,
            scope=scope,
            kind=kind,
            kw=kw,
        )
        for candidate in candidates:
            yield (schema, candidate), []

    def get_multi_table_comment(
        self,
        connection: Any,
        *,
        schema: str | None = None,
        filter_names: Any = None,
        scope: Any = reflection.ObjectScope.DEFAULT,
        kind: Any = reflection.ObjectKind.ANY,
        **kw: Any,
    ) -> Generator[tuple[TableKey, Any], Any, None]:
        candidates = self._multi_candidates(
            connection,
            schema=schema,
            filter_names=filter_names,
            scope=scope,
            kind=kind,
            kw=kw,
        )
        if not candidates:
            return
        schema_name = self._reflection_schema(connection, schema)
        comments: dict[str, str | None] = {}
        normalized = [self.normalize_name(name) for name in candidates]
        for chunk in self._chunks(normalized):
            placeholders = self._in_placeholders(len(chunk))
            for row in connection.exec_driver_sql(
                "SELECT tablename, description FROM _v_table "
                f"WHERE schema = ? AND tablename IN ({placeholders})",
                (schema_name, *chunk),
            ).fetchall():
                comments.setdefault(
                    str(row[0]), None if row[1] is None else str(row[1])
                )
            for row in connection.exec_driver_sql(
                "SELECT viewname, description FROM _v_view "
                f"WHERE schema = ? AND viewname IN ({placeholders})",
                (schema_name, *chunk),
            ).fetchall():
                comments.setdefault(
                    str(row[0]), None if row[1] is None else str(row[1])
                )
        for candidate in candidates:
            comment: ReflectedTableComment = {
                "text": comments.get(self.normalize_name(candidate))
            }
            yield (schema, candidate), comment

    def get_multi_table_options(
        self,
        connection: Any,
        *,
        schema: str | None = None,
        filter_names: Any = None,
        scope: Any = reflection.ObjectScope.DEFAULT,
        kind: Any = reflection.ObjectKind.ANY,
        **kw: Any,
    ) -> Generator[tuple[TableKey, Any], Any, None]:
        candidates = self._multi_candidates(
            connection,
            schema=schema,
            filter_names=filter_names,
            scope=scope,
            kind=kind,
            kw=kw,
        )
        if not candidates:
            return
        schema_name = self._reflection_schema(connection, schema)
        normalized = [self.normalize_name(name) for name in candidates]
        distribute: dict[str, list[str]] = {}
        organize: dict[str, list[str]] = {}
        distmethods: dict[str, tuple[Any, Any]] = {}
        for chunk in self._chunks(normalized):
            placeholders = self._in_placeholders(len(chunk))
            for row in connection.exec_driver_sql(
                "SELECT tablename, attname FROM _v_table_dist_map "
                f"WHERE schema = ? AND tablename IN ({placeholders}) "
                "ORDER BY tablename, distseqno",
                (schema_name, *chunk),
            ).fetchall():
                distribute.setdefault(str(row[0]), []).append(str(row[1]))
            for row in connection.exec_driver_sql(
                "SELECT tablename, attname FROM _v_table_organize_column "
                f"WHERE schema = ? AND tablename IN ({placeholders}) "
                "ORDER BY tablename, orgseqno",
                (schema_name, *chunk),
            ).fetchall():
                organize.setdefault(str(row[0]), []).append(str(row[1]))
            for row in connection.exec_driver_sql(
                "SELECT tablename, objtype, reldistmethod FROM _v_table "
                f"WHERE schema = ? AND tablename IN ({placeholders})",
                (schema_name, *chunk),
            ).fetchall():
                distmethods[str(row[0])] = (row[1], row[2])
        for candidate in candidates:
            key = self.normalize_name(candidate)
            objtype, distmethod = distmethods.get(key, (None, None))
            yield (schema, candidate), self._options_from_parts(
                distribute.get(key, []),
                organize.get(key, []),
                objtype=objtype,
                distmethod=distmethod,
            )


__all__ = ["NetezzaDialect"]

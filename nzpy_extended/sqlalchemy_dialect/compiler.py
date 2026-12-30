"""SQL and DDL compilers for the Netezza dialect."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Table, util
from sqlalchemy.engine import default
from sqlalchemy.exc import CompileError
from sqlalchemy.sql import compiler
from sqlalchemy.sql.schema import Sequence

from .types import MAX_CHAR_LENGTH, MAX_NCHAR_LENGTH


class NetezzaIdentifierPreparer(compiler.IdentifierPreparer):
    """Quote identifiers using Netezza's reserved words.

    Unquoted identifiers fold to upper case on the server; SQLAlchemy's normal
    quoting rules already preserve this for names that need quoting.  Names
    supplied as :class:`~sqlalchemy.sql.elements.quoted_name` with ``quote=True``
    stay exact.
    """

    reserved_words = compiler.IdentifierPreparer.reserved_words | {
        "collect",
        "distribute",
        "external",
        "groom",
        "include",
        "limit",
        "materialized",
        "organize",
        "sip",
        "statistics",
        "vector",
        "zone",
    }


class NetezzaExecutionContext(default.DefaultExecutionContext):
    """Execution context that knows how to fire a Netezza sequence."""

    def create_server_side_cursor(self) -> Any:
        if not self.dialect.supports_server_side_cursors:
            raise NotImplementedError()
        return self._dbapi_connection.cursor(server_side=True)

    def fire_sequence(self, seq: Sequence, type_: Any) -> int:
        """Run ``SELECT NEXT VALUE FOR seq`` for a column default."""
        statement = (
            "SELECT NEXT VALUE FOR "
            + self.identifier_preparer.format_sequence(seq)
        )
        value = self._execute_scalar(statement, type_)
        return int(value)


class NetezzaSQLCompiler(compiler.SQLCompiler):
    """Compile SQL expressions against Netezza."""

    def visit_sequence(self, sequence: Sequence, **kw: Any) -> str:
        """Render a sequence fetch as ``NEXT VALUE FOR schema.name``.

        Netezza has no ``nextval()`` function; ``NEXT VALUE FOR`` is the only
        supported spelling.
        """
        return "NEXT VALUE FOR " + self.preparer.format_sequence(sequence)


class NetezzaTypeCompiler(compiler.GenericTypeCompiler):
    """Render SQLAlchemy types using Netezza DDL spellings."""

    def visit_BYTEINT(self, type_: Any, **kw: Any) -> str:
        return "BYTEINT"

    def visit_NCHAR(self, type_: Any, **kw: Any) -> str:
        return self._render_char(
            type_,
            "NATIONAL CHARACTER",
            MAX_NCHAR_LENGTH,
            default_length=1,
        )

    def visit_NVARCHAR(self, type_: Any, **kw: Any) -> str:
        return self._render_char(
            type_, "NATIONAL CHARACTER VARYING", MAX_NCHAR_LENGTH
        )

    def visit_VARBINARY(self, type_: Any, **kw: Any) -> str:
        return self._render_char(type_, "BINARY VARYING", MAX_CHAR_LENGTH)

    def visit_ST_GEOMETRY(self, type_: Any, **kw: Any) -> str:
        length = getattr(type_, "length", None)
        return f"ST_GEOMETRY({length})" if length else "ST_GEOMETRY"

    def visit_NETEZZA_INTERVAL(self, type_: Any, **kw: Any) -> str:
        return "INTERVAL"

    # -- generic types whose default spelling Netezza rejects or normalizes ---

    def visit_VARCHAR(self, type_: Any, **kw: Any) -> str:
        # A size is mandatory for varying character columns on Netezza.
        return self._render_char(type_, "VARCHAR", MAX_CHAR_LENGTH)

    def visit_CHAR(self, type_: Any, **kw: Any) -> str:
        return self._render_char(
            type_, "CHAR", MAX_CHAR_LENGTH, default_length=1
        )

    def visit_TEXT(self, type_: Any, **kw: Any) -> str:
        # Netezza has no TEXT type; the widest VARCHAR is the faithful mapping.
        return f"VARCHAR({MAX_CHAR_LENGTH})"

    def visit_FLOAT(self, type_: Any, **kw: Any) -> str:
        # Netezza rejects FLOAT(precision); FLOAT is an alias for DOUBLE.
        return "DOUBLE PRECISION"

    def visit_DOUBLE(self, type_: Any, **kw: Any) -> str:
        return "DOUBLE PRECISION"

    def visit_TIMESTAMP(self, type_: Any, **kw: Any) -> str:
        return "TIMESTAMP"

    def visit_DATETIME(self, type_: Any, **kw: Any) -> str:
        return "TIMESTAMP"

    def visit_BINARY(self, type_: Any, **kw: Any) -> str:
        return self._render_char(type_, "BINARY VARYING", MAX_CHAR_LENGTH)

    def visit_large_binary(self, type_: Any, **kw: Any) -> str:
        return self._render_char(type_, "BINARY VARYING", MAX_CHAR_LENGTH)

    def visit_BLOB(self, type_: Any, **kw: Any) -> str:
        return self._render_char(type_, "BINARY VARYING", MAX_CHAR_LENGTH)

    def _render_char(
        self,
        type_: Any,
        spelling: str,
        maximum: int,
        default_length: int | None = None,
    ) -> str:
        length = getattr(type_, "length", None)
        if length is None:
            length = maximum if default_length is None else default_length
        if length > maximum:
            raise CompileError(
                f"{spelling} length {length} exceeds the server maximum "
                f"of {maximum}"
            )
        return f"{spelling}({length})"


class NetezzaDDLCompiler(compiler.DDLCompiler):
    """DDL compiler with Netezza distribution/organization clauses."""

    def _column_list(self, option: str, columns: Any) -> str:
        if isinstance(columns, str):
            columns = [columns]
        names = list(columns)
        if not names:
            raise CompileError(
                f"netezza_{option} requires at least one column"
            )
        return ", ".join(self.preparer.quote(column) for column in names)

    def visit_create_index(
        self,
        create: Any,
        include_schema: Any = False,
        include_table_schema: Any = True,
        **kw: Any,
    ) -> str:
        """Skip ``CREATE INDEX``: Netezza has no SQL indexes.

        ``DataFrame.to_sql`` creates an index for the default ``index=True``.
        Returning an empty statement (skipped by the dialect's ``do_execute``)
        lets that call succeed while warning that the index was not created.
        """
        index = create.element
        name = getattr(index, "name", None) or getattr(
            getattr(index, "table", None), "name", None
        )
        util.warn(
            f"Netezza does not support indexes; skipping CREATE INDEX "
            f"for {name!r}. Pass index=False to DataFrame.to_sql to avoid "
            f"the extra index column and this warning."
        )
        return ""

    def visit_drop_index(self, drop: Any, **kw: Any) -> str:
        index = drop.element
        name = getattr(index, "name", None)
        util.warn(
            f"Netezza does not support indexes; skipping DROP INDEX "
            f"for {name!r}"
        )
        return ""

    def post_create_table(  # pyright: ignore[reportIncompatibleMethodOverride]
        self, table: Table
    ) -> str:
        clauses: list[str] = []
        distribute_on = table.dialect_options["netezza"].get("distribute_on")
        if distribute_on is not None:
            if (
                isinstance(distribute_on, str)
                and distribute_on.strip().upper() == "RANDOM"
            ):
                clauses.append("DISTRIBUTE ON RANDOM")
            else:
                clauses.append(
                    f"DISTRIBUTE ON ({self._column_list('distribute_on', distribute_on)})"
                )
        organize_on = table.dialect_options["netezza"].get("organize_on")
        if organize_on is not None:
            clauses.append(
                f"ORGANIZE ON ({self._column_list('organize_on', organize_on)})"
            )
        return (" " + " ".join(clauses)) if clauses else ""


__all__ = [
    "NetezzaIdentifierPreparer",
    "NetezzaExecutionContext",
    "NetezzaSQLCompiler",
    "NetezzaTypeCompiler",
    "NetezzaDDLCompiler",
]

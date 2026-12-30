"""Alembic implementation for the Netezza dialect.

Importing this module registers :class:`NetezzaImpl` with Alembic's
``DefaultImpl`` registry under the ``netezza`` dialect name. Alembic
environments for Netezza must import it once (the templates in
``examples/27_alembic`` do)::

    import nzpy_extended.sqlalchemy_dialect.alembic_impl  # noqa: F401
"""

from __future__ import annotations

from typing import Any

from alembic import util
from alembic.ddl.impl import DefaultImpl
from sqlalchemy.sql import sqltypes


class NetezzaImpl(DefaultImpl):
    """Alembic migration implementation for IBM Netezza (NPS)."""

    __dialect__ = "netezza"

    transactional_ddl = False
    type_synonyms = DefaultImpl.type_synonyms + (
        {"FLOAT", "DOUBLE PRECISION"},
        {"VARCHAR", "CHARACTER VARYING"},
        {"CHAR", "CHARACTER"},
    )

    def create_index(self, index: Any, **kw: Any) -> None:
        raise util.CommandError(
            "Netezza does not support CREATE INDEX; model unique "
            "constraints instead of Index objects"
        )

    def drop_index(self, index: Any, **kw: Any) -> None:
        raise util.CommandError(
            "Netezza does not support DROP INDEX; indexes are not modelled"
        )

    def _commit_open_transaction(self) -> None:
        # Netezza rejects ADD/DROP COLUMN inside a transaction block
        # ("Add column may not be called in a transaction block"), so the
        # open transaction is committed first.  Migrations using those
        # operations are therefore not atomic on Netezza.
        connection = self.connection
        if connection is None:
            return
        if connection.in_transaction():
            connection.commit()
            return
        # A driver-level transaction can exist without a SQLAlchemy one
        # (for example left by a pool pre-ping on older pools); roll the
        # native connection back so the server is not in a transaction.
        try:
            driver = connection.connection.driver_connection
        except Exception:
            return
        if driver is None:
            return
        native = getattr(driver, "_conn", driver)
        native = getattr(native, "_connection", native)
        if getattr(native, "in_transaction", False) and not getattr(
            driver, "autocommit", True
        ):
            driver.rollback()

    def _run_outside_transaction(self, fn: Any) -> None:
        self._commit_open_transaction()
        connection = self.connection
        if connection is None:
            fn()
            return
        connection.execution_options(isolation_level="AUTOCOMMIT")
        try:
            fn()
        finally:
            if connection.in_transaction():
                connection.commit()
            connection.execution_options(isolation_level="READ COMMITTED")

    def add_column(self, table_name: str, column: Any, **kw: Any) -> None:
        self._run_outside_transaction(
            lambda: DefaultImpl.add_column(self, table_name, column, **kw)
        )

    def drop_column(  # pyright: ignore[reportIncompatibleMethodOverride]
        self, table_name: Any, column: Any, **kw: Any
    ) -> None:
        # Netezza requires an explicit DROP behaviour (RESTRICT | CASCADE);
        # Alembic's default DROP COLUMN omits it and the server rejects it.
        # Alembic's base parameter is named ``column`` and may carry a
        # Column object instead of a plain name.
        schema = kw.get("schema")
        preparer = self.dialect.identifier_preparer
        table_label = getattr(table_name, "name", table_name)
        column_label = getattr(column, "name", column)

        def _drop() -> None:
            self._exec(
                "ALTER TABLE "
                f"{self._format_table(str(table_label), schema)} "
                f"DROP COLUMN {preparer.quote(str(column_label))} CASCADE"
            )

        self._run_outside_transaction(_drop)

    def _format_table(self, table_name: str, schema: str | None) -> str:
        preparer = self.dialect.identifier_preparer
        if schema:
            return f"{preparer.quote(schema)}.{preparer.quote(table_name)}"
        return preparer.quote(table_name)

    def alter_column(
        self,
        table_name: str,
        column_name: str,
        *,
        nullable: bool | None = None,
        server_default: Any = False,
        name: str | None = None,
        type_: Any = None,
        schema: str | None = None,
        autoincrement: bool | None = None,
        comment: Any = False,
        existing_comment: str | None = None,
        existing_type: Any = None,
        existing_server_default: Any = None,
        existing_nullable: bool | None = None,
        existing_autoincrement: bool | None = None,
        **kw: Any,
    ) -> None:
        if nullable is not None:
            raise util.CommandError(
                "Netezza does not support changing column nullability "
                "with ALTER TABLE; recreate the table or column instead"
            )

        if type_ is not None:
            type_instance = sqltypes.to_instance(type_)
            type_sql = self.dialect.type_compiler.process(type_instance)
            preparer = self.dialect.identifier_preparer
            self._exec(
                f"ALTER TABLE {self._format_table(table_name, schema)} "
                f"MODIFY COLUMN {preparer.quote(column_name)} {type_sql}"
            )

        super().alter_column(
            table_name,
            column_name,
            nullable=None,
            server_default=server_default,
            name=name,
            type_=None,
            schema=schema,
            autoincrement=autoincrement,
            comment=comment,
            existing_comment=existing_comment,
            existing_type=existing_type,
            existing_server_default=existing_server_default,
            existing_nullable=existing_nullable,
            existing_autoincrement=existing_autoincrement,
            **kw,
        )


__all__ = ["NetezzaImpl"]

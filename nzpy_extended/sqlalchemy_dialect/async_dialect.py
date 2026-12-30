"""Native asyncio SQLAlchemy dialect for ``nzpy_extended``.

SQLAlchemy's asyncio bridge expects a synchronous DB-API facade. The adapter
classes below wrap the driver's native async connection and cursor in that
facade using SQLAlchemy's greenlet helpers, so the regular ``NetezzaDialect``
compilers and reflection code can be reused unchanged.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.connectors.asyncio import (
    AsyncAdapt_dbapi_connection,
    AsyncAdapt_dbapi_ss_cursor,
)
from sqlalchemy.pool import AsyncAdaptedQueuePool
from sqlalchemy.util.concurrency import await_only

from .dialect import NetezzaDialect

_ERROR_NAMES = (
    "Warning",
    "Error",
    "InterfaceError",
    "DataError",
    "DatabaseError",
    "OperationalError",
    "IntegrityError",
    "InternalError",
    "ProgrammingError",
    "NotSupportedError",
    "ConnectionClosedError",
)

_TYPE_NAMES = ("Binary", "STRING", "NUMBER", "BINARY", "DATETIME")


class AsyncAdapt_nzpy_dbapi:
    """A synchronous DB-API facade over the native async driver module."""

    def __init__(self, module: Any) -> None:
        from nzpy_extended import exceptions as nzpy_exceptions

        self.module = module
        self.paramstyle = module.paramstyle
        for name in _ERROR_NAMES:
            setattr(self, name, getattr(nzpy_exceptions, name))
        for name in _TYPE_NAMES:
            if hasattr(module, name):
                setattr(self, name, getattr(module, name))

    def __getattr__(self, name: str) -> Any:
        return getattr(self.module, name)

    def connect(self, *args: Any, **kwargs: Any) -> Any:
        return AsyncAdapt_nzpy_connection(
            self,
            await_only(self.module.connect(*args, **kwargs)),
        )


class AsyncAdapt_nzpy_ss_cursor(AsyncAdapt_dbapi_ss_cursor):
    """Server-side cursor adapted to the driver's fetch signatures."""

    def fetchmany(self, size: Any = None) -> Any:
        # Driver Cursor.fetchmany takes ``num`` positionally; the generic
        # adapter passes ``size=`` by keyword.  Use await_only directly:
        # SQLAlchemy 2.0 cursors expose ``await_`` per instance, 2.1 uses a
        # module-level helper.
        return await_only(self._cursor.fetchmany(size))


class AsyncAdapt_nzpy_connection(AsyncAdapt_dbapi_connection):
    """Expose the driver's async connection through the DB-API facade."""

    _ss_cursor_cls = AsyncAdapt_nzpy_ss_cursor

    @property
    def autocommit(self) -> bool:
        return bool(getattr(self._connection, "autocommit"))

    @autocommit.setter
    def autocommit(self, value: bool) -> None:
        setattr(self._connection, "autocommit", value)

    @property
    def in_transaction(self) -> bool:
        return bool(getattr(self._connection, "in_transaction"))


class NetezzaAsyncDialect(NetezzaDialect):
    """Async SQLAlchemy dialect backed by the native async driver."""

    driver = "nzpy_extended_async"
    is_async = True

    # Defined on this class (not only inherited) so SQLAlchemy's
    # statement-cache warning check sees the explicit opt-out.
    supports_statement_cache = False
    supports_server_side_cursors = True

    @classmethod
    def import_dbapi(cls) -> Any:
        import nzpy_extended

        return AsyncAdapt_nzpy_dbapi(nzpy_extended)

    @classmethod
    def get_pool_class(cls, url: Any) -> type[Any]:
        return AsyncAdaptedQueuePool

    def get_driver_connection(self, connection: Any) -> Any:
        # Unwrap the AsyncAdapt facade to the native async connection, so
        # ``AsyncConnection.get_raw_connection().driver_connection`` is the
        # driver's ``nzpy_extended.Connection`` rather than the adapter.
        return getattr(connection, "_connection", connection)


__all__ = [
    "AsyncAdapt_nzpy_connection",
    "AsyncAdapt_nzpy_dbapi",
    "AsyncAdapt_nzpy_ss_cursor",
    "NetezzaAsyncDialect",
]

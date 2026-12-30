"""Database-free coverage for the native asyncio Netezza dialect."""

from __future__ import annotations

import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("greenlet")

from sqlalchemy.dialects import registry
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import AsyncAdaptedQueuePool

import nzpy_extended
from nzpy_extended import exceptions as nzpy_exceptions
from nzpy_extended.sqlalchemy_dialect import NetezzaAsyncDialect
from nzpy_extended.sqlalchemy_dialect.async_dialect import AsyncAdapt_nzpy_dbapi

registry.register(
    "netezza.nzpy_extended_async",
    "nzpy_extended.sqlalchemy_dialect",
    "NetezzaAsyncDialect",
)
registry.register(
    "netezza.async",
    "nzpy_extended.sqlalchemy_dialect",
    "NetezzaAsyncDialect",
)

pytestmark = pytest.mark.unit


def test_async_dialect_flags() -> None:
    dialect = NetezzaAsyncDialect()

    assert dialect.name == "netezza"
    assert dialect.driver == "nzpy_extended_async"
    assert dialect.is_async is True
    assert dialect.default_paramstyle == "qmark"
    assert dialect.supports_statement_cache is False
    assert dialect.supports_savepoints is False
    assert dialect.supports_server_side_cursors is True
    assert (
        dialect.get_pool_class(
            make_url("netezza+nzpy_extended_async://user:pass@host/db")
        )
        is AsyncAdaptedQueuePool
    )


def test_async_adapter_exposes_driver_errors_and_types() -> None:
    adapter = AsyncAdapt_nzpy_dbapi(nzpy_extended)

    assert adapter.paramstyle == "qmark"
    assert adapter.Error is nzpy_exceptions.Error
    assert adapter.InterfaceError is nzpy_exceptions.InterfaceError
    assert adapter.DatabaseError is nzpy_exceptions.DatabaseError
    assert (
        adapter.ConnectionClosedError
        is nzpy_exceptions.ConnectionClosedError
    )
    assert adapter.Binary is nzpy_extended.Binary


def test_async_dialect_unwraps_native_connection() -> None:
    dialect = NetezzaAsyncDialect()

    class FakeNative:
        pass

    class FakeAdapted:
        _connection = FakeNative()

    adapted = FakeAdapted()
    assert dialect.get_driver_connection(adapted) is adapted._connection


def test_create_async_engine_uses_registered_dialect() -> None:
    engine = create_async_engine(
        "netezza+nzpy_extended_async://user:password@host:5480/database"
    )
    try:
        assert engine.dialect.name == "netezza"
        assert engine.dialect.driver == "nzpy_extended_async"
        assert engine.dialect.is_async is True
        assert isinstance(engine.sync_engine.pool, AsyncAdaptedQueuePool)
    finally:
        engine.sync_engine.dispose()


def test_create_async_engine_accepts_short_name() -> None:
    engine = create_async_engine(
        "netezza+async://user:password@host:5480/database"
    )
    try:
        assert engine.dialect.driver == "nzpy_extended_async"
        assert engine.dialect.is_async is True
    finally:
        engine.sync_engine.dispose()

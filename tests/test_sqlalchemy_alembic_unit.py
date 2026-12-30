"""Unit coverage for the Alembic Netezza implementation."""

from __future__ import annotations

import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("alembic")

from alembic import util as alembic_util
from alembic.ddl.impl import DefaultImpl

import nzpy_extended.sqlalchemy_dialect.alembic_impl as alembic_impl
from nzpy_extended.sqlalchemy_dialect import NetezzaDialect

pytestmark = pytest.mark.unit


def test_impl_is_registered_for_netezza() -> None:
    assert DefaultImpl.get_by_dialect(NetezzaDialect()) is alembic_impl.NetezzaImpl


def test_create_index_is_rejected_with_clear_message() -> None:
    impl = alembic_impl.NetezzaImpl.__new__(alembic_impl.NetezzaImpl)

    with pytest.raises(alembic_util.CommandError, match="CREATE INDEX"):
        impl.create_index(None)  # type: ignore[arg-type]


def test_isolation_levels_toggle_driver_autocommit() -> None:
    class FakeConnection:
        autocommit = False

    dialect = NetezzaDialect()
    connection = FakeConnection()

    assert dialect.get_isolation_level_values(connection) == [
        "AUTOCOMMIT",
        "READ COMMITTED",
    ]
    assert dialect.get_isolation_level(connection) == "READ COMMITTED"
    dialect.set_isolation_level(connection, "AUTOCOMMIT")
    assert connection.autocommit is True
    assert dialect.detect_autocommit_setting(connection) is True
    dialect.set_isolation_level(connection, "READ COMMITTED")
    assert connection.autocommit is False

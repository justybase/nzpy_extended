"""Regression tests for external-table statement context ownership."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

import pytest

from nzpy_extended._protocol import ProtocolHandler

pytestmark = pytest.mark.unit


class _FakeExtab:
    def __init__(self) -> None:
        self.finished = 0

    async def finish_statement(self) -> None:
        self.finished += 1


def _handler() -> tuple[ProtocolHandler, Any, _FakeExtab]:
    extab = _FakeExtab()
    conn = SimpleNamespace(
        log=logging.getLogger("test"),
        _extab=extab,
        _extab_context=object(),
        _extab_paths=frozenset(),
    )
    handler = ProtocolHandler(conn)

    async def fake_read_result_frames(cursor: Any) -> Any:
        yield "ROW_DESCRIPTION"

    handler._read_result_frames = fake_read_result_frames  # type: ignore[method-assign]
    return handler, conn, extab


@pytest.mark.asyncio
async def test_stale_result_generator_does_not_clear_new_extab_context() -> None:
    handler, conn, extab = _handler()
    old_generator = handler._connNextResultSetGenerator(None)  # type: ignore[arg-type]
    assert await old_generator.__anext__() == "ROW_DESCRIPTION"

    # A new statement has installed its own authorization context; finalizing
    # the stale generator must not clear it.
    conn._extab_context = object()
    await old_generator.aclose()
    assert extab.finished == 0

    current_generator = handler._connNextResultSetGenerator(None)  # type: ignore[arg-type]
    assert await current_generator.__anext__() == "ROW_DESCRIPTION"
    await current_generator.aclose()
    assert extab.finished == 1

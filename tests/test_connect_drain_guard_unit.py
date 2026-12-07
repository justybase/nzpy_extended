"""connect() must not assume its setup result was fully consumed.

``connect()`` ends with an unconditional ``_read(4)`` that expects the wire to
sit on the trailing padding after ReadyForQuery. A caller that reads the last
setup statement with ``fetchone()`` stops at COMMAND_COMPLETE with the rest of
the result still queued, so that blind read would consume row bytes and
desynchronise the stream ("Unknown backend message b'\\xff'").

The guard drains any still-active result generator before the padding read.
"""

from __future__ import annotations

import inspect
from collections import deque

import pytest

from nzpy_extended import core

pytestmark = pytest.mark.unit


class _FakeStream:
    def __init__(self, chunks):
        self.chunks = deque(chunks)

    @property
    def buffered_available(self) -> int:
        return 0

    def has_buffered_non_null(self) -> bool:
        return False

    async def read(self, n):
        chunk = self.chunks.popleft()
        assert len(chunk) == n, (n, chunk)
        return chunk


def _connection_with(chunks):
    conn = core.Connection()
    conn._stream = _FakeStream(chunks)
    conn._dirty_socket = False
    conn._frame_in_progress = False
    conn._peek_socket_bytes = lambda: b""  # type: ignore[method-assign]
    conn._read = conn._stream.read
    return conn


def _guard_and_read(conn):
    """The tail of connect(), extracted so it can run against a fake stream."""
    async def run():
        active_gen = getattr(conn, "_active_generator", None)
        if active_gen is not None:
            await conn.drain_protocol_generator(active_gen)
        return await conn._read(4)
    return run()


@pytest.mark.asyncio
async def test_pending_generator_is_drained_before_the_padding_read():
    """A partially-consumed setup result must not be read as padding."""
    conn = _connection_with([b"\x00\x00\x00\x00"])
    drained = []

    async def fake_generator():
        yield "DATA_ROW"
        yield "READY_FOR_QUERY"

    conn._active_generator = fake_generator()
    original = conn.drain_protocol_generator

    async def tracked(generator):
        drained.append(generator)
        await original(generator)

    conn.drain_protocol_generator = tracked  # type: ignore[method-assign]

    padding = await _guard_and_read(conn)

    assert drained, "the pending generator was not drained"
    assert conn._active_generator is None
    assert padding == b"\x00\x00\x00\x00"


@pytest.mark.asyncio
async def test_no_generator_makes_the_padding_read_unconditional():
    """With nothing pending, connect() still performs its trailing read."""
    conn = _connection_with([b"\x00\x00\x00\x00"])
    conn._active_generator = None

    drained = []

    async def tracked(generator):
        drained.append(generator)

    conn.drain_protocol_generator = tracked  # type: ignore[method-assign]

    padding = await _guard_and_read(conn)

    assert padding == b"\x00\x00\x00\x00"
    assert drained == []


def test_connect_drains_before_the_trailing_read():
    """Pin the order in the source: drain, then read."""
    source = inspect.getsource(core.Connection.connect)
    tail = source[source.rindex("self.commandNumber = 0"):]
    guard = tail.index("drain_protocol_generator")
    read = tail.index("await self._read(4)")
    assert guard < read, "the trailing _read(4) is not guarded"

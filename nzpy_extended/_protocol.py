"""Wire-protocol message handlers and the main result-set generator.

``ProtocolHandler`` owns:
  - All ``handle_*`` methods that process individual wire-protocol messages
  - The ``message_types`` dispatch dictionary
  - The long-running async generator ``_connNextResultSetGenerator``
  - ``_drain_socket``
  - ``handle_messages``, ``close_prepared_statement``, ``_send_message``
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncGenerator
from typing import TYPE_CHECKING, Any, cast

from ._errors import error_from_response
from .exceptions import (
    ConnectionClosedError,
    DataError,
    InterfaceError,
    InternalError,
    OperationalError,
    ProgrammingError,
)
from .protocol import (
    BIND_COMPLETE,
    CLOSE,
    CLOSE_COMPLETE,
    COMMAND_COMPLETE,
    CONN_EXECUTING,
    COPY_DATA,
    COPY_DONE,
    COPY_DONE_MSG,
    COPY_IN_RESPONSE,
    COPY_OUT_RESPONSE,
    DATA_ROW,
    EMPTY_QUERY_RESPONSE,
    ERROR_RESPONSE,
    EXECUTE_MSG,
    FLUSH_MSG,
    IDLE,
    NOTICE_RESPONSE,
    NOTIFICATION_RESPONSE,
    NO_DATA,
    NULL_BYTE,
    PARAMETER_DESCRIPTION,
    PARAMETER_STATUS,
    PARSE_COMPLETE,
    PORTAL_SUSPENDED,
    READY_FOR_QUERY,
    ROW_DESCRIPTION,
    STATEMENT,
    SYNC_MSG,
)
from .types import DbosTupleDesc, Interval
from .utils import (
    bh_unpack,
    c_unpack,
    ci_unpack,
    h_unpack,
    i_pack,
    i_unpack,
    ihic_unpack,
    pg_to_py_encodings,
)
from ._serializers import build_pg_types, build_py_types
from . import _native

# Command tag of a statement ignored inside an aborted transaction block.
ABORT_STATE_TAG = b"*ABORT STATE*"


async def _finish_external_statement(conn: Any) -> None:
    """Close/delete any pending unload and clear the statement's authorization."""
    extab = getattr(conn, "_extab", None)
    if extab is None:
        return
    try:
        await extab.finish_statement()
    except Exception as exc:
        log = getattr(conn, "log", None)
        if log is not None:
            log.debug("Error cleaning up external-table state: %s", exc, exc_info=True)


# Every message type the result reader understands (plus NUL padding).
RESULT_MESSAGE_CODES = frozenset({
    COMMAND_COMPLETE, READY_FOR_QUERY, ERROR_RESPONSE, ROW_DESCRIPTION, DATA_ROW,
    NOTICE_RESPONSE, b"L", b"0", b"A", b"P", b"X", b"Y", b"u", b"U", b"l", b"x",
    b"e", b"I", b"s", b"\x00",
})

# Longest stretch the result reader may run without giving the event loop a turn.
_LOOP_YIELD_INTERVAL_S = 0.005


def _backend_text(data: bytes, encoding: str) -> str:
    """Decode informational server text (notices, errors, logs) without raising.

    The length prefix has already been consumed, so the session stays in sync;
    a bad byte must not turn an informational message into a bare Python error.
    """
    return str(data, encoding, "replace")

if TYPE_CHECKING:
    from .core import Connection, Cursor


class ProtocolHandler:
    """Handles wire-protocol message parsing and response dispatch.

    Created by ``Connection`` and stored as ``self._protocol``.
    """

    def __init__(self, conn: Connection) -> None:
        self._conn = conn
        self.message_types: dict[bytes, Any] = {
            PARAMETER_STATUS: self.handle_PARAMETER_STATUS,
            READY_FOR_QUERY: self.handle_READY_FOR_QUERY,
            ROW_DESCRIPTION: self.handle_ROW_DESCRIPTION,
            ERROR_RESPONSE: self.handle_ERROR_RESPONSE,
            EMPTY_QUERY_RESPONSE: self.handle_EMPTY_QUERY_RESPONSE,
            DATA_ROW: self.handle_DATA_ROW,
            COMMAND_COMPLETE: self.handle_COMMAND_COMPLETE,
            PARSE_COMPLETE: self.handle_PARSE_COMPLETE,
            BIND_COMPLETE: self.handle_BIND_COMPLETE,
            CLOSE_COMPLETE: self.handle_CLOSE_COMPLETE,
            PORTAL_SUSPENDED: self.handle_PORTAL_SUSPENDED,
            NO_DATA: self.handle_NO_DATA,
            PARAMETER_DESCRIPTION: self.handle_PARAMETER_DESCRIPTION,
            NOTIFICATION_RESPONSE: self.handle_NOTIFICATION_RESPONSE,
            COPY_DONE: self.handle_COPY_DONE,
            COPY_DATA: self.handle_COPY_DATA,
            COPY_IN_RESPONSE: self.handle_COPY_IN_RESPONSE,
            COPY_OUT_RESPONSE: self.handle_COPY_OUT_RESPONSE,
        }

    # ------------------------------------------------------------------
    # Individual message handlers
    # ------------------------------------------------------------------

    async def handle_ERROR_RESPONSE(self, data: bytes, ps: Any) -> None:
        conn = self._conn
        conn.error = error_from_response(data, conn._client_encoding)
        if conn.in_transaction:
            # Netezza aborts the whole transaction block on an error; every later
            # statement is ignored and COMMIT only ends the block.
            conn._transaction_failed = True

    async def handle_EMPTY_QUERY_RESPONSE(self, data: bytes, ps: Any) -> None:
        self._conn.error = ProgrammingError("query was empty")

    async def handle_CLOSE_COMPLETE(self, data: bytes, ps: Any) -> None:
        pass

    async def handle_PARSE_COMPLETE(self, data: bytes, ps: Any) -> None:
        pass

    async def handle_BIND_COMPLETE(self, data: bytes, ps: Any) -> None:
        pass

    async def handle_PORTAL_SUSPENDED(self, data: bytes, cursor: Any) -> None:
        pass

    async def handle_PARAMETER_DESCRIPTION(self, data: bytes, ps: Any) -> None:
        pass

    async def _deliver_notice(
        self,
        cursor: Cursor,
        notice: str,
        *,
        append_empty_row: bool = False,
    ) -> None:
        conn = self._conn
        cursor.notices.append(notice)
        handler = cursor.notice_handler
        if handler is not None and callable(handler):
            try:
                handler(notice)
            except Exception as e:
                conn.log.warning("Error in notice_handler: %s", e)
        conn.log.debug("Response received from backend:%s", notice)
        if append_empty_row:
            cursor.cached_rows.append([])

    async def handle_COPY_DONE(self, data: bytes, ps: Any) -> None:
        self._conn._copy_done = True

    async def handle_COPY_OUT_RESPONSE(self, data: bytes, ps: Any) -> None:
        _, _ = bh_unpack(data)
        if ps.stream is None:
            raise InterfaceError("An output stream is required for the COPY OUT response.")

    async def handle_COPY_DATA(self, data: bytes, ps: Any) -> None:
        await asyncio.to_thread(ps.stream.write, data)

    async def handle_COPY_IN_RESPONSE(self, data: bytes, ps: Any) -> None:
        conn = self._conn
        _, _ = bh_unpack(data)
        if ps.stream is None:
            raise InterfaceError("An input stream is required for the COPY IN response.")
        bffr = bytearray(conn._buffer_size)
        while True:
            bytes_read = await asyncio.to_thread(ps.stream.readinto, bffr)
            if bytes_read == 0:
                break
            await conn._write(COPY_DATA + i_pack(bytes_read + 4))
            await conn._write(bffr[:bytes_read])
            await conn._flush()
        await conn._write(COPY_DONE_MSG)
        await conn._write(SYNC_MSG)
        await conn._flush()

    async def handle_NOTIFICATION_RESPONSE(self, data: bytes, ps: Any) -> None:
        conn = self._conn
        backend_pid = i_unpack(data)[0]
        idx = 4
        null = data.find(NULL_BYTE, idx) - idx
        condition = data[idx: idx + null].decode("ascii")
        idx += null + 1
        conn.notifications.append((backend_pid, condition))

    async def handle_READY_FOR_QUERY(self, data: bytes, ps: Any) -> None:
        self._conn.in_transaction = data != IDLE

    async def handle_ROW_DESCRIPTION(self, data: bytes, cursor: Cursor) -> None:
        conn = self._conn
        if len(data) < 2:
            raise InterfaceError(
                "Invalid RowDescription payload: field count is truncated; "
                "reconnect is required.")
        count = h_unpack(data)[0]
        idx = 2
        for _ in range(count):
            name_end = data.find(NULL_BYTE, idx)
            if name_end < 0 or name_end + 1 + 11 > len(data):
                raise InterfaceError(
                    "Invalid RowDescription payload: field descriptor is "
                    "truncated; reconnect is required.")
            name = data[idx:name_end]
            idx = name_end + 1
            field: dict[str, Any] = dict(
                zip(
                    ("type_oid", "type_size", "type_modifier", "format"),
                    ihic_unpack(data, idx),
                )
            )
            field["name"] = name
            idx += 11
            cursor.ps["row_desc"].append(field)  # type: ignore[index]
            field["nzpy_extended_fc"] = conn.pg_types[field["type_oid"]][0]
            field["func"] = conn.pg_types[field["type_oid"]][1]

    async def handle_COMMAND_COMPLETE(self, data: bytes, cursor: Cursor) -> bool:
        """Apply a CommandComplete tag; True when it reports a failed transaction."""
        conn = self._conn
        values = data[:-1].split(b" ")
        command = values[0]
        if data.startswith(ABORT_STATE_TAG):
            # The statement was not executed: an earlier error aborted the block.
            conn.in_transaction = True
            conn._transaction_failed = True
            conn.error = InternalError(
                "current transaction is aborted by an earlier error; the statement "
                "was ignored. Issue ROLLBACK to end the transaction.")
            return True
        if command == b"BEGIN":
            conn.in_transaction = True
            conn._transaction_failed = False
        elif command in (b"COMMIT", b"ROLLBACK"):
            failed = conn._transaction_failed
            conn.in_transaction = False
            conn._transaction_failed = False
            if command == b"COMMIT" and failed and conn.error is None:
                conn.error = InternalError(
                    "the transaction was aborted by an earlier error; COMMIT rolled "
                    "it back and no changes were saved")
                return True
        if command in conn._commands_with_count:
            row_count = int(values[-1])
            if cursor.row_count == -1:
                cursor.row_count = row_count
            else:
                cursor.row_count += row_count
        if command in (b"ALTER", b"CREATE"):
            for scache in conn._caches.values():
                for pcache in scache.values():
                    for ps in pcache["ps"].values():
                        await self.close_prepared_statement(ps["statement_name_bin"])
                    pcache["ps"].clear()
        return False

    async def handle_DATA_ROW(self, data: bytes, cursor: Cursor) -> None:
        from .types import decimalToBinary as _decimalToBinary

        row_desc = cursor.ps["row_desc"]  # type: ignore[index]
        input_funcs = cursor.ps["input_funcs"]  # type: ignore[index]
        numberofcol = len(row_desc)
        if len(input_funcs) != numberofcol:
            raise InterfaceError(
                "Invalid DataRow: column metadata is inconsistent; "
                "reconnect is required.")
        bitmaplen = numberofcol // 8
        if numberofcol % 8 > 0:
            bitmaplen += 1

        if len(data) < bitmaplen:
            raise InterfaceError(
                f"Invalid DataRow payload: truncated NULL bitmap "
                f"({len(data)} < {bitmaplen} bytes); reconnect is required.")

        if bitmaplen:
            dec = int(data[0:bitmaplen].hex(), 16)
            bitmap = _decimalToBinary(dec, bitmaplen * 8)
            bitmap.reverse()
        else:
            bitmap = []

        # Validate every cell boundary before decoding any value: a malformed
        # value in an early column must not hide truncated framing in a later
        # one and leave the connection reusable.
        spans: list[tuple[int, int, int]] = []
        data_idx = bitmaplen
        for i in range(numberofcol):
            if bitmap[i] == 0:
                continue
            if data_idx + 4 > len(data):
                raise InterfaceError(
                    f"Invalid DataRow payload: column {i} length prefix is "
                    "truncated; reconnect is required.")
            vlen = i_unpack(data, data_idx)[0]
            data_idx += 4
            if vlen < 4:
                raise InterfaceError(
                    f"Invalid data row: vlen={vlen} for column {i} "
                    "(min 4 expected); reconnect is required.")
            value_len = vlen - 4
            if data_idx + value_len > len(data):
                raise InterfaceError(
                    f"Invalid DataRow payload: column {i} value extends beyond "
                    "the payload; reconnect is required.")
            spans.append((i, data_idx, value_len))
            data_idx += value_len
        if data_idx != len(data):
            raise InterfaceError(
                f"Invalid DataRow payload: {len(data) - data_idx} trailing "
                "byte(s) after the last column; reconnect is required.")

        row: list[Any] = [None] * numberofcol
        for i, start, value_len in spans:
            func = input_funcs[i]
            try:
                val = func(data, start, value_len)
            except Exception as exc:
                raise DataError(
                    f"cannot decode value for column {i} "
                    f"({row_desc[i].get('name', b'')!r}): {exc}") from exc
            if row_desc[i]["type_oid"] == 1042:
                mod = row_desc[i]["type_modifier"]
                if mod > 0:
                    pad_to = (mod >> 16) & 0xFFFF
                    if pad_to > 0:
                        val = val.rstrip("\x00").ljust(pad_to)
            row[i] = val
        cursor.cached_rows.append(row)

    async def handle_PARAMETER_STATUS(self, data: bytes, ps: Any) -> None:
        from .types import (
            FC_BINARY,
            FC_TEXT,
            interval_recv_float,
            interval_recv_integer,
            interval_send_float,
            interval_send_integer,
            timestamp_in,
            timestamp_send_float,
            timestamp_send_integer,
            timestamptz_in,
            timestamptz_send_float,
            timestamptz_send_integer,
        )
        from datetime import timedelta as Timedelta
        from looseversion import LooseVersion

        conn = self._conn
        pos = data.find(NULL_BYTE)
        key, value = data[:pos], data[pos + 1:-1]
        conn.parameter_statuses.append((key, value))

        if key == b"client_encoding":
            encoding = value.decode("ascii").lower()
            conn._client_encoding = pg_to_py_encodings.get(encoding) or encoding
            # `char_varchar_encoding` is a separate, explicit setting for the
            # DBOS CHAR/VARCHAR bytes. The session `client_encoding` describes
            # the text protocol, not the database charset: overwriting it here
            # silently changed a configured `latin9` to `utf8` whenever the
            # server reported its text encoding (for example through
            # `handle_messages()` after a prepared-statement close).
            tupdesc = getattr(conn, "tupdesc", None)
            if tupdesc is not None:
                tupdesc._native_decoder = None

        elif key == b"integer_datetimes":
            if value == b"on":
                conn.py_types[1114] = (1114, FC_BINARY, timestamp_send_integer)
                conn.pg_types[1114] = (FC_TEXT, timestamp_in)
                conn.py_types[1184] = (1184, FC_BINARY, timestamptz_send_integer)
                conn.pg_types[1184] = (FC_TEXT, timestamptz_in)
                conn.py_types[Interval] = (1186, FC_BINARY, interval_send_integer)
                conn.py_types[Timedelta] = (1186, FC_BINARY, interval_send_integer)
                conn.pg_types[1186] = (FC_TEXT, interval_recv_integer)
            else:
                conn.py_types[1114] = (1114, FC_BINARY, timestamp_send_float)
                conn.pg_types[1114] = (FC_TEXT, timestamp_in)
                conn.py_types[1184] = (1184, FC_BINARY, timestamptz_send_float)
                conn.pg_types[1184] = (FC_TEXT, timestamptz_in)
                conn.py_types[Interval] = (1186, FC_BINARY, interval_send_float)
                conn.py_types[Timedelta] = (1186, FC_BINARY, interval_send_float)
                conn.pg_types[1186] = (FC_TEXT, interval_recv_float)

        elif key == b"server_version":
            conn._server_version = LooseVersion(value.decode("ascii"))
            if conn._server_version < LooseVersion("8.2.0"):
                conn._commands_with_count = (
                    b"INSERT",
                    b"DELETE",
                    b"UPDATE",
                    b"MOVE",
                    b"FETCH",
                )
            elif conn._server_version < LooseVersion("9.0.0"):
                conn._commands_with_count = (
                    b"INSERT",
                    b"DELETE",
                    b"UPDATE",
                    b"MOVE",
                    b"FETCH",
                    b"COPY",
                )

    def handle_NO_DATA(self, msg: bytes, ps: Any) -> None:
        pass

    # ------------------------------------------------------------------
    # Dispatch loop
    # ------------------------------------------------------------------

    async def handle_messages(self, cursor: Cursor) -> None:
        conn = self._conn
        code: bytes | None = None
        conn.error = None

        while code != READY_FOR_QUERY:
            code, data_len = ci_unpack(await conn._read(5))
            if not isinstance(code, bytes):
                raise InterfaceError("protocol message code missing")
            try:
                await self.message_types[code](await conn._read(data_len - 4), cursor)
            except DataError as exc:
                conn._defer_decode_error(exc)

        if conn.error is not None:
            raise conn.error
        deferred = conn._take_deferred_decode_error()
        if deferred is not None:
            raise deferred

    async def close_prepared_statement(self, statement_name_bin: bytes) -> None:
        conn = self._conn
        await self._send_message(CLOSE, STATEMENT + statement_name_bin)
        await conn._write(SYNC_MSG)
        await conn._flush()
        await self.handle_messages(conn._cursor)

    # ------------------------------------------------------------------
    # Protocol generators
    # ------------------------------------------------------------------

    async def _connNextResultSetGenerator(self, cursor: Cursor) -> AsyncGenerator[str, None]:
        """Yield protocol states for one result set.

        A framing fault leaves the byte stream untrustworthy, so the connection
        is closed here instead of being left for a later drain to misread.
        Value errors are not framing faults; handlers defer those.
        """
        conn = self._conn
        # Remember the statement's authorization context.  A stale generator
        # from an earlier statement may be finalized by the garbage collector
        # while a new statement is already running; it must not clear the new
        # statement's context (that would reject a legitimate EXTERNAL load).
        context = getattr(conn, "_extab_context", None)
        try:
            async for state in self._read_result_frames(cursor):
                yield state
        except InterfaceError:
            conn.log.warning("Protocol framing error; closing connection")
            await conn.close()
            raise
        finally:
            if getattr(conn, "_extab_context", None) is context:
                await _finish_external_statement(conn)

    async def _read_result_frames(self, cursor: Cursor) -> AsyncGenerator[str, None]:
        conn = self._conn
        stream = conn._stream
        assert stream is not None
        conn._cached_header = None
        last_loop_yield = time.monotonic()

        while True:
            if conn._cached_header is not None:
                header = conn._cached_header
                conn._cached_header = None
            else:
                # Nothing of the next message has been consumed yet, so a cancel
                # during this read leaves the stream at a message boundary.
                conn._frame_in_progress = False
                header = await conn._read(5)
            # From here until ReadyForQuery the message body may still be unread.
            conn._frame_in_progress = True
            response = bytes(header[:1])
            if response not in RESULT_MESSAGE_CODES:
                # Without a known framing the rest of the stream cannot be read
                # correctly; the caller closes the connection.
                raise InterfaceError(
                    f"Unknown backend message {response!r} in a result; "
                    "reconnect is required.")
            if response == b"\x00":
                # Appliance padding: the five bytes read above were all NUL.
                continue

            if response == COMMAND_COMPLETE:
                length = i_unpack(await conn._read(4))[0]
                data = await conn._read(length)
                transaction_failed = await self.handle_COMMAND_COMPLETE(data, cursor)
                conn.log.debug(
                    "Response received from backend: %s",
                    _backend_text(data, conn._client_encoding),
                )
                if transaction_failed:
                    yield "ERROR"
                    continue
                yield "COMMAND_COMPLETE"
                continue
            if response == READY_FOR_QUERY:
                await _finish_external_statement(conn)
                conn._dirty_socket = False
                conn._frame_in_progress = False
                conn._active_generator = None
                conn._active_cursor = None
                yield "READY_FOR_QUERY"
                return
            if response == b"L":
                await _finish_external_statement(conn)
                conn._dirty_socket = False
                conn._frame_in_progress = False
                conn._active_generator = None
                conn._active_cursor = None
                yield "READY_FOR_QUERY"
                return
            if response == b"0":
                length = i_unpack(await conn._read(4))[0]
                await conn._read(length)
                conn.log.debug("Unknown response code '0' received from backend")
                continue
            if response == b"A":
                length = i_unpack(await conn._read(4))[0]
                data = await conn._read(length)
                await self.handle_NOTIFICATION_RESPONSE(data, cursor)
                conn.log.debug("Notification received from backend")
                continue
            if response == b"P":
                length = i_unpack(await conn._read(4))[0]
                conn.log.debug(
                    "Response received from backend:%s",
                    _backend_text(await conn._read(length), conn._client_encoding),
                )
                continue
            if response == ERROR_RESPONSE:
                length = i_unpack(await conn._read(4))[0]
                data = await conn._read(length)
                await self.handle_ERROR_RESPONSE(data, cursor)
                conn.log.debug("Response received from backend:%s", conn.error)
                yield "ERROR"
                continue
            if response == ROW_DESCRIPTION:
                length = i_unpack(await conn._read(4))[0]
                prev_tupdesc = cursor.ps.get("tupdesc") if cursor.ps else None
                cursor.ps = {"row_desc": [], "tupdesc": prev_tupdesc}
                await self.handle_ROW_DESCRIPTION(await conn._read(length), cursor)
                cursor.ps["input_funcs"] = list(
                    f["func"] for f in cursor.ps["row_desc"]
                )
                yield "ROW_DESCRIPTION"
            if response == DATA_ROW:
                length = i_unpack(await conn._read(4))[0]
                data = await conn._read(length)
                try:
                    await self.handle_DATA_ROW(data, cursor)
                except DataError as exc:
                    conn._defer_decode_error(exc)
                cursor.has_rows = True
                yield "DATA_ROW"
            if response == b"X":
                length = i_unpack(await conn._read(4))[0]
                conn.tupdesc = DbosTupleDesc()
                conn._dbos.Res_get_dbos_column_descriptions(
                    await conn._read(length), conn.tupdesc
                )
                if cursor.ps is not None:
                    cursor.ps["tupdesc"] = conn.tupdesc
                    if len(cursor.ps.get("row_desc", [])) == 0:
                        for i in range(conn.tupdesc.numFields):
                            cursor.ps["row_desc"].append({
                                "name": b"",
                                "type_oid": conn.tupdesc.field_type[i],
                                "type_size": conn.tupdesc.field_size[i],
                                "type_modifier": -1,
                                "format": 0,
                            })
                yield "ROW_DESCRIPTION"
                continue
            if response == b"Y":
                inner_header = stream.read_view_sync(8)
                if inner_header is None:
                    inner_header = await conn._read(8)
                tup_len = i_unpack(inner_header, 4)[0]
                data = stream.read_view_sync(tup_len)
                if data is None:
                    data = await stream.read_view(tup_len)
                try:
                    conn._dbos._process_dbos_payload(cursor, conn.tupdesc, data)
                except DataError as exc:
                    conn._defer_decode_error(exc)

                if _native._HAVE_NATIVE:
                    view = stream.read_available_view()
                    if view is not None and len(view) > 13:
                        try:
                            rows, consumed = conn._dbos._decoder(conn.tupdesc).batch(view)
                        except BufferError as exc:
                            raise InterfaceError(
                                f"Invalid RowStandard payload: {exc}; "
                                "reconnect is required.") from exc
                        except (UnicodeDecodeError, ValueError, OverflowError):
                            # Leave the bytes unconsumed. The next pass reads
                            # them one row at a time, where the value error is
                            # deferred instead of aborting the batch.
                            rows, consumed = [], 0
                        if rows:
                            cursor.cached_rows.extend(rows)
                            stream.advance_head(consumed)

                # The row body is fully consumed, so this read starts a new message.
                conn._frame_in_progress = False
                header = stream.read_view_sync(5)
                if header is None:
                    header = await conn._read(5)
                conn._cached_header = header
                if len(cursor.cached_rows) > 0:
                    cursor.has_rows = True
                # A socket that is never empty (fast server, slow decoder) lets the
                # reads above return without suspending, so the event loop would
                # not run timers or cancel() until the result ends. Yield now and then.
                now = time.monotonic()
                if now - last_loop_yield >= _LOOP_YIELD_INTERVAL_S:
                    await asyncio.sleep(0)
                    last_loop_yield = time.monotonic()
                yield "DATA_BATCH"
                continue
            if response == b"u":
                await conn._read(10)
                await conn._read(16)
                length = i_unpack(await conn._read(4))[0]
                fnameBuf = await conn._read(length)
                fname = str(fnameBuf, conn._client_encoding)
                await conn._extab.open_unload(fname)
                continue

            if response == b"U":
                await conn._extab.receive_pending_export()
                yield "EXTAB_DATA"
                continue

            if response == b"l":
                await conn._extab.xferTable()
                yield "EXTAB_IMPORT"
                continue

            if response == b"x":
                await conn._read(4)
                await conn._extab.cleanup_pending_export()
                conn.log.warning("Error operation cancel")
                yield "EXTAB_CANCEL"
                continue

            if response == b"e":
                length = i_unpack(await conn._read(4))[0]
                logDir = str(await conn._read(length - 1), conn._client_encoding)
                await conn._read(1)
                char = c_unpack(await conn._read(1))[0]
                filenameBuf = bytearray(char)
                while True:
                    char = c_unpack(await conn._read(1))[0]
                    if char == b"\x00":
                        break
                    filenameBuf.extend(char)
                filename = str(filenameBuf, conn._client_encoding)
                logType = i_unpack(await conn._read(4))[0]
                if not await conn._extab.getFileFromBE(logDir, filename, logType):
                    conn.log.debug("Error in writing file received from BE")
                continue

            if response == NOTICE_RESPONSE:
                length = i_unpack(await conn._read(4))[0]
                notice = _backend_text(await conn._read(length), conn._client_encoding)
                if notice.startswith("NOTICE:"):
                    notice = notice[len("NOTICE:"):]
                notice = notice.strip().rstrip("\x00")
                await self._deliver_notice(cursor, notice)
                yield "NOTICE"

            if response == b"I":
                length = i_unpack(await conn._read(4))[0]
                notice = _backend_text(await conn._read(length), conn._client_encoding)
                if notice.startswith("NOTICE:"):
                    notice = notice[len("NOTICE:"):]
                notice = notice.strip().rstrip("\x00")
                await self._deliver_notice(cursor, notice, append_empty_row=True)
                yield "NOTICE"

            if response == b"s":
                length = i_unpack(await conn._read(4))[0]
                await conn._read(length)
                continue

    async def _drain_socket(self) -> None:
        """Consume orphaned backend messages up to ReadyForQuery.

        Raises InterfaceError if ReadyForQuery is not reached within ~2s. The
        connection is closed on any failure, since the stream is then unusable.
        """
        conn = self._conn
        assert conn._stream is not None
        conn.log.debug("Draining dirty socket stream...")
        # The abandoned statement's unload file (if any) must not survive the
        # drain, and its authorization must not be reused by stray messages.
        await _finish_external_statement(conn)

        deadline = asyncio.get_event_loop().time() + 2.0

        async def _read_exact(n: int) -> bytes:
            remaining = deadline - asyncio.get_event_loop().time()
            if remaining <= 0:
                raise InterfaceError(
                    "Connection protocol out of sync: orphaned response incomplete "
                    "(no ReadyForQuery). Reconnect required."
                )
            try:
                return cast(
                    bytes,
                    await asyncio.wait_for(conn._read(n), timeout=remaining),
                )
            except asyncio.TimeoutError as exc:
                raise InterfaceError(
                    "Connection protocol out of sync: orphaned response incomplete "
                    "(no ReadyForQuery). Reconnect required."
                ) from exc

        try:
            # Discard leading null padding already buffered (and any still on the socket
            # that arrives as part of the first reads below).
            conn._stream.discard_buffered_leading_nulls()

            cached_header = None
            while True:
                if asyncio.get_event_loop().time() > deadline:
                    raise InterfaceError(
                        "Connection protocol out of sync: orphaned response incomplete "
                        "(no ReadyForQuery). Reconnect required."
                    )

                if cached_header is not None:
                    header = cached_header
                    cached_header = None
                else:
                    # Skip null padding between messages / after previous RFQ.
                    while True:
                        b = await _read_exact(1)
                        if b != b"\x00":
                            break
                    header = b + await _read_exact(4)

                response = header[:1]

                conn.log.debug("Drain read msg code: %s", response)

                if response in (READY_FOR_QUERY, b"L"):
                    await _finish_external_statement(conn)
                    conn.status = CONN_EXECUTING
                    conn._dirty_socket = False
                    conn.log.debug("Socket successfully drained to READY_FOR_QUERY.")
                    return

                if response in (
                    COMMAND_COMPLETE,
                    b"P",
                    ERROR_RESPONSE,
                    ROW_DESCRIPTION,
                    DATA_ROW,
                    b"X",
                ):
                    length = i_unpack(await _read_exact(4))[0]
                    if length > 0:
                        await _read_exact(length)
                    continue

                if response == b"Y":
                    inner_header: bytes | memoryview | None = conn._stream.read_view_sync(8)
                    if inner_header is None:
                        inner_header = await _read_exact(8)
                    tup_len = i_unpack(inner_header, 4)[0]
                    data = conn._stream.read_view_sync(tup_len)
                    if data is None:
                        await _read_exact(tup_len)
                    while True:
                        next_header = conn._stream.read_view_sync(5)
                        if next_header is None:
                            # Skip nulls then read type+4
                            while True:
                                b = await _read_exact(1)
                                if b != b"\x00":
                                    break
                            header = b + await _read_exact(4)
                        else:
                            header = bytes(next_header)
                        if header[:1] != b"Y":
                            cached_header = header
                            break
                        inner_header = conn._stream.read_view_sync(8)
                        if inner_header is None:
                            inner_header = await _read_exact(8)
                        tup_len = i_unpack(inner_header, 4)[0]
                        data = conn._stream.read_view_sync(tup_len)
                        if data is None:
                            await _read_exact(tup_len)
                    continue

                if response == b"u":
                    await _read_exact(10)
                    await _read_exact(16)
                    length = i_unpack(await _read_exact(4))[0]
                    if length > 0:
                        await _read_exact(length)
                    continue

                if response == b"U":
                    try:
                        await conn._extab.receiveAndWriteDatatoExternal(None, None)
                    except Exception:
                        pass
                    continue

                if response == b"l":
                    await conn._extab.xferTable()
                    continue

                if response == b"x":
                    await _read_exact(4)
                    continue

                if response == b"e":
                    length = i_unpack(await _read_exact(4))[0]
                    await _read_exact(length - 1)
                    await _read_exact(1)
                    while True:
                        char = await _read_exact(1)
                        if char == b"\x00":
                            break
                    await _read_exact(4)
                    while True:
                        numBytes = i_unpack(await _read_exact(4))[0]
                        if numBytes == 0:
                            break
                        await _read_exact(numBytes)
                    continue

                if response in (NOTICE_RESPONSE, b"I"):
                    length = i_unpack(await _read_exact(4))[0]
                    if length > 0:
                        await _read_exact(length)
                    continue

                if response in (b"0", b"A"):
                    # Same framing as _connNextResultSetGenerator: length + payload.
                    length = i_unpack(await _read_exact(4))[0]
                    if length > 0:
                        await _read_exact(length)
                    continue

                length = i_unpack(await _read_exact(4))[0]
                if length > 0:
                    await _read_exact(length)

        except (asyncio.CancelledError, InterfaceError):
            # A partly drained response cannot be resynchronized: retire the socket.
            await conn.close()
            raise
        except Exception as e:
            await conn.close()
            raise InterfaceError(
                f"Connection protocol out of sync while draining orphaned response: {e}. "
                "Reconnect required."
            ) from e

    # ------------------------------------------------------------------
    # Outbound helpers
    # ------------------------------------------------------------------

    async def send_EXECUTE(self, cursor: Cursor) -> None:
        conn = self._conn
        await conn._write(EXECUTE_MSG)
        await conn._write(FLUSH_MSG)

    async def _send_message(self, code: bytes, data: bytes) -> None:
        conn = self._conn
        try:
            await conn._write(code)
            await conn._write(i_pack(len(data) + 4))
            await conn._write(data)
            await conn._write(FLUSH_MSG)
        except ValueError as e:
            if str(e) == "write to closed file":
                raise ConnectionClosedError()
            raise
        except AttributeError:
            raise ConnectionClosedError()


__all__ = [
    "ProtocolHandler",
]

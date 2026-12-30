"""External table operations for Netezza COPY / UNLOAD.

``ExternalTableManager`` handles data streaming between the Python client
and the Netezza server for external-table import (``INSERT INTO ... FROM
EXTERNAL``) and export (``CREATE EXTERNAL TABLE ... AS SELECT``), plus the
server-requested log files.

The statement classifier mirrors the gateway gate of the other drivers: only
syntactically positioned ``FROM EXTERNAL ... USING (... REMOTESOURCE ...)``
(load direction) and ``CREATE EXTERNAL TABLE ... USING (... REMOTESOURCE ...)``
(unload direction) constructs authorize paths; comments (including nested
block comments), literals and quoted identifiers cannot activate or extend a
construct, and an unterminated statement fails closed.
"""

from __future__ import annotations

import asyncio
import os
import re
import stat
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .protocol import (
    EXTERNAL_TABLE_STREAM_MARKER,
    EXTAB_SOCK_DATA,
    EXTAB_SOCK_DONE,
    EXTAB_SOCK_ERROR,
)
from .exceptions import OperationalError
from .utils import c_unpack, h_pack, h_unpack, i_pack, i_unpack

if TYPE_CHECKING:
    from .core import Connection

# In-memory sources are split into pieces of this size before framing.
_SOURCE_PIECE_BYTES = 65536

_ERROR_FIELD_MAX = 1000
_MAX_LOG_TRANSFERS_PER_STATEMENT = 3

_LOG_EXTENSIONS = {1: ".nzlog", 2: ".nzbad", 3: ".nzstats"}

# Cheap prefilter mirroring the .NET classifier.
_EXTERNAL_KEYWORD = re.compile(r"external|remotesource", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Statement analysis (SQL tokenizer + external-table construct parser)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _Token:
    kind: str  # "word" | "string" | "other"
    value: str
    start: int
    end: int


def _is_word_char(ch: str) -> bool:
    return ch.isalpha() or ch.isdigit() or ch == "_"


def _tokenize_external_sql(sql: str) -> list[_Token] | None:
    tokens: list[_Token] = []
    index = 0
    length = len(sql)
    while index < length:
        current = sql[index]

        if current.isspace():
            index += 1
            continue

        if current == "'":
            start = index
            index += 1
            value: list[str] = []
            closed = False
            while index < length:
                ch = sql[index]
                if ch == "'":
                    if index + 1 < length and sql[index + 1] == "'":
                        value.append("'")
                        index += 2
                        continue
                    index += 1
                    closed = True
                    break
                value.append(ch)
                index += 1
            if not closed:
                return None
            tokens.append(_Token("string", "".join(value), start, index))
            continue

        if current == '"':
            start = index
            index += 1
            closed = False
            while index < length:
                if sql[index] == '"':
                    if index + 1 < length and sql[index + 1] == '"':
                        index += 2
                        continue
                    index += 1
                    closed = True
                    break
                index += 1
            if not closed:
                return None
            # A quoted identifier is never a keyword or a path literal.
            tokens.append(_Token("other", "", start, index))
            continue

        if current == "-" and index + 1 < length and sql[index + 1] == "-":
            index += 2
            while index < length and sql[index] != "\n":
                index += 1
            continue

        if current == "/" and index + 1 < length and sql[index + 1] == "*":
            # Netezza/PostgreSQL block comments nest.
            index += 2
            depth = 1
            while index < length and depth > 0:
                if index + 1 < length and sql[index] == "/" and sql[index + 1] == "*":
                    depth += 1
                    index += 2
                elif index + 1 < length and sql[index] == "*" and sql[index + 1] == "/":
                    depth -= 1
                    index += 2
                else:
                    index += 1
            if depth != 0:
                return None
            continue

        if current == "$":
            start = index
            tag_end = index + 1
            while tag_end < length and _is_word_char(sql[tag_end]):
                tag_end += 1
            if tag_end < length and sql[tag_end] == "$":
                tag = sql[index + 1:tag_end]
                terminator = f"${tag}$"
                content_start = tag_end + 1
                close = sql.find(terminator, content_start)
                if close < 0:
                    return None
                tokens.append(
                    _Token("string", sql[content_start:close], start, close + len(terminator))
                )
                index = close + len(terminator)
                continue
            # A bare '$' is not a token in the reference scanner.
            index += 1
            continue

        if current.isalpha() or current == "_":
            start = index
            index += 1
            while index < length and (
                sql[index].isalpha() or sql[index].isdigit() or sql[index] in "_$"
            ):
                index += 1
            tokens.append(_Token("word", sql[start:index], start, index))
            continue

        tokens.append(_Token("other", current, index, index + 1))
        index += 1
    return tokens


def _is_windows() -> bool:
    return sys.platform == "win32" or os.name == "nt"


def _equal_path(left: str, right: str) -> bool:
    if _is_windows():
        return left.casefold() == right.casefold()
    return left == right


def _normalize_path(value: str) -> str | None:
    try:
        normalized = os.path.normpath(os.path.abspath(value))
    except (OSError, ValueError):
        return None
    if len(normalized) > 1 and normalized.endswith(("/", "\\")):
        stripped = normalized.rstrip("/\\")
        if stripped:
            normalized = stripped
    return normalized


def _match_path_index(server_value: str | None, declared: tuple[str, ...]) -> int:
    if server_value is None or not declared:
        return -1
    for index, candidate in enumerate(declared):
        if _equal_path(candidate, server_value):
            return index
        normalized_candidate = _normalize_path(candidate)
        normalized_server = _normalize_path(server_value)
        if (
            normalized_candidate is not None
            and normalized_server is not None
            and _equal_path(normalized_candidate, normalized_server)
        ):
            return index
    return -1


class ExternalTableAnalysis:
    """Paths and LOGDIRs declared by one external-table statement."""

    __slots__ = (
        "allows_transfer",
        "load_paths",
        "unload_paths",
        "log_directories",
        "unparseable",
    )

    def __init__(
        self,
        allows_transfer: bool,
        load_paths: tuple[str, ...] = (),
        unload_paths: tuple[str, ...] = (),
        log_directories: tuple[str, ...] = (),
        unparseable: bool = False,
    ) -> None:
        self.allows_transfer = bool(allows_transfer) and not unparseable
        self.load_paths = tuple(load_paths)
        self.unload_paths = tuple(unload_paths)
        self.log_directories = tuple(log_directories)
        self.unparseable = unparseable

    @classmethod
    def none(cls) -> ExternalTableAnalysis:
        return cls(False)

    def match_load_path_index(self, server_path: str | None) -> int:
        if self.unparseable:
            return -1
        return _match_path_index(server_path, self.load_paths)

    def match_unload_path_index(self, server_path: str | None) -> int:
        if self.unparseable:
            return -1
        return _match_path_index(server_path, self.unload_paths)

    def matches_load_path(self, server_path: str | None) -> bool:
        return self.match_load_path_index(server_path) >= 0

    def matches_unload_path(self, server_path: str | None) -> bool:
        return self.match_unload_path_index(server_path) >= 0

    def matches_path(self, server_path: str | None) -> bool:
        return self.matches_load_path(server_path) or self.matches_unload_path(server_path)

    def matches_log_directory(self, server_log_directory: str | None) -> bool:
        if self.unparseable:
            return False
        return _match_path_index(server_log_directory, self.log_directories) >= 0


def _is_word(token: _Token, word: str) -> bool:
    return token.kind == "word" and token.value.upper() == word


def _is_other(token: _Token, value: str) -> bool:
    return token.kind == "other" and token.value == value


def _has_qualifier(tokens: list[_Token], index: int) -> bool:
    return index > 0 and _is_other(tokens[index - 1], ".")


def _find_matching_paren(tokens: list[_Token], open_index: int) -> int:
    depth = 0
    for index in range(open_index, len(tokens)):
        token = tokens[index]
        if token.kind != "other":
            continue
        if token.value == "(":
            depth += 1
        elif token.value == ")":
            depth -= 1
            if depth == 0:
                return index
        elif token.value == ";" and depth == 1:
            return -1
    return -1


def _read_option_value(
    sql: str, tokens: list[_Token], index: int, end: int
) -> tuple[str, int] | None:
    if index >= end:
        return None
    if _is_other(tokens[index], "="):
        index += 1
    if index >= end:
        return None

    token = tokens[index]
    if token.kind == "string":
        return token.value, index + 1

    # Bare value: scan the source text up to a delimiter, staying inside the
    # option list.
    start = token.start
    limit = tokens[end].start
    position = start
    while position < limit:
        ch = sql[position]
        if ch.isspace() or ch in "),;":
            break
        position += 1
    if position <= start:
        return None
    value = sql[start:position]
    next_index = index + 1
    while next_index < end and tokens[next_index].start < position:
        next_index += 1
    return value, next_index


def _read_string_value(tokens: list[_Token], index: int, end: int) -> tuple[str, int] | None:
    if index >= end:
        return None
    if _is_other(tokens[index], "=") or _is_other(tokens[index], "("):
        index += 1
    if index >= end or tokens[index].kind != "string":
        return None
    return tokens[index].value, index + 1


class _OptionValues:
    __slots__ = ("has_remote_source", "data_objects", "log_directories")

    def __init__(self) -> None:
        self.has_remote_source = False
        self.data_objects: list[str] = []
        self.log_directories: list[str] = []


def _parse_options(sql: str, tokens: list[_Token], start: int, end: int) -> _OptionValues:
    options = _OptionValues()
    depth = 0
    index = start
    while index < end:
        token = tokens[index]
        if token.kind == "other":
            if token.value == "(":
                depth += 1
            elif token.value == ")" and depth > 0:
                depth -= 1
            index += 1
            continue
        if depth != 0 or token.kind != "word":
            index += 1
            continue
        if _is_word(token, "REMOTESOURCE"):
            options.has_remote_source = True
        elif _is_word(token, "LOGDIR"):
            read = _read_option_value(sql, tokens, index + 1, end)
            if read is not None:
                options.log_directories.append(read[0])
                index = read[1]
                continue
        elif _is_word(token, "DATAOBJECT"):
            read = _read_string_value(tokens, index + 1, end)
            if read is not None:
                options.data_objects.append(read[0])
                index = read[1]
                continue
        index += 1
    return options


def _skip_external_preamble(
    tokens: list[_Token], start_cursor: int, is_create: bool, target_index: int
) -> int | None:
    cursor = start_cursor
    if is_create and cursor == target_index:
        # Identifier target (possibly qualified and/or quoted). The target is
        # not a path literal, so it contributes no client path.
        while cursor < len(tokens):
            token = tokens[cursor]
            if _is_word(token, "USING"):
                return cursor
            if _is_other(token, "("):
                break
            if _is_other(token, ".") or token.kind == "word":
                cursor += 1
                continue
            if token.kind == "other" and token.value == "" and token.start < token.end:
                cursor += 1
                continue
            return None

    if cursor >= len(tokens):
        return cursor
    if _is_other(tokens[cursor], "("):
        close = _find_matching_paren(tokens, cursor)
        if close < 0:
            return None
        cursor = close + 1
    return cursor


def analyze_external_sql(sql: str | None) -> ExternalTableAnalysis:
    """Classify one statement for external-table transfers."""
    if not sql:
        return ExternalTableAnalysis.none()
    if not _EXTERNAL_KEYWORD.search(sql):
        return ExternalTableAnalysis.none()

    tokens = _tokenize_external_sql(sql)
    if tokens is None:
        return ExternalTableAnalysis(False, unparseable=True)

    state: dict[str, Any] = {
        "has_active_transfer": False,
        "load_paths": [],
        "unload_paths": [],
        "log_directories": [],
    }

    def parse_construct(target_index: int, is_create: bool) -> None:
        if target_index >= len(tokens):
            return
        target_path: str | None = None
        cursor = target_index
        if tokens[cursor].kind == "string":
            target_path = tokens[cursor].value
            cursor += 1
        elif not is_create:
            # A bare name is not a path literal, but it still consumes the
            # EXTERNAL target position (USING follows the target).
            cursor += 1

        after_preamble = _skip_external_preamble(tokens, cursor, is_create, target_index)
        if after_preamble is None:
            return
        cursor = after_preamble

        if cursor >= len(tokens) or not _is_word(tokens[cursor], "USING"):
            return
        if cursor + 1 >= len(tokens) or not _is_other(tokens[cursor + 1], "("):
            return
        open_index = cursor + 1
        close_index = _find_matching_paren(tokens, open_index)
        if close_index < 0:
            return

        options = _parse_options(sql, tokens, open_index + 1, close_index)
        if not options.has_remote_source:
            return

        state["has_active_transfer"] = True
        paths = state["unload_paths"] if is_create else state["load_paths"]
        if target_path is not None:
            paths.append(target_path)
        paths.extend(options.data_objects)
        state["log_directories"].extend(options.log_directories)

    for index, token in enumerate(tokens):
        if token.kind != "word" or _has_qualifier(tokens, index):
            continue
        if (
            _is_word(token, "CREATE")
            and index + 2 < len(tokens)
            and _is_word(tokens[index + 1], "EXTERNAL")
            and _is_word(tokens[index + 2], "TABLE")
        ):
            parse_construct(index + 3, True)
        elif (
            _is_word(token, "FROM")
            and index + 1 < len(tokens)
            and _is_word(tokens[index + 1], "EXTERNAL")
        ):
            parse_construct(index + 2, False)

    if not state["has_active_transfer"]:
        return ExternalTableAnalysis.none()
    return ExternalTableAnalysis(
        True,
        tuple(state["load_paths"]),
        tuple(state["unload_paths"]),
        tuple(state["log_directories"]),
        False,
    )


def statement_file_literals(sql: str) -> frozenset[str]:
    """Declared external-table paths and LOGDIRs for *sql* (compatibility helper)."""
    analysis = analyze_external_sql(sql)
    return frozenset(
        (*analysis.load_paths, *analysis.unload_paths, *analysis.log_directories)
    )


# ---------------------------------------------------------------------------
# Per-statement authorization state
# ---------------------------------------------------------------------------

class RemoteFileRefused(PermissionError):
    """The server asked for a client file the statement does not authorize."""


class ExternalTableContext:
    """Per-statement transfer claims: direction and duplicate protection."""

    __slots__ = (
        "analysis",
        "_used_load_indexes",
        "_used_unload_indexes",
        "_used_log_transfers",
        "_log_transfer_count",
    )

    def __init__(self, analysis: ExternalTableAnalysis | None = None) -> None:
        self.analysis = analysis or ExternalTableAnalysis.none()
        self._used_load_indexes: set[int] = set()
        self._used_unload_indexes: set[int] = set()
        self._used_log_transfers: set[str] = set()
        self._log_transfer_count = 0

    @classmethod
    def none(cls) -> ExternalTableContext:
        return cls(ExternalTableAnalysis.none())

    def permits_transfers(self) -> bool:
        return self.analysis.allows_transfer

    def require_load_path(self, server_path: str) -> None:
        index = self.analysis.match_load_path_index(server_path)
        if index < 0:
            raise RemoteFileRefused(
                f"the server named {server_path!r}, which the current statement "
                "did not name as a load source"
            )
        if index in self._used_load_indexes:
            raise RemoteFileRefused(
                f"the current statement already transferred the load source {server_path!r}"
            )
        self._used_load_indexes.add(index)

    def require_unload_path(self, server_path: str, unload_open: bool = False) -> None:
        index = self.analysis.match_unload_path_index(server_path)
        if index < 0:
            raise RemoteFileRefused(
                f"the server named {server_path!r}, which the current statement "
                "did not name as an unload target"
            )
        if unload_open:
            raise RemoteFileRefused("an unload target is already open for this statement")
        if index in self._used_unload_indexes:
            raise RemoteFileRefused(
                f"the current statement already unloaded to {server_path!r}"
            )
        self._used_unload_indexes.add(index)

    def require_log_directory(self, server_log_directory: str) -> None:
        if not self.analysis.matches_log_directory(server_log_directory):
            raise RemoteFileRefused(
                f"the server named log directory {server_log_directory!r}, which the "
                "current statement did not declare in LOGDIR"
            )

    def claim_log_transfer(self, filename: str, log_type: int) -> None:
        if self._log_transfer_count >= _MAX_LOG_TRANSFERS_PER_STATEMENT:
            raise RemoteFileRefused(
                "the current statement already received the maximum of "
                f"{_MAX_LOG_TRANSFERS_PER_STATEMENT} log file transfers"
            )
        key = f"{log_type}:{filename}"
        if _is_windows():
            key = key.casefold()
        if key in self._used_log_transfers:
            raise RemoteFileRefused(
                f"the server repeated the log file transfer {filename!r} (type {log_type})"
            )
        self._used_log_transfers.add(key)
        self._log_transfer_count += 1


def check_remote_path(conn: Any, path: str, direction: str = "load") -> None:
    """Raise ``RemoteFileRefused`` unless *path* is declared in *direction*."""
    context = getattr(conn, "_extab_context", None)
    if context is None:
        raise RemoteFileRefused(
            f"the server requested client file {path!r}, which the statement does "
            "not name; the request was refused"
        )
    if direction == "unload":
        context.require_unload_path(path, unload_open=False)
    else:
        context.require_load_path(path)


@dataclass
class PendingExport:
    fh: Any
    fname: str
    created: bool


def _valid_log_file_name(filename: str) -> bool:
    if not filename or filename.strip() == "":
        return False
    if filename in (".", ".."):
        return False
    if ".." in filename:
        return False
    if any(ch in filename for ch in ("\\", "/", ":", "\0")):
        return False
    return True


class ExternalTableManager:
    """Owns the ``xferTable``, ``receiveAndWriteDatatoExternal``, and
    ``getFileFromBE`` methods.

    An instance is created by ``Connection`` and kept as ``self._extab``.
    """

    def __init__(self, conn: Connection) -> None:
        self._conn = conn

    # ----- Statement lifecycle ---------------------------------------------

    async def cleanup_pending_export(self) -> None:
        conn = self._conn
        pending = getattr(conn, "_extab_pending_export", None)
        if pending is None:
            return
        conn._extab_pending_export = None
        fh = pending.fh
        pending.fh = None
        if fh is not None:
            try:
                await asyncio.to_thread(fh.close)
            except Exception as exc:
                conn.log.debug(
                    "Error closing external table export file: %s", exc, exc_info=True
                )
        if pending.created and pending.fname:
            try:
                def _remove_created() -> None:
                    if (
                        os.path.isfile(pending.fname)
                        and not os.path.islink(pending.fname)
                    ):
                        os.remove(pending.fname)

                await asyncio.to_thread(_remove_created)
            except Exception as exc:
                conn.log.debug(
                    "Error removing created external table export file: %s",
                    exc,
                    exc_info=True,
                )

    async def finish_statement(self) -> None:
        await self.cleanup_pending_export()
        conn = self._conn
        if hasattr(conn, "_extab_context"):
            conn._extab_context = ExternalTableContext.none()
        if hasattr(conn, "_extab_paths"):
            conn._extab_paths = frozenset()

    def _record_refusal(self, conn: Any, exc: BaseException) -> None:
        if getattr(conn, "error", None) is None:
            conn.error = OperationalError(str(exc))

    # ----- Inbound (server to client) — unload data ------------------------

    async def open_unload(self, fname: str) -> None:
        """Authorize and open one server-requested unload target.

        The acknowledgement (status 0) is written even when the request is
        refused so the server sends its data block, which the ``U`` handler
        drains without touching the filesystem.
        """
        conn = self._conn
        context = getattr(conn, "_extab_context", None)
        if context is None:
            context = ExternalTableContext.none()
        pending_open = getattr(conn, "_extab_pending_export", None) is not None
        try:
            context.require_unload_path(fname, unload_open=pending_open)
        except RemoteFileRefused as exc:
            conn.log.warning("Refusing external table unload file %r: %s", fname, exc)
            self._record_refusal(conn, exc)
            await conn._write(bytearray(i_pack(0)))
            await conn._flush()
            return

        try:
            existed = await asyncio.to_thread(os.path.lexists, fname)
            stat_result = (
                await asyncio.to_thread(os.stat, fname)
                if os.path.exists(fname)
                else None
            )
            is_fifo = stat.S_ISFIFO(stat_result.st_mode) if stat_result else False
            if is_fifo:
                fh = await asyncio.to_thread(open, fname, "wb")
            else:
                fh = await asyncio.to_thread(open, fname, "wb+")  # type: ignore[arg-type]
            conn._extab_pending_export = PendingExport(
                fh=fh, fname=fname, created=(not existed) and not is_fifo
            )
            conn.log.debug("Successfully opened file: %s", fname)
        except OSError as exc:
            # Refused or unopenable: the data that follows is read and
            # discarded so the session stays in sync, and the statement fails.
            conn.log.warning("Not writing external table file %r: %s", fname, exc)
            self._record_refusal(
                conn,
                OperationalError(f"external table file {fname!r} was not written: {exc}"),
            )
        await conn._write(bytearray(i_pack(0)))
        await conn._flush()

    async def receiveAndWriteDatatoExternal(
        self,
        fname: str | None,
        fh: Any,
    ) -> bool:
        """Receive data blocks from the backend and write them to *fh*.

        Returns True only when the server ended the transfer with DONE.
        The handle is always closed, including on an error status or when a
        read/write raises.
        """
        conn = self._conn
        completed = False
        try:
            await conn._read(4)
            while True:
                try:
                    status = i_unpack(await conn._read(4))[0]
                except Exception as e:
                    conn.log.warning("Error while retrieving status: %s", str(e))
                    break

                if status == EXTAB_SOCK_DATA:
                    numBytes = i_unpack(await conn._read(4))[0]
                    try:
                        blockBuffer = await conn._read(numBytes)
                        if fh is not None:
                            await asyncio.to_thread(fh.write, blockBuffer)
                            await asyncio.to_thread(fh.flush)
                        conn.log.info("Successfully written %d bytes to file", numBytes)
                    except Exception as e:
                        conn.log.error(
                            "Error writing data to file '%s': %s", fname, str(e)
                        )
                        raise
                    continue

                elif status == EXTAB_SOCK_DONE:
                    conn.log.info("unload - done receiving data")
                    completed = True
                    break

                elif status == EXTAB_SOCK_ERROR:
                    len_msg = h_unpack(await conn._read(2))[0]
                    errorMsg = str(await conn._read(len_msg), conn._client_encoding)

                    len_obj = h_unpack(await conn._read(2))[0]
                    errorObject = str(await conn._read(len_obj), conn._client_encoding)

                    conn.log.warning("unload - ErrorMsg: %s", errorMsg)
                    conn.log.warning("unload - ErrorObj: %s", errorObject)
                    break

                else:
                    conn.log.warning("unload - unexpected status: %d", status)
                    break

        finally:
            if fh is not None:
                try:
                    await asyncio.to_thread(fh.close)
                    conn.log.debug("Closed export file: %s", fname)
                except Exception as exc:
                    conn.log.debug(
                        "Error closing external table export file: %s",
                        exc,
                        exc_info=True,
                    )
        return completed

    async def receive_pending_export(self) -> bool:
        """Handle a ``U`` block for the connection's pending unload export."""
        conn = self._conn
        pending = getattr(conn, "_extab_pending_export", None)
        if pending is None:
            conn.log.warning("unload data block arrived without a matching unload request")
            if getattr(conn, "error", None) is None:
                conn.error = OperationalError(
                    "an unload data block arrived without a matching unload request"
                )
            try:
                await self.receiveAndWriteDatatoExternal(None, None)
            except Exception as exc:
                conn.log.debug("Error draining unexpected unload data: %s", exc)
            return False

        completed = False
        try:
            completed = await self.receiveAndWriteDatatoExternal(pending.fname, pending.fh)
        finally:
            if completed:
                pending.fh = None
                if getattr(conn, "_extab_pending_export", None) is pending:
                    conn._extab_pending_export = None
            elif getattr(conn, "_extab_pending_export", None) is pending:
                await self.cleanup_pending_export()
        return completed

    # ----- Outbound (client to server) — data transmission -----------------

    async def xferTable(self) -> None:
        """Handle the External Table transfer protocol (``l`` response).

        Supports both in-memory data sources
        (``self._conn._ext_table_source``) and on-disk file paths.
        """
        conn = self._conn
        await conn._read(4)
        clientversion = 1

        char = c_unpack(await conn._read(1))[0]
        filenameBuf = bytearray(char)
        while True:
            char = c_unpack(await conn._read(1))[0]
            if char == b"\x00":
                break
            filenameBuf.extend(char)

        filename = str(filenameBuf, conn._client_encoding)

        hostversion = i_unpack(await conn._read(4))[0]

        val = bytearray(i_pack(clientversion))
        await conn._write(val)
        await conn._flush()

        fmt = i_unpack(await conn._read(4))[0]
        blockSize = i_unpack(await conn._read(4))[0]
        conn.log.info(
            "Format=%d Block size=%d Host version=%d ", fmt, blockSize, hostversion
        )

        effectiveBlockSize = max(blockSize, 1)

        async def _send_chunk(data_chunk: bytes) -> None:
            # All server-sized blocks of one chunk go out in a single write and flush.
            data_len = len(data_chunk)
            frames = bytearray()
            for offset in range(0, data_len, effectiveBlockSize):
                block = data_chunk[offset:offset + effectiveBlockSize]
                frames.extend(i_pack(EXTAB_SOCK_DATA))
                frames.extend(i_pack(len(block)))
                frames.extend(block)
            if frames:
                await conn._write(frames)
                await conn._flush()
            conn.log.debug("No. of bytes sent to BE:%s", data_len)

        try:
            virtual_stream = (
                filename.startswith(EXTERNAL_TABLE_STREAM_MARKER)
                and conn._ext_table_source is not None
            )
            context = getattr(conn, "_extab_context", None)
            if context is not None:
                context.require_load_path(filename)
            elif not virtual_stream:
                raise RemoteFileRefused(
                    f"the server named {filename!r}, which the current statement "
                    "did not name as a load source"
                )

            if virtual_stream:
                conn.log.info("Using in-memory data source for external table import")
                source: Any = conn._ext_table_source
                conn._ext_table_source = None

                if isinstance(source, (bytes, bytearray, memoryview)):
                    view = memoryview(source)
                    for offset in range(0, len(view), _SOURCE_PIECE_BYTES):
                        await _send_chunk(view[offset:offset + _SOURCE_PIECE_BYTES].tobytes())
                elif hasattr(source, "__aiter__"):
                    async for chunk in source:
                        if not chunk:
                            continue
                        await _send_chunk(bytes(chunk))
                else:
                    for chunk in source:
                        if not chunk:
                            continue
                        await _send_chunk(bytes(chunk))
            else:
                filehandle = await asyncio.to_thread(open, filename, "rb")
                conn.log.info(
                    "Successfully opened External file to read:%s", filename
                )
                try:
                    while True:
                        data = await asyncio.to_thread(filehandle.read, effectiveBlockSize)
                        if not data:
                            break
                        await _send_chunk(data)
                finally:
                    await asyncio.to_thread(filehandle.close)

            val = bytearray(i_pack(EXTAB_SOCK_DONE))
            await conn._write(val)
            await conn._flush()
            conn.log.info("sent EXTAB_SOCK_DONE to reader")

        except Exception as e:
            # Tell the server the stream is over, then let the protocol read the
            # server's answer to the statement (its error and ReadyForQuery). Raising
            # here would leave that answer unread and desynchronise the connection.
            conn.log.error("External table transfer for '%s' failed: %s", filename, str(e))
            conn._ext_table_failure = e
            if isinstance(e, RemoteFileRefused) and getattr(conn, "error", None) is None:
                conn.error = OperationalError(str(e))
            try:
                # The server reads an error message and an error object after the
                # status code, mirroring the EXTAB_SOCK_ERROR frame it sends to us.
                message = str(e).encode("utf-8", "replace")[:_ERROR_FIELD_MAX]
                obj = filename.encode("utf-8", "replace")[:_ERROR_FIELD_MAX]
                val = bytearray(i_pack(EXTAB_SOCK_ERROR))
                val.extend(h_pack(len(message)))
                val.extend(message)
                val.extend(h_pack(len(obj)))
                val.extend(obj)
                await conn._write(val)
                await conn._flush()
            except Exception as exc:
                conn.log.debug(
                    "Error sending EXTAB_SOCK_ERROR after file failure: %s",
                    exc,
                    exc_info=True,
                )

    # ----- Log / error file retrieval --------------------------------------

    async def getFileFromBE(self, logDir: str, filename: str, logType: int) -> bool:
        """Retrieve a log / bad-row / stats file from the backend after an
        external table operation.
        """
        conn = self._conn
        status = True
        fh: Any = None
        fullpath = filename
        try:
            # The directory must be the statement's LOGDIR, the name a plain
            # file name, and the type a known log kind, so the server cannot
            # place an arbitrary file or pick an unchecked extension.
            context = getattr(conn, "_extab_context", None)
            if context is None:
                context = ExternalTableContext.none()
            context.require_log_directory(logDir)
            if not _valid_log_file_name(filename):
                raise RemoteFileRefused(
                    f"the server supplied an invalid external-table log file name {filename!r}"
                )
            suffix = _LOG_EXTENSIONS.get(logType)
            if suffix is None:
                raise RemoteFileRefused(f"unknown external-table log type {logType}")
            context.claim_log_transfer(filename, logType)
            base = os.path.join(logDir, filename + suffix)
            candidate = base
            counter = 2
            while True:
                try:
                    fh = await asyncio.to_thread(open, candidate, "xb")
                    fullpath = candidate
                    break
                except FileExistsError:
                    candidate = f"{base}.{counter}"
                    counter += 1
        except OSError as exc:
            # Refused or unopenable: the file's data is still read and discarded,
            # so the session stays in sync.
            conn.log.warning("Not writing server log file %r: %s", filename, exc)
            if isinstance(exc, RemoteFileRefused) and getattr(conn, "error", None) is None:
                conn.error = OperationalError(str(exc))
            status = False

        try:
            while True:
                numBytes = i_unpack(await conn._read(4))[0]
                if numBytes == 0:
                    break
                dataBuffer = await conn._read(numBytes)
                if status and fh is not None:
                    try:
                        await asyncio.to_thread(fh.write, dataBuffer)
                        conn.log.info(
                            "Successfully written data into file: %s", fullpath
                        )
                    except Exception as e:
                        conn.log.error(
                            "Error in writing data to file '%s': %s", fullpath, str(e)
                        )
                        status = False
        finally:
            if fh is not None:
                await asyncio.to_thread(fh.close)

        return status


__all__ = [
    "ExternalTableAnalysis",
    "ExternalTableContext",
    "ExternalTableManager",
    "PendingExport",
    "RemoteFileRefused",
    "analyze_external_sql",
    "check_remote_path",
    "statement_file_literals",
]

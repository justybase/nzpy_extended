"""External table operations for Netezza COPY / UNLOAD.

``ExternalTableManager`` handles data streaming between the Python client
and the Netezza server for external-table import (``INSERT INTO ... FROM
EXTERNAL``) and export (``CREATE EXTERNAL TABLE ... AS SELECT``).

Previously these methods lived on ``Connection``.
"""

from __future__ import annotations

import asyncio
import os
import re
import stat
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


@dataclass(frozen=True)
class _Token:
    kind: str  # "word", "string" or "other"
    value: str
    start: int
    end: int


def _fold(path: str) -> str:
    return path.casefold() if os.name == "nt" else path


def _normalize_path(path: str) -> str | None:
    try:
        normalized = os.path.abspath(path)
    except (OSError, ValueError):
        return None
    while len(normalized) > 1 and normalized.endswith(os.sep):
        normalized = normalized[:-1]
    return normalized


def _matches_any(server_value: str, declared: tuple[str, ...]) -> bool:
    if not declared:
        return False
    folded_server = _fold(server_value)
    normalized_server = _normalize_path(server_value)
    for candidate in declared:
        if _fold(candidate) == folded_server:
            return True
        normalized_candidate = _normalize_path(candidate)
        if (normalized_candidate is not None and normalized_server is not None
                and _fold(normalized_candidate) == _fold(normalized_server)):
            return True
    return False


@dataclass(frozen=True)
class ExternalTableAnalysis:
    """What the statement the driver just sent authorizes the server to ask for."""

    allows_transfer: bool = False
    paths: tuple[str, ...] = ()
    log_dirs: tuple[str, ...] = ()
    unparseable: bool = False

    def matches_path(self, server_path: str) -> bool:
        return _matches_any(server_path, self.paths)

    def matches_log_directory(self, server_log_dir: str) -> bool:
        # No LOGDIR declared: any server directory is accepted for the check,
        # but the file is still written inside local_data_dir, never there.
        return not self.log_dirs or _matches_any(server_log_dir, self.log_dirs)


def _tokenize(sql: str) -> list[_Token] | None:
    """Tokenize SQL, skipping comments and quoted identifiers.

    Returns None for an unterminated string/identifier/comment, which makes
    the statement unparseable (fail closed, like the .NET driver).
    """
    tokens: list[_Token] = []
    i, n = 0, len(sql)
    while i < n:
        current = sql[i]
        if current.isspace():
            i += 1
            continue
        if current == "'":
            start = i
            i += 1
            value: list[str] = []
            closed = False
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        value.append("'")
                        i += 2
                        continue
                    i += 1
                    closed = True
                    break
                value.append(sql[i])
                i += 1
            if not closed:
                return None
            tokens.append(_Token("string", "".join(value), start, i))
            continue
        if current == '"':
            start = i
            i += 1
            closed = False
            while i < n:
                if sql[i] == '"':
                    if i + 1 < n and sql[i + 1] == '"':
                        i += 2
                        continue
                    i += 1
                    closed = True
                    break
                i += 1
            if not closed:
                return None
            tokens.append(_Token("other", "", start, i))
            continue
        if current == "-" and i + 1 < n and sql[i + 1] == "-":
            i += 2
            while i < n and sql[i] != "\n":
                i += 1
            continue
        if current == "/" and i + 1 < n and sql[i + 1] == "*":
            close = sql.find("*/", i + 2)
            if close < 0:
                return None
            i = close + 2
            continue
        if current == "$":
            start = i
            tag_end = i + 1
            while tag_end < n and (sql[tag_end].isalnum() or sql[tag_end] == "_"):
                tag_end += 1
            if tag_end < n and sql[tag_end] == "$":
                tag = sql[i + 1:tag_end]
                terminator = "$" + tag + "$"
                content_start = tag_end + 1
                close = sql.find(terminator, content_start)
                if close < 0:
                    return None
                tokens.append(_Token("string", sql[content_start:close], start,
                                     close + len(terminator)))
                i = close + len(terminator)
                continue
            tokens.append(_Token("other", "$", start, start + 1))
            i += 1
            continue
        if current.isalpha() or current == "_":
            start = i
            i += 1
            while i < n and (sql[i].isalnum() or sql[i] in "_$"):
                i += 1
            tokens.append(_Token("word", sql[start:i], start, i))
            continue
        tokens.append(_Token("other", current, i, i + 1))
        i += 1
    return tokens


def _string_after(tokens: list[_Token], index: int) -> str | None:
    if index >= len(tokens):
        return None
    token = tokens[index]
    if token.kind == "string":
        return token.value
    # One optional '=' or '(' before the literal: LOGDIR = 'x', DATAOBJECT('x').
    if token.kind == "other" and token.value in ("=", "("):
        if index + 1 < len(tokens) and tokens[index + 1].kind == "string":
            return tokens[index + 1].value
    return None


def _bare_value_after(sql: str, tokens: list[_Token], index: int) -> str | None:
    if index >= len(tokens):
        return None
    if tokens[index].kind == "other" and tokens[index].value == "=":
        index += 1
        if index >= len(tokens):
            return None
    start = tokens[index].start
    end = start
    while end < len(sql) and not sql[end].isspace() and sql[end] not in "),;":
        end += 1
    return sql[start:end] or None


def analyze_statement(sql: str | None) -> ExternalTableAnalysis:
    """Classify one statement for external-table transfers.

    A transfer is allowed only when the fully parseable statement names an
    EXTERNAL table together with REMOTESOURCE as SQL words (not inside
    literals, quoted identifiers or comments), and the server-named path then
    has to match a literal extracted from ``CREATE EXTERNAL TABLE '...'``,
    ``FROM EXTERNAL '...'`` or ``DATAOBJECT('...')``.
    """
    if not sql:
        return ExternalTableAnalysis()
    lowered = sql.lower()
    if "external" not in lowered and "remotesource" not in lowered:
        return ExternalTableAnalysis()
    tokens = _tokenize(sql)
    if tokens is None:
        return ExternalTableAnalysis(unparseable=True)

    has_external = False
    has_remote_source = False
    paths: list[str] = []
    log_dirs: list[str] = []
    for index, token in enumerate(tokens):
        if token.kind != "word":
            continue
        keyword = token.value.upper()
        if keyword == "EXTERNAL":
            has_external = True
            if (index + 1 < len(tokens) and tokens[index + 1].kind == "word"
                    and tokens[index + 1].value.upper() == "TABLE"):
                # CREATE EXTERNAL TABLE 'file' ... (unload target).
                if (path := _string_after(tokens, index + 2)) is not None:
                    paths.append(path)
            elif (path := _string_after(tokens, index + 1)) is not None:
                # ... FROM EXTERNAL 'file' ... (load source).
                paths.append(path)
        elif keyword == "REMOTESOURCE":
            has_remote_source = True
        elif keyword == "DATAOBJECT":
            if (path := _string_after(tokens, index + 1)) is not None:
                paths.append(path)
        elif keyword == "LOGDIR":
            if (log_dir := _string_after(tokens, index + 1)) is not None:
                log_dirs.append(log_dir)
            elif (bare := _bare_value_after(sql, tokens, index + 1)) is not None:
                log_dirs.append(bare)

    return ExternalTableAnalysis(
        allows_transfer=has_external and has_remote_source,
        paths=tuple(paths),
        log_dirs=tuple(log_dirs),
    )


def statement_file_literals(sql: str) -> frozenset[str]:
    """Data/log path literals extracted from an external-table statement."""
    analysis = analyze_statement(sql)
    return frozenset(analysis.paths) | frozenset(analysis.log_dirs)


class RemoteFileRefused(PermissionError):
    """The server asked for a client file the current statement does not authorize."""


def _analysis_for(conn: Any) -> ExternalTableAnalysis | None:
    return getattr(conn, "_extab_analysis", None)


def external_transfer_permitted(conn: Any) -> bool:
    if not getattr(conn, "_external_table_transfers", True):
        return False
    if getattr(conn, "_ext_table_active", False) or getattr(conn, "_ext_table_source", None) is not None:
        return True
    analysis = _analysis_for(conn)
    return bool(analysis is not None and analysis.allows_transfer)


def _refusal_detail(conn: Any) -> str:
    if not getattr(conn, "_external_table_transfers", True):
        return "external-table transfers are disabled (external_table_transfers=False)"
    return "the current statement did not name an EXTERNAL table with REMOTESOURCE"


def check_remote_path(conn: Any, path: str) -> None:
    """Raise ``RemoteFileRefused`` unless ``path`` is a data path of this statement."""
    if not getattr(conn, "_external_table_transfers", True):
        raise RemoteFileRefused(
            f"refusing server-requested external-table file {path!r}: "
            + _refusal_detail(conn))
    if getattr(conn, "_ext_table_active", False) or getattr(conn, "_ext_table_source", None) is not None:
        raise RemoteFileRefused(
            f"refusing server-requested external-table file {path!r}: "
            "a bulk copy streams rows from memory and does not name a local file")
    analysis = _analysis_for(conn)
    if analysis is None:
        # Backwards-compatible fallback for lightweight test doubles.
        if path in getattr(conn, "_extab_paths", frozenset()):
            return
        raise RemoteFileRefused(
            f"refusing server-requested external-table file {path!r}: "
            + _refusal_detail(conn))
    if not analysis.allows_transfer or not analysis.matches_path(path):
        raise RemoteFileRefused(
            f"refusing server-requested external-table file {path!r}: "
            + (_refusal_detail(conn) if not analysis.allows_transfer
               else "the server named a path the current statement did not name"))


_DEVICE_PREFIXES = ("\\\\.\\", "\\\\?\\", "//./", "//?/")


def is_device_path(path: str) -> bool:
    return path.startswith(_DEVICE_PREFIXES)


def is_named_pipe_path(path: str) -> bool:
    """Only a simple ``\\\\.\\pipe\\NAME`` on Windows is an accepted device path."""
    if os.name != "nt":
        return False
    prefix = "\\\\.\\pipe\\"
    if path[:len(prefix)].lower() != prefix:
        return False
    name = path[len(prefix):]
    return bool(name) and ".." not in name and not any(c in name for c in "\\/:")


def _is_within_root(full_path: str, root: str) -> bool:
    folded_root = _fold(root)
    folded_full = _fold(full_path)
    prefix = folded_root if folded_root.endswith(os.sep) else folded_root + os.sep
    return folded_full == folded_root or folded_full.startswith(prefix)


def _ensure_no_linked_ancestor(full_path: str, root: str) -> None:
    directory = os.path.dirname(full_path)
    while directory and _fold(directory) != _fold(root):
        if os.path.islink(directory):
            raise RemoteFileRefused(
                f"refusing external-table file {full_path!r}: {directory!r} is a "
                "symbolic link or reparse point")
        parent = os.path.dirname(directory)
        if parent == directory:
            return
        directory = parent


def ensure_not_link(path: str) -> None:
    if is_named_pipe_path(path):
        return
    if os.path.islink(path):
        raise RemoteFileRefused(
            f"refusing external-table file {path!r}: symbolic link or reparse point")


def resolve_local_path(conn: Any, path: str) -> str:
    """Resolve an authorized data/log path inside ``local_data_dir``.

    A validated Windows named pipe is handed through untouched (probing it
    would consume the server's only pipe instance). Every other device path
    is refused.
    """
    if is_named_pipe_path(path):
        return path
    if is_device_path(path):
        raise RemoteFileRefused(
            f"refusing external-table file {path!r}: device paths are not allowed; "
            "only a Windows named pipe (\\\\.\\pipe\\NAME) is accepted")
    root = getattr(conn, "_local_data_dir", None)
    if not root:
        raise RemoteFileRefused(
            f"refusing external-table file {path!r}: local_data_dir is not configured; "
            "set local_data_dir to the directory external-table files may use, or set "
            "external_table_transfers=False when the application does not use them")
    root_abs = os.path.abspath(os.fspath(root))
    full = os.path.abspath(path)
    if not _is_within_root(full, root_abs):
        raise RemoteFileRefused(
            f"refusing external-table file {path!r}: outside the configured "
            f"local_data_dir {root!r}")
    _ensure_no_linked_ancestor(full, root_abs)
    return full
_ERROR_FIELD_MAX = 1000


class ExternalTableManager:
    """Owns the ``xferTable``, ``receiveAndWriteDatatoExternal``, and
    ``getFileFromBE`` methods.

    An instance is created by ``Connection`` and kept as ``self._extab``.
    """

    def __init__(self, conn: Connection) -> None:
        self._conn = conn

    # ----- Inbound (server to client) — data reception ---------------------

    async def receiveAndWriteDatatoExternal(
        self,
        fname: str | None,
        fh: Any,
    ) -> None:
        """Receive data blocks from the backend and write them to *fh*."""
        conn = self._conn
        await conn._read(4)

        try:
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
            if filename == EXTERNAL_TABLE_STREAM_MARKER and conn._ext_table_source is not None:
                conn.log.info("Using in-memory data source for external table import")
                source = conn._ext_table_source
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
                check_remote_path(conn, filename)
                resolved = resolve_local_path(conn, filename)
                ensure_not_link(resolved)
                filehandle = await asyncio.to_thread(open, resolved, "rb")
                conn.log.info(
                    "Successfully opened External file to read:%s", resolved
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
            if isinstance(e, RemoteFileRefused) and conn.error is None:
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

    async def openUnloadFile(self, fname: str) -> Any:
        """Open the unload target named by a 'u' request, or raise OSError.

        The server-named path must be a data path of the current statement and
        resolve inside local_data_dir (a validated Windows named pipe is the
        only device-path exception). Symlinked targets are refused.
        """
        conn = self._conn
        check_remote_path(conn, fname)
        resolved = resolve_local_path(conn, fname)
        ensure_not_link(resolved)
        if is_named_pipe_path(resolved):
            return await asyncio.to_thread(open, resolved, "wb")
        stat_result = (
            await asyncio.to_thread(os.stat, resolved)
            if os.path.exists(resolved)
            else None
        )
        is_fifo = stat.S_ISFIFO(stat_result.st_mode) if stat_result else False
        return await asyncio.to_thread(open, resolved, "wb" if is_fifo else "wb+")

    # ----- Log / error file retrieval --------------------------------------

    async def getFileFromBE(self, logDir: str, filename: str, logType: int) -> bool:
        """Retrieve a log / bad-row / stats file from the backend after an
        external table operation.
        """
        conn = self._conn
        status = True
        fh: Any = None
        fullpath = filename
        bulk_active = bool(getattr(conn, "_ext_table_active", False)
                           or getattr(conn, "_ext_table_source", None) is not None)
        try:
            if bulk_active:
                # Bulk loads stream rows from memory: server log payloads are
                # drained below without creating a local file.
                pass
            else:
                if not external_transfer_permitted(conn):
                    raise RemoteFileRefused(
                        "refusing server-requested external-table log file: "
                        + _refusal_detail(conn))
                analysis = _analysis_for(conn)
                if analysis is not None:
                    if not analysis.allows_transfer:
                        raise RemoteFileRefused(
                            "refusing server-requested external-table log file: "
                            + _refusal_detail(conn))
                    if not analysis.matches_log_directory(logDir):
                        raise RemoteFileRefused(
                            f"refusing server-requested log directory {logDir!r}: "
                            "the current statement did not declare it in LOGDIR")
                elif logDir not in getattr(conn, "_extab_paths", frozenset()):
                    raise RemoteFileRefused(
                        f"refusing server-requested log directory {logDir!r}: "
                        + _refusal_detail(conn))
                suffixes = {1: ".nzlog", 2: ".nzbad", 3: ".nzstats"}
                if logType not in suffixes:
                    raise RemoteFileRefused(
                        f"refusing external-table log file: unknown log type {logType}")
                # One plain file name: no separators, drive/stream colon, NUL or
                # parent-directory segments. The extension is appended here.
                if (not filename or filename in (".", "..")
                        or any(c in filename for c in "\\/:\x00")
                        or ".." in filename):
                    raise RemoteFileRefused(
                        f"the server sent an invalid log file name {filename!r}")
                root = getattr(conn, "_local_data_dir", None)
                if not root:
                    raise RemoteFileRefused(
                        "refusing server-requested external-table log file: "
                        "local_data_dir is not configured")
                candidate = resolve_local_path(
                    conn, os.path.join(os.fspath(root), filename + suffixes[logType]))
                ensure_not_link(candidate)
                # Never overwrite an existing log: take a fresh ".2"/".3" name.
                fullpath = candidate
                suffix_number = 2
                while True:
                    try:
                        fh = await asyncio.to_thread(open, fullpath, "xb")
                        break
                    except FileExistsError:
                        fullpath = f"{candidate}.{suffix_number}"
                        suffix_number += 1
        except RemoteFileRefused as exc:
            # Refused: the payload is still read and discarded below, so the
            # session stays in sync, and conn.error surfaces the refusal.
            conn.log.warning("Not writing server log file %r: %s", filename, exc)
            if conn.error is None:
                conn.error = OperationalError(str(exc))
            status = False
        except OSError as exc:
            conn.log.warning("Not writing server log file %r: %s", filename, exc)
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
    "ExternalTableManager",
    "RemoteFileRefused",
    "analyze_statement",
    "check_remote_path",
    "external_transfer_permitted",
    "is_device_path",
    "is_named_pipe_path",
    "resolve_local_path",
    "statement_file_literals",
]

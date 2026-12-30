from __future__ import annotations

import getpass
import os
import platform
import tempfile
import logging
import logging.handlers
import socket
import ssl as ssl_module
import asyncio
from collections import defaultdict, deque
from collections.abc import Callable, Iterable, AsyncIterable, Iterator, Sequence
from contextlib import contextmanager
from copy import deepcopy
from datetime import (datetime as Datetime)


from typing import Any
from warnings import warn

import nzpy_extended

from . import _bulk, handshake
from ._extab import (
    ExternalTableAnalysis,
    ExternalTableContext,
    analyze_external_sql,
)
from ._constants import DEFAULT_BUFFER_SIZE, DEFAULT_HANDSHAKE_TIMEOUT
from .buffered_stream import NzBufferedStream

from .exceptions import (Warning, Error, InterfaceError,
                         ConnectionClosedError, DatabaseError, DataError,
                         OperationalError, IntegrityError, InternalError,
                         ProgrammingError, NotSupportedError,
                         ArrayContentNotSupportedError,
                         ArrayContentNotHomogenousError,
                         ArrayDimensionsNotConsistentError)

from .types import (BINARY, Binary, Date, Time, Timestamp,
                    DateFromTicks, TimeFromTicks, TimestampFromTicks,
                    Interval, LogOptions,
                    PGType, PGEnum, PGJson, PGJsonb, PGText, PGTsvector,
                    PGVarchar,
                    FC_BINARY,
                    null_send)

from .protocol import (
    CONN_EXECUTING,
    EXTERNAL_TABLE_STREAM_MARKER,
    NULL_BYTE,
    nzpy_extended_client_version,
)

from .cursor import Cursor

from .load_data import load_data

from .utils import (
    i_pack, h_pack, q_pack, iii_pack, ii_pack,
    min_int2, max_int2, min_int4, max_int4,
    min_int8, max_int8,
    convert_paramstyle,
    render_prepared_statement,
    walk_array, array_find_first_element, array_flatten,
    array_check_dimensions, array_has_null,
    array_dim_lengths,
    pg_array_types,
    pg_to_py_encodings,
)

NULL_CHAR = "\x00"

arr_trans = dict(zip(map(ord, "[] 'u"), list('{}') + [None] * 3))

# The label the vendor ODBC driver and the C# driver send in their client-info
# probe. Kept identical so a tool that recognises one driver's audit row
# recognises ours; it names the protocol rather than this package, because the
# column it feeds lives in _V_SESSION and is read by DBA tooling.
_ODBC_COMPATIBLE_CLIENT_LABEL = f"ODBC Client Version: {nzpy_extended_client_version}"


def _client_os_user() -> str:
    """Local account name reported to the appliance when the caller opts in.

    Falls back to environment variables because ``getpass.getuser()`` raises
    ``OSError`` where no login record exists - containers and service accounts
    often have neither ``LOGNAME`` nor ``USER``. A partial value is worse than
    none, so an unresolvable account yields an empty string and the statement is
    skipped rather than sent with a blank value.
    """
    try:
        return getpass.getuser()
    except (OSError, KeyError):
        return os.environ.get("USERNAME") or os.environ.get("USER") or ""


def _client_info_statement(os_user: str) -> str:
    """The startup probe that reports who is connected.

    This mirrors the statement both the vendor ODBC driver and the C# driver
    send: Netezza has no handshake field for the client OS account, so the
    server copies the text after ``OS Username: `` out of a statement's text
    into ``_V_SESSION.CLIENT_OS_USERNAME``. Keeping the same shape as those
    drivers means the same value lands in the same column.

    ``version()`` is kept first so the statement is still useful on its own:
    it returns the server release, which the connection logs at debug level.
    """
    return (
        "select version(), "
        f"'{_ODBC_COMPATIBLE_CLIENT_LABEL}', "
        "'64-bit', "
        f"'OS Platform: {platform.system()}', "
        f"'OS Username: {os_user}'"
    )


def _client_info_matches(row: Sequence[Any]) -> bool:
    """Whether a client-info row really came from this statement.

    Some servers answer an unknown ``version()`` shape differently, and a
    prepared-statement cache could in principle return a stale row. Only a row
    whose first column looks like a Netezza release is accepted.
    """
    if not row:
        return False
    release = row[0]
    return isinstance(release, str) and "Release" in release


async def _collect_rows(rows: Iterable[Any] | AsyncIterable[Any]) -> list[Any]:
    """Materialise rows so the schema can be inferred from every one of them."""
    if isinstance(rows, AsyncIterable):
        return [row async for row in rows]
    return list(rows)


class Connection:
    sock: Any
    _usock: Any
    _stream: NzBufferedStream | None
    in_transaction: bool
    # True after an error inside a transaction block, until it is ended.
    _transaction_failed: bool
    error: Any
    _ext_table_source: Any
    _ext_table_failure: BaseException | None
    _extab_pending_export: Any
    command_generation: int
    _char_varchar_encoding: str
    _client_encoding: str
    _commands_with_count: tuple[bytes, ...]
    notifications: deque[Any]
    parameter_statuses: deque[Any]
    max_prepared_statements: int
    log: logging.Logger
    user: bytes
    password: bytes | None
    autocommit: bool
    _caches: dict[str, Any]
    commandNumber: int
    status: int | None
    _host: str | None
    _port: int
    _unix_sock: str | None
    _backend_pid: int | None
    _backend_key: int | None
    _read: Callable[[int], Any]
    _write: Callable[[bytes | bytearray], Any]
    _flush: Callable[[], Any]
    _backend_key_data: Any
    _dirty_socket: bool
    # True from a response header until ReadyForQuery: the body may be unread.
    _frame_in_progress: bool
    # First DataError seen while reading a result; raised at ReadyForQuery.
    _deferred_decode_error: DataError | None
    pg_types: defaultdict[Any, Any]
    py_types: dict[Any, Any] = {}
    inspect_funcs: dict[Any, Any] = {}
    message_types: dict[Any, Any]
    _cursor: Cursor
    _active_generator: Any
    _active_cursor: Any
    _cached_header: Any
    _copy_done: bool
    _server_version: Any
    _server_release: str | None
    tupdesc: Any

    Warning = property(lambda self: self._getError(Warning))
    Error = property(lambda self: self._getError(Error))
    InterfaceError = property(lambda self: self._getError(InterfaceError))
    ConnectionClosedError = property(lambda self:
                                     self._getError(ConnectionClosedError))
    DatabaseError = property(lambda self: self._getError(DatabaseError))
    OperationalError = property(lambda self: self._getError(OperationalError))
    IntegrityError = property(lambda self: self._getError(IntegrityError))
    InternalError = property(lambda self: self._getError(InternalError))
    ProgrammingError = property(lambda self: self._getError(ProgrammingError))
    NotSupportedError = property(
        lambda self: self._getError(NotSupportedError))

    async def __aenter__(self) -> Connection:
        return self

    async def __aexit__(self, exc_type: object, exc_value: object, traceback: object) -> None:
        try:
            if exc_type is None:
                await self.commit()
            else:
                try:
                    await self.rollback()
                except Exception:
                    self.log.debug("Rollback failed during context exit", exc_info=True)
        finally:
            try:
                await self.close()
            except Exception:
                self.log.debug("Close failed during context exit", exc_info=True)

    def __del__(self) -> None:
        try:
            pending = getattr(self, '_extab_pending_export', None)
            if pending is not None:
                self._extab_pending_export = None
                try:
                    if getattr(pending, 'fh', None) is not None:
                        pending.fh.close()
                except Exception:
                    pass
                if getattr(pending, 'created', False) and getattr(pending, 'fname', None):
                    try:
                        if os.path.isfile(pending.fname) and not os.path.islink(pending.fname):
                            os.remove(pending.fname)
                    except Exception:
                        pass
            usock = getattr(self, '_usock', None)
            if usock is not None:
                log = getattr(self, 'log', logging.getLogger("nzpy_extended"))
                try:
                    usock.shutdown(socket.SHUT_RDWR)
                except Exception as exc:
                    log.debug(
                        "Socket shutdown error in Connection.__del__: %s",
                        exc,
                        exc_info=True,
                    )
                try:
                    usock.close()
                except Exception as exc:
                    log.debug(
                        "Socket close error in Connection.__del__: %s",
                        exc,
                        exc_info=True,
                    )
        except Exception as exc:
            logging.getLogger("nzpy_extended").debug(
                "Error in Connection.__del__: %s", exc, exc_info=True
            )

    def _getError(self, error: type) -> type:
        warn(
            "DB-API extension connection.%s used" %
            error.__name__, stacklevel=3)
        return error

    def __init__(self) -> None:
        self._closed = False
        self.sock = None
        self._usock = None
        self._stream = None
        self._frame_in_progress = False
        self._deferred_decode_error = None
        self.in_transaction = False
        self._transaction_failed = False
        self.error = None
        self._ext_table_source = None
        self._ext_table_failure = None
        self._extab_paths: frozenset[str] = frozenset()
        self._extab_context = ExternalTableContext.none()
        self._extab_pending_export = None
        self.command_generation = 0
        self._buffer_size = DEFAULT_BUFFER_SIZE
        # Task that currently owns the wire; see ``_operation``.
        self._op_owner: asyncio.Task[Any] | None = None

        # Internal service objects — created here so they're available
        # immediately after ``Connection()``, even before ``connect()``.
        from ._protocol import ProtocolHandler
        from ._dbos import DbosParser
        from ._extab import ExternalTableManager
        from ._metadata import MetadataResolver
        from ._metadata_api import ConnectionMetadataProvider

        self._protocol = ProtocolHandler(self)
        self._dbos = DbosParser(self)
        self._extab = ExternalTableManager(self)
        self._meta = MetadataResolver()
        self.meta = ConnectionMetadataProvider(self)

    async def connect(
            self, user: str | bytes, host: str | None, unix_sock: str | None, port: int,
            database: str | None, password: str | bytes | None, ssl: Any,
            securityLevel: int, timeout: float | None, application_name: str | None,
            max_prepared_statements: int, datestyle: str, logLevel: int | None, tcp_keepalive: bool,
            char_varchar_encoding: str, logOptions: LogOptions = LogOptions.Inherit,
            client_encoding: str = "utf8",
            pgOptions: str | None = None, ssl_verify: bool = True,
            connect_timeout: float | None = None,
            buffer_size: int = DEFAULT_BUFFER_SIZE,
            send_client_os_user: bool = False,
            ssl_target_host: str | None = None) -> None:
        if ssl_target_host is not None:
            if not isinstance(ssl_target_host, str):
                raise TypeError("ssl_target_host must be a str or None")
            ssl_target_host = ssl_target_host.strip()
            if not ssl_target_host:
                ssl_target_host = None
            elif any(c.isspace() for c in ssl_target_host):
                raise ValueError(
                    "ssl_target_host must be a host name or IP address without whitespace")
        self._buffer_size = buffer_size
        self._char_varchar_encoding = char_varchar_encoding
        self._client_encoding = "utf8"
        self._send_client_os_user = bool(send_client_os_user)
        # Set by the protocol when the server reports its version; a
        # LooseVersion used for feature comparisons.
        self._server_version: Any = None
        # Release string from the client-info SELECT, when send_client_os_user
        # is on. Deliberately separate from ``_server_version``: overwriting
        # that LooseVersion with a string would break the comparisons.
        self._server_release: str | None = None
        self._commands_with_count = (
            b"INSERT", b"DELETE", b"UPDATE"
        )
        self.notifications = deque(maxlen=100)
        self.parameter_statuses = deque(maxlen=100)
        self.max_prepared_statements = int(max_prepared_statements)

        # None (the default) leaves the logger level to the application's logging
        # configuration. 0/1/2 are the legacy DEBUG/INFO/WARNING shorthands.
        if logLevel is not None and logLevel not in (
                logging.DEBUG, logging.INFO, logging.ERROR, logging.CRITICAL,
                logging.FATAL, logging.WARN, logging.WARNING):
            if logLevel == 0:
                logLevel = logging.DEBUG
            elif logLevel == 1:
                logLevel = logging.INFO
            elif logLevel == 2:
                logLevel = logging.WARNING
            else:
                logLevel = logging.INFO

        database_name = database if database is not None else "<default>"
        self.log = logging.getLogger(f"nzpy_extended.Connection[{database_name}]")
        if logLevel is not None:
            self.log.setLevel(logLevel)

        # The logger is shared by every connection to the same database, so the
        # file handler is added once instead of once per connection.
        if logOptions & LogOptions.Logfile and not any(
                getattr(handler, "_nzpy_logfile", False) for handler in self.log.handlers):
            h = logging.handlers.RotatingFileHandler(
                'nzpy_extended.log', maxBytes=100 * 1024 ** 2, backupCount=5)
            fmt = logging.Formatter(
                '%(asctime)s (%(process)s) [%(name)s:%(filename)s:'
                '%(lineno)s] %(levelname)s: %(message)s',
                datefmt='%Y-%m-%d %H:%M:%S.000000 %Z')
            h.setFormatter(fmt)
            h._nzpy_logfile = True  # type: ignore[attr-defined]
            self.log.addHandler(h)
        if not logOptions & LogOptions.Inherit:
            self.log.propagate = False

        if user is None:
            raise InterfaceError(
                "The 'user' connection parameter cannot be None")

        if isinstance(user, str):
            self.user = user.encode('utf8')
        else:
            self.user = user

        if isinstance(password, str):
            self.password = password.encode('utf8')
        else:
            self.password = password

        self.autocommit = True

        self._caches = {}
        self.commandNumber = -1
        self.status = None
        self._host = host
        self._port = port
        self._unix_sock = unix_sock

        try:
            if unix_sock is None and host is not None:
                self._usock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            elif unix_sock is not None:
                if not hasattr(socket, "AF_UNIX"):  # pyright: ignore[reportAttributeAccessIssue]
                    raise InterfaceError(
                        "attempt to connect to unix socket on unsupported "
                        "platform")
                self._usock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)  # pyright: ignore[reportAttributeAccessIssue,reportUnknownMemberType,reportUnknownArgumentType]
            else:
                raise ProgrammingError(
                    "one of host or unix_sock must be provided")
            sock_timeout = connect_timeout if connect_timeout is not None else timeout

            self._usock.setblocking(False)
            loop = asyncio.get_event_loop()
            if unix_sock is None and host is not None:
                connect_coro = loop.sock_connect(self._usock, (host, port))
            elif unix_sock is not None:
                connect_coro = loop.sock_connect(self._usock, unix_sock)
            else:
                connect_coro = None
            if sock_timeout is not None and connect_coro is not None:
                await asyncio.wait_for(connect_coro, timeout=sock_timeout)
            elif connect_coro is not None:
                await connect_coro

            if tcp_keepalive:
                self._usock.setsockopt(
                    socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        except socket.error as e:
            if self._usock is not None:
                self._usock.close()
                self._usock = None
            raise InterfaceError("communication error", e) from e

        # The handshake runs on a blocking socket in a worker thread, which asyncio
        # cannot cancel, so it is bounded by a socket timeout instead.
        handshake_timeout = (connect_timeout if connect_timeout is not None
                             else timeout if timeout is not None
                             else DEFAULT_HANDSHAKE_TIMEOUT)
        self._usock.settimeout(handshake_timeout)
        if not isinstance(ssl, dict):
            hs_ssl: dict[str, Any] = {}
        else:
            hs_ssl = dict(ssl)  # pyright: ignore[reportUnknownArgumentType]
        hs_ssl.setdefault('ssl_verify', ssl_verify)
        if ssl_target_host is not None:
            # The dedicated option wins over a legacy ``ssl`` dict entry:
            # it names the host TLS presents (SNI) and verifies against,
            # while the socket above still dials ``host``.
            hs_ssl['server_hostname'] = ssl_target_host
        else:
            hs_ssl.setdefault('server_hostname', host)
        hs = handshake.SyncHandshake(
            self._usock, hs_ssl, self.log,
            send_client_os_user=self._send_client_os_user,
        )
        if application_name:
            hs.guardium_applName = application_name
        try:
            result = await asyncio.to_thread(
                hs.startup, database, securityLevel, user, password, pgOptions)
            if result is False:
                raise ProgrammingError(hs.last_error or "Error in handshake")
            self._usock = result
        except TimeoutError as exc:
            self._close_failed_handshake(hs)
            raise OperationalError(
                f"connection handshake did not complete within {handshake_timeout:g}s"
            ) from exc
        except BaseException:
            self._close_failed_handshake(hs)
            raise
        self._usock.settimeout(None)
        self._backend_pid = hs.backend_pid
        self._backend_key = hs.backend_key
        self._usock.setblocking(False)

        self._stream = NzBufferedStream(self._usock, max_size=self._buffer_size,
                                        buffer_size=self._buffer_size,
                                        on_fatal=self.close)

        stream = self._stream
        assert stream is not None

        async def _read(n: int) -> bytes:
            return await stream.read(n)

        async def _write(data: bytes | bytearray) -> None:
            await stream.write(data)

        async def _flush() -> None:
            pass

        self._read = _read
        self._write = _write
        self._flush = _flush
        self._backend_key_data = None
        self._dirty_socket = False
        self._frame_in_progress = False
        self._deferred_decode_error = None

        if hs.server_client_encoding is not None:
            encoding_lower = hs.server_client_encoding
        else:
            encoding_lower = client_encoding.lower()
        self._client_encoding = pg_to_py_encodings.get(encoding_lower) or encoding_lower

        from ._serializers import build_pg_types, build_py_types

        self.pg_types = build_pg_types(self._client_encoding)
        self.py_types = build_py_types(self._client_encoding)

        self.inspect_funcs = {
            Datetime: self.inspect_datetime,
            list: self.array_inspect,
            tuple: self.array_inspect,
            int: self.inspect_int}

        self.message_types = self._protocol.message_types

        async def conn_send_query() -> bool:

            if not await self._execute(self._cursor, "set nz_encoding to "
                                               f"'{client_encoding}'", None):
                return False

            if datestyle == 'MDY':
                query = "set DateStyle to 'US'"
            elif datestyle == 'DMY':
                query = "set DateStyle to 'EUROPEAN'"
            else:
                query = "set DateStyle to 'ISO'"

            if not await self._execute(self._cursor, query, None):
                return False

            # The client-version statement tells the server which driver is
            # connected.
            query = f"SET CLIENT_VERSION = '{nzpy_extended_client_version}'"
            if not await self._execute(self._cursor, query, None):
                return False

            # Opt-in: report the local OS account so _V_SESSION names the client
            # login. Netezza has no handshake field for it; the server copies
            # the text after "OS Username: " out of a statement into the
            # session row, which is why this is a SELECT rather than a SET.
            # The statement is the same shape the ODBC and C# drivers send.
            if send_client_os_user:
                os_user = _client_os_user()
                # Resolved once: an empty account fills nothing, so skip the
                # round trip rather than send a blank marker.
                if os_user:
                    if not await self._execute(
                            self._cursor,
                            _client_info_statement(os_user), None):
                        return False
                    # fetchall, not fetchone: it also exhausts the result
                    # generator, so the connection is left idle rather than
                    # mid-result.
                    rows = await self._cursor.fetchall()
                    if rows and _client_info_matches(rows[0]):
                        self._server_release = rows[0][0]

            return True

        self._cursor = self.cursor()
        self.error = None

        if not await conn_send_query():
            self.log.warning("Error sending initial setup queries")

        self.commandNumber = 0

        if self.error is not None:
            raise self.error

        self.in_transaction = False
        # The setup statements above are consumed by their callers, but a caller
        # may stop early (fetchone() on a multi-row result, for example), which
        # leaves the generator mid-result with ReadyForQuery still unread. The
        # read below is unconditional and assumes the wire is positioned at the
        # trailing padding, so drain any such result first: without this the
        # padding read consumes row bytes and desynchronises the stream.
        active_gen = getattr(self, '_active_generator', None)
        if active_gen is not None:
            await self.drain_protocol_generator(active_gen)
        await self._read(4)
        self.status = None

    def _close_failed_handshake(self, hs: Any) -> None:
        failed_socket = getattr(hs, '_usock', self._usock)
        try:
            failed_socket.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        try:
            failed_socket.close()
            failed_file = getattr(hs, '_sock', None)
            if failed_file is not None:
                failed_file.close()
        except Exception:
            self.log.debug("Error cleaning up failed handshake", exc_info=True)
        self._usock = None

    # (handle_* methods moved to _protocol.py)

    def cursor(self) -> Cursor:
        if self._closed:
            raise ConnectionClosedError()
        return Cursor(self)

    async def execute(self, operation: str, args: Any | None = None, timeout: float | None = None) -> Cursor:
        c = self.cursor()
        await c.execute(operation, args, timeout=timeout)
        return c

    @contextmanager
    def _operation(self) -> Iterator[None]:
        """Hold the wire for one public operation.

        The protocol has one request/response stream per connection, so two tasks
        using it at once would interleave messages. A second task fails fast with
        ``InterfaceError`` instead of corrupting the stream. The owning task may
        re-enter, so internal helpers can nest. ``cancel()`` and ``close()`` do not
        take the guard, because they have to run while an operation is in flight.
        """
        task = asyncio.current_task()
        owner = self._op_owner
        if owner is not None and owner is not task:
            raise InterfaceError(
                "Another operation is already in progress on this connection. "
                "Use a separate connection for each concurrent task."
            )
        if owner is not None:
            yield
            return
        self._op_owner = task
        try:
            yield
        finally:
            self._op_owner = None

    async def commit(self) -> None:
        if self._closed:
            raise ConnectionClosedError()
        with self._operation():
            await self._execute(self._cursor, "commit", None)
        self.in_transaction = False

    async def rollback(self) -> None:
        if self._closed:
            raise ConnectionClosedError()
        if not self.in_transaction:
            return
        with self._operation():
            await self._execute(self._cursor, "rollback", None)
        self.in_transaction = False

    async def close(self) -> None:
        self._closed = True
        extab = getattr(self, '_extab', None)
        if extab is not None:
            try:
                await extab.finish_statement()
            except Exception as exc:
                self.log.debug("Error cleaning external-table state during close: %s", exc)
        if getattr(self, '_usock', None) is None:
            return

        try:
            if getattr(self, '_usock', None) is not None:
                try:
                    self._usock.shutdown(socket.SHUT_RDWR)
                except OSError as e:
                    self.log.warning("Socket shutdown error during close: %s", e)
                try:
                    self._usock.close()
                except OSError as e:
                    self.log.warning("Socket close error during close: %s", e)
                self._usock = None
        except Exception as exc:
            self.log.debug("Error during connection close cleanup: %s", exc, exc_info=True)

        if hasattr(self, '_stream') and self._stream is not None:
            try:
                self._stream.close()
            except OSError as e:
                self.log.warning("Stream close error during close: %s", e)
            self._stream = None

        self.sock = None

    async def cancel(self, exec_gen: int | None = None) -> None:
        if getattr(self, '_backend_pid', None) is None or getattr(self, '_backend_key', None) is None:
            return

        if exec_gen is not None and exec_gen != self.command_generation:
            return

        try:
            if getattr(self, '_unix_sock', None) is not None:
                open_unix = getattr(asyncio, "open_unix_connection", None)
                if open_unix is None:
                    return
                reader, writer = await open_unix(self._unix_sock)
            else:
                if getattr(self, '_host', None) is None:
                    return
                reader, writer = await asyncio.open_connection(self._host, self._port)

            if exec_gen is not None and exec_gen != self.command_generation:
                writer.close()  # pyright: ignore[reportUnknownMemberType]
                return

            cancel_code = 80877102
            msg = bytearray(i_pack(16) + i_pack(cancel_code) + i_pack(self._backend_pid) + i_pack(self._backend_key))
            writer.write(msg)  # pyright: ignore[reportUnknownMemberType]
            await writer.drain()  # pyright: ignore[reportUnknownMemberType]
            try:
                await reader.read(1)  # pyright: ignore[reportUnknownMemberType]
            except Exception as exc:
                self.log.debug(
                    "Error reading cancel response: %s", exc, exc_info=True
                )
            writer.close()  # pyright: ignore[reportUnknownMemberType]
            await writer.wait_closed()  # pyright: ignore[reportUnknownMemberType]
            self.log.info("Sent cancellation request to backend")
        except Exception as e:
            self.log.warning("Could not send cancel request: %s", str(e))

    async def load_data(self, table_name: str, rows: Iterable[Any] | AsyncIterable[Any],
                        columns: Sequence[Any] | None = None,
                        delimiter: str = '|', encoding: str | None = None,
                        create_if_missing: bool = True, temporary: bool = False,
                        distribute_on_random: bool = True, logdir: str | None = None,
                        escape_char: str | None = '\\') -> int:
        """Bulk-load ``rows`` through the external-table protocol and return the row count.

        Validation happens before any DDL when the rows are materialised (lists,
        inference, existing tables are checked against the catalog). Generators with
        an explicit schema are streamed and validated as they are sent.
        """
        table = _bulk.check_table_name(table_name)
        options = _bulk.build_options(delimiter, escape_char, encoding,
                                      logdir if logdir is not None else tempfile.gettempdir())
        requested = _bulk.requested_columns(columns)

        catalog = await self._catalog_columns(table)
        schema: list[_bulk.Column] | None
        if catalog:
            schema = _bulk.columns_from_catalog(table, catalog, requested)
        elif not create_if_missing:
            raise ProgrammingError(f"table {table} does not exist")
        else:
            schema = _bulk.explicit_columns(requested)

        if schema is None:
            data = await _collect_rows(rows)
            if not data:
                raise ProgrammingError("No rows to load")
            schema = _bulk.infer_columns(data, requested)
            rows = data

        renderer = _bulk.RowRenderer(schema, options)
        source: Any
        if isinstance(rows, (list, tuple)):
            source = renderer.render(rows)
        else:
            source = renderer.stream(rows)

        sql = _bulk.insert_sql(table, schema, EXTERNAL_TABLE_STREAM_MARKER, options, renderer.encoding)
        # A table created here and its rows share one transaction: when the stream fails,
        # the server rolls back the CREATE too, so no empty table is left behind.
        transactional = not catalog and self.autocommit and not self.in_transaction
        if transactional:
            self.autocommit = False
        self._ext_table_failure = None
        self._ext_table_source = source
        try:
            if not catalog:
                await self.cursor().execute(
                    _bulk.create_table_sql(table, schema, temporary, distribute_on_random))
            cur = self.cursor()
            await cur.execute(sql)
            rowcount = cur.rowcount
            if transactional:
                await self.commit()
            return rowcount
        except Exception as exc:
            failure = self._ext_table_failure
            if failure is not None:
                # The server ends the session after an aborted stream, so the connection
                # cannot be used again. Close it and report the client-side error.
                await self.close()
                raise failure from exc
            if transactional:
                try:
                    await self.rollback()
                except Exception as rollback_exc:
                    self.log.warning("Rollback after failed load_data failed: %s", rollback_exc)
            raise
        finally:
            self._ext_table_source = None
            self._ext_table_failure = None
            if transactional and not self._closed:
                self.autocommit = True

    async def _catalog_columns(self, table: str) -> list[tuple[str, str]]:
        """(name, format_type) of each column of ``table`` in table order; empty if missing."""
        found = await self.meta.get_columns(table)
        return [(str(row['column_name']), str(row['data_type'])) for row in found]

    async def load_csv(
        self,
        table_name: str,
        csv_path: str,
        delimiter: str = ',',
        has_header: bool = True,
        sample_size: int = 1000,
        encoding: str = 'UTF8',
        create_if_missing: bool = True,
        temporary: bool = False,
        distribute_on_random: bool = True,
        escape_char: str | None = '\\',
        logdir: str | None = None,
    ) -> int:
        from .csv_import import load_csv as _load_csv

        return await _load_csv(
            self, table_name, csv_path,
            delimiter=delimiter,
            has_header=has_header,
            sample_size=sample_size,
            encoding=encoding,
            create_if_missing=create_if_missing,
            temporary=temporary,
            distribute_on_random=distribute_on_random,
            escape_char=escape_char,
            logdir=logdir,
        )

    def inspect_datetime(self, value: Datetime) -> Any:
        if value.tzinfo is None:
            return self.py_types[1114]
        else:
            return self.py_types[1184]

    def inspect_int(self, value: int) -> Any | None:
        if min_int2 < value < max_int2:
            return self.py_types[21]
        if min_int4 < value < max_int4:
            return self.py_types[23]
        if min_int8 < value < max_int8:
            return self.py_types[20]
        return None

    def make_params(self, values: tuple[Any, ...]) -> tuple[Any, ...]:
        params: list[Any] = []
        for value in values:
            typ = type(value)  # pyright: ignore[reportUnknownVariableType]
            try:
                params.append(self.py_types[typ])
            except KeyError:
                try:
                    params.append(self.inspect_funcs[typ](value))
                except KeyError as e:
                    param = None
                    for k, v in self.py_types.items():
                        try:
                            if isinstance(value, k):
                                param = v
                                break
                        except TypeError:
                            pass

                    if param is None:
                        for k, v in self.inspect_funcs.items():
                            try:
                                if isinstance(value, k):
                                    param = v(value)
                                    break
                            except TypeError:
                                pass
                            except KeyError:
                                pass

                    if param is None:
                        raise NotSupportedError(
                            "type " + str(e) + " not mapped to pg type")
                    else:
                        params.append(param)

        return tuple(params)

    async def Prepare(self, cursor: Cursor, query: str, vals: Any) -> str:
        statement, make_args = convert_paramstyle(nzpy_extended.paramstyle, query)
        args = tuple(make_args(vals))
        if len(args) >= 65536:
            self.log.warning("got %d parameters but PostgreSQL only "
                             "supports 65535 parameters", len(args))
        rendered_query, expected_args = render_prepared_statement(statement, args)
        if len(args) != expected_args:
            raise ProgrammingError(
                f"the statement uses {expected_args} parameter(s), but {len(args)} "
                "value(s) were supplied")
        if expected_args == 0:
            return statement
        return rendered_query

    async def drain_protocol_generator(self, generator: Any) -> None:
        if generator is None:
            return
        try:
            async for _state in generator:
                pass
        except StopAsyncIteration:
            pass
        finally:
            self._active_generator = None

    def _defer_decode_error(self, exc: DataError) -> None:
        """Keep the first value error and keep reading the result set.

        The row's bytes were already consumed, so the stream stays in sync.
        """
        if self._deferred_decode_error is None:
            self._deferred_decode_error = exc

    def _take_deferred_decode_error(self) -> DataError | None:
        """Pop the deferred value error to raise at ReadyForQuery.

        A server ErrorResponse takes precedence, so the value error is dropped.
        """
        exc = self._deferred_decode_error
        self._deferred_decode_error = None
        return None if self.error is not None else exc

    async def _retire_if_desynced(self) -> bool:
        """Close the connection if a read stopped mid-frame; return True if closed.

        The unread rest of such a frame cannot be re-framed, so draining it would
        read payload bytes as message headers.
        """
        stream = self._stream
        if not self._frame_in_progress and not (stream is not None and stream.partial_read):
            return False
        self.log.warning("Connection interrupted mid-frame; closing it")
        await self.close()
        return True

    def _is_reusable(self) -> bool:
        """False once the connection is closed or a read was cut mid-frame."""
        stream = self._stream
        return not self._closed and stream is not None and not stream.partial_read

    def _idle_socket_is_healthy(self) -> bool:
        """Non-blocking check that an idle connection shows no EOF or stray bytes.

        Such a socket would fail the ping query only after a round trip, and
        stray bytes mean the connection is already out of sync.
        """
        usock = self._usock
        if not self._is_reusable() or usock is None or self._stream is None:
            return False
        if self._stream.has_buffered_non_null():
            return False
        if isinstance(usock, ssl_module.SSLSocket):
            # MSG_PEEK is not supported on TLS sockets; the ping query covers them.
            return True
        try:
            usock.recv(1, socket.MSG_PEEK)
        except (BlockingIOError, InterruptedError):
            return True
        except OSError:
            return False
        # b"" means the peer closed the socket; any byte is an unread response.
        return False

    def _peek_socket_bytes(self) -> bytes:
        """Non-blocking peek of bytes sitting on the OS socket (not yet buffered)."""
        usock = getattr(self, '_usock', None)
        if usock is None:
            return b''
        if isinstance(usock, ssl_module.SSLSocket):
            return self._stream.peek_tls() if self._stream is not None else b''
        try:
            return bytes(usock.recv(65536, socket.MSG_PEEK))
        except (BlockingIOError, InterruptedError):
            return b''
        except OSError:
            return b''

    def _has_unread_non_null_bytes(self) -> bool:
        """True when buffered or socket data contains a non-null protocol byte."""
        stream = getattr(self, '_stream', None)
        if stream is not None and stream.has_buffered_non_null():
            return True
        peeked = self._peek_socket_bytes()
        for b in peeked:
            if b != 0:
                return True
        return False

    async def _execute(self, cursor: Cursor, query: str, vals: Any) -> str | None:
        # Render first: a bad parameter must fail before any connection state
        # changes, so the session stays usable.
        template = query
        if vals is not None:
            query = await self.Prepare(cursor, query, vals)
        if NULL_CHAR in query:
            # The query frame is NUL-terminated; the rest would be read as a new message.
            raise ProgrammingError("the query text contains a NUL character")

        active_gen = getattr(self, '_active_generator', None)
        old_cursor = getattr(self, '_active_cursor', None)
        if old_cursor is not None and old_cursor is not cursor and (
                active_gen is not None or old_cursor.cached_rows):
            # Its unread rows are about to be lost: make a later fetch fail loudly.
            old_cursor._discarded = True
        if active_gen is not None:
            await self.drain_protocol_generator(active_gen)
        extab = getattr(self, '_extab', None)
        if extab is not None:
            # An abandoned statement must not keep an unload file open while
            # the next statement resets its authorization window.
            await extab.finish_statement()
        if old_cursor is not None:
            old_cursor.cached_rows.clear()
            old_cursor.generator = None
            self._active_cursor = None

        # Results of the previous statement are discarded, and so is its deferred error.
        self._deferred_decode_error = None
        # Only a read cut mid-payload leaves bytes that cannot be re-framed. A
        # flag left set by a drained result is not a reason to close the socket.
        _s = self._stream
        if _s is not None and _s.partial_read:
            await self.close()
            raise ConnectionClosedError(
                "connection was interrupted mid-frame; reconnect is required")

        if getattr(self, '_dirty_socket', False) or self._has_unread_non_null_bytes():
            await self._protocol._drain_socket()

        self.command_generation += 1
        self.error = None
        cursor.notices = deque()
        cursor.row_count = -1
        cursor.has_rows = False
        cursor.ps = {'row_desc': []}

        if self.status == CONN_EXECUTING:
            await self._read(4)

        buf = bytearray(b'P\xFF\xFF\xFF\xFF')

        if self.commandNumber != -1:
            self.commandNumber += 1
            buf = bytearray(b'P' + i_pack(self.commandNumber))

        if self.commandNumber > 100000:
            self.commandNumber = 1

        query_bytes = query.encode('utf8')
        buf.extend(query_bytes + NULL_BYTE)
        # The only client files the server may request for this statement.
        analysis = analyze_external_sql(query)
        self._extab_context = ExternalTableContext(analysis)
        self._extab_paths = frozenset(
            (*analysis.load_paths, *analysis.unload_paths, *analysis.log_directories)
        )
        # From here on a response is owed: an interrupted read must drain it.
        self._dirty_socket = True
        # A cancel during the write leaves a partial query on the wire.
        self._frame_in_progress = True
        await self._write(buf)
        await self._flush()

        # The template only: rendered parameter values must never reach the log.
        self.log.debug("Query sent (%d bytes): %s", len(buf), template)

        self.status = CONN_EXECUTING

        cursor.generator = self._protocol._connNextResultSetGenerator(cursor)
        self._active_generator = cursor.generator
        self._active_cursor = cursor
        response = None
        try:
            while True:
                try:
                    state = await cursor.generator.__anext__()
                except StopAsyncIteration:
                    break
                if state == "ROW_DESCRIPTION":
                    response = state
                    if (cursor.ps.get('tupdesc') is None and
                            len(cursor.ps.get('row_desc', [])) > 0):
                        continue
                    break
                if state in ("DATA_ROW", "DATA_BATCH"):
                    response = "ROW_DESCRIPTION"
                    break
                if state == "COMMAND_COMPLETE":
                    response = "COMMAND_COMPLETE"
                    continue
                if state == "READY_FOR_QUERY":
                    response = "READY_FOR_QUERY"
                    break
                if state == "ERROR":
                    response = state
                    await self.drain_protocol_generator(cursor.generator)
                    cursor.generator = None
                    break
        except StopAsyncIteration:
            pass

        if self.error is not None:
            raise self.error
        if response == "READY_FOR_QUERY":
            deferred = self._take_deferred_decode_error()
            if deferred is not None:
                raise deferred

        if response == "ROW_DESCRIPTION" and len(cursor.ps.get('row_desc', [])) > 0:
            cursor.has_rows = True
        else:
            cursor.has_rows = len(cursor.cached_rows) > 0
        return response

    # (methods moved to _protocol.py, _dbos.py, _extab.py, _metadata.py)

    def array_inspect(self, value: list[Any]) -> Any:
        first_element = array_find_first_element(value)
        oid: int = 25
        fc: int = FC_BINARY
        array_oid: int = 0
        send_func: Any = null_send
        typ: Any = str
        if first_element is None:
            oid = 25
            fc = FC_BINARY
            array_oid = pg_array_types[oid]
        else:
            typ = type(first_element)

            if issubclass(typ, int):
                typ = int
                int2_ok, int4_ok, int8_ok = True, True, True
                for v in array_flatten(value):
                    if v is None:
                        continue
                    if min_int2 < v < max_int2:  # type: ignore[operator]
                        continue
                    int2_ok = False
                    if min_int4 < v < max_int4:  # type: ignore[operator]
                        continue
                    int4_ok = False
                    if min_int8 < v < max_int8:  # type: ignore[operator]
                        continue
                    int8_ok = False
                if int2_ok:
                    array_oid = 1005
                    oid, fc, send_func = (21, FC_BINARY, h_pack)
                elif int4_ok:
                    array_oid = 1007
                    oid, fc, send_func = (23, FC_BINARY, i_pack)
                elif int8_ok:
                    array_oid = 1016
                    oid, fc, send_func = (20, FC_BINARY, q_pack)
                else:
                    raise ArrayContentNotSupportedError(
                        "numeric not supported as array contents")
            else:
                try:
                    oid, fc, send_func = self.make_params((first_element,))[0]

                    if oid in (705, 1043, 25):
                        oid = 25
                        fc = FC_BINARY
                    array_oid = pg_array_types[oid]
                except KeyError:
                    raise ArrayContentNotSupportedError(
                        "oid " + str(oid) + " not supported as array contents")
                except NotSupportedError:
                    raise ArrayContentNotSupportedError(
                        "type " + str(typ) +
                        " not supported as array contents")
        if fc == FC_BINARY:
            def send_array_binary(arr: list[Any]) -> bytearray:
                array_check_dimensions(arr)

                has_null = array_has_null(arr)
                dim_lengths = array_dim_lengths(arr)
                data = bytearray(iii_pack(len(dim_lengths), has_null, oid))
                for i in dim_lengths:
                    data.extend(ii_pack(i, 1))
                for v in array_flatten(arr):
                    if v is None:
                        data += i_pack(-1)
                    elif isinstance(v, typ):
                        inner_data = send_func(v)
                        data += i_pack(len(inner_data))
                        data += inner_data
                    else:
                        raise ArrayContentNotHomogenousError(
                            "not all array elements are of type " + str(typ))
                return data
        else:
            def send_array_text(arr: list[Any]) -> bytes:
                array_check_dimensions(arr)
                ar = deepcopy(arr)
                for a, i, v in walk_array(ar):
                    if v is None:
                        a[i] = 'NULL'
                    elif isinstance(v, typ):
                        a[i] = send_func(v).decode('ascii')
                    else:
                        raise ArrayContentNotHomogenousError(
                            "not all array elements are of type " + str(typ))
                return str(ar).translate(arr_trans).encode('ascii')

        return (array_oid, fc, send_array_binary if fc == FC_BINARY else send_array_text)


def __getattr__(name: str) -> Any:
    """Dynamic re-exports for native extension state so that monkeypatching
    ``_native._HAVE_NATIVE`` is always reflected here.
    """
    if name in ("_HAVE_NATIVE", "_native_ext"):
        from . import _native
        return getattr(_native, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "Connection",
    "Warning", "Error", "InterfaceError", "ConnectionClosedError",
    "DatabaseError", "DataError", "OperationalError", "IntegrityError",
    "InternalError", "ProgrammingError", "NotSupportedError",
    "ArrayContentNotSupportedError", "ArrayContentNotHomogenousError",
    "ArrayDimensionsNotConsistentError",
    "BINARY", "Binary", "Date", "Time", "Timestamp",
    "DateFromTicks", "TimeFromTicks", "TimestampFromTicks",
    "Interval", "LogOptions",
    "PGType", "PGEnum", "PGJson", "PGJsonb", "PGText", "PGTsvector",
    "PGVarchar",
    "Cursor",
    "load_data",
]

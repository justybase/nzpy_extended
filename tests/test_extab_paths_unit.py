"""The server may only read or write client files that the statement names."""

from __future__ import annotations

import logging
import os
import struct
from pathlib import Path
from typing import Any

import pytest

from nzpy_extended._extab import (
    ExternalTableAnalysis,
    ExternalTableManager,
    RemoteFileRefused,
    analyze_statement,
    is_device_path,
    is_named_pipe_path,
    statement_file_literals,
)
from nzpy_extended.exceptions import OperationalError
from nzpy_extended.protocol import (
    EXTERNAL_TABLE_STREAM_MARKER,
    EXTAB_SOCK_DATA,
    EXTAB_SOCK_DONE,
    EXTAB_SOCK_ERROR,
)

pytestmark = [pytest.mark.full, pytest.mark.unit]


def be32(value: int) -> bytes:
    return struct.pack(">i", value)


def _analysis(
    paths: tuple[str, ...] = (),
    log_dirs: tuple[str, ...] = (),
    allows: bool = True,
) -> ExternalTableAnalysis:
    return ExternalTableAnalysis(allows_transfer=allows, paths=paths, log_dirs=log_dirs)


class FakeConn:
    """The subset of Connection that ExternalTableManager uses."""

    def __init__(
        self,
        incoming: bytes,
        analysis: ExternalTableAnalysis | None = None,
        *,
        local_data_dir: str | Path | None = None,
        external_table_transfers: bool = True,
        ext_table_active: bool = False,
        ext_table_source: Any = None,
    ) -> None:
        self._incoming = bytearray(incoming)
        self.sent = bytearray()
        self._client_encoding = "utf8"
        self._ext_table_source = ext_table_source
        self._ext_table_active = ext_table_active
        self._ext_table_failure: BaseException | None = None
        self._extab_analysis = analysis if analysis is not None else _analysis()
        self._local_data_dir = str(local_data_dir) if local_data_dir is not None else None
        self._external_table_transfers = external_table_transfers
        self.error: Any = None
        self.log = logging.getLogger("test.extab")

    async def _read(self, n: int) -> bytes:
        chunk = bytes(self._incoming[:n])
        del self._incoming[:n]
        assert len(chunk) == n, "the manager read past the server's message"
        return chunk

    async def _write(self, data: bytes | bytearray) -> None:
        self.sent += data

    async def _flush(self) -> None:
        pass


def _import_request(filename: str) -> bytes:
    """Server side of an 'l' (send me this file) request, after its header."""
    return (b"\x00" * 4 + filename.encode() + b"\x00" + be32(1)  # host version
            + be32(0) + be32(4096))  # format, block size


def test_statement_literals_are_collected_only_for_external_statements() -> None:
    sql = ("INSERT INTO T SELECT * FROM EXTERNAL '/data/in.csv' "
           "USING (REMOTESOURCE 'python' LOGDIR '/tmp/it''s')")
    # Only the data path and LOGDIR are authorized, not every literal.
    assert statement_file_literals(sql) == {"/data/in.csv", "/tmp/it's"}
    assert statement_file_literals("SELECT '/etc/passwd'") == frozenset()


def test_analyzer_requires_external_and_remotesource_as_sql_words() -> None:
    allowed = analyze_statement(
        "INSERT INTO T SELECT * FROM EXTERNAL '/data/in.csv' "
        "USING (REMOTESOURCE 'python' LOGDIR '/tmp/logs')")
    assert allowed.allows_transfer
    assert allowed.matches_path("/data/in.csv")
    assert allowed.matches_log_directory("/tmp/logs")
    assert not allowed.matches_log_directory("/tmp/other")
    assert not allowed.matches_path("/data/other.csv")

    assert not analyze_statement(
        "SELECT * FROM EXTERNAL '/data/in.csv'").allows_transfer
    assert not analyze_statement(
        "SELECT 'REMOTESOURCE' FROM EXTERNAL '/data/in.csv'").allows_transfer
    assert not analyze_statement(
        "SELECT * FROM EXTERNAL '/data/in.csv' -- REMOTESOURCE 'python'"
    ).allows_transfer
    assert not analyze_statement(
        "SELECT * FROM EXTERNAL '/data/in.csv' USING (REMOTESOURCE 'python') /* open"
    ).allows_transfer


def test_analyzer_extracts_create_and_dataobject_paths() -> None:
    create = analyze_statement(
        "CREATE EXTERNAL TABLE '/data/out.dat' USING (REMOTESOURCE 'python') AS SELECT 1")
    assert create.allows_transfer
    assert create.matches_path("/data/out.dat")

    dataobject = analyze_statement(
        "CREATE EXTERNAL TABLE T (ID INTEGER) USING (DATAOBJECT('/data/fixed.txt') "
        "REMOTESOURCE 'python')")
    assert dataobject.allows_transfer
    assert dataobject.matches_path("/data/fixed.txt")


def test_device_and_pipe_path_classification() -> None:
    assert is_device_path(r"\\.\C:\Windows\win.ini")
    assert is_device_path(r"\\?\C:\Windows\win.ini")
    assert is_device_path("//./C:/Windows/win.ini")
    assert is_device_path("//?/C:/Windows/win.ini")
    assert not is_device_path(r"C:\data\file.csv")
    if os.name == "nt":
        assert is_named_pipe_path(r"\\.\pipe\JDE_probe")
    else:
        assert not is_named_pipe_path(r"\\.\pipe\JDE_probe")
    assert not is_named_pipe_path(r"\\.\pipe\name\child")
    assert not is_named_pipe_path(r"\\.\pipe\..\\escape")


async def test_import_of_a_file_the_statement_does_not_name_is_refused(tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_bytes(b"TOP-SECRET")
    conn = FakeConn(
        _import_request(str(secret)),
        _analysis(paths=(str(tmp_path / "other.csv"),)),
        local_data_dir=tmp_path,
    )
    await ExternalTableManager(conn).xferTable()  # type: ignore[arg-type]
    assert b"TOP-SECRET" not in conn.sent
    assert be32(EXTAB_SOCK_ERROR) in conn.sent
    assert isinstance(conn.error, OperationalError)
    assert "refusing" in str(conn.error)


async def test_import_of_the_named_file_inside_local_data_dir_is_sent(tmp_path: Path) -> None:
    data = tmp_path / "in.csv"
    data.write_bytes(b"1|a\n")
    conn = FakeConn(
        _import_request(str(data)),
        _analysis(paths=(str(data),)),
        local_data_dir=tmp_path,
    )
    await ExternalTableManager(conn).xferTable()  # type: ignore[arg-type]
    assert b"1|a\n" in conn.sent
    assert conn.sent.endswith(be32(EXTAB_SOCK_DONE))
    assert conn.error is None


async def test_import_without_local_data_dir_is_refused(tmp_path: Path) -> None:
    data = tmp_path / "in.csv"
    data.write_bytes(b"LOCAL-SECRET")
    conn = FakeConn(_import_request(str(data)), _analysis(paths=(str(data),)))
    await ExternalTableManager(conn).xferTable()  # type: ignore[arg-type]
    assert b"LOCAL-SECRET" not in conn.sent
    assert be32(EXTAB_SOCK_ERROR) in conn.sent
    assert "local_data_dir is not configured" in str(conn.error)


async def test_import_outside_local_data_dir_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"OUTSIDE-SECRET")
    conn = FakeConn(
        _import_request(str(outside)),
        _analysis(paths=(str(outside),)),
        local_data_dir=root,
    )
    await ExternalTableManager(conn).xferTable()  # type: ignore[arg-type]
    assert b"OUTSIDE-SECRET" not in conn.sent
    assert be32(EXTAB_SOCK_ERROR) in conn.sent
    assert "outside the configured" in str(conn.error)


async def test_import_device_path_is_refused(tmp_path: Path) -> None:
    device = r"\\.\C:\Windows\win.ini"
    conn = FakeConn(
        _import_request(device),
        _analysis(paths=(device,)),
        local_data_dir=tmp_path,
    )
    await ExternalTableManager(conn).xferTable()  # type: ignore[arg-type]
    assert be32(EXTAB_SOCK_ERROR) in conn.sent
    assert "device paths are not allowed" in str(conn.error)


async def test_kill_switch_refuses_import_unload_and_log(tmp_path: Path) -> None:
    data = tmp_path / "in.csv"
    data.write_bytes(b"1|a\n")
    analysis = _analysis(paths=(str(data),), log_dirs=(str(tmp_path),))

    importing = FakeConn(
        _import_request(str(data)), analysis,
        local_data_dir=tmp_path, external_table_transfers=False)
    await ExternalTableManager(importing).xferTable()  # type: ignore[arg-type]
    assert b"1|a\n" not in importing.sent
    assert "external_table_transfers=False" in str(importing.error)

    unloading = FakeConn(b"", analysis, local_data_dir=tmp_path,
                         external_table_transfers=False)
    with pytest.raises(RemoteFileRefused, match="disabled"):
        await ExternalTableManager(unloading).openUnloadFile(str(data))  # type: ignore[arg-type]

    logging_conn = FakeConn(_log_file_blocks(b"LOG"), analysis, local_data_dir=tmp_path,
                            external_table_transfers=False)
    written = await ExternalTableManager(logging_conn).getFileFromBE(  # type: ignore[arg-type]
        str(tmp_path), "T.log", 1)
    assert written is False
    assert list(tmp_path.iterdir()) == [data]
    assert not logging_conn._incoming


async def test_bulk_marker_must_match_exactly(tmp_path: Path) -> None:
    conn = FakeConn(
        _import_request(EXTERNAL_TABLE_STREAM_MARKER + "evil"),
        _analysis(paths=(EXTERNAL_TABLE_STREAM_MARKER,)),
        local_data_dir=tmp_path,
        ext_table_source=[b"1|a\n"],
    )
    await ExternalTableManager(conn).xferTable()  # type: ignore[arg-type]
    assert b"1|a\n" not in conn.sent
    assert be32(EXTAB_SOCK_ERROR) in conn.sent


async def test_unload_target_inside_local_data_dir_opens(tmp_path: Path) -> None:
    target = tmp_path / "out.dat"
    conn = FakeConn(b"", _analysis(paths=(str(target),)), local_data_dir=tmp_path)
    fh = await ExternalTableManager(conn).openUnloadFile(str(target))  # type: ignore[arg-type]
    fh.write(b"hello")
    fh.close()
    assert target.read_bytes() == b"hello"


async def test_unload_symlink_target_is_refused(tmp_path: Path) -> None:
    real = tmp_path / "real.dat"
    real.write_bytes(b"original")
    link = tmp_path / "link.dat"
    try:
        link.symlink_to(real)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable on this platform")
    conn = FakeConn(b"", _analysis(paths=(str(link),)), local_data_dir=tmp_path)
    with pytest.raises(RemoteFileRefused, match="symbolic link"):
        await ExternalTableManager(conn).openUnloadFile(str(link))  # type: ignore[arg-type]
    assert real.read_bytes() == b"original"


def _log_file_blocks(payload: bytes) -> bytes:
    return be32(len(payload)) + payload + be32(0)


@pytest.mark.parametrize("name", ["../escape", "/abs/path", "sub/dir", "a..b", ".."])
async def test_log_file_names_with_paths_are_refused(tmp_path: Path, name: str) -> None:
    analysis = _analysis(log_dirs=(str(tmp_path),))
    conn = FakeConn(_log_file_blocks(b"LOG"), analysis, local_data_dir=tmp_path)
    written = await ExternalTableManager(conn).getFileFromBE(str(tmp_path), name, 1)  # type: ignore[arg-type]
    assert written is False
    assert list(tmp_path.iterdir()) == []
    assert not conn._incoming, "the log data must still be consumed"


async def test_log_file_outside_the_statement_logdir_is_refused(tmp_path: Path) -> None:
    analysis = _analysis(log_dirs=("/declared/logs",))
    conn = FakeConn(_log_file_blocks(b"LOG"), analysis, local_data_dir=tmp_path)
    written = await ExternalTableManager(conn).getFileFromBE(str(tmp_path), "T.log", 1)  # type: ignore[arg-type]
    assert written is False
    assert list(tmp_path.iterdir()) == []
    assert not conn._incoming


async def test_log_file_in_the_statement_logdir_is_written(tmp_path: Path) -> None:
    analysis = _analysis(log_dirs=(str(tmp_path),))
    conn = FakeConn(_log_file_blocks(b"LOG"), analysis, local_data_dir=tmp_path)
    written = await ExternalTableManager(conn).getFileFromBE(str(tmp_path), "T.log", 2)  # type: ignore[arg-type]
    assert written is True
    assert (tmp_path / "T.log.nzbad").read_bytes() == b"LOG"


async def test_log_file_without_local_data_dir_is_refused(tmp_path: Path) -> None:
    analysis = _analysis(log_dirs=(str(tmp_path),))
    conn = FakeConn(_log_file_blocks(b"LOG"), analysis)
    written = await ExternalTableManager(conn).getFileFromBE(str(tmp_path), "T.log", 1)  # type: ignore[arg-type]
    assert written is False
    assert list(tmp_path.iterdir()) == []
    assert "local_data_dir is not configured" in str(conn.error)


@pytest.mark.parametrize("log_type", [0, 4, -1])
async def test_log_file_with_unknown_type_is_refused(tmp_path: Path, log_type: int) -> None:
    analysis = _analysis(log_dirs=(str(tmp_path),))
    conn = FakeConn(_log_file_blocks(b"LOG"), analysis, local_data_dir=tmp_path)
    written = await ExternalTableManager(conn).getFileFromBE(  # type: ignore[arg-type]
        str(tmp_path), "T.log", log_type)
    assert written is False
    assert list(tmp_path.iterdir()) == []
    assert "unknown log type" in str(conn.error)


async def test_existing_log_file_is_preserved_with_fresh_suffix(tmp_path: Path) -> None:
    existing = tmp_path / "T.log.nzlog"
    existing.write_bytes(b"original")
    analysis = _analysis(log_dirs=(str(tmp_path),))
    conn = FakeConn(_log_file_blocks(b"LOG"), analysis, local_data_dir=tmp_path)
    written = await ExternalTableManager(conn).getFileFromBE(str(tmp_path), "T.log", 1)  # type: ignore[arg-type]
    assert written is True
    assert existing.read_bytes() == b"original"
    assert (tmp_path / "T.log.nzlog.2").read_bytes() == b"LOG"


async def test_bulk_log_payload_is_drained_without_a_file(tmp_path: Path) -> None:
    analysis = _analysis(paths=(EXTERNAL_TABLE_STREAM_MARKER,), log_dirs=(str(tmp_path),))
    conn = FakeConn(_log_file_blocks(b"LOG"), analysis, local_data_dir=tmp_path,
                    ext_table_active=True)
    written = await ExternalTableManager(conn).getFileFromBE(str(tmp_path), "T.log", 1)  # type: ignore[arg-type]
    assert written is True
    assert list(tmp_path.iterdir()) == []
    assert not conn._incoming


def test_sock_data_constant_is_distinct() -> None:
    # Guards the assertions above: the error status must not equal a data status.
    assert EXTAB_SOCK_ERROR not in (EXTAB_SOCK_DATA, EXTAB_SOCK_DONE)

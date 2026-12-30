"""The server may only read or write client files that the statement authorizes."""

from __future__ import annotations

import logging
import struct
from pathlib import Path
from typing import Any

import pytest

from nzpy_extended._extab import (
    ExternalTableContext,
    ExternalTableManager,
    PendingExport,
    analyze_external_sql,
    statement_file_literals,
)
from nzpy_extended.core import Connection
from nzpy_extended.exceptions import OperationalError
from nzpy_extended.protocol import EXTAB_SOCK_DATA, EXTAB_SOCK_DONE, EXTAB_SOCK_ERROR

pytestmark = [pytest.mark.full, pytest.mark.unit]


def be32(value: int) -> bytes:
    return struct.pack(">i", value)


def load_sql(path: str, logdir: str | None = None) -> str:
    escaped = path.replace("'", "''")
    extra = f" LOGDIR '{logdir.replace(chr(39), chr(39) * 2)}'" if logdir else ""
    return (
        f"INSERT INTO TARGET SELECT * FROM EXTERNAL '{escaped}' "
        f"USING (REMOTESOURCE 'python' DELIMITER '|'{extra})"
    )


def unload_sql(path: str, logdir: str | None = None) -> str:
    escaped = path.replace("'", "''")
    extra = f" LOGDIR '{logdir.replace(chr(39), chr(39) * 2)}'" if logdir else ""
    return (
        f"CREATE EXTERNAL TABLE '{escaped}' "
        f"USING (REMOTESOURCE 'python' DELIMITER '|'{extra}) AS SELECT 1"
    )


class FakeConn:
    """The subset of Connection that ExternalTableManager uses."""

    def __init__(self, incoming: bytes = b"", analysis: Any = None) -> None:
        self._incoming = bytearray(incoming)
        self.sent = bytearray()
        self._client_encoding = "utf8"
        self._ext_table_source: Any = None
        self._ext_table_failure: BaseException | None = None
        self._extab_context = ExternalTableContext(analysis)
        self._extab_pending_export: PendingExport | None = None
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
    return (
        b"\x00" * 4 + filename.encode() + b"\x00" + be32(1)  # host version
        + be32(0) + be32(4096)  # format, block size
    )


def _log_file_blocks(payload: bytes) -> bytes:
    return be32(len(payload)) + payload + be32(0)


def _unload_data_blocks(payload: bytes) -> bytes:
    return (
        b"\x00" * 4
        + be32(EXTAB_SOCK_DATA) + be32(len(payload)) + payload
        + be32(EXTAB_SOCK_DONE)
    )


# ----- statement analysis -------------------------------------------------

def test_statement_analysis_extracts_declared_direction_and_logdir() -> None:
    sql = (
        "INSERT INTO T SELECT * FROM EXTERNAL '/data/in.csv' "
        "USING (REMOTESOURCE 'python' LOGDIR '/tmp/it''s')"
    )
    analysis = analyze_external_sql(sql)
    assert analysis.allows_transfer
    assert analysis.load_paths == ("/data/in.csv",)
    assert analysis.unload_paths == ()
    assert analysis.log_directories == ("/tmp/it's",)
    assert analysis.matches_load_path("/data/in.csv")
    assert not analysis.matches_unload_path("/data/in.csv")
    assert analysis.matches_log_directory("/tmp/it's")
    assert not analysis.matches_log_directory("/tmp/other")
    assert statement_file_literals(sql) == {"/data/in.csv", "/tmp/it's"}
    assert analyze_external_sql("SELECT '/etc/passwd'").allows_transfer is False


def test_statement_analysis_binds_direction_to_construct_kind() -> None:
    load = analyze_external_sql(load_sql("/data/source.csv"))
    unload = analyze_external_sql(unload_sql("/data/target.dat", "/data/logs"))
    assert load.allows_transfer and unload.allows_transfer
    assert load.matches_load_path("/data/source.csv")
    assert not load.matches_unload_path("/data/source.csv")
    assert unload.matches_unload_path("/data/target.dat")
    assert not unload.matches_load_path("/data/target.dat")
    assert unload.matches_log_directory("/data/logs")
    assert not unload.matches_log_directory("/data/other")
    assert not analyze_external_sql(load_sql("/data/source.csv")).matches_log_directory(
        "/data/anything"
    )


def test_dataobject_inside_using_inherits_direction_but_outside_does_not() -> None:
    load_sql_text = (
        "SELECT * FROM EXTERNAL '/data/a.csv' "
        "USING (REMOTESOURCE 'python' DATAOBJECT('/data/b.csv'))"
    )
    load = analyze_external_sql(load_sql_text)
    assert load.matches_load_path("/data/a.csv")
    assert load.matches_load_path("/data/b.csv")
    assert not load.matches_unload_path("/data/b.csv")

    unload_sql_text = (
        "CREATE EXTERNAL TABLE T USING (REMOTESOURCE 'python' "
        "DATAOBJECT('/data/b.csv')) AS SELECT 1"
    )
    unload = analyze_external_sql(unload_sql_text)
    assert unload.matches_unload_path("/data/b.csv")
    assert not unload.matches_load_path("/data/b.csv")

    trailing = analyze_external_sql(
        "SELECT * FROM EXTERNAL '/data/a.csv' USING (REMOTESOURCE 'python') "
        "DATAOBJECT('/data/secret.dat')"
    )
    assert trailing.matches_load_path("/data/a.csv")
    assert not trailing.matches_path("/data/secret.dat")

    in_select = analyze_external_sql(
        "SELECT dataobject('/data/secret.dat') FROM EXTERNAL '/data/a.csv' "
        "USING (REMOTESOURCE 'python')"
    )
    assert in_select.matches_load_path("/data/a.csv")
    assert not in_select.matches_path("/data/secret.dat")


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM T WHERE external = '/data/a.csv' AND remotesource = 1",
        "SELECT dataobject('/data/secret.dat') FROM T WHERE external = 'x' AND remotesource = 'y'",
        "SELECT * FROM EXTERNAL '/data/a.csv' WHERE remotesource = 'python'",
        "SELECT 1 /* outer /* inner */ FROM EXTERNAL '/data/a.csv' USING (REMOTESOURCE 'python') */",
        "SELECT * FROM EXTERNAL '/data/a.csv' -- REMOTESOURCE 'python'",
        "SELECT * FROM EXTERNAL '/data/a.csv' USING (\"REMOTESOURCE\" 'python')",
    ],
)
def test_false_positives_do_not_authorize_a_path(sql: str) -> None:
    analysis = analyze_external_sql(sql)
    assert analysis.allows_transfer is False
    assert analysis.matches_path("/data/a.csv") is False
    assert analysis.matches_path("/data/secret.dat") is False


def test_unterminated_constructs_fail_closed() -> None:
    for sql in [
        "SELECT * FROM EXTERNAL '/data/a.csv' USING (REMOTESOURCE 'python') /* unterminated",
        "SELECT * FROM EXTERNAL '/data/a.csv' USING (REMOTESOURCE 'python') 'unterminated",
        "SELECT * FROM EXTERNAL '/data/a.csv' USING (REMOTESOURCE 'python') \"unterminated",
        "SELECT * FROM EXTERNAL '/data/a.csv' USING (REMOTESOURCE 'python') $tag$unterminated",
        "SELECT 1 /* outer /* inner */",
    ]:
        analysis = analyze_external_sql(sql)
        assert analysis.allows_transfer is False, sql
        assert analysis.matches_path("/data/a.csv") is False, sql


def test_bare_from_external_target_allows_transfer_but_no_path() -> None:
    analysis = analyze_external_sql("SELECT * FROM EXTERNAL source USING (REMOTESOURCE 'python')")
    assert analysis.allows_transfer
    assert not analysis.matches_path("source")


# ----- load direction -----------------------------------------------------

async def test_import_of_a_file_the_statement_does_not_name_is_refused(tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_bytes(b"TOP-SECRET")
    other = tmp_path / "other.csv"
    conn = FakeConn(_import_request(str(secret)), analyze_external_sql(load_sql(str(other))))
    await ExternalTableManager(conn).xferTable()  # type: ignore[arg-type]
    assert b"TOP-SECRET" not in conn.sent
    assert be32(EXTAB_SOCK_ERROR) in conn.sent
    assert isinstance(conn.error, OperationalError)
    assert "as a load source" in str(conn.error)


async def test_import_of_the_named_file_is_sent(tmp_path: Path) -> None:
    data = tmp_path / "in.csv"
    data.write_bytes(b"1|a\n")
    conn = FakeConn(_import_request(str(data)), analyze_external_sql(load_sql(str(data))))
    await ExternalTableManager(conn).xferTable()  # type: ignore[arg-type]
    assert b"1|a\n" in conn.sent
    assert conn.sent.endswith(be32(EXTAB_SOCK_DONE))
    assert conn.error is None


async def test_same_load_path_requested_twice_is_refused(tmp_path: Path) -> None:
    data = tmp_path / "in.csv"
    data.write_bytes(b"1|a\n")
    request = _import_request(str(data))
    conn = FakeConn(request + request, analyze_external_sql(load_sql(str(data))))
    manager = ExternalTableManager(conn)  # type: ignore[arg-type]
    await manager.xferTable()
    first_data_count = conn.sent.count(b"1|a\n")
    assert first_data_count == 1
    await manager.xferTable()
    assert conn.sent.count(b"1|a\n") == 1
    assert isinstance(conn.error, OperationalError)
    assert "already transferred the load source" in str(conn.error)


async def test_unload_statement_cannot_authorize_load(tmp_path: Path) -> None:
    target = tmp_path / "same.dat"
    target.write_bytes(b"LOCAL-SECRET")
    conn = FakeConn(
        _import_request(str(target)),
        analyze_external_sql(unload_sql(str(target))),
    )
    await ExternalTableManager(conn).xferTable()  # type: ignore[arg-type]
    assert b"LOCAL-SECRET" not in conn.sent
    assert be32(EXTAB_SOCK_ERROR) in conn.sent
    assert isinstance(conn.error, OperationalError)
    assert "as a load source" in str(conn.error)


# ----- unload direction and cleanup ---------------------------------------

async def test_load_statement_cannot_authorize_unload(tmp_path: Path) -> None:
    target = tmp_path / "same.dat"
    conn = FakeConn(analysis=analyze_external_sql(load_sql(str(target))))
    await ExternalTableManager(conn).open_unload(str(target))  # type: ignore[arg-type]
    assert not target.exists()
    assert isinstance(conn.error, OperationalError)
    assert "as an unload target" in str(conn.error)


async def test_unload_opened_but_never_filled_is_closed_and_removed(tmp_path: Path) -> None:
    target = tmp_path / "never-filled.dat"
    conn = FakeConn(analysis=analyze_external_sql(unload_sql(str(target))))
    manager = ExternalTableManager(conn)  # type: ignore[arg-type]
    await manager.open_unload(str(target))
    assert target.exists()
    assert conn._extab_pending_export is not None
    await manager.cleanup_pending_export()
    assert not target.exists()
    assert conn._extab_pending_export is None
    # The handle is closed: the same path can be created and removed at once.
    target.write_text("probe")
    target.unlink()


async def test_repeated_unload_request_is_refused_and_cleans_up(tmp_path: Path) -> None:
    target = tmp_path / "target.dat"
    conn = FakeConn(analysis=analyze_external_sql(unload_sql(str(target))))
    manager = ExternalTableManager(conn)  # type: ignore[arg-type]
    await manager.open_unload(str(target))
    await manager.open_unload(str(target))
    assert isinstance(conn.error, OperationalError)
    assert "already open" in str(conn.error)
    assert target.exists()
    await manager.cleanup_pending_export()
    assert not target.exists()


async def test_completed_unload_keeps_file_and_cannot_be_repeated(tmp_path: Path) -> None:
    target = tmp_path / "target.dat"
    conn = FakeConn(
        _unload_data_blocks(b"hello"),
        analyze_external_sql(unload_sql(str(target))),
    )
    manager = ExternalTableManager(conn)  # type: ignore[arg-type]
    await manager.open_unload(str(target))
    assert await manager.receive_pending_export() is True
    assert target.read_bytes() == b"hello"
    assert conn._extab_pending_export is None

    await manager.open_unload(str(target))
    assert target.read_bytes() == b"hello"
    assert isinstance(conn.error, OperationalError)
    assert "already unloaded to" in str(conn.error)


async def test_unload_data_without_request_is_refused_and_drained(tmp_path: Path) -> None:
    conn = FakeConn(
        _unload_data_blocks(b"discard"),
        analyze_external_sql(unload_sql(str(tmp_path / "target.dat"))),
    )
    assert await ExternalTableManager(conn).receive_pending_export() is False  # type: ignore[arg-type]
    assert not conn._incoming
    assert isinstance(conn.error, OperationalError)
    assert "without a matching unload request" in str(conn.error)


async def test_connection_close_cleans_pending_unload(tmp_path: Path) -> None:
    target = tmp_path / "never-filled.dat"
    conn = Connection()
    fh = open(target, "wb+")
    conn._extab_pending_export = PendingExport(fh=fh, fname=str(target), created=True)
    await conn.close()
    assert not target.exists()
    assert fh.closed


# ----- logs ---------------------------------------------------------------

@pytest.mark.parametrize(
    "name",
    ["../escape", "/abs/path", "sub/dir", "sub\\dir", "..", ".", "a..b", "name:stream", ""],
)
async def test_log_file_names_with_paths_are_refused(tmp_path: Path, name: str) -> None:
    analysis = analyze_external_sql(load_sql(str(tmp_path / "in.csv"), str(tmp_path)))
    conn = FakeConn(_log_file_blocks(b"LOG"), analysis)
    written = await ExternalTableManager(conn).getFileFromBE(str(tmp_path), name, 1)  # type: ignore[arg-type]
    assert written is False
    assert list(tmp_path.iterdir()) == []
    assert not conn._incoming, "the log data must still be consumed"
    assert isinstance(conn.error, OperationalError)
    assert "invalid external-table log file name" in str(conn.error)


@pytest.mark.parametrize("log_type", [0, 4, -1])
async def test_unknown_log_types_are_refused(tmp_path: Path, log_type: int) -> None:
    analysis = analyze_external_sql(load_sql(str(tmp_path / "in.csv"), str(tmp_path)))
    conn = FakeConn(_log_file_blocks(b"LOG"), analysis)
    written = await ExternalTableManager(conn).getFileFromBE(  # type: ignore[arg-type]
        str(tmp_path), "job", log_type
    )
    assert written is False
    assert list(tmp_path.iterdir()) == []
    assert not conn._incoming
    assert "unknown external-table log type" in str(conn.error)


async def test_log_file_outside_the_statement_logdir_is_refused(tmp_path: Path) -> None:
    analysis = analyze_external_sql(load_sql(str(tmp_path / "in.csv")))
    conn = FakeConn(_log_file_blocks(b"LOG"), analysis)
    written = await ExternalTableManager(conn).getFileFromBE(str(tmp_path), "T.log", 1)  # type: ignore[arg-type]
    assert written is False
    assert list(tmp_path.iterdir()) == []
    assert not conn._incoming
    assert "did not declare in LOGDIR" in str(conn.error)


async def test_log_file_in_the_statement_logdir_is_written(tmp_path: Path) -> None:
    analysis = analyze_external_sql(load_sql(str(tmp_path / "in.csv"), str(tmp_path)))
    conn = FakeConn(_log_file_blocks(b"LOG"), analysis)
    written = await ExternalTableManager(conn).getFileFromBE(str(tmp_path), "T.log", 2)  # type: ignore[arg-type]
    assert written is True
    assert (tmp_path / "T.log.nzbad").read_bytes() == b"LOG"
    assert conn.error is None


async def test_export_statement_with_declared_logdir_accepts_log(tmp_path: Path) -> None:
    analysis = analyze_external_sql(unload_sql(str(tmp_path / "out.dat"), str(tmp_path)))
    conn = FakeConn(_log_file_blocks(b"LOG"), analysis)
    written = await ExternalTableManager(conn).getFileFromBE(str(tmp_path), "job", 1)  # type: ignore[arg-type]
    assert written is True
    assert (tmp_path / "job.nzlog").read_bytes() == b"LOG"


async def test_existing_log_files_are_preserved_with_suffix(tmp_path: Path) -> None:
    (tmp_path / "job.nzlog").write_bytes(b"original")
    (tmp_path / "job.nzlog.2").write_bytes(b"second")
    analysis = analyze_external_sql(load_sql(str(tmp_path / "in.csv"), str(tmp_path)))
    conn = FakeConn(_log_file_blocks(b"new"), analysis)
    written = await ExternalTableManager(conn).getFileFromBE(str(tmp_path), "job", 1)  # type: ignore[arg-type]
    assert written is True
    assert (tmp_path / "job.nzlog").read_bytes() == b"original"
    assert (tmp_path / "job.nzlog.2").read_bytes() == b"second"
    assert (tmp_path / "job.nzlog.3").read_bytes() == b"new"


async def test_repeated_log_file_request_is_refused(tmp_path: Path) -> None:
    analysis = analyze_external_sql(load_sql(str(tmp_path / "in.csv"), str(tmp_path)))
    conn = FakeConn(_log_file_blocks(b"one"), analysis)
    manager = ExternalTableManager(conn)  # type: ignore[arg-type]
    assert await manager.getFileFromBE(str(tmp_path), "job", 1) is True
    conn._incoming.extend(_log_file_blocks(b"two"))
    assert await manager.getFileFromBE(str(tmp_path), "job", 1) is False
    assert isinstance(conn.error, OperationalError)
    assert "repeated the log file transfer" in str(conn.error)
    assert (tmp_path / "job.nzlog").read_bytes() == b"one"
    assert not (tmp_path / "job.nzlog.2").exists()
    assert not conn._incoming


async def test_more_than_three_log_files_in_one_statement_are_refused(tmp_path: Path) -> None:
    analysis = analyze_external_sql(load_sql(str(tmp_path / "in.csv"), str(tmp_path)))
    conn = FakeConn(_log_file_blocks(b"one"), analysis)
    manager = ExternalTableManager(conn)  # type: ignore[arg-type]
    assert await manager.getFileFromBE(str(tmp_path), "one", 1) is True
    conn._incoming.extend(_log_file_blocks(b"two"))
    assert await manager.getFileFromBE(str(tmp_path), "two", 2) is True
    conn._incoming.extend(_log_file_blocks(b"three"))
    assert await manager.getFileFromBE(str(tmp_path), "three", 3) is True
    conn._incoming.extend(_log_file_blocks(b"four"))
    assert await manager.getFileFromBE(str(tmp_path), "four", 1) is False
    assert "maximum of 3" in str(conn.error)
    assert not (tmp_path / "four.nzlog").exists()
    assert not conn._incoming


def test_sock_data_constant_is_distinct() -> None:
    # Guards the assertions above: the error status must not equal a data status.
    assert EXTAB_SOCK_ERROR not in (EXTAB_SOCK_DATA, EXTAB_SOCK_DONE)

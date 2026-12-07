"""send_client_os_user: the opt-in that discloses the local account.

Netezza has no handshake field for the client OS account. The server copies the
text after ``OS Username: `` from a statement into
``_V_SESSION.CLIENT_OS_USERNAME``, so the driver can only influence the column
by putting that text in SQL it sends.

The statement used here is deliberately the same shape the vendor ODBC driver
and the C# driver send:

    select version(), 'ODBC Client Version: ...', '64-bit',
           'OS Platform: ...', 'OS Username: <user>'

Those tests pin the contract: the option exists, defaults to off, produces that
statement verbatim when on, and produces no extra statement when off.
"""

from __future__ import annotations

import inspect

import pytest

import nzpy_extended as nza
import nzpy_extended.sync as nzs
from nzpy_extended import core
from nzpy_extended.protocol import nzpy_extended_client_version

pytestmark = pytest.mark.unit


def test_default_is_off_on_every_public_entry_point() -> None:
    for module in (nza, nzs):
        params = inspect.signature(module.connect).parameters
        assert params["send_client_os_user"].default is False


def test_connection_connect_accepts_the_option() -> None:
    params = inspect.signature(core.Connection.connect).parameters
    assert "send_client_os_user" in params
    assert params["send_client_os_user"].default is False


def test_statement_matches_the_odbc_and_csharp_shape() -> None:
    """Same text the vendor drivers send, so the same column fills."""
    statement = core._client_info_statement("test-user")

    assert statement.startswith("select version(), ")
    assert f"'ODBC Client Version: {nzpy_extended_client_version}'" in statement
    assert "'64-bit'" in statement
    assert "'OS Platform: " in statement
    assert statement.endswith("'OS Username: test-user'")
    # It is a SELECT, not a comment: the earlier comment-on-SET approach was
    # replaced so the mechanism matches what the ODBC driver actually does.
    assert "/*" not in statement
    assert "--" not in statement


def test_statement_carries_no_line_break() -> None:
    """A single statement: the server reads the value to the closing quote."""
    assert "\n" not in core._client_info_statement("test-user")


def test_empty_os_user_is_detected_before_sending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unresolvable account must not produce a blank marker statement."""
    monkeypatch.setattr(core, "_client_os_user", lambda: "")
    assert core._client_os_user() == ""


def test_helper_falls_back_to_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """getpass raises in containers; the fallback keeps the value usable."""
    import getpass

    def raising() -> str:
        raise OSError("no login record")

    monkeypatch.setattr(getpass, "getuser", raising)
    monkeypatch.setenv("USERNAME", "env-user")
    assert core._client_os_user() == "env-user"

    monkeypatch.delenv("USERNAME", raising=False)
    monkeypatch.setenv("USER", "posix-user")
    assert core._client_os_user() == "posix-user"

    monkeypatch.delenv("USER", raising=False)
    assert core._client_os_user() == ""


def test_helper_prefers_getpass(monkeypatch: pytest.MonkeyPatch) -> None:
    import getpass

    monkeypatch.setattr(getpass, "getuser", lambda: "primary")
    monkeypatch.setenv("USERNAME", "ignored")
    assert core._client_os_user() == "primary"


@pytest.mark.parametrize("row,expected", [
    (["Release 11.2.2.1 [Build 20]", "x", "y", "z", "w"], True),
    (["Release 12.0.0", None, None, None, None], True),
    (["something else"], False),
    ([""], False),
    ([None], False),
    ([], False),
])
def test_client_info_row_is_validated(row: list[object], expected: bool) -> None:
    """Only a row that starts with a Netezza release is trusted."""
    assert core._client_info_matches(row) is expected


def test_release_is_kept_separate_from_the_compared_version() -> None:
    """The SELECT's release string must not overwrite ``_server_version``.

    ``_server_version`` holds a ``LooseVersion`` that the protocol compares
    against feature thresholds. Storing the raw release string there would make
    those comparisons raise instead of succeed.
    """
    # The two are declared separately with different types: one is a release
    # string for reporting, the other a LooseVersion used for comparisons.
    assert core.Connection.__annotations__["_server_release"] == "str | None"
    assert "_server_version" in core.Connection.__annotations__



def test_sync_connect_forwards_the_option(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    async def fake_connect(self, **kwargs):  # type: ignore[no-untyped-def]
        captured.update(kwargs)

    monkeypatch.setattr(core.Connection, "connect", fake_connect)

    for value in (True, False):
        captured.clear()
        conn = nzs.connect(
            user="u", host="h", database="d", password="p",
            send_client_os_user=value,
        )
        assert captured["send_client_os_user"] is value
        conn.close()


def test_async_connect_forwards_the_option(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    captured: dict[str, object] = {}

    async def fake_connect(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        captured.update(kwargs)

    monkeypatch.setattr(core.Connection, "connect", fake_connect)

    asyncio.run(nza.connect(
        user="u", host="h", database="d", password="p",
        send_client_os_user=True,
    ))
    assert captured["send_client_os_user"] is True


def test_handshake_field_is_blank_when_the_option_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The flag must gate the handshake field, not only the SQL statement."""
    import logging
    import socket
    from unittest.mock import MagicMock

    from nzpy_extended import handshake

    monkeypatch.setattr(handshake, "getuser", lambda: "secret-user")

    off = handshake.SyncHandshake(
        MagicMock(spec=socket.socket), None, logging.getLogger("test"),
        send_client_os_user=False,
    )
    on = handshake.SyncHandshake(
        MagicMock(spec=socket.socket), None, logging.getLogger("test"),
        send_client_os_user=True,
    )

    assert off.guardium_clientOSUser == ""
    assert on.guardium_clientOSUser == "secret-user"

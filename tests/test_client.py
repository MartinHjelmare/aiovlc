"""Test the client."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import errno
from pathlib import Path
import re
import secrets
import shutil
import socket
from unittest.mock import AsyncMock, call, patch
from urllib.parse import unquote

import pytest

from aiovlc.client import MAX_RESPONSE_SIZE, Client
from aiovlc.exceptions import (
    AuthError,
    CommandError,
    CommandParameterError,
    CommandParseError,
    ConnectError,
    ConnectReadError,
)
from aiovlc.model.command import (
    Command,
    ListValueChoice,
    NoOutputCommand,
    StatusOutput,
    VolumeOutput,
)

from .conftest import MEDIA_FILE_SECONDS
from .fake_server import FakeVLCServer
from .real_vlc import RealVLC, run_real_vlc


class Title(Command[list[str]]):
    """Represent the title command, with the output lines."""

    prefix = "title"

    def parse_output(self, output: list[str]) -> list[str]:
        """Return the output lines."""
        return output


class VolumeUpText(NoOutputCommand):
    """Represent the volup command with a text argument, which VLC refuses."""

    prefix = "volup x"


class PlaylistIds(Command[list[int]]):
    """Represent the playlist command, with the ids of the playlist items.

    The library has no playlist command, because the output changes in VLC 4.
    """

    prefix = "playlist 1"

    def parse_output(self, output: list[str]) -> list[int]:
        """Return the item ids in playlist order."""
        # Example: "| 4 - a.wav (00:00:10)", "|*3 - b.wav" for the current item.
        return [
            int(match.group(1))
            for line in output
            if (match := re.match(r"\|[ *](\d+) - ", line))
        ]


async def test_client_connect_disconnect(transport: AsyncMock, client: Client) -> None:
    """Test the client transport connect and disconnect."""
    await client.connect()

    assert transport.call_count == 1
    assert transport.call_args == call(host="localhost", port=4212)

    await client.disconnect()

    mock_writer: AsyncMock = transport.return_value[1]
    assert mock_writer.close.call_count == 1
    assert mock_writer.wait_closed.call_count == 1

    transport.reset_mock()
    mock_writer.reset_mock()

    async with client:
        assert transport.call_count == 1
        assert transport.call_args == call(host="localhost", port=4212)

    assert mock_writer.close.call_count == 1
    assert mock_writer.wait_closed.call_count == 1


async def test_client_connect_failure(transport: AsyncMock, client: Client) -> None:
    """Test the client transport connect failure."""
    transport.side_effect = OSError("Boom")

    with pytest.raises(ConnectError) as err:
        await client.connect()

    assert str(err.value) == "Failed to connect: Boom"


async def test_client_disconnect_failure(transport: AsyncMock, client: Client) -> None:
    """Test the client transport disconnect failure."""
    mock_writer: AsyncMock = transport.return_value[1]
    mock_writer.wait_closed.side_effect = OSError("Boom")

    await client.connect()
    # Disconnect error should be caught.
    await client.disconnect()

    assert transport.call_count == 1
    assert transport.call_args == call(host="localhost", port=4212)

    assert mock_writer.close.call_count == 1
    assert mock_writer.wait_closed.call_count == 1


async def test_client_disconnect_timeout(transport: AsyncMock) -> None:
    """Test that disconnect does not wait longer than the timeout."""
    mock_writer: AsyncMock = transport.return_value[1]
    mock_writer.wait_closed.side_effect = asyncio.Event().wait
    client = Client("test-password", timeout=0.01)

    await client.connect()
    async with asyncio.timeout(1):
        await client.disconnect()

    assert not client.connected
    assert mock_writer.close.call_count == 1


async def test_client_read_write(transport: AsyncMock, client: Client) -> None:
    """Test the client transport read and write."""
    mock_reader: AsyncMock = transport.return_value[0]
    mock_writer: AsyncMock = transport.return_value[1]
    bytes_messages = [b"\xff\xfb\x01\xff\xfc\x01\r\n", b"test\n"]
    mock_reader.readuntil.side_effect = bytes_messages

    await client.connect()

    assert transport.call_count == 1
    assert transport.call_args == call(host="localhost", port=4212)

    # The telnet commands are removed and the rest of the line is kept.
    assert await client.read() == "\r\n"
    assert await client.read() == "test\n"

    message = "stop\n"

    await client.write("stop\n")
    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(message.encode())

    await client.disconnect()

    assert mock_writer.close.call_count == 1
    assert mock_writer.wait_closed.call_count == 1


async def test_client_read_failure(transport: AsyncMock, client: Client) -> None:
    """Test that a read failure raises an error and closes the connection."""
    mock_reader: AsyncMock = transport.return_value[0]
    mock_writer: AsyncMock = transport.return_value[1]

    await client.connect()

    assert transport.call_count == 1
    assert transport.call_args == call(host="localhost", port=4212)

    mock_reader.readuntil.side_effect = asyncio.LimitOverrunError("Boom", consumed=2)

    with pytest.raises(ConnectReadError) as err:
        await client.read()

    assert str(err.value) == "Failed to read: Boom."
    assert not client.connected
    assert mock_writer.close.call_count == 1

    await client.connect()
    mock_reader.readuntil.side_effect = asyncio.IncompleteReadError(
        partial=b"partial_test",
        expected=20,
    )

    with pytest.raises(ConnectReadError) as err:
        await client.read()

    assert str(err.value) == (
        "Failed to read: 12 bytes read on a total of 20 expected bytes. "
        "Partial bytes read: b'partial_test'"
    )
    assert err.value.partial_bytes == b"partial_test"
    assert not client.connected
    assert mock_writer.close.call_count == 2

    await client.connect()
    mock_reader.readuntil.side_effect = OSError("Boom")

    with pytest.raises(ConnectError) as connect_error:
        await client.read()

    assert str(connect_error.value) == "Failed to read: Boom"
    assert not client.connected
    assert mock_writer.close.call_count == 3

    # The connection is already closed.
    await client.disconnect()

    assert mock_writer.close.call_count == 3
    assert mock_writer.wait_closed.call_count == 0


async def test_client_write_failure(transport: AsyncMock, client: Client) -> None:
    """Test that a write failure raises an error and closes the connection."""
    mock_reader: AsyncMock = transport.return_value[0]
    mock_writer: AsyncMock = transport.return_value[1]
    bytes_message = b"test\n"
    mock_reader.readuntil.return_value = bytes_message

    await client.connect()

    assert transport.call_count == 1
    assert transport.call_args == call(host="localhost", port=4212)

    read = await client.read()

    mock_writer.write.side_effect = OSError("Boom")

    with pytest.raises(ConnectError) as err:
        await client.write(read)

    assert str(err.value) == "Failed to write: Boom"
    assert not client.connected
    assert mock_writer.close.call_count == 1

    # The connection is already closed.
    await client.disconnect()

    assert mock_writer.close.call_count == 1
    assert mock_writer.wait_closed.call_count == 0


async def test_login(stream_client: Client) -> None:
    """Test login with the correct password."""
    await stream_client.connect()

    output = await stream_client.login()

    assert output.response == "Welcome, Master"


async def test_login_wrong_password(stream_client: Client) -> None:
    """Test login with a wrong password."""
    stream_client.password = "wrong-password"  # noqa: S105
    await stream_client.connect()

    with pytest.raises(AuthError):
        await stream_client.login()


async def test_login_wrong_password_twice(stream_client: Client) -> None:
    """Test two logins with a wrong password on the same connection."""
    stream_client.password = "wrong-password"  # noqa: S105
    await stream_client.connect()

    for _ in range(2):
        with pytest.raises(AuthError):
            await stream_client.login()
        assert stream_client.connected

    stream_client.password = "test-password"  # noqa: S105
    output = await stream_client.login()

    assert output.response == "Welcome, Master"
    assert (await stream_client.status()).state == "stopped"


async def test_login_unexpected_reply_closes_connection(
    fake_server: FakeVLCServer,
    stream_client: Client,
) -> None:
    """Test that an unexpected login reply closes the connection."""
    fake_server.welcome = b"Unexpected reply"
    await stream_client.connect()
    await fake_server.wait_for(lambda: fake_server.open_connections == 1)

    with pytest.raises(CommandError) as err:
        await stream_client.login()

    assert str(err.value) == "Unexpected password response: Unexpected reply"

    assert not stream_client.connected
    await fake_server.wait_for(lambda: fake_server.open_connections == 0)
    with pytest.raises(ConnectError) as connect_err:
        await stream_client.status()

    assert str(connect_err.value) == "Client is not connected"
    fake_server.welcome = b"Welcome, Master"
    await stream_client.connect()
    output = await stream_client.login()

    assert output.response == "Welcome, Master"
    assert (await stream_client.status()).state == "stopped"
    assert fake_server.commands == ["status"]


async def test_command_before_login(
    fake_server: FakeVLCServer,
    stream_client: Client,
) -> None:
    """Test that a command before login is refused and not sent."""
    client = stream_client
    await client.connect()

    assert not client.logged_in
    with pytest.raises(ConnectError, match=r"^Client is not logged in$"):
        await client.status()
    with pytest.raises(ConnectError, match=r"^Client is not logged in$"):
        await client.logout()
    with pytest.raises(ConnectError, match=r"^Client is not logged in$"):
        await client.shutdown()

    assert client.connected
    assert (await client.login()).response == "Welcome, Master"
    assert client.logged_in
    assert (await client.status()).state == "stopped"
    assert fake_server.password_lines == 1
    assert fake_server.commands == ["status"]


async def test_command_after_wrong_password(
    fake_server: FakeVLCServer,
    stream_client: Client,
) -> None:
    """Test that a command after a wrong password is refused and not sent."""
    client = stream_client
    client.password = "wrong-password"  # noqa: S105
    await client.connect()

    with pytest.raises(AuthError):
        await client.login()

    assert not client.logged_in
    with pytest.raises(ConnectError, match=r"^Client is not logged in$"):
        await client.status()

    assert client.connected
    client.password = "test-password"  # noqa: S105
    assert (await client.login()).response == "Welcome, Master"
    assert (await client.status()).state == "stopped"
    assert fake_server.password_lines == 2
    assert fake_server.commands == ["status"]


async def test_command_waiting_for_failed_login(
    fake_server: FakeVLCServer,
    stream_client: Client,
) -> None:
    """Test that a command waiting for a failed login is refused and not sent."""
    client = stream_client
    client.password = "wrong-password"  # noqa: S105
    await client.connect()

    login_result, status_result = await asyncio.gather(
        client.login(),
        client.status(),
        return_exceptions=True,
    )

    assert isinstance(login_result, AuthError)
    assert isinstance(status_result, ConnectError)
    assert str(status_result) == "Client is not logged in"
    assert client.connected
    assert fake_server.password_lines == 1
    assert fake_server.commands == []


async def test_logged_in(
    fake_server: FakeVLCServer,
    stream_client: Client,
) -> None:
    """Test that logged_in is only true for the connection that logged in."""
    client = stream_client
    assert not client.logged_in

    await client.connect()
    await client.login()
    assert client.logged_in

    await client.disconnect()
    assert not client.logged_in

    await client.connect()
    assert not client.logged_in
    await client.login()
    await client.connect()
    assert not client.logged_in
    await client.login()

    await client.logout()
    assert not client.logged_in

    await client.connect()
    await client.login()
    client.timeout = 0.05
    fake_server.delays["status"] = 0.2
    with pytest.raises(ConnectError, match=r"^Failed to read: timed out"):
        await client.status()
    assert not client.logged_in


async def test_login_connection_replaced(
    fake_server: FakeVLCServer,
    stream_client: Client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that connect during a login stops the login on the old connection."""
    client = stream_client
    await client.connect()
    read = client.read
    reconnect = True

    async def read_and_reconnect(read_until: str = "\n") -> str:
        """Read, and connect again after the first password prompt."""
        nonlocal reconnect
        line = await read(read_until)
        if reconnect and read_until == "Password: ":
            reconnect = False
            await client.connect()
            await fake_server.wait_for(lambda: fake_server.open_connections == 1)
        return line

    monkeypatch.setattr(client, "read", read_and_reconnect)

    with pytest.raises(ConnectError) as err:
        await client.login()

    assert str(err.value) == (
        "Client connection was closed or replaced during the login"
    )
    assert client.connected
    assert not client.logged_in
    monkeypatch.undo()
    output = await client.login()

    assert output.response == "Welcome, Master"
    assert (await client.status()).state == "stopped"
    assert fake_server.password_lines == 1
    assert fake_server.commands == ["status"]


async def test_login_concurrent_with_command(
    fake_server: FakeVLCServer,
    stream_client: Client,
) -> None:
    """Test that a command sent during login waits for the login to finish."""
    await stream_client.connect()

    output, status = await asyncio.gather(
        stream_client.login(),
        stream_client.status(),
    )

    assert output.response == "Welcome, Master"
    assert status.state == "stopped"
    assert fake_server.commands == ["status"]


async def test_command_not_utf8(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test a refused text parameter sends nothing and keeps the connection."""
    client = stream_client_logged_in

    with pytest.raises(CommandParameterError):
        await client.add("/media/\udcff.mp3")

    assert client.connected
    assert (await client.status()).state == "stopped"
    assert fake_server.commands == ["status"]


async def test_commands_stopped(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test commands in sequence when the player is stopped."""
    client = stream_client_logged_in

    status = await client.status()
    assert status.audio_volume == 0
    assert status.state == "stopped"
    assert status.input_loc is None
    assert (await client.get_length()).length == 0
    assert (await client.get_time()).time == 0
    assert (await client.get_title()).title == ""
    assert (await client.info()).data == {}
    assert (await client.is_playing()).is_playing is False
    assert await client.stats() is None
    assert (await client.volume()).audio_volume == 0

    assert fake_server.commands == [
        "status",
        "get_length",
        "get_time",
        "get_title",
        "info",
        "is_playing",
        "stats",
        "volume",
    ]


async def test_commands_playing(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test commands in sequence when the player is playing."""
    client = stream_client_logged_in
    fake_server.responses |= {
        "status": (
            b"( new input: file:///music/test.wav )\r\n"
            b"( audio volume: 256 )\r\n"
            b"( state playing )\r\n"
        ),
        "get_length": b"120\r\n",
        "get_time": b"12\r\n",
        "info": (
            b"+----[ Meta data ]\r\n"
            b"|\r\n"
            b"| filename: test.wav\r\n"
            b"|\r\n"
            b"+----[ Stream 0 ]\r\n"
            b"|\r\n"
            b"| Channels: Mono\r\n"
            b"| Type: Audio\r\n"
            b"|\r\n"
            b"+----[ end of stream info ]\r\n"
        ),
    }

    status = await client.status()
    assert status.audio_volume == 256
    assert status.state == "playing"
    assert status.input_loc == "file:///music/test.wav"
    assert (await client.get_length()).length == 120
    assert (await client.get_time()).time == 12
    assert (await client.info()).data == {
        "data": {"filename": "test.wav"},
        0: {"Channels": "Mono", "Type": "Audio"},
    }


@pytest.mark.parametrize(
    ("method", "args", "command"),
    [
        ("chapter", (), "chapter"),
        ("set_chapter", (1,), "chapter 1"),
        ("chapter_next", (), "chapter_n"),
        ("chapter_prev", (), "chapter_p"),
        ("title", (), "title"),
        ("set_title", (1,), "title 1"),
        ("title_next", (), "title_n"),
        ("title_prev", (), "title_p"),
    ],
)
async def test_chapter_title_commands_stopped(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
    method: str,
    args: tuple[int, ...],
    command: str,
) -> None:
    """Test that the chapter and title commands fail when nothing plays."""
    client = stream_client_logged_in

    with pytest.raises(CommandError, match=rf"^Error in `{command}' lua/intf/cli"):
        await getattr(client, method)(*args)

    # The connection can be used after the error.
    assert (await client.status()).state == "stopped"
    assert fake_server.commands == [command, "status"]


async def test_chapter_title_commands_playing(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test the chapter and title commands when a file with chapters plays."""
    client = stream_client_logged_in
    fake_server.responses |= {
        "chapter": b"2\r\n",
        "chapter 1": b"",
        "chapter_n": b"",
        "title": b"0\r\n",
    }

    assert (await client.chapter()).chapter == 2
    await client.chapter_next()
    await client.set_chapter(1)
    assert (await client.title()).title == 0

    assert fake_server.commands == ["chapter", "chapter_n", "chapter 1", "title"]


async def test_command_without_output(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test commands that have no output."""
    await stream_client_logged_in.add("file:///music/test.wav")
    await stream_client_logged_in.set_volume(300)
    await stream_client_logged_in.pause()

    assert fake_server.commands == [
        "add file:///music/test.wav",
        "volume 300",
        "pause",
    ]


async def test_command_parameters(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test the commands with relative and percent parameters and item options."""
    client = stream_client_logged_in

    await client.add("file:///music/test.wav", ["start-time=10", ":no-video"])
    await client.enqueue("file:///music/next.wav", [":run-time=5"])
    await client.seek_relative(15)
    await client.seek_relative(-5)
    await client.seek_percent(50)
    await client.seek_percent(-10, relative=True)
    await client.change_volume(-10)
    assert (await client.volup()).audio_volume == 13
    assert (await client.volup(2)).audio_volume == 26
    assert (await client.volup(3)).audio_volume == 38
    assert (await client.voldown()).audio_volume == 0

    assert fake_server.commands == [
        "add file:///music/test.wav :start-time=10 :no-video",
        "enqueue file:///music/next.wav :run-time=5",
        "seek +15",
        "seek -5",
        "seek 50%",
        "seek -10%",
        "volume -10",
        "volup 1",
        "volup 2",
        "volup 3",
        "voldown 1",
    ]


async def test_hotkey(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test the hotkey command and the unknown hotkey error."""
    client = stream_client_logged_in

    await client.hotkey("vol-up")
    with pytest.raises(CommandError) as err:
        await client.hotkey("foo")

    assert str(err.value) == "Unknown hotkey 'foo'"
    assert fake_server.commands == ["hotkey vol-up", "hotkey foo"]


async def test_hotkey_quit(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test an action that stops VLC before it sends the response."""
    fake_server.close_on.add("hotkey")

    with pytest.raises(ConnectReadError):
        await stream_client_logged_in.hotkey("quit")


async def test_server_closes_connection(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test that a connection closed during a command raises an error."""
    fake_server.close_on.add("status")

    with pytest.raises(ConnectReadError) as err:
        await stream_client_logged_in.status()

    assert err.value.partial_bytes == b""


async def test_response_timeout(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test that a response slower than the timeout raises an error."""
    stream_client_logged_in.timeout = 0.05
    fake_server.delays["status"] = 0.5

    with pytest.raises(ConnectError, match="Failed to read") as err:
        await stream_client_logged_in.status()

    assert isinstance(err.value.__cause__, TimeoutError)


async def test_reconnect(fake_server: FakeVLCServer, stream_client: Client) -> None:
    """Test connect, disconnect and connect again."""
    for _ in range(2):
        async with stream_client:
            await stream_client.login()
            await stream_client.status()

    assert fake_server.commands == ["status", "status"]


async def test_logout(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test that logout closes the connection and that connect works again."""
    client = stream_client_logged_in

    await client.logout()

    assert not client.connected
    await fake_server.wait_for(lambda: fake_server.open_connections == 0)
    with pytest.raises(ConnectError, match=r"^Client is not connected$"):
        await client.status()

    await client.connect()
    assert (await client.login()).response == "Welcome, Master"
    assert (await client.status()).state == "stopped"
    assert fake_server.commands == ["logout", "status"]


async def test_shutdown(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test that shutdown closes the connections of all clients."""
    other_client = Client(
        fake_server.password,
        host="127.0.0.1",
        port=fake_server.port,
        timeout=1,
    )
    async with other_client:
        await other_client.login()

        await stream_client_logged_in.shutdown()

        assert not stream_client_logged_in.connected
        assert not stream_client_logged_in.logged_in
        with pytest.raises(ConnectError, match=r"^Client is not connected$"):
            await stream_client_logged_in.status()
        with pytest.raises(ConnectReadError) as err:
            await other_client.status()
        assert err.value.partial_bytes == b"Shutting down.\r\n"
        assert not other_client.connected

    with pytest.raises(ConnectError, match="Failed to connect"):
        await stream_client_logged_in.connect()
    assert fake_server.commands == ["shutdown"]


async def test_login_after_shutdown(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test login on a connection that VLC closed with the shutdown reply."""
    other_client = Client(
        fake_server.password,
        host="127.0.0.1",
        port=fake_server.port,
        timeout=1,
    )
    async with other_client:
        await fake_server.wait_for(lambda: fake_server.open_connections == 2)
        await stream_client_logged_in.shutdown()

        # The password write can fail first, which is also a ConnectError.
        with pytest.raises(ConnectError):
            await other_client.login()

        assert not other_client.connected
    assert fake_server.commands == ["shutdown"]


@pytest.mark.parametrize("command", ["logout", "shutdown"])
async def test_closing_command_closed_without_reply(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
    command: str,
) -> None:
    """Test a closing command when the server closes with no reply."""
    fake_server.close_on.add(command)

    with pytest.raises(ConnectError, match=r"^Connection closed with no reply$"):
        await getattr(stream_client_logged_in, command)()

    assert not stream_client_logged_in.connected


async def test_closing_command_cancelled(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test that a cancelled logout closes the connection."""
    client = stream_client_logged_in
    fake_server.delays["logout"] = 0.5
    logout_task = asyncio.create_task(client.logout())
    await fake_server.wait_for(lambda: fake_server.commands == ["logout"])

    logout_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await logout_task

    assert not client.connected
    await fake_server.wait_for(lambda: fake_server.open_connections == 0)
    await client.connect()
    assert (await client.login()).response == "Welcome, Master"


@pytest.mark.parametrize("action", ["connect", "disconnect"])
async def test_connection_changed_during_closing_command(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
    action: str,
) -> None:
    """Test a connect or disconnect while a logout reads the reply."""
    client = stream_client_logged_in
    fake_server.delays["logout"] = 0.5
    logout_task = asyncio.create_task(client.logout())
    await fake_server.wait_for(lambda: fake_server.commands == ["logout"])

    await getattr(client, action)()

    with pytest.raises(
        ConnectError,
        match=r"^Client connection was closed or replaced during the command$",
    ):
        await logout_task
    assert client.connected is (action == "connect")


@pytest.mark.parametrize("command", ["logout", "shutdown"])
async def test_closing_command_timeout(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
    command: str,
) -> None:
    """Test that a closing command slower than the timeout closes the connection."""
    stream_client_logged_in.timeout = 0.05
    fake_server.delays[command] = 0.5

    with pytest.raises(
        ConnectError,
        match=r"^Failed to read: timed out after 0\.05 seconds$",
    ):
        await getattr(stream_client_logged_in, command)()

    assert not stream_client_logged_in.connected
    await fake_server.wait_for(lambda: fake_server.open_connections == 0)


async def test_closing_command_not_connected(stream_client: Client) -> None:
    """Test logout and shutdown on a client that is not connected."""
    with pytest.raises(ConnectError, match=r"^Client is not connected$"):
        await stream_client.logout()
    with pytest.raises(ConnectError, match=r"^Client is not connected$"):
        await stream_client.shutdown()


async def test_closing_command_waiting_during_connect(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test that a logout waiting during connect is not sent before login."""
    client = stream_client_logged_in

    async with client.command_lock:
        logout_task = asyncio.create_task(client.logout())
        await asyncio.sleep(0)
        await client.connect()

    with pytest.raises(
        ConnectError,
        match="Client connection was replaced while the command waited",
    ):
        await logout_task

    assert client.connected
    assert (await client.login()).response == "Welcome, Master"
    assert fake_server.commands == []


async def test_disconnect_while_closing_command_waits(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test that a logout waiting during disconnect is not sent."""
    client = stream_client_logged_in

    async with client.command_lock:
        logout_task = asyncio.create_task(client.logout())
        await asyncio.sleep(0)
        await client.disconnect()

    with pytest.raises(ConnectError, match=r"^Client is not connected$"):
        await logout_task

    assert fake_server.commands == []


async def test_connect_refused(
    fake_server: FakeVLCServer,
    stream_client: Client,
) -> None:
    """Test connect when no server listens on the port."""
    await fake_server.stop()

    with pytest.raises(ConnectError, match="Failed to connect"):
        await stream_client.connect()


async def _input_is_open(client: Client) -> bool:
    """Return if VLC has opened the input and knows its length.

    VLC reports the playing state and the input before it has opened the file.
    Until then the length is 0 or -1, and the info and the tracks are empty.
    """
    return (await client.get_length()).length > 0


async def _wait_for_state(client: Client, state: str) -> StatusOutput:
    """Poll the status until the player has the state and an open input.

    VLC can report the state before the input. Poll for max 5 seconds.
    """
    for _ in range(50):
        status = await client.status()
        if (
            status.state == state
            and status.input_loc is not None
            and await _input_is_open(client)
        ):
            return status
        await asyncio.sleep(0.1)
    pytest.fail(f"The player status is {status}, not {state} with an open input")


async def test_real_vlc_playing(real_vlc: RealVLC, media_file: str) -> None:
    """Test the client against a real VLC that plays a file."""
    client = Client(real_vlc.password, host=real_vlc.host, port=real_vlc.port)
    async with client:
        await client.login()
        await client.clear()
        try:
            await client.add(media_file)
            status = await _wait_for_state(client, "playing")
            # VLC gives the file URI without percent-encoding.
            assert status.input_loc is not None
            assert unquote(status.input_loc) == unquote(Path(media_file).as_uri())
            assert (await client.get_length()).length == MEDIA_FILE_SECONDS
            info = await client.info()
            assert any(
                section.get("filename") == Path(media_file).name
                for section in info.data.values()
            )
            assert (await client.is_playing()).is_playing is True
            assert (await client.get_title()).title == Path(media_file).name
            assert await client.stats() is not None
            # The media file has no titles and no chapters, but VLC stores
            # the index that the commands set.
            assert (await client.title()).title == 0
            assert (await client.chapter()).chapter == 0
            await client.title_next()
            assert (await client.title()).title == 1
            await client.title_prev()
            assert (await client.title()).title == 0
            await client.chapter_next()
            assert (await client.chapter()).chapter == 1
            await client.chapter_prev()
            assert (await client.chapter()).chapter == 0
            await client.set_title(2)
            assert (await client.title()).title == 2
            await client.set_chapter(2)
            assert (await client.chapter()).chapter == 2

            await client.pause()
            await _wait_for_state(client, "paused")
            # VLC says that a paused stream is playing.
            assert (await client.is_playing()).is_playing is True
        finally:
            await client.clear()
            await client.stop()


async def test_real_vlc_status_line_break(real_vlc: RealVLC, media_file: str) -> None:
    """Test the status of a real VLC that plays a file with a line break in its name.

    VLC writes the file name of the input location without percent-encoding,
    so the line break splits the location over two lines.
    """
    line_break_file = real_vlc.media_dir / "line\r\nbreak.wav"
    shutil.copy(media_file, line_break_file)
    line_break_file.chmod(0o644)
    client = Client(real_vlc.password, host=real_vlc.host, port=real_vlc.port)
    async with client:
        await client.login()
        await client.clear()
        try:
            # A parameter can not have a line break, so add the file by its URI.
            await client.add(line_break_file.as_uri())
            status = await _wait_for_state(client, "playing")

            assert status.input_loc is not None
            assert unquote(status.input_loc) == unquote(line_break_file.as_uri())
            assert client.connected
        finally:
            line_break_file.unlink()
            await client.clear()
            await client.stop()


async def _wait_for_time(client: Client, check: Callable[[int], bool]) -> int:
    """Poll the time until the check is true. Poll for max 5 seconds."""
    for _ in range(50):
        if check(time := (await client.get_time()).time):
            return time
        await asyncio.sleep(0.1)
    pytest.fail(f"The player time {time} is not as expected")


async def test_real_vlc_logout(real_vlc: RealVLC) -> None:
    """Test logout and login again on a real VLC."""
    client = Client(real_vlc.password, host=real_vlc.host, port=real_vlc.port)
    async with client:
        await client.login()
        await client.logout()
        assert not client.connected

        await client.connect()
        await client.login()
        assert (await client.status()).state is not None


async def test_real_vlc_shutdown() -> None:
    """Test shutdown on a real VLC of its own, because shutdown stops it."""
    with run_real_vlc() as real_vlc:
        client = Client(real_vlc.password, host=real_vlc.host, port=real_vlc.port)
        other_client = Client(
            real_vlc.password,
            host=real_vlc.host,
            port=real_vlc.port,
        )
        async with client, other_client:
            await client.login()

            await client.shutdown()

            assert not client.connected
            with pytest.raises(ConnectError):
                await other_client.login()
            assert not other_client.connected
            assert await asyncio.to_thread(real_vlc.process.wait, timeout=5) == 0
            with pytest.raises(ConnectError, match="Failed to connect"):
                await client.connect()


async def test_real_vlc_command_parameters(real_vlc: RealVLC, media_file: str) -> None:
    """Test item options, relative and percent seek and volume steps on a real VLC.

    The player is paused, so that the time changes only with a seek.
    """
    client = Client(real_vlc.password, host=real_vlc.host, port=real_vlc.port)
    async with client:
        await client.login()
        await client.clear()
        try:
            await client.add(media_file, ["start-time=5"])
            await _wait_for_state(client, "playing")
            await _wait_for_time(client, lambda time: time >= 5)
            await client.pause()
            await _wait_for_state(client, "paused")
            start = (await client.get_time()).time

            await client.seek_relative(-3)
            await _wait_for_time(client, lambda time: time == start - 3)

            await client.seek_percent(50)
            await _wait_for_time(client, lambda time: time == MEDIA_FILE_SECONDS // 2)

            await client.seek_percent(-20, relative=True)
            await _wait_for_time(
                client,
                lambda time: time == MEDIA_FILE_SECONDS * 3 // 10,
            )

            # The dummy audio output of the tests gives 13 for one step up.
            assert (await client.volup()).audio_volume == 13
            assert (await client.voldown()).audio_volume == 0
        finally:
            await client.clear()
            await client.stop()


async def test_real_vlc_rate_and_frame(real_vlc: RealVLC, media_file: str) -> None:
    """Test the playback rate and frame commands against a real VLC."""
    client = Client(real_vlc.password, host=real_vlc.host, port=real_vlc.port)
    async with client:
        await client.login()
        await client.clear()
        try:
            # VLC stops asynchronously. Wait until it has no input to step a frame in.
            for _ in range(50):
                if (await client.status()).input_loc is None:
                    break
                await asyncio.sleep(0.1)
            with pytest.raises(CommandError, match=r"^Error in `frame'"):
                await client.frame()

            await client.add(media_file)
            await _wait_for_state(client, "playing")
            await client.set_rate(2)
            await client.set_rate(0.5)
            await client.faster()
            await client.slower()
            await client.normal()
            await client.fastforward()
            await client.rewind()

            await client.frame()
            await _wait_for_state(client, "paused")
            # Each more call shows the next frame and keeps the stream paused.
            await client.frame()
            await _wait_for_state(client, "paused")
        finally:
            await client.normal()
            await client.clear()
            await client.stop()


async def test_real_vlc_hotkey(real_vlc: RealVLC) -> None:
    """Test the hotkey command against a real VLC."""
    client = Client(real_vlc.password, host=real_vlc.host, port=real_vlc.port)
    async with client:
        await client.login()
        # The volume actions have no effect with the dummy audio output.
        await client.hotkey("vol-up")
        await client.hotkey("key-vol-down")
        with pytest.raises(CommandError, match=r"^Unknown hotkey 'foo'$"):
            await client.hotkey("foo")


async def test_real_vlc_sort(real_vlc: RealVLC, media_file: str) -> None:
    """Test that the sort command changes the playlist order of a real VLC."""
    # A copy that sorts before the media file by title.
    other_file = real_vlc.media_dir / "another.wav"
    shutil.copy(media_file, other_file)
    other_file.chmod(0o644)
    client = Client(real_vlc.password, host=real_vlc.host, port=real_vlc.port)
    async with client:
        await client.login()
        await client.clear()
        try:
            await client.enqueue(media_file)
            await client.enqueue(str(other_file))
            ids = await PlaylistIds().send(client)
            assert len(ids) == 2

            await client.sort("title")
            assert await PlaylistIds().send(client) == ids[::-1]

            await client.sort("id")
            assert await PlaylistIds().send(client) == ids
        finally:
            other_file.unlink()
            await client.clear()


async def test_list_value_commands(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test the list value commands and the commands that set a value."""
    client = stream_client_logged_in
    fake_server.responses |= {
        "vratio": (
            b"+----[ aspect-ratio ]\r\n"
            b"|  - Default\r\n"
            b"| 16:9 - 16:9 *\r\n"
            b"| 4:3 - 4:3\r\n"
            b"+----[ end of aspect-ratio ]\r\n"
        ),
    }

    assert (await client.atrack()).choices == []
    assert (await client.achan()).choices == []
    await client.set_vratio("16:9")
    assert (await client.vratio()).choices == [
        ListValueChoice(value="", label="Default", current=False),
        ListValueChoice(value="16:9", label="16:9", current=True),
        ListValueChoice(value="4:3", label="4:3", current=False),
    ]
    await client.set_atrack(1)
    await client.set_vzoom(0.5)
    await client.snapshot()

    assert fake_server.commands == [
        "atrack",
        "achan",
        "vratio 16:9",
        "vratio",
        "atrack 1",
        "vzoom 0.5",
        "snapshot",
    ]


async def test_real_vlc_track_and_video_commands(
    real_vlc: RealVLC,
    media_file: str,
) -> None:
    """Test the track, fullscreen and snapshot commands on a real VLC."""
    client = Client(real_vlc.password, host=real_vlc.host, port=real_vlc.port)
    async with client:
        await client.login()
        await client.clear()
        try:
            await client.add(media_file)
            await _wait_for_state(client, "playing")

            assert (await client.atrack()).choices == [
                ListValueChoice(value="-1", label="Disable", current=False),
                ListValueChoice(value="0", label="Track 1", current=True),
            ]
            await client.set_atrack(-1)
            assert (await client.atrack()).choices == [
                ListValueChoice(value="-1", label="Disable", current=True),
                ListValueChoice(value="0", label="Track 1", current=False),
            ]
            await client.set_atrack(0)
            assert (await client.vtrack()).choices == []
            assert (await client.strack()).choices == []
            # There is no video output in the tests.
            assert (await client.vratio()).choices == []
            with pytest.raises(CommandError, match=r"^Error in `fullscreen' "):
                await client.fullscreen()
            await client.snapshot()
        finally:
            await client.clear()
            await client.stop()


@pytest.mark.parametrize(
    "name",
    [
        pytest.param("> x.wav", id="prompt_at_start"),
        pytest.param("a\r\n> b.wav", id="line_break_and_prompt"),
    ],
)
async def test_real_vlc_prompt_at_line_start(
    real_vlc: RealVLC,
    media_file: str,
    name: str,
) -> None:
    """Test a file name with the prompt at the start of a line on a real VLC."""
    other_file = real_vlc.media_dir / name
    shutil.copy(media_file, other_file)
    other_file.chmod(0o644)
    # The add command refuses a line break, so send the name percent-encoded.
    uri = other_file.as_uri()
    client = Client(real_vlc.password, host=real_vlc.host, port=real_vlc.port)
    async with client:
        await client.login()
        await client.clear()
        try:
            await client.add(uri)
            await _wait_for_title(client, name)
            info = await client.info()
            assert any(
                section.get("filename") == name.replace("\r\n", "\n")
                for section in info.data.values()
            )
            input_loc = (await client.status()).input_loc
            assert input_loc is not None
            assert unquote(input_loc) == unquote(uri)
            assert (await client.is_playing()).is_playing is True
            assert client.connected
        finally:
            other_file.unlink()
            await client.clear()
            await client.stop()


async def _wait_for_title(client: Client, name: str) -> None:
    """Poll until the title is the file name and the input is open.

    Do not use the status: it can not be parsed for a file name with a line break.
    Poll for max 5 seconds.
    """
    title = name.replace("\r\n", "\n")
    for _ in range(50):
        if (await client.get_title()).title == title and await _input_is_open(client):
            return
        await asyncio.sleep(0.1)
    pytest.fail(f"The title is not {title!r} with an open input")


async def test_real_vlc_title_like_error_line(
    real_vlc: RealVLC,
    media_file: str,
) -> None:
    """Test a title that starts with "Error in" on a real VLC."""
    name = "Error in x.wav"
    other_file = real_vlc.media_dir / name
    shutil.copy(media_file, other_file)
    other_file.chmod(0o644)
    client = Client(real_vlc.password, host=real_vlc.host, port=real_vlc.port)
    async with client:
        await client.login()
        await client.clear()
        try:
            await client.add(str(other_file))
            await _wait_for_title(client, name)
            # An error of a command with an argument still raises.
            with pytest.raises(CommandError, match=r"^Error in `volup x' "):
                await VolumeUpText().send(client)
        finally:
            other_file.unlink()
            await client.clear()
            await client.stop()


async def test_prompt_in_output(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test output that contains the prompt in a file name and in a title."""
    client = stream_client_logged_in
    fake_server.responses |= {
        "status": (
            b"( new input: file:///tmp/w/A > B.wav )\r\n"
            b"( audio volume: 0 )\r\n"
            b"( state playing )\r\n"
        ),
        "get_length": b"120\r\n",
        "get_time": b"12\r\n",
        "info": (
            b"+----[ Meta data ]\r\n"
            b"|\r\n"
            b"| title: Artist > Song> \r\n"
            b"| filename: A > B.wav\r\n"
            b"|\r\n"
            b"+----[ Stream 0 ]\r\n"
            b"|\r\n"
            b"| Type: Audio\r\n"
            b"|\r\n"
            b"+----[ end of stream info ]\r\n"
        ),
    }

    status = await client.status()
    assert status.input_loc == "file:///tmp/w/A%20>%20B.wav"
    assert status.state == "playing"
    assert (await client.get_length()).length == 120
    assert (await client.info()).data == {
        "data": {"title": "Artist > Song>", "filename": "A > B.wav"},
        0: {"Type": "Audio"},
    }
    assert (await client.get_time()).time == 12

    assert fake_server.commands == ["status", "get_length", "info", "get_time"]


async def test_prompt_at_line_start_in_output(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test a title and a file name with the prompt at the start of a line.

    The bytes are the ones that VLC 3.0.20 sends for the file "> x.wav", and for
    a file with "a", a line break and "> b.wav" in its name.
    """
    client = stream_client_logged_in
    fake_server.responses |= {
        "get_title": b"> x.wav\r\n",
        "info": (
            b"+----[ Meta data ]\r\n"
            b"|\r\n"
            b"| filename: a\r\n"
            b"> b.wav\r\n"
            b"|\r\n"
            b"+----[ end of stream info ]\r\n"
        ),
        "status": (
            b"( new input: file:///tmp/w/a\r\n"
            b"> b.wav )\r\n"
            b"( audio volume: 0 )\r\n"
            b"( state playing )\r\n"
        ),
        "get_time": b"> \r\n> \r\n",
    }

    assert (await client.get_title()).title == "> x.wav"
    assert (await client.info()).data == {"data": {"filename": "a\n> b.wav"}}
    assert (await client.status()).input_loc == "file:///tmp/w/a\r\n>%20b.wav"
    with pytest.raises(CommandParseError, match="Could not get time"):
        await client.get_time()
    assert (await client.volume()).audio_volume == 0
    assert client.connected
    assert _sync_as_name(fake_server.commands) == [
        "get_title",
        "info",
        "status",
        "get_time",
        "sync",
        "volume",
    ]


@pytest.mark.parametrize(
    ("title", "splits"),
    [
        pytest.param(b"> x.wav", (1,), id="in_prompt"),
        pytest.param(b"> x.wav", (4,), id="in_line"),
        pytest.param(b"> x.wav", (8,), id="in_line_break"),
        pytest.param(b"> x.wav", (9,), id="before_prompt"),
        pytest.param(b"> x.wav", (10,), id="in_last_prompt"),
        pytest.param("> \u00e9.wav".encode(), (3,), id="in_character"),
        pytest.param(b"a\r\n> b.wav", (1, 3, 6, 12), id="many_parts"),
    ],
)
async def test_split_response(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
    title: bytes,
    splits: tuple[int, ...],
) -> None:
    """Test that a response in more than one part is read to its end."""
    client = stream_client_logged_in
    fake_server.responses["get_title"] = title + b"\r\n"
    fake_server.splits["get_title"] = splits

    output = await client.get_title()

    assert output.title == title.decode().replace("\r\n", "\n")
    assert (await client.volume()).audio_volume == 0
    assert fake_server.commands == ["get_title", "volume"]


async def test_split_response_after_prompt_in_value(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test a split after a prompt in a value, which ends the response early.

    The parse error sends a sync command, which drops the rest of the response,
    so that the next command gets its own response.
    """
    client = stream_client_logged_in
    fake_server.responses["get_title"] = b"> x.wav\r\n"
    fake_server.splits["get_title"] = (2,)

    with pytest.raises(CommandParseError, match="Could not get title"):
        await client.get_title()

    assert client.connected
    assert (await client.volume()).audio_volume == 0
    assert _sync_as_name(fake_server.commands) == ["get_title", "sync", "volume"]


def _sync_as_name(commands: list[str]) -> list[str]:
    """Return the commands with "sync" for each sync command."""
    return [
        "sync" if re.fullmatch(r"aiovlc-sync-[0-9a-f]{16}", command) else command
        for command in commands
    ]


async def test_parse_error_sync_before_waiting_command(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test that the sync is sent before a command that waits for its turn."""
    client = stream_client_logged_in
    fake_server.responses["get_title"] = b"> x.wav\r\n"
    fake_server.splits["get_title"] = (2,)

    results = await asyncio.gather(
        client.get_title(),
        client.volume(),
        return_exceptions=True,
    )

    assert isinstance(results[0], CommandParseError)
    assert results[1] == VolumeOutput(audio_volume=0)
    assert client.connected
    assert _sync_as_name(fake_server.commands) == ["get_title", "sync", "volume"]


async def test_error_line_no_sync(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test that an error line of VLC is a full response and sends no sync."""
    client = stream_client_logged_in
    fake_server.responses["volume"] = b"Error in `volume' x\r\n"

    with pytest.raises(CommandError, match=r"^Error in `volume' x$"):
        await client.volume()

    assert client.connected
    assert fake_server.commands == ["volume"]


async def test_sync_wrong_reply(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test that the connection is closed if the sync reply does not come."""
    client = stream_client_logged_in
    client.timeout = 0.1
    fake_server.responses["volume"] = b"x\r\n"
    with patch("aiovlc.client.secrets.token_hex", return_value="0" * 16):
        fake_server.responses[f"aiovlc-sync-{'0' * 16}"] = b"other\r\n"

        with pytest.raises(CommandParseError, match="Could not get volume"):
            await client.volume()

    assert not client.connected
    with pytest.raises(ConnectError, match=r"^Client is not connected$"):
        await client.volume()


async def test_sync_rest_too_large(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test that a rest larger than the size limit closes the connection."""
    client = stream_client_logged_in
    fake_server.responses["get_title"] = b"> " + b"x" * MAX_RESPONSE_SIZE + b"\r\n"
    fake_server.splits["get_title"] = (2,)

    with pytest.raises(CommandParseError, match="Could not get title"):
        await client.get_title()

    assert not client.connected
    with pytest.raises(ConnectError, match=r"^Client is not connected$"):
        await client.volume()


async def test_sync_connection_closed(
    transport: AsyncMock,
    client_connected: Client,
) -> None:
    """Test that the connection is closed if the sync read fails."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.read.side_effect = [b"x\r\n> ", b""]

    with pytest.raises(CommandParseError, match="Could not get volume"):
        await client_connected.volume()

    assert mock_writer.write.call_count == 2
    assert mock_writer.write.call_args_list[1][0][0].startswith(b"aiovlc-sync-")
    assert not client_connected.connected
    assert mock_writer.close.called


async def test_sync_cancelled(
    transport: AsyncMock,
    client_connected: Client,
) -> None:
    """Test that a cancelled sync closes the connection and is not caught."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.read.side_effect = [b"x\r\n> ", asyncio.CancelledError]

    with pytest.raises(asyncio.CancelledError):
        await client_connected.volume()

    assert not client_connected.connected
    assert mock_writer.close.called


async def test_sync_connection_replaced(
    transport: AsyncMock,
    client_connected: Client,
) -> None:
    """Test that no sync is sent if connect() replaced the connection."""
    mock_reader, mock_writer = transport.return_value
    new_writer = AsyncMock(spec=asyncio.StreamWriter)

    async def read(_n: int = -1) -> bytes:
        """Replace the connection, as connect() does, and return the response."""
        client_connected._writer = new_writer  # noqa: SLF001
        return b"x\r\n> "

    mock_reader.read.side_effect = read

    with pytest.raises(CommandParseError, match="Could not get volume"):
        await client_connected.volume()

    assert mock_writer.write.call_count == 1
    assert mock_writer.close.called
    assert client_connected._writer is new_writer  # noqa: SLF001
    assert not new_writer.close.called


async def test_split_response_before_no_output_command(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test a cut response that parses, followed by a command without output.

    The info response ends early after a prompt in a value, and the cut
    response can be parsed. The command without output reads the rest of the
    info response, which is a parse error. The sync then gets the stream in
    step again, so that the next command gets its own response. VLC ran the
    command without output, so it raises no error.
    """
    client = stream_client_logged_in
    info = b"+----[ Meta data ]\r\n|\r\n| filename: a\r\n> b.wav\r\n|\r\n"
    end = b"+----[ end of stream info ]\r\n"
    fake_server.responses["info"] = info + end
    fake_server.splits["info"] = (info.index(b"> ") + 2,)
    # The response of pause comes after the rest of the info response.
    fake_server.delays["pause"] = 0.1

    assert (await client.info()).data == {"data": {"filename": "a"}}
    assert await client.pause() is None

    assert client.connected
    assert (await client.volume()).audio_volume == 0
    assert (await client.get_time()).time == 0
    assert _sync_as_name(fake_server.commands) == [
        "info",
        "pause",
        "sync",
        "volume",
        "get_time",
    ]


@pytest.mark.parametrize(
    "splits",
    [pytest.param((), id="one_part"), pytest.param((1000, 30000), id="parts")],
)
async def test_response_size_limit(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
    splits: tuple[int, ...],
) -> None:
    """Test that a response is read to the size limit, in parts or not."""
    client = stream_client_logged_in
    # The response with the line break and the prompt is at the limit.
    title = b"x" * (MAX_RESPONSE_SIZE - 4)
    fake_server.responses["get_title"] = title + b"\r\n"
    fake_server.splits["get_title"] = splits

    assert (await client.get_title()).title == title.decode()
    assert client.connected


@pytest.mark.parametrize(
    "splits",
    [pytest.param((), id="one_part"), pytest.param((1000, 30000), id="parts")],
)
async def test_response_too_large(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
    splits: tuple[int, ...],
) -> None:
    """Test that a response larger than the size limit closes the client."""
    client = stream_client_logged_in
    fake_server.responses["get_title"] = b"x" * (MAX_RESPONSE_SIZE - 3) + b"\r\n"
    fake_server.splits["get_title"] = splits

    with pytest.raises(ConnectReadError, match="No prompt at the end of") as err:
        await client.get_title()

    assert err.value.partial_bytes is not None
    assert len(err.value.partial_bytes) == MAX_RESPONSE_SIZE
    assert not client.connected


async def test_response_in_parts_timeout(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test that the timeout is for the full response, not for each part."""
    client = stream_client_logged_in
    # Each part comes in less time than the timeout, the full response does not.
    client.timeout = 0.05
    fake_server.responses["get_title"] = b"x.wav\r\n"
    fake_server.splits["get_title"] = (1, 2, 3, 4, 5)

    with pytest.raises(
        ConnectError,
        match=r"^Failed to read: timed out after 0\.05 seconds$",
    ):
        await client.get_title()

    assert not client.connected


async def test_response_connection_closed(
    transport: AsyncMock,
    client_connected: Client,
) -> None:
    """Test that a connection closed in a response gives the partial bytes."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.read.side_effect = [b"x.w", b"av\r\n", b""]

    with pytest.raises(ConnectReadError) as err:
        await client_connected.get_title()

    assert err.value.partial_bytes == b"x.wav\r\n"
    assert str(err.value) == (
        "Failed to read: 7 bytes read on a total of undefined expected bytes. "
        "Partial bytes read: b'x.wav\\r\\n'"
    )
    assert not client_connected.connected
    assert mock_writer.close.called


async def test_non_utf8_output(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test output with a file name in Latin-1."""
    client = stream_client_logged_in
    fake_server.responses |= {
        "status": (
            b"( new input: file:///music/\xe9t\xe9.wav )\r\n"
            b"( audio volume: 0 )\r\n"
            b"( state playing )\r\n"
        ),
    }

    status = await client.status()
    assert status.input_loc == "file:///music/\ufffdt\ufffd.wav"
    assert status.state == "playing"
    assert client.connected
    assert (await client.volume()).audio_volume == 0
    assert fake_server.commands == ["status", "volume"]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        pytest.param(b"a\xffb", "a\ufffdb", id="lone_ff"),
        pytest.param(b"a\xff\xffb", "a\ufffd\ufffdb", id="double_ff"),
        pytest.param(b"a\xff\xfa\x01b", "a\ufffd\ufffd\x01b", id="ff_then_other_byte"),
        pytest.param(b"a\xffb\xff", "a\ufffdb\ufffd", id="ff_at_end"),
        pytest.param(b"a\xff\xfb b", "a\ufffd\ufffd%20b", id="ff_then_space"),
        pytest.param(b"a\xff\xfb> b", "a\ufffd\ufffd>%20b", id="ff_then_prompt"),
        pytest.param(
            b"a\xff\xfe\x01b",
            "a\ufffd\ufffd\x01b",
            id="command_that_vlc_does_not_send",
        ),
        # VLC does not escape 0xFF, so this is removed as a telnet command.
        pytest.param(b"a\xff\xfb\x01b", "ab", id="telnet_command"),
    ],
)
async def test_output_with_ff_byte(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
    name: bytes,
    expected: str,
) -> None:
    """Test that a 0xFF byte is kept, unless it starts a telnet echo command.

    The status parser puts %20 in place of the spaces of the input location.
    """
    client = stream_client_logged_in
    fake_server.responses |= {
        "status": (
            b"( new input: file:///music/" + name + b".wav )\r\n"
            b"( audio volume: 0 )\r\n"
            b"( state playing )\r\n"
        ),
    }

    status = await client.status()
    assert status.input_loc == f"file:///music/{expected}.wav"
    assert (await client.volume()).audio_volume == 0
    assert fake_server.commands == ["status", "volume"]


async def test_ff_byte_at_line_end(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test that 0xFF and a negotiation byte at a line end keep the line break."""
    client = stream_client_logged_in
    fake_server.responses |= {
        "info": (
            b"+----[ Meta data ]\r\n"
            b"|\r\n"
            b"| title: x\xff\xfb\r\n"
            b"|\r\n"
            b"+----[ end of stream info ]\r\n"
        ),
        "title": b"x\xff\xfe\r\n",
    }
    command = Title()

    assert (await client.info()).data == {"data": {"title": "x\ufffd\ufffd"}}
    # The response ends with the value, so the prompt framing needs the line break.
    assert await command.send(client) == ["x\ufffd\ufffd"]
    assert (await client.status()).state == "stopped"
    assert fake_server.commands == ["info", "title", "status"]


async def test_concurrent_commands(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test that concurrent commands each get their own response."""
    client = stream_client_logged_in
    fake_server.responses |= {"get_length": b"120\r\n", "get_time": b"12\r\n"}
    fake_server.delays["get_length"] = 0.05

    length, time, status = await asyncio.gather(
        client.get_length(),
        client.get_time(),
        client.status(),
    )

    assert length.length == 120
    assert time.time == 12
    assert status.state == "stopped"


async def test_response_timeout_closes_connection(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test that a response timeout closes the connection.

    The late response must not be read by the next command.
    """
    client = stream_client_logged_in
    client.timeout = 0.05
    fake_server.responses |= {"get_length": b"120\r\n", "get_time": b"12\r\n"}
    fake_server.delays["status"] = 0.2

    with pytest.raises(
        ConnectError,
        match=r"^Failed to read: timed out after 0\.05 seconds$",
    ):
        await client.status()

    assert not client.connected
    await fake_server.wait_for(lambda: fake_server.open_connections == 0)

    with pytest.raises(ConnectError, match=r"^Client is not connected$"):
        await client.get_length()

    client.timeout = 1
    del fake_server.delays["status"]
    await client.connect()
    await client.login()

    assert client.connected
    assert (await client.status()).state == "stopped"
    assert (await client.get_length()).length == 120
    assert (await client.get_time()).time == 12


async def test_cancelled_command_closes_connection(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test that a command cancelled after the write closes the connection."""
    client = stream_client_logged_in
    fake_server.responses |= {"get_length": b"120\r\n"}
    fake_server.delays["status"] = 0.2

    task = asyncio.create_task(client.status())
    await fake_server.wait_for(lambda: fake_server.commands == ["status"])
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert not client.connected
    await fake_server.wait_for(lambda: fake_server.open_connections == 0)

    with pytest.raises(ConnectError, match=r"^Client is not connected$"):
        await client.get_length()

    del fake_server.delays["status"]
    await client.connect()
    await client.login()

    assert (await client.get_length()).length == 120


async def test_command_waiting_for_lock_cancelled(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test that a command cancelled before the write keeps the connection."""
    client = stream_client_logged_in
    fake_server.delays["status"] = 0.1

    status_task = asyncio.create_task(client.status())
    volume_task = asyncio.create_task(client.volume())
    await fake_server.wait_for(lambda: fake_server.commands == ["status"])
    volume_task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await volume_task

    assert (await status_task).state == "stopped"
    assert client.connected
    assert (await client.volume()).audio_volume == 0
    assert fake_server.commands == ["status", "volume"]


async def test_command_waiting_during_connect(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test that a command waiting during connect is not sent before login."""
    client = stream_client_logged_in

    async with client.command_lock:
        volume_task = asyncio.create_task(client.volume())
        await asyncio.sleep(0)
        await client.connect()
        await fake_server.wait_for(lambda: fake_server.open_connections == 1)

    with pytest.raises(
        ConnectError,
        match="Client connection was replaced while the command waited",
    ):
        await volume_task

    assert client.connected
    assert (await client.login()).response == "Welcome, Master"
    assert (await client.volume()).audio_volume == 0
    assert fake_server.commands == ["volume"]


async def test_login_waiting_during_connect(
    fake_server: FakeVLCServer,
    stream_client: Client,
) -> None:
    """Test that a login waiting during connect does not log in a new connection."""
    client = stream_client
    await client.connect()

    async with client.command_lock:
        login_task = asyncio.create_task(client.login())
        await asyncio.sleep(0)
        await client.connect()
        await fake_server.wait_for(lambda: fake_server.open_connections == 1)

    with pytest.raises(
        ConnectError,
        match=r"^Client connection was replaced while the login waited$",
    ):
        await login_task

    assert client.connected
    assert not client.logged_in
    assert (await client.login()).response == "Welcome, Master"
    assert (await client.volume()).audio_volume == 0
    assert fake_server.password_lines == 1
    assert fake_server.commands == ["volume"]


async def test_login_not_connected_while_lock_held(
    fake_server: FakeVLCServer,
    stream_client: Client,
) -> None:
    """Test that a login on a client with no connection does not run later."""
    client = stream_client

    async with client.command_lock:
        login_task = asyncio.create_task(client.login())
        await asyncio.sleep(0)
        await client.connect()

    with pytest.raises(ConnectError, match=r"^Client is not connected$"):
        await login_task

    assert (await client.login()).response == "Welcome, Master"
    assert fake_server.password_lines == 1


async def test_login_disconnect_while_waiting(
    fake_server: FakeVLCServer,
    stream_client: Client,
) -> None:
    """Test that a login waiting during disconnect raises and sends nothing."""
    client = stream_client
    await client.connect()

    async with client.command_lock:
        login_task = asyncio.create_task(client.login())
        await asyncio.sleep(0)
        await client.disconnect()

    with pytest.raises(ConnectError, match=r"^Client is not connected$"):
        await login_task

    assert not client.connected
    assert fake_server.password_lines == 0


async def test_command_not_connected_while_lock_held(
    fake_server: FakeVLCServer,
    stream_client: Client,
) -> None:
    """Test that a command on a client with no connection is not sent later."""
    client = stream_client

    async with client.command_lock:
        volume_task = asyncio.create_task(client.volume())
        await asyncio.sleep(0)
        await client.connect()

    with pytest.raises(ConnectError, match="Client is not connected"):
        await volume_task

    assert (await client.login()).response == "Welcome, Master"
    assert (await client.volume()).audio_volume == 0
    assert fake_server.commands == ["volume"]


async def test_disconnect_while_command_waits(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test that a command waiting during disconnect is not sent."""
    client = stream_client_logged_in

    async with client.command_lock:
        volume_task = asyncio.create_task(client.volume())
        await asyncio.sleep(0)
        await client.disconnect()

    with pytest.raises(ConnectError, match="Client is not connected"):
        await volume_task

    assert fake_server.commands == []


async def test_server_closes_connection_closes_client(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test that a connection closed by the server closes the client."""
    fake_server.close_on.add("status")

    with pytest.raises(ConnectReadError):
        await stream_client_logged_in.status()

    assert not stream_client_logged_in.connected

    with pytest.raises(ConnectError, match=r"^Client is not connected$"):
        await stream_client_logged_in.status()


async def test_connect_twice_closes_first_connection(
    fake_server: FakeVLCServer,
    stream_client: Client,
) -> None:
    """Test that connect on a connected client closes the first connection."""
    await stream_client.connect()
    await fake_server.wait_for(lambda: fake_server.open_connections == 1)
    # Keep a reference, so that garbage collection does not close it.
    first_writer = stream_client._writer  # noqa: SLF001
    assert first_writer is not None

    await stream_client.connect()
    await stream_client.login()

    assert first_writer.is_closing()
    await fake_server.wait_for(lambda: fake_server.open_connections == 1)
    assert stream_client.connected
    assert (await stream_client.status()).state == "stopped"


async def test_disconnect_not_connected(
    fake_server: FakeVLCServer,
    stream_client: Client,
) -> None:
    """Test disconnect before connect and disconnect two times."""
    assert not stream_client.connected
    await stream_client.disconnect()

    await stream_client.connect()
    assert stream_client.connected

    await stream_client.disconnect()
    assert not stream_client.connected
    await fake_server.wait_for(lambda: fake_server.open_connections == 0)

    await stream_client.disconnect()
    assert not stream_client.connected


async def test_command_not_connected(stream_client: Client) -> None:
    """Test a command, read and write on a client that is not connected."""
    with pytest.raises(ConnectError, match=r"^Client is not connected$"):
        await stream_client.status()
    with pytest.raises(ConnectError, match=r"^Client is not connected$"):
        await stream_client.login()
    with pytest.raises(ConnectError, match=r"^Client is not connected$"):
        await stream_client.read()
    with pytest.raises(ConnectError, match=r"^Client is not connected$"):
        await stream_client.write("status\n")


async def test_write_timeout(transport: AsyncMock, client: Client) -> None:
    """Test the error message of a write timeout and that it closes."""
    mock_writer: AsyncMock = transport.return_value[1]
    mock_writer.drain.side_effect = TimeoutError

    await client.connect()

    with pytest.raises(ConnectError) as err:
        await client.write("status\n")

    assert str(err.value) == "Failed to write: timed out after 10 seconds"
    assert not client.connected
    assert mock_writer.close.call_count == 1


async def test_write_not_utf8(transport: AsyncMock, client: Client) -> None:
    """Test that a command that is not valid UTF-8 does not close the connection."""
    mock_writer: AsyncMock = transport.return_value[1]

    await client.connect()

    with pytest.raises(UnicodeEncodeError):
        await client.write("add /media/\udcff.mp3\n")

    assert client.connected
    assert mock_writer.write.call_count == 0
    assert mock_writer.close.call_count == 0


async def test_write_cancelled(transport: AsyncMock, client: Client) -> None:
    """Test that a cancelled write closes the connection."""
    mock_writer: AsyncMock = transport.return_value[1]
    mock_writer.drain.side_effect = asyncio.CancelledError

    await client.connect()

    with pytest.raises(asyncio.CancelledError):
        await client.write("status\n")

    assert not client.connected
    assert mock_writer.close.call_count == 1


async def test_read_cancelled(transport: AsyncMock, client: Client) -> None:
    """Test that a cancelled read closes the connection."""
    mock_reader: AsyncMock = transport.return_value[0]
    mock_writer: AsyncMock = transport.return_value[1]
    mock_reader.readuntil.side_effect = asyncio.CancelledError

    await client.connect()

    with pytest.raises(asyncio.CancelledError):
        await client.read()

    assert not client.connected
    assert mock_writer.close.call_count == 1


async def test_disconnect_during_command(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test disconnect while a command waits for its response."""
    client = stream_client_logged_in
    fake_server.delays["status"] = 0.2

    task = asyncio.create_task(client.status())
    await fake_server.wait_for(lambda: fake_server.commands == ["status"])
    await client.disconnect()

    with pytest.raises(ConnectReadError):
        await task

    assert not client.connected


async def test_reconnect_during_read(transport: AsyncMock, client: Client) -> None:
    """Test that a read that fails after a reconnect keeps the new connection."""
    old_reader: AsyncMock = transport.return_value[0]
    old_writer: AsyncMock = transport.return_value[1]
    new_reader = AsyncMock(spec=asyncio.StreamReader)
    new_writer = AsyncMock(spec=asyncio.StreamWriter)
    read_started = asyncio.Event()
    fail_read = asyncio.Event()

    async def blocked_readuntil(_separator: bytes) -> bytes:
        read_started.set()
        await fail_read.wait()
        raise asyncio.IncompleteReadError(partial=b"", expected=None)

    old_reader.readuntil.side_effect = blocked_readuntil
    await client.connect()
    read_task = asyncio.create_task(client.read())
    await read_started.wait()

    transport.return_value = (new_reader, new_writer)
    await client.connect()
    fail_read.set()

    with pytest.raises(ConnectReadError):
        await read_task

    assert client.connected
    assert old_writer.close.call_count == 2
    assert new_writer.close.call_count == 0


async def test_concurrent_connect(transport: AsyncMock, client: Client) -> None:
    """Test that concurrent connects close the first connection."""
    first = (
        AsyncMock(spec=asyncio.StreamReader),
        AsyncMock(spec=asyncio.StreamWriter),
    )
    second = (
        AsyncMock(spec=asyncio.StreamReader),
        AsyncMock(spec=asyncio.StreamWriter),
    )
    connections = iter([first, second])
    finish_connect = asyncio.Event()

    async def slow_open_connection(
        **_kwargs: object,
    ) -> tuple[AsyncMock, AsyncMock]:
        await finish_connect.wait()
        return next(connections)

    transport.side_effect = slow_open_connection
    tasks = [asyncio.create_task(client.connect()) for _ in range(2)]
    await asyncio.sleep(0)
    finish_connect.set()
    await asyncio.gather(*tasks)

    assert first[1].close.call_count == 1
    assert second[1].close.call_count == 0
    assert client._writer is second[1]  # noqa: SLF001


async def test_disconnect_during_connect(
    transport: AsyncMock,
    client: Client,
) -> None:
    """Test that a disconnect during a connect waits for the connect."""
    connect_started = asyncio.Event()
    finish_connect = asyncio.Event()
    connection = transport.return_value

    async def slow_open_connection(
        **_kwargs: object,
    ) -> tuple[AsyncMock, AsyncMock]:
        connect_started.set()
        await finish_connect.wait()
        return connection

    transport.side_effect = slow_open_connection
    connect_task = asyncio.create_task(client.connect())
    await connect_started.wait()
    disconnect_task = asyncio.create_task(client.disconnect())
    await asyncio.sleep(0)
    finish_connect.set()
    await connect_task
    await disconnect_task

    assert not client.connected
    assert connection[1].close.call_count == 1


@pytest.mark.parametrize(
    ("side_effect", "message"),
    [
        (TimeoutError, "Failed to connect: timed out after 10 seconds"),
        (
            TimeoutError(errno.ETIMEDOUT, "Connection timed out"),
            "Failed to connect: [Errno 110] Connection timed out",
        ),
    ],
)
async def test_connect_timeout_message(
    transport: AsyncMock,
    client: Client,
    side_effect: BaseException | type[BaseException],
    message: str,
) -> None:
    """Test the messages of a timeout and of an operating system timeout."""
    transport.side_effect = side_effect

    with pytest.raises(ConnectError) as err:
        await client.connect()

    assert str(err.value) == message


async def test_split_response_before_get_title(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
) -> None:
    """Test a cut response that parses, and the rest that comes before get_title.

    The info response ends early after a prompt in a value, and the cut
    response can be parsed. get_title accepts any text, so it would take the
    rest of the info response as its title. The client syncs the stream before
    it sends get_title, because data was received before the command.
    """
    client = stream_client_logged_in
    info = b"+----[ Meta data ]\r\n|\r\n| filename: a\r\n> b.wav\r\n|\r\n"
    end = b"+----[ end of stream info ]\r\n"
    fake_server.responses |= {"info": info + end, "get_title": b"x.wav\r\n"}
    fake_server.splits["info"] = (info.index(b"> ") + 2,)

    assert (await client.info()).data == {"data": {"filename": "a"}}
    # Wait for the rest of the info response.
    await asyncio.sleep(0.1)
    assert (await client.get_title()).title == "x.wav"

    assert client.connected
    assert (await client.volume()).audio_volume == 0
    assert _sync_as_name(fake_server.commands) == [
        "info",
        "sync",
        "get_title",
        "volume",
    ]


async def test_received_before_command_sync_fails(
    fake_server: FakeVLCServer,
    stream_client_logged_in: Client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that the command is not sent if the sync after received data fails."""
    client = stream_client_logged_in
    fake_server.responses["get_title"] = b"a\r\n> b.wav\r\n"
    fake_server.splits["get_title"] = (5,)
    monkeypatch.setattr(secrets, "token_hex", lambda _n: "0" * 16)
    fake_server.close_on.add(f"aiovlc-sync-{'0' * 16}")

    # The title is cut after the prompt, and the rest comes before the next command.
    assert (await client.get_title()).title == "a"
    await asyncio.sleep(0.1)
    with pytest.raises(ConnectReadError) as err:
        await client.volume()

    assert err.value.partial_bytes == b"b.wav\r\n> "
    assert str(err.value) == (
        "Failed to read: the stream could not be put in step again after data "
        "that was received before the command. Partial bytes read: b'b.wav\\r\\n> '"
    )
    assert not client.connected
    assert _sync_as_name(fake_server.commands) == ["get_title", "sync"]


async def test_read_received_error() -> None:
    """Test that a failed read of received data closes the connection."""
    client = Client("test-password")
    reader = asyncio.StreamReader()
    writer = AsyncMock(spec=asyncio.StreamWriter)
    client._reader, client._writer = reader, writer  # noqa: SLF001
    client._set_logged_in(writer)  # noqa: SLF001
    reader.set_exception(ConnectionResetError("Connection reset by peer"))

    with pytest.raises(
        ConnectError,
        match=r"^Failed to read: Connection reset by peer$",
    ):
        await client.volume()

    assert not client.connected
    assert writer.write.call_count == 0
    assert writer.close.call_count == 1


async def test_read_received_eof() -> None:
    """Test that the end of the stream before a command is not received data."""
    client = Client("test-password", timeout=1)
    reader = asyncio.StreamReader()
    writer = AsyncMock(spec=asyncio.StreamWriter)
    client._reader, client._writer = reader, writer  # noqa: SLF001
    client._set_logged_in(writer)  # noqa: SLF001
    reader.feed_eof()

    with pytest.raises(ConnectReadError) as err:
        await client.volume()

    assert err.value.partial_bytes == b""
    assert writer.write.call_args == call(b"volume\n")
    assert not client.connected


async def test_received_before_command_not_in_reader() -> None:
    """Test data that is at the socket, but not yet in the reader, before a command.

    The event loop does not run between the end of the cut response and the
    next command, so the rest of the response is not yet in the reader.
    """
    loop = asyncio.get_running_loop()
    client_sock, server_sock = socket.socketpair()
    server_sock.setblocking(False)  # noqa: FBT003
    reader, writer = await asyncio.open_connection(sock=client_sock)
    client = Client("test-password", timeout=1)
    client._reader, client._writer = reader, writer  # noqa: SLF001
    client._set_logged_in(writer)  # noqa: SLF001
    received_lines: list[str] = []

    async def serve() -> None:
        """Respond to the sync command and to get_title."""
        data = b""
        while chunk := await loop.sock_recv(server_sock, 1024):
            data += chunk
            while b"\n" in data:
                line, data = data.split(b"\n", maxsplit=1)
                name = line.decode()
                received_lines.append(name)
                reply = (
                    b"x.wav\r\n"
                    if name == "get_title"
                    else f"Unknown command `{name}'. Type `help' for help.\r\n".encode()
                )
                await loop.sock_sendall(server_sock, reply + b"> ")

    # The rest of a cut response, sent with no chance for the loop to read it.
    server_sock.send(b"b.wav\r\n> ")
    server = asyncio.create_task(serve())
    try:
        assert (await client.get_title()).title == "x.wav"
    finally:
        await client.disconnect()
        await server
        server_sock.close()

    assert _sync_as_name(received_lines) == ["sync", "get_title"]

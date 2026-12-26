"""Test the client."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, call
from urllib.parse import unquote

import pytest

from aiovlc.client import Client
from aiovlc.exceptions import AuthError, CommandError, ConnectError, ConnectReadError
from aiovlc.model.command import Command, StatusOutput

from .conftest import MEDIA_FILE_SECONDS
from .fake_server import FakeVLCServer
from .real_vlc import RealVLC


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


async def test_client_read_write(transport: AsyncMock, client: Client) -> None:
    """Test the client transport read and write."""
    mock_reader: AsyncMock = transport.return_value[0]
    mock_writer: AsyncMock = transport.return_value[1]
    bytes_messages = [b"\xff\xfb\x01\xff\xfc\x01\r\n", b"test\n"]
    mock_reader.readuntil.side_effect = bytes_messages

    await client.connect()

    assert transport.call_count == 1
    assert transport.call_args == call(host="localhost", port=4212)

    read = await client.read()
    assert read == "test\n"

    message = "stop\n"

    await client.write("stop\n")
    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(message.encode())

    await client.disconnect()

    assert mock_writer.close.call_count == 1
    assert mock_writer.wait_closed.call_count == 1


async def test_client_read_failure(transport: AsyncMock, client: Client) -> None:
    """Test the client transport read failure."""
    mock_reader: AsyncMock = transport.return_value[0]
    mock_writer: AsyncMock = transport.return_value[1]

    await client.connect()

    assert transport.call_count == 1
    assert transport.call_args == call(host="localhost", port=4212)

    mock_reader.readuntil.side_effect = asyncio.LimitOverrunError("Boom", consumed=2)

    with pytest.raises(ConnectReadError) as err:
        await client.read()

    assert str(err.value) == "Failed to read: Boom."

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

    mock_reader.readuntil.side_effect = OSError("Boom")

    with pytest.raises(ConnectError) as connect_error:
        await client.read()

    assert str(connect_error.value) == "Failed to read: Boom"

    await client.disconnect()

    assert mock_writer.close.call_count == 1
    assert mock_writer.wait_closed.call_count == 1


async def test_client_write_failure(transport: AsyncMock, client: Client) -> None:
    """Test the client transport write failure."""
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

    await client.disconnect()

    assert mock_writer.close.call_count == 1
    assert mock_writer.wait_closed.call_count == 1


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

    stream_client.password = "test-password"  # noqa: S105
    output = await stream_client.login()

    assert output.response == "Welcome, Master"
    assert (await stream_client.status()).state == "stopped"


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
    assert (await client.info()).data == {}
    assert (await client.volume()).audio_volume == 0

    assert fake_server.commands == [
        "status",
        "get_length",
        "get_time",
        "info",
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


async def test_unknown_command(stream_client_logged_in: Client) -> None:
    """Test that the client can be used after an unknown command."""
    command = Command[None]()
    command.prefix = "bogus"

    with pytest.raises(CommandError, match="Unknown Command"):
        await command.send(stream_client_logged_in)

    assert (await stream_client_logged_in.status()).state == "stopped"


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
    stream_client_logged_in.timeout = 0.05  # ty: ignore[invalid-assignment]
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


async def test_connect_refused(
    fake_server: FakeVLCServer,
    stream_client: Client,
) -> None:
    """Test connect when no server listens on the port."""
    await fake_server.stop()

    with pytest.raises(ConnectError, match="Failed to connect"):
        await stream_client.connect()


async def _wait_for_state(client: Client, state: str) -> StatusOutput:
    """Poll the status until the player has the state and an input.

    VLC can report the state before the input. Poll for max 5 seconds.
    """
    for _ in range(50):
        status = await client.status()
        if status.state == state and status.input_loc is not None:
            return status
        await asyncio.sleep(0.1)
    pytest.fail(f"The player status is {status}, not {state} with an input")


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

            await client.pause()
            await _wait_for_state(client, "paused")
        finally:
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

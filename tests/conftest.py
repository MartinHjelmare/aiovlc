"""Provide common fixtures."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Generator
from unittest.mock import AsyncMock, patch
import wave

import pytest

from aiovlc.client import Client

from .fake_server import FakeVLCServer
from .real_vlc import RealVLC, run_real_vlc

MEDIA_FILE_SECONDS = 10


@pytest.fixture(name="transport")
def transport_fixture() -> Generator[AsyncMock]:
    """Mock the transport."""
    mock_reader = AsyncMock(spec=asyncio.StreamReader)
    mock_writer = AsyncMock(spec=asyncio.StreamWriter)

    async def read(_n: int = -1) -> bytes:
        """Return the next readuntil value.

        The client reads a command response with read, and the login lines
        with readuntil. The mocked tests set both with readuntil.
        """
        return await mock_reader.readuntil(b"> ")

    mock_reader.read.side_effect = read
    # The mocked reader returns the next response for each read, so the read of
    # the data that was received before a command would take it. That read is
    # tested with the fake server.
    with (
        patch("asyncio.open_connection", autospec=True) as open_connection,
        patch.object(Client, "_read_received", autospec=True, return_value=b""),
    ):
        open_connection.return_value = (mock_reader, mock_writer)
        yield open_connection


@pytest.fixture(name="client")
async def client_fixture(transport: tuple[AsyncMock, AsyncMock]) -> Client:  # noqa: ARG001
    """Mock a client."""
    return Client("test-password")


@pytest.fixture(name="client_connected")
async def client_connected_fixture(client: Client) -> Client:
    """Mock a connected client that can send commands.

    The mocked stream has no login, so the client is set as logged in.
    """
    await client.connect()
    client._set_logged_in(client._writer)  # noqa: SLF001
    return client


@pytest.fixture(name="fake_server")
async def fake_server_fixture() -> AsyncGenerator[FakeVLCServer]:
    """Run a fake VLC telnet server."""
    async with FakeVLCServer("test-password") as server:
        yield server


@pytest.fixture(name="stream_client")
async def stream_client_fixture(fake_server: FakeVLCServer) -> AsyncGenerator[Client]:
    """Return a client for the fake server, that is not connected."""
    client = Client(
        fake_server.password,
        host="127.0.0.1",
        port=fake_server.port,
        timeout=1,
    )
    yield client
    await client.disconnect()


@pytest.fixture(name="stream_client_logged_in")
async def stream_client_logged_in_fixture(stream_client: Client) -> Client:
    """Return a client that is connected and logged in to the fake server."""
    await stream_client.connect()
    await stream_client.login()
    return stream_client


@pytest.fixture(name="real_vlc", scope="session")
def real_vlc_fixture() -> Generator[RealVLC]:
    """Run a real VLC with the telnet interface, shared by all tests."""
    with run_real_vlc() as real_vlc:
        yield real_vlc


@pytest.fixture(name="media_file", scope="session")
def media_file_fixture(real_vlc: RealVLC) -> str:
    """Write a silent WAV file that the real VLC can read, and return its path."""
    path = real_vlc.media_dir / "silence.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(8000)
        wav.writeframes(b"\x00\x00" * 8000 * MEDIA_FILE_SECONDS)
    # VLC can run as another user than the tests.
    path.chmod(0o644)
    return str(path)

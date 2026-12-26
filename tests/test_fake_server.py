"""Test that the fake VLC telnet server responds as a real VLC does."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
import os

import pytest

from .fake_server import (
    ARGUMENT_RESPONSES,
    DEFAULT_RESPONSES,
    GREETING,
    PASSWORD_PROMPT,
    PROMPT,
    WILL_ECHO,
    FakeVLCServer,
)
from .real_vlc import REQUIRE_VLC_ENV, RealVLC, run_real_vlc

READ_TIMEOUT = 5

# Each case is the lines that a client sends after it connects.
# The first lines log in, except in the login case.
CONTRACT_CASES: dict[str, list[str]] = {
    "login": ["wrong", "wrong-again", "{password}"],
    "no_argument": [
        "{password}",
        *sorted(DEFAULT_RESPONSES),
        "unknown",
        "",
    ],
    "argument": [
        "{password}",
        "volume 300",
        "volume +10",
        "volume -10",
        "seek 1",
        "seek +5",
        "seek -5",
        "seek 50%",
        "seek +10%",
        "seek -10%",
        "volup 1",
        "volup 2",
        "volup 3",
        "volup 0",
        "volup 41",
        "volup x",
        "voldown 1",
        "voldown 2",
        "sort id",
        "title 1",
        "chapter 1",
        "rate 2",
        "rate 0.5",
        "hotkey vol-up",
        "hotkey key-vol-down",
        "hotkey foo",
        "random on",
        "random off",
        "repeat on",
        "repeat off",
        "loop on",
        "loop off",
        # Nothing plays, so there is no input or video output and VLC sets no
        # value, except for achan, which has an audio output. The lines up to
        # vdeinterlace_mode only check that the response is empty.
        "atrack 1",
        "vtrack -1",
        "strack 2",
        "achan 1",
        "vratio 16:9",
        "vcrop 4:3",
        "vzoom 0.5",
        "vdeinterlace 1",
        "vdeinterlace_mode yadif",
        # There is no video output, so VLC gives an error.
        "fullscreen on",
        "fullscreen off",
        "unknown x y",
    ],
    "playlist_item": [
        "{password}",
        "add {media}",
        "enqueue {media}",
        "add {media} :start-time=1 :no-video",
        "pause",
        "pause",
        "next",
        "prev",
        "play",
        "seek 5",
        "stop",
        "clear",
    ],
}

RESET_LINES = ["clear", "stop", "normal", "random off", "repeat off", "loop off"]


async def _read_response(
    reader: asyncio.StreamReader,
    terminators: tuple[bytes, ...],
) -> bytes:
    """Read until the data ends with one of the terminators."""
    data = b""
    async with asyncio.timeout(READ_TIMEOUT):
        while not data.endswith(terminators):
            if not (chunk := await reader.read(65536)):
                pytest.fail(f"Connection closed after {data!r}")
            data += chunk
    return data


async def _read_to_end(reader: asyncio.StreamReader) -> bytes:
    """Read until the end of the stream."""
    data = b""
    async with asyncio.timeout(READ_TIMEOUT):
        while chunk := await reader.read(65536):
            data += chunk
    return data


async def _run_session(
    port: int,
    lines: list[str],
    closing_line: str | None = None,
) -> list[tuple[str, bytes]]:
    """Send the lines on a raw stream and return the response to each line.

    The first item is the response to the connection. The response to the
    closing line, if there is one, is read to the end of the stream.
    """
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        responses = [("<connect>", await _read_response(reader, (WILL_ECHO,)))]
        for line in lines:
            writer.write(f"{line}\n".encode())
            await writer.drain()
            responses.append(
                (line, await _read_response(reader, (PROMPT, PASSWORD_PROMPT))),
            )
        if closing_line is not None:
            writer.write(f"{closing_line}\n".encode())
            await writer.drain()
            responses.append((closing_line, await _read_to_end(reader)))
    finally:
        writer.close()
        await writer.wait_closed()
    return responses


async def _run_shutdown_session(port: int, password: str) -> list[tuple[str, bytes]]:
    """Send shutdown and return what a logged in and another connection get.

    The other connection is not logged in.
    """
    other_reader, other_writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        other_connect = await _read_response(other_reader, (WILL_ECHO,))
        responses = await _run_session(port, [password], closing_line="shutdown")
        other_end = await _read_to_end(other_reader)
    finally:
        other_writer.close()
        await other_writer.wait_closed()
    return [
        ("<other connect>", other_connect),
        *responses,
        ("<other shutdown>", other_end),
    ]


async def _assert_refused(port: int) -> None:
    """Assert that the port refuses a connection."""
    with pytest.raises(ConnectionRefusedError):
        await asyncio.open_connection("127.0.0.1", port)


def _check_greeting(connect_response: bytes) -> None:
    """Skip or fail the test if VLC is not the version of the fake server."""
    if not connect_response.startswith(GREETING):
        message = (
            f"The fake server is made for {GREETING!r}, VLC gives {connect_response!r}"
        )
        if os.environ.get(REQUIRE_VLC_ENV):
            pytest.fail(message)
        pytest.skip(message)


@pytest.fixture(name="real_vlc_reset")
async def real_vlc_reset_fixture(real_vlc: RealVLC) -> AsyncGenerator[RealVLC]:
    """Reset the shared real VLC before and after the test."""
    await _run_session(real_vlc.port, [real_vlc.password, *RESET_LINES])
    yield real_vlc
    await _run_session(real_vlc.port, [real_vlc.password, *RESET_LINES])


@pytest.mark.parametrize("case", CONTRACT_CASES)
async def test_fake_server_contract(
    case: str,
    real_vlc_reset: RealVLC,
    media_file: str,
) -> None:
    """Test that the fake server gives the same bytes as a real VLC."""
    lines = [
        line.format(password=real_vlc_reset.password, media=media_file)
        for line in CONTRACT_CASES[case]
    ]

    real = await _run_session(real_vlc_reset.port, lines)
    _check_greeting(real[0][1])
    async with FakeVLCServer(real_vlc_reset.password) as fake_server:
        fake = await _run_session(fake_server.port, lines)

    assert fake == real


async def test_fake_server_contract_logout(real_vlc_reset: RealVLC) -> None:
    """Test that logout gives the same bytes as a real VLC, to the end of the stream."""
    lines = [real_vlc_reset.password]

    real = await _run_session(real_vlc_reset.port, lines, closing_line="logout")
    _check_greeting(real[0][1])
    async with FakeVLCServer(real_vlc_reset.password) as fake_server:
        fake = await _run_session(fake_server.port, lines, closing_line="logout")

    assert fake == real


async def test_fake_server_contract_shutdown() -> None:
    """Test that shutdown gives the same bytes as a real VLC, which then stops.

    The test runs its own VLC, because shutdown stops it.
    """
    with run_real_vlc() as real_vlc:
        real = await _run_shutdown_session(real_vlc.port, real_vlc.password)
        exit_code = await asyncio.to_thread(
            real_vlc.process.wait,
            timeout=READ_TIMEOUT,
        )
        await _assert_refused(real_vlc.port)
    _check_greeting(real[0][1])
    async with FakeVLCServer(real_vlc.password) as fake_server:
        fake = await _run_shutdown_session(fake_server.port, real_vlc.password)
        await _assert_refused(fake_server.port)

    assert exit_code == 0
    assert fake == real


def test_fake_server_contract_covers_responses() -> None:
    """Test that each command of the fake server is in a contract case."""
    names = {
        line.split(" ", maxsplit=1)[0]
        for lines in CONTRACT_CASES.values()
        for line in lines
    }

    assert set(DEFAULT_RESPONSES) <= names


def test_fake_server_contract_covers_argument_responses() -> None:
    """Test that each command line with an argument response is in a contract case."""
    lines = {line for lines in CONTRACT_CASES.values() for line in lines}

    assert set(ARGUMENT_RESPONSES) <= lines

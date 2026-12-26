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
from .real_vlc import REQUIRE_VLC_ENV, RealVLC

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


async def _run_session(port: int, lines: list[str]) -> list[tuple[str, bytes]]:
    """Send the lines on a raw stream and return the response to each line.

    The first item is the response to the connection.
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
    finally:
        writer.close()
        await writer.wait_closed()
    return responses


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
    if not real[0][1].startswith(GREETING):
        message = f"The fake server is made for {GREETING!r}, VLC gives {real[0][1]!r}"
        if os.environ.get(REQUIRE_VLC_ENV):
            pytest.fail(message)
        pytest.skip(message)
    async with FakeVLCServer(real_vlc_reset.password) as fake_server:
        fake = await _run_session(fake_server.port, lines)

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

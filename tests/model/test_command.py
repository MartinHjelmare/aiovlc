"""Test the commands."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from fractions import Fraction
import logging
import re
from typing import Any, Literal
from unittest.mock import AsyncMock, call

import pytest

from aiovlc.client import Client
from aiovlc.exceptions import (
    AuthError,
    CommandError,
    CommandParameterError,
    CommandParseError,
    ConnectError,
    ConnectReadError,
)
from aiovlc.model.command import (
    ListValueChoice,
    NoOutputCommand,
    Password,
    StatsOutput,
    is_error_line,
)


class Bogus(NoOutputCommand):
    """Represent a command that VLC does not know."""

    prefix = "bogus"


class AddWithoutItem(NoOutputCommand):
    """Represent the add command without the playlist item, which VLC refuses."""

    prefix = "add"


async def test_add_command(
    transport: AsyncMock,
    client_connected: Client,
) -> None:
    """Test the add command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await client_connected.add("/media/song.mp3")

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"add /media/song.mp3\n")
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize("line_break", ["\n", "\r", "\r\n"])
async def test_add_command_error(
    transport: AsyncMock,
    client_connected: Client,
    line_break: str,
) -> None:
    """Test the add command refuses line breaks in the playlist item."""
    mock_reader, mock_writer = transport.return_value

    with pytest.raises(CommandParameterError) as err:
        await client_connected.add(f"/media/song.mp3{line_break}stop")

    assert str(err.value) == "Parameter playlist_item must not contain line breaks"
    assert mock_writer.write.call_count == 0
    assert mock_reader.readuntil.call_count == 0


@pytest.mark.parametrize("command", ["add", "enqueue"])
async def test_playlist_item_not_utf8(
    transport: AsyncMock,
    client_connected: Client,
    command: Literal["add", "enqueue"],
) -> None:
    """Test the add and enqueue commands refuse a lone surrogate in the item."""
    mock_reader, mock_writer = transport.return_value

    with pytest.raises(CommandParameterError) as err:
        await getattr(client_connected, command)("/media/\udcff.mp3")

    assert str(err.value) == "Parameter playlist_item must be valid UTF-8 text"
    assert mock_writer.write.call_count == 0
    assert mock_reader.readuntil.call_count == 0
    assert client_connected.connected


@pytest.mark.parametrize("name", ["chapter", "title"])
@pytest.mark.parametrize(
    ("read", "index"),
    [(b"0\r\n> ", 0), (b"2\r\n> ", 2), (b"-1\r\n> ", -1)],
)
async def test_chapter_title_command(
    transport: AsyncMock,
    client_connected: Client,
    name: Literal["chapter", "title"],
    read: bytes,
    index: int,
) -> None:
    """Test the chapter and title commands, which get the index."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = read

    output = await getattr(client_connected, name)()

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(f"{name}\n".encode())
    assert mock_reader.readuntil.call_count == 1
    assert getattr(output, name) == index


@pytest.mark.parametrize("name", ["chapter", "title"])
@pytest.mark.parametrize(
    "read",
    [
        pytest.param(b"> ", id="missing_line"),
        pytest.param(b"\r\n> ", id="empty_line"),
        pytest.param(b"one\r\n> ", id="bad_value"),
        pytest.param(b"1\r\n1\r\n> ", id="extra_line"),
    ],
)
async def test_chapter_title_command_parse_error(
    transport: AsyncMock,
    client_connected: Client,
    name: Literal["chapter", "title"],
    read: bytes,
) -> None:
    """Test the chapter and title commands with output that is not an index."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = read

    with pytest.raises(CommandParseError) as err:
        await getattr(client_connected, name)()

    assert str(err.value) == f"Could not get {name}."
    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(f"{name}\n".encode())
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize("name", ["chapter", "title"])
@pytest.mark.parametrize(
    ("index", "command_index"),
    [(0, "0"), (3, "3"), ("4", "4"), (2**31 - 1, "2147483647")],
)
async def test_set_chapter_title_command(
    transport: AsyncMock,
    client_connected: Client,
    name: Literal["chapter", "title"],
    index: Any,
    command_index: str,
) -> None:
    """Test the set chapter and set title commands."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await getattr(client_connected, f"set_{name}")(index)

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(f"{name} {command_index}\n".encode())
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize("name", ["chapter", "title"])
@pytest.mark.parametrize(
    ("index", "error_message"),
    [
        ("1\nshutdown", "Invalid {name} parameter: '1\\nshutdown'"),
        ("abc", "Invalid {name} parameter: 'abc'"),
        (None, "Invalid {name} parameter: None"),
        (float("inf"), "Invalid {name} parameter: inf"),
        (-1, "Parameter {name} not in range(0, 2147483648)"),
        (2**31, "Parameter {name} not in range(0, 2147483648)"),
        pytest.param(
            10**5000,
            "Parameter {name} not in range(0, 2147483648)",
            id="too_many_digits",
        ),
    ],
)
async def test_set_chapter_title_command_error(
    transport: AsyncMock,
    client_connected: Client,
    name: Literal["chapter", "title"],
    index: Any,
    error_message: str,
) -> None:
    """Test the set chapter and set title command errors."""
    mock_reader, mock_writer = transport.return_value

    with pytest.raises(CommandParameterError) as err:
        await getattr(client_connected, f"set_{name}")(index)

    assert str(err.value) == error_message.format(name=name)
    assert mock_reader.readuntil.call_count == 0
    assert mock_writer.write.call_count == 0


@pytest.mark.parametrize(
    ("method", "command"),
    [
        ("chapter_next", "chapter_n"),
        ("chapter_prev", "chapter_p"),
        ("title_next", "title_n"),
        ("title_prev", "title_p"),
    ],
)
async def test_chapter_title_change_command(
    transport: AsyncMock,
    client_connected: Client,
    method: str,
    command: str,
) -> None:
    """Test the commands that go to the next or previous chapter or title."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await getattr(client_connected, method)()

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(f"{command}\n".encode())
    assert mock_reader.readuntil.call_count == 1


async def test_clear_command(
    transport: AsyncMock,
    client_connected: Client,
) -> None:
    """Test the clear command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await client_connected.clear()

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"clear\n")
    assert mock_reader.readuntil.call_count == 1


async def test_enqueue_command(
    transport: AsyncMock,
    client_connected: Client,
) -> None:
    """Test the enqueue command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await client_connected.enqueue("/media/song.mp3")

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"enqueue /media/song.mp3\n")
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize("line_break", ["\n", "\r", "\r\n"])
async def test_enqueue_command_error(
    transport: AsyncMock,
    client_connected: Client,
    line_break: str,
) -> None:
    """Test the enqueue command refuses line breaks in the playlist item."""
    mock_reader, mock_writer = transport.return_value

    with pytest.raises(CommandParameterError) as err:
        await client_connected.enqueue(f"/media/song.mp3{line_break}stop")

    assert str(err.value) == "Parameter playlist_item must not contain line breaks"
    assert mock_writer.write.call_count == 0
    assert mock_reader.readuntil.call_count == 0


@pytest.mark.parametrize(
    ("options", "command_line"),
    [
        (None, b"add /media/song.mp3\n"),
        ([], b"add /media/song.mp3\n"),
        (["start-time=10"], b"add /media/song.mp3 :start-time=10\n"),
        (
            [":start-time=10", "no-video"],
            b"add /media/song.mp3 :start-time=10 :no-video\n",
        ),
        (("run-time=5",), b"add /media/song.mp3 :run-time=5\n"),
    ],
)
@pytest.mark.parametrize("command", ["add", "enqueue"])
async def test_playlist_item_options(
    transport: AsyncMock,
    client_connected: Client,
    command: Literal["add", "enqueue"],
    options: list[str] | None,
    command_line: bytes,
) -> None:
    """Test the add and enqueue commands with item options."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await getattr(client_connected, command)("/media/song.mp3", options)

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(
        command_line.replace(b"add", command.encode(), 1),
    )
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize(
    ("options", "error_message"),
    [
        ([""], "Invalid option parameter: ''"),
        ([":"], "Invalid option parameter: ':'"),
        (["start-time=10 stop"], "Invalid option parameter: 'start-time=10 stop'"),
        (["start-time=10\nstop"], "Invalid option parameter: 'start-time=10\\nstop'"),
        (["start-time=10\rstop"], "Invalid option parameter: 'start-time=10\\rstop'"),
        (["start-time=10\tstop"], "Invalid option parameter: 'start-time=10\\tstop'"),
        pytest.param(
            ["start-time=\ud800"],
            "Invalid option parameter: 'start-time=\\ud800'",
            id="lone_surrogate",
        ),
        (
            ["no-video", "a b"],
            "Invalid option parameter: 'a b'",
        ),
        (
            "no-video",
            "Parameter options must be a sequence of strings: 'no-video'",
        ),
        (
            b"no-video",
            "Parameter options must be a sequence of strings: b'no-video'",
        ),
        (5, "Parameter options must be a sequence of strings: 5"),
        (
            {"start-time": "10"},
            "Parameter options must be a sequence of strings: {'start-time': '10'}",
        ),
        ([None], "Invalid option parameter: None"),
        ([b"no-video"], "Invalid option parameter: b'no-video'"),
        pytest.param(
            10**5000,
            "Parameter options must be a sequence of strings: <int too large to show>",
            id="too_large",
        ),
        pytest.param(
            [10**5000],
            "Invalid option parameter: <int too large to show>",
            id="too_large_option",
        ),
    ],
)
@pytest.mark.parametrize("command", ["add", "enqueue"])
async def test_playlist_item_options_error(
    transport: AsyncMock,
    client_connected: Client,
    command: Literal["add", "enqueue"],
    options: Any,
    error_message: str,
) -> None:
    """Test the add and enqueue commands refuse invalid item options."""
    mock_reader, mock_writer = transport.return_value

    with pytest.raises(CommandParameterError) as err:
        await getattr(client_connected, command)("/media/song.mp3", options)

    assert str(err.value) == error_message
    assert mock_writer.write.call_count == 0
    assert mock_reader.readuntil.call_count == 0
    assert client_connected.connected


@pytest.mark.parametrize(
    ("read", "length"),
    [(b"372\r\n> ", 372), (b"\r\n> ", 0)],
)
async def test_get_length_command(
    transport: AsyncMock,
    client_connected: Client,
    read: list[bytes],
    length: int,
) -> None:
    """Test the get length command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = read

    output = await client_connected.get_length()

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"get_length\n")
    assert mock_reader.readuntil.call_count == 1
    assert output
    assert output.length == length


@pytest.mark.parametrize(
    ("read", "error", "error_message"),
    [
        (b"> ", CommandParseError, "Could not get length."),
        (
            b"unexpected\r\n> ",
            CommandParseError,
            "Could not get length.",
        ),
    ],
)
async def test_get_length_command_error(
    transport: AsyncMock,
    client_connected: Client,
    read: list[bytes],
    error: type[Exception],
    error_message: str,
) -> None:
    """Test the get length command errors."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = read

    with pytest.raises(error) as err:
        await client_connected.get_length()

    assert str(err.value) == error_message
    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"get_length\n")
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize(
    ("read", "time_result"),
    [(b"8\r\n> ", 8), (b"\r\n> ", 0)],
)
async def test_get_time_command(
    transport: AsyncMock,
    client_connected: Client,
    read: list[bytes],
    time_result: int,
) -> None:
    """Test the get time command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = read

    output = await client_connected.get_time()

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"get_time\n")
    assert mock_reader.readuntil.call_count == 1
    assert output
    assert output.time == time_result


@pytest.mark.parametrize(
    ("read", "error", "error_message"),
    [
        (b"> ", CommandParseError, "Could not get time."),
        (
            b"unexpected\r\n> ",
            CommandParseError,
            "Could not get time.",
        ),
    ],
)
async def test_get_time_command_error(
    transport: AsyncMock,
    client_connected: Client,
    read: list[bytes],
    error: type[Exception],
    error_message: str,
) -> None:
    """Test the get time command errors."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = read

    with pytest.raises(error) as err:
        await client_connected.get_time()

    assert str(err.value) == error_message
    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"get_time\n")
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize(
    ("read", "title"),
    [
        pytest.param(b"\r\n> ", "", id="stopped"),
        pytest.param(b"silence.wav\r\n> ", "silence.wav", id="playing"),
        pytest.param(b"a\nb.wav\r\n> ", "a\nb.wav", id="line_feed"),
        pytest.param(b"first\r\nsecond\r\n> ", "first\nsecond", id="line_break"),
        pytest.param(b"Error in x.wav\r\n> ", "Error in x.wav", id="error_in"),
        pytest.param(
            b"Unknown command `x.wav\r\n> ",
            "Unknown command `x.wav",
            id="unknown_command",
        ),
        pytest.param(
            b"Error in `get_titlex' y\r\n> ",
            "Error in `get_titlex' y",
            id="other_command_name",
        ),
    ],
)
async def test_get_title_command(
    transport: AsyncMock,
    client_connected: Client,
    read: bytes,
    title: str,
) -> None:
    """Test the get title command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = read

    output = await client_connected.get_title()

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"get_title\n")
    assert mock_reader.readuntil.call_count == 1
    assert output.title == title


async def test_get_title_command_error(
    transport: AsyncMock,
    client_connected: Client,
) -> None:
    """Test the get title command error."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    with pytest.raises(CommandParseError) as err:
        await client_connected.get_title()

    assert str(err.value) == "Could not get title."
    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"get_title\n")
    assert mock_reader.readuntil.call_count == 1


class FormatInjectingName(str):
    """Represent a hotkey name that adds a second command when formatted."""

    __slots__ = ()

    def __format__(self, format_spec: str) -> str:
        """Return the name with a second command."""
        return f"{self}\nquit"


class NestedInjectingName(str):
    """Represent a hotkey name whose text is a name that injects when formatted."""

    __slots__ = ()

    def __str__(self) -> str:
        """Return a name that adds a second command when formatted."""
        return FormatInjectingName("vol-up")


class StrInjectingName(str):
    """Represent a hotkey name that adds a second command as text."""

    __slots__ = ()

    def __str__(self) -> str:
        """Return the name with a second command."""
        return "vol-up\nquit"


@pytest.mark.parametrize(
    ("name", "command"),
    [
        ("vol-up", b"hotkey vol-up\n"),
        (FormatInjectingName("vol-up"), b"hotkey vol-up\n"),
        (NestedInjectingName("vol-up"), b"hotkey vol-up\n"),
        (StrInjectingName("vol-up"), b"hotkey vol-up\n"),
        ("key-vol-down", b"hotkey key-vol-down\n"),
    ],
)
async def test_hotkey_command(
    transport: AsyncMock,
    client_connected: Client,
    name: Any,
    command: bytes,
) -> None:
    """Test the hotkey command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    assert await client_connected.hotkey(name) is None

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(command)
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize(
    "read",
    [
        b"Unknown hotkey 'foo'\r\n> ",
        b"Please specify a hotkey (ie key-quit or quit)\r\n> ",
    ],
)
async def test_hotkey_command_error(
    transport: AsyncMock,
    client_connected: Client,
    read: bytes,
) -> None:
    """Test the hotkey command errors from VLC."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = read

    with pytest.raises(CommandError) as err:
        await client_connected.hotkey("foo")

    assert str(err.value) == read.decode().removesuffix("\r\n> ")
    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"hotkey foo\n")
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize(
    ("name", "error_message"),
    [
        ("", "Invalid name parameter: ''"),
        ("vol-up quit", "Invalid name parameter: 'vol-up quit'"),
        ("vol-up\tquit", "Invalid name parameter: 'vol-up\\tquit'"),
        ("vol-up\nquit", "Invalid name parameter: 'vol-up\\nquit'"),
        ("vol-up\r", "Invalid name parameter: 'vol-up\\r'"),
        (" vol-up", "Invalid name parameter: ' vol-up'"),
        ("vol-up\u00a0", "Invalid name parameter: 'vol-up\\xa0'"),
        (None, "Invalid name parameter: None"),
        (1, "Invalid name parameter: 1"),
        ("vol-up\x00quit", "Invalid name parameter: 'vol-up\\x00quit'"),
        ("vol-\u00fcp", "Invalid name parameter: 'vol-\u00fcp'"),
        ("\ud800", "Invalid name parameter: '\\ud800'"),
    ],
)
async def test_hotkey_command_parameter_error(
    transport: AsyncMock,
    client_connected: Client,
    name: Any,
    error_message: str,
) -> None:
    """Test the hotkey command parameter errors."""
    mock_reader, mock_writer = transport.return_value

    with pytest.raises(CommandParameterError) as err:
        await client_connected.hotkey(name)

    assert str(err.value) == error_message
    assert mock_reader.readuntil.call_count == 0
    assert mock_writer.write.call_count == 0


async def test_info_command(
    transport: AsyncMock,
    client_connected: Client,
) -> None:
    """Test the info command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = (
        b"+----[ Meta data ]\r\n"
        b"|\r\n"
        b"| filename: test_song.mp3\r\n"
        b"|\r\n"
        b"+----[ Stream 0 ]\r\n"
        b"|\r\n"
        b"| Channels: Stereo\r\n"
        b"| Codec: MPEG Audio layer 1/2 (mpga)\r\n"
        b"| Bits per sample: 32\r\n"
        b"| Type: Audio\r\n"
        b"| Sample rate: 44100 Hz\r\n"
        b"|\r\n"
        b"+----[ end of stream info ]\r\n"
        b"> "
    )

    output = await client_connected.info()

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"info\n")
    assert mock_reader.readuntil.call_count == 1
    assert output
    assert output.data == {
        0: {
            "Bits per sample": "32",
            "Channels": "Stereo",
            "Codec": "MPEG Audio layer 1/2 (mpga)",
            "Sample rate": "44100 Hz",
            "Type": "Audio",
        },
        "data": {"filename": "test_song.mp3"},
    }


@pytest.mark.parametrize(
    ("read", "data"),
    [
        pytest.param(b"> ", {}, id="no_output"),
        pytest.param(b"\r\n> ", {}, id="empty_line_only"),
        pytest.param(
            b"+----[ Meta data ]\r\n\r\n| filename: test.mp3\r\n\r\n> ",
            {"data": {"filename": "test.mp3"}},
            id="empty_line",
        ),
        pytest.param(
            (
                b"+----[ Meta data ]\r\n"
                b"| no colon\r\n"
                b"|: x\r\n"
                b"|:\r\n"
                b"| filename: test.mp3\r\n"
                b"> "
            ),
            {"data": {"filename": "test.mp3"}},
            id="value_line_without_colon",
        ),
        pytest.param(
            (
                b"+----[ Meta data ]\r\n"
                b"| description: first line\r\n"
                b"+1 for this\r\n"
                b"+----\r\n"
                b"> "
            ),
            {"data": {"description": "first line\n+1 for this\n+----"}},
            id="value_line_break_with_plus",
        ),
        pytest.param(
            (
                b"+----[ Meta data ]\r\n"
                b"| description: para one\r\n"
                b"\r\n"
                b"para two\r\n"
                b"| track_number: 3\r\n"
                b"\r\n"
                b"> "
            ),
            {
                "data": {
                    "description": "para one\n\npara two",
                    "track_number": "3",
                },
            },
            id="value_line_break_with_empty_line",
        ),
        pytest.param(
            b"| filename: test.mp3\r\n+----[ Stream 0 ]\r\n| Type: Audio\r\n> ",
            {"unknown": {"filename": "test.mp3"}, 0: {"Type": "Audio"}},
            id="value_line_before_section",
        ),
        pytest.param(
            (
                b"+----[ Meta data ]\r\n"
                b"| title: a\r\n"
                b"+----[ Chapters ]\r\n"
                b"| name: c\r\n"
                b"> "
            ),
            {"data": {"title": "a"}, "Chapters": {"name": "c"}},
            id="section_name_with_one_word",
        ),
        pytest.param(
            (
                b"+----[ Meta data ]\r\n"
                b"| url: http://x/a\r\n"
                b"+----[ data ]\r\n"
                b"| q: 1\r\n"
                b"> "
            ),
            {"data": {"url": "http://x/a", "q": "1"}},
            id="same_section_name_twice",
        ),
        pytest.param(
            (
                b"+----[ Meta data ]\r\n"
                b"| description: first line\r\n"
                b"second line\r\n"
                b"| title: 2024\r\n"
                b"part two\r\n"
                b"| track_number: 3\r\n"
                b"> "
            ),
            {
                "data": {
                    "description": "first line\nsecond line",
                    "title": "2024\npart two",
                    "track_number": "3",
                },
            },
            id="value_with_line_break",
        ),
        pytest.param(
            (
                b"+----[ Meta data ]\r\n"
                b"| title: 007\r\n"
                b"| album: 0\r\n"
                b"| artist: 1_000\r\n"
                b"| genre: 1e3\r\n"
                b"| track_number: nan\r\n"
                b"| date: infinity\r\n"
                b"| track_total:  12 \r\n"
                b"| rating: 1.5\r\n"
                b"> "
            ),
            {
                "data": {
                    "title": "007",
                    "album": "0",
                    "artist": "1_000",
                    "genre": "1e3",
                    "track_number": "nan",
                    "date": "infinity",
                    "track_total": "12",
                    "rating": "1.5",
                },
            },
            id="number_like_values",
        ),
        pytest.param(
            (
                b"unexpected\r\n"
                b"+----[ Meta data ]\r\n"
                b"|\r\n"
                b"unexpected\r\n"
                b"| filename: test.mp3\r\n"
                b"+----[ end of stream info ]\r\n"
                b"unexpected\r\n"
                b"> "
            ),
            {"data": {"filename": "test.mp3"}},
            id="unexpected_line_without_value_before",
        ),
    ],
)
async def test_info_command_unusual_output(
    transport: AsyncMock,
    client_connected: Client,
    read: bytes,
    data: dict[str | int, dict[str, str]],
) -> None:
    """Test the info command with unusual output."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = read

    output = await client_connected.info()

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"info\n")
    assert mock_reader.readuntil.call_count == 1
    assert output.data == data


@pytest.mark.parametrize(
    ("read", "error_message"),
    [
        (b"+----[\r\n> ", "Unexpected section in info output: +----["),
        (b"unexpected\r\n> ", "Unexpected line in info output: unexpected"),
        (
            b"( audio volume: 256 )\r\n( state playing )\r\n> ",
            "Unexpected line in info output: ( audio volume: 256 )",
        ),
        (b"+----[ ]\r\n> ", "Unexpected section in info output: +----[ ]"),
    ],
)
async def test_info_command_error(
    transport: AsyncMock,
    client_connected: Client,
    read: bytes,
    error_message: str,
) -> None:
    """Test the info command error."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = read

    with pytest.raises(CommandParseError) as err:
        await client_connected.info()

    assert str(err.value) == error_message

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"info\n")
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize(
    ("read", "is_playing"),
    [(b"0\r\n> ", False), (b"1\r\n> ", True)],
)
async def test_is_playing_command(
    transport: AsyncMock,
    client_connected: Client,
    read: bytes,
    *,
    is_playing: bool,
) -> None:
    """Test the is playing command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = read

    output = await client_connected.is_playing()

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"is_playing\n")
    assert mock_reader.readuntil.call_count == 1
    assert output.is_playing is is_playing


@pytest.mark.parametrize(
    "read",
    [
        pytest.param(b"> ", id="missing_line"),
        pytest.param(b"\r\n> ", id="empty_line"),
        pytest.param(b"2\r\n> ", id="bad_value"),
        pytest.param(b"1\r\n1\r\n> ", id="extra_line"),
    ],
)
async def test_is_playing_command_error(
    transport: AsyncMock,
    client_connected: Client,
    read: bytes,
) -> None:
    """Test the is playing command errors."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = read

    with pytest.raises(CommandParseError) as err:
        await client_connected.is_playing()

    assert str(err.value) == "Could not get is playing."
    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"is_playing\n")
    assert mock_reader.readuntil.call_count == 1


async def test_next_command(
    transport: AsyncMock,
    client_connected: Client,
) -> None:
    """Test the next command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await client_connected.next()

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"next\n")
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize(
    ("read", "read_call_count"),
    [([b"Welcome, Master\r\n", b"> "], 4), ([b"Welcome, Master> \r\n"], 3)],
)
async def test_password_command(
    transport: AsyncMock,
    client_connected: Client,
    read: list[bytes],
    read_call_count: int,
) -> None:
    """Test the password command."""
    password = "test-password"  # noqa: S105
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.side_effect = [
        b"VLC media player 3.0.9.2 Vetinari\nPassword: ",
        b"\xff\xfb\x01\xff\xfc\x01\r\n",
        *read,
    ]

    output = await client_connected.login()

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(f"{password}\n".encode())
    assert mock_reader.readuntil.call_count == read_call_count
    assert output
    assert output.response == "Welcome, Master"


@pytest.mark.parametrize(
    ("read", "error", "error_message", "connected"),
    [
        ([b"Wrong password\r\n"], AuthError, "Failed to login to VLC.", True),
        (
            [b"\r\n", b"Wrong password\r\n"],
            AuthError,
            "Failed to login to VLC.",
            True,
        ),
        (
            [b"unexpected reply\r\n"],
            CommandError,
            "Unexpected password response: unexpected reply",
            False,
        ),
        (
            [b"Shutting down.\r\n"],
            ConnectError,
            "VLC is shutting down",
            False,
        ),
    ],
)
async def test_password_command_error(
    transport: AsyncMock,
    client_connected: Client,
    read: list[bytes],
    error: type[Exception],
    error_message: str,
    connected: bool,  # noqa: FBT001
) -> None:
    """Test the password command errors."""
    password = "test-password"  # noqa: S105
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.side_effect = [
        b"VLC media player 3.0.9.2 Vetinari\nPassword: ",
        b"\xff\xfb\x01\xff\xfc\x01\r\n",
        *read,
    ]

    with pytest.raises(error) as err:
        await client_connected.login()

    assert str(err.value) == error_message
    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(f"{password}\n".encode())
    assert client_connected.connected is connected
    assert mock_writer.close.call_count == (0 if connected else 1)


async def test_password_command_connection_closed(
    transport: AsyncMock,
    client_connected: Client,
) -> None:
    """Test that a connection closed after an empty password line raises."""
    mock_reader, _ = transport.return_value
    mock_reader.readuntil.side_effect = [
        b"VLC media player 3.0.9.2 Vetinari\nPassword: ",
        b"\r\n",
        asyncio.IncompleteReadError(partial=b"", expected=None),
    ]

    with pytest.raises(ConnectReadError):
        await client_connected.login()


@pytest.mark.parametrize("empty_lines", [1, 3])
async def test_password_command_empty_lines_in_time_limit(
    transport: AsyncMock,
    client_connected: Client,
    empty_lines: int,
) -> None:
    """Test a login that gets empty lines and the reply in the time limit."""
    client_connected.timeout = 0.5
    mock_reader, _ = transport.return_value
    reads = iter(
        [
            b"VLC media player 3.0.9.2 Vetinari\nPassword: ",
            *[b"\r\n"] * empty_lines,
            b"Welcome, Master\r\n",
            b"> ",
        ],
    )

    async def readuntil(_separator: bytes) -> bytes:
        await asyncio.sleep(0.01)
        return next(reads)

    mock_reader.readuntil.side_effect = readuntil

    output = await client_connected.login()

    assert output.response == "Welcome, Master"
    assert client_connected.logged_in


async def test_password_command_time_limit(
    transport: AsyncMock,
    client_connected: Client,
) -> None:
    """Test that a login that gets empty lines without end times out.

    Each read ends before the read timeout, but the login has one time limit
    for all its steps.
    """
    client_connected.timeout = 0.2
    mock_reader, mock_writer = transport.return_value
    reads = 0

    async def readuntil(_separator: bytes) -> bytes:
        nonlocal reads
        reads += 1
        await asyncio.sleep(0.05)
        if reads == 1:
            return b"VLC media player 3.0.9.2 Vetinari\nPassword: "
        return b"\r\n"

    mock_reader.readuntil.side_effect = readuntil
    loop = asyncio.get_running_loop()
    start = loop.time()

    with pytest.raises(ConnectError) as err:
        await client_connected.login()

    assert loop.time() - start < 1
    assert str(err.value) == "Failed to login: timed out after 0.2 seconds"
    assert isinstance(err.value.__cause__, TimeoutError)
    assert reads > 2
    assert mock_writer.write.call_count == 1
    assert mock_writer.close.called
    assert not client_connected.connected
    assert not client_connected.logged_in
    assert not client_connected.command_lock.locked()
    with pytest.raises(ConnectError, match=r"^Client is not connected$"):
        await client_connected.status()


async def test_password_command_cancelled(
    transport: AsyncMock,
    client_connected: Client,
) -> None:
    """Test that a cancelled login is not turned into a ConnectError."""
    mock_reader, mock_writer = transport.return_value
    read_started = asyncio.Event()

    async def readuntil(_separator: bytes) -> bytes:
        read_started.set()
        await asyncio.sleep(10)
        return b""  # pragma: no cover

    mock_reader.readuntil.side_effect = readuntil
    task = asyncio.create_task(client_connected.login())
    await read_started.wait()
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert mock_writer.close.called
    assert not client_connected.connected
    assert not client_connected.command_lock.locked()


async def test_password_command_logs_in(
    transport: AsyncMock,
    client: Client,
) -> None:
    """Test that a correct login logs in the connection."""
    mock_reader, _ = transport.return_value
    mock_reader.readuntil.side_effect = [
        b"VLC media player 3.0.9.2 Vetinari\nPassword: ",
        b"\xff\xfb\x01\xff\xfc\x01\r\n",
        b"Welcome, Master\r\n",
        b"> ",
    ]
    await client.connect()

    assert not client.logged_in
    await client.login()
    assert client.logged_in


LOGIN_READS = [
    b"VLC media player 3.0.9.2 Vetinari\nPassword: ",
    b"\xff\xfb\x01\xff\xfc\x01\r\n",
    b"Welcome, Master\r\n",
    b"> ",
]


@pytest.mark.parametrize(
    ("replace_on_read", "replace_on_write", "old_write_count"),
    [
        (0, False, 0),
        (None, True, 1),
        (1, False, 1),
        (2, False, 1),
        (3, False, 1),
    ],
    ids=["password prompt", "password", "empty line", "reply", "command prompt"],
)
async def test_password_command_connection_replaced(
    transport: AsyncMock,
    client_connected: Client,
    replace_on_read: int | None,
    replace_on_write: bool,  # noqa: FBT001
    old_write_count: int,
) -> None:
    """Test that a login stops when connect replaces the connection during it."""
    old_reader, old_writer = transport.return_value
    new_reader = AsyncMock(spec=asyncio.StreamReader)
    new_writer = AsyncMock(spec=asyncio.StreamWriter)
    reads = iter(LOGIN_READS)
    read_count = 0

    async def replace_connection() -> None:
        transport.return_value = (new_reader, new_writer)
        await client_connected.connect()

    async def readuntil(_separator: bytes) -> bytes:
        nonlocal read_count
        read = next(reads)
        if read_count == replace_on_read:
            await replace_connection()
        read_count += 1
        return read

    async def drain() -> None:
        if replace_on_write:
            await replace_connection()

    old_reader.readuntil.side_effect = readuntil
    old_writer.drain.side_effect = drain

    with pytest.raises(ConnectError) as err:
        await client_connected.login()

    assert str(err.value) == (
        "Client connection was closed or replaced during the login"
    )
    assert old_writer.write.call_count == old_write_count
    assert old_writer.close.call_count >= 1
    assert new_writer.write.call_count == 0
    assert new_writer.close.call_count == 0
    assert new_reader.readuntil.call_count == 0
    assert new_reader.read.call_count == 0
    assert client_connected.connected
    assert not client_connected.logged_in


async def test_password_command_disconnected(
    transport: AsyncMock,
    client_connected: Client,
) -> None:
    """Test that a login stops when disconnect closes the connection during it."""
    mock_reader, mock_writer = transport.return_value
    reads = iter(LOGIN_READS)

    async def readuntil(_separator: bytes) -> bytes:
        read = next(reads)
        if read.startswith(b"Welcome"):
            await client_connected.disconnect()
        return read

    mock_reader.readuntil.side_effect = readuntil

    with pytest.raises(ConnectError) as err:
        await client_connected.login()

    assert str(err.value) == (
        "Client connection was closed or replaced during the login"
    )
    assert mock_writer.write.call_count == 1
    assert mock_reader.readuntil.call_count == 3
    assert not client_connected.connected
    assert not client_connected.logged_in


def test_password_parse_empty_output() -> None:
    """Test the password command with empty output."""
    with pytest.raises(CommandError, match="Empty password response"):
        Password("test-password").parse_output([""])


@pytest.mark.parametrize("line_break", ["\n", "\r", "\r\n"])
async def test_password_command_line_break(
    transport: AsyncMock,
    line_break: str,
) -> None:
    """Test the password command refuses line breaks in the password."""
    password = f"secret{line_break}stop"
    client = Client(password)
    await client.connect()
    mock_reader, mock_writer = transport.return_value

    with pytest.raises(AuthError) as err:
        await client.login()

    assert str(err.value) == "The password must not contain line breaks."
    assert "secret" not in str(err.value)
    assert mock_writer.write.call_count == 0
    assert mock_reader.readuntil.call_count == 0


async def test_password_command_not_utf8(transport: AsyncMock) -> None:
    """Test the password command refuses a lone surrogate in the password."""
    client = Client("secret\ud800")
    await client.connect()
    mock_reader, mock_writer = transport.return_value

    with pytest.raises(AuthError) as err:
        await client.login()

    assert str(err.value) == "The password must be valid UTF-8 text."
    assert "secret" not in str(err.value)
    assert mock_writer.write.call_count == 0
    assert mock_reader.readuntil.call_count == 0
    assert client.connected


async def test_pause_command(
    transport: AsyncMock,
    client_connected: Client,
) -> None:
    """Test the pause command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await client_connected.pause()

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"pause\n")
    assert mock_reader.readuntil.call_count == 1


async def test_play_command(
    transport: AsyncMock,
    client_connected: Client,
) -> None:
    """Test the play command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await client_connected.play()

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"play\n")
    assert mock_reader.readuntil.call_count == 1


async def test_prev_command(
    transport: AsyncMock,
    client_connected: Client,
) -> None:
    """Test the prev command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await client_connected.prev()

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"prev\n")
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize(
    ("mode", "call_argument"),
    [
        ("on", " on"),
        ("off", " off"),
        (None, ""),
    ],
)
async def test_random_command(
    transport: AsyncMock,
    client_connected: Client,
    mode: Literal["on", "off"] | None,
    call_argument: str,
) -> None:
    """Test the random command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await client_connected.random(mode)

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(f"random{call_argument}\n".encode())
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize(
    ("mode", "error", "error_message"),
    [
        (
            "bad_mode",
            CommandParameterError,
            f"Parameter mode not in {(None, 'on', 'off')}",
        ),
        (
            42,
            CommandParameterError,
            f"Parameter mode not in {(None, 'on', 'off')}",
        ),
    ],
)
async def test_random_command_error(
    transport: AsyncMock,
    client_connected: Client,
    mode: Any,
    error: type[Exception],
    error_message: str,
) -> None:
    """Test the random command errors."""
    mock_reader, mock_writer = transport.return_value

    with pytest.raises(error) as err:
        await client_connected.random(mode)

    assert str(err.value) == error_message
    assert mock_reader.readuntil.call_count == 0
    assert mock_writer.write.call_count == 0


@pytest.mark.parametrize(
    ("mode", "call_argument"),
    [
        ("on", " on"),
        ("off", " off"),
        (None, ""),
    ],
)
async def test_repeat_command(
    transport: AsyncMock,
    client_connected: Client,
    mode: Literal["on", "off"] | None,
    call_argument: str,
) -> None:
    """Test the repeat command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await client_connected.repeat(mode)

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(f"repeat{call_argument}\n".encode())
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize(
    ("mode", "error", "error_message"),
    [
        (
            "bad_mode",
            CommandParameterError,
            f"Parameter mode not in {(None, 'on', 'off')}",
        ),
        (
            42,
            CommandParameterError,
            f"Parameter mode not in {(None, 'on', 'off')}",
        ),
    ],
)
async def test_repeat_command_error(
    transport: AsyncMock,
    client_connected: Client,
    mode: Any,
    error: type[Exception],
    error_message: str,
) -> None:
    """Test the repeat command errors."""
    mock_reader, mock_writer = transport.return_value

    with pytest.raises(error) as err:
        await client_connected.repeat(mode)

    assert str(err.value) == error_message
    assert mock_reader.readuntil.call_count == 0
    assert mock_writer.write.call_count == 0


@pytest.mark.parametrize(
    ("mode", "call_argument"),
    [
        ("on", " on"),
        ("off", " off"),
        (None, ""),
    ],
)
async def test_loop_command(
    transport: AsyncMock,
    client_connected: Client,
    mode: Literal["on", "off"] | None,
    call_argument: str,
) -> None:
    """Test the loop command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await client_connected.loop(mode)

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(f"loop{call_argument}\n".encode())
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize(
    ("mode", "error", "error_message"),
    [
        (
            "bad_mode",
            CommandParameterError,
            f"Parameter mode not in {(None, 'on', 'off')}",
        ),
        (
            42,
            CommandParameterError,
            f"Parameter mode not in {(None, 'on', 'off')}",
        ),
    ],
)
async def test_loop_command_error(
    transport: AsyncMock,
    client_connected: Client,
    mode: Any,
    error: type[Exception],
    error_message: str,
) -> None:
    """Test the loop command errors."""
    mock_reader, mock_writer = transport.return_value

    with pytest.raises(error) as err:
        await client_connected.loop(mode)

    assert str(err.value) == error_message
    assert mock_reader.readuntil.call_count == 0
    assert mock_writer.write.call_count == 0


@pytest.mark.parametrize(
    ("seconds", "command_line"),
    [
        (10, b"seek 10\n"),
        (0, b"seek 0\n"),
        ("7", b"seek 7\n"),
    ],
)
async def test_seek_command(
    transport: AsyncMock,
    client_connected: Client,
    seconds: Any,
    command_line: bytes,
) -> None:
    """Test the seek command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await client_connected.seek(seconds)

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(command_line)
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize(
    ("seconds", "error_message"),
    [
        ("10\nshutdown", "Invalid seconds parameter: '10\\nshutdown'"),
        ("abc", "Invalid seconds parameter: 'abc'"),
        (None, "Invalid seconds parameter: None"),
        (float("inf"), "Invalid seconds parameter: inf"),
        (-1, "Parameter seconds must be 0 or more: -1"),
        (-5, "Parameter seconds must be 0 or more: -5"),
        (-0.5, "Parameter seconds must be 0 or more: -0.5"),
        ("-0.5", "Invalid seconds parameter: '-0.5'"),
        ("-5", "Parameter seconds must be 0 or more: '-5'"),
        (Decimal("-0.5"), "Parameter seconds must be 0 or more: Decimal('-0.5')"),
        (Fraction(-1, 2), "Parameter seconds must be 0 or more: Fraction(-1, 2)"),
        pytest.param(
            Fraction(-1, 10**5000),
            "Parameter seconds must be 0 or more: <Fraction too large to show>",
            id="negative_fraction_too_large",
        ),
        pytest.param(
            10**5000,
            "Invalid seconds parameter: <int too large to show>",
            id="too_large",
        ),
    ],
)
async def test_seek_command_error(
    transport: AsyncMock,
    client_connected: Client,
    seconds: Any,
    error_message: str,
) -> None:
    """Test the seek command errors."""
    mock_reader, mock_writer = transport.return_value

    with pytest.raises(CommandParameterError) as err:
        await client_connected.seek(seconds)

    assert str(err.value) == error_message
    assert mock_reader.readuntil.call_count == 0
    assert mock_writer.write.call_count == 0


@pytest.mark.parametrize(
    ("seconds", "command_line"),
    [
        (15, b"seek +15\n"),
        (-5, b"seek -5\n"),
        (0, b"seek +0\n"),
        (2.9, b"seek +2\n"),
        ("7", b"seek +7\n"),
    ],
)
async def test_seek_relative_command(
    transport: AsyncMock,
    client_connected: Client,
    seconds: Any,
    command_line: bytes,
) -> None:
    """Test the seek command with relative seconds."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await client_connected.seek_relative(seconds)

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(command_line)
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize(
    ("seconds", "error_message"),
    [
        ("10\nshutdown", "Invalid seconds parameter: '10\\nshutdown'"),
        ("abc", "Invalid seconds parameter: 'abc'"),
        (None, "Invalid seconds parameter: None"),
        (float("inf"), "Invalid seconds parameter: inf"),
        (float("nan"), "Invalid seconds parameter: nan"),
        pytest.param(
            10**5000,
            "Invalid seconds parameter: <int too large to show>",
            id="too_large",
        ),
    ],
)
async def test_seek_relative_command_error(
    transport: AsyncMock,
    client_connected: Client,
    seconds: Any,
    error_message: str,
) -> None:
    """Test the seek command with relative seconds refuses invalid values."""
    mock_reader, mock_writer = transport.return_value

    with pytest.raises(CommandParameterError) as err:
        await client_connected.seek_relative(seconds)

    assert str(err.value) == error_message
    assert mock_reader.readuntil.call_count == 0
    assert mock_writer.write.call_count == 0


@pytest.mark.parametrize(
    ("percent", "relative", "command_line"),
    [
        (50, False, b"seek 50%\n"),
        (0, False, b"seek 0%\n"),
        (100, False, b"seek 100%\n"),
        (12.5, False, b"seek 12.5%\n"),
        (33.33333, False, b"seek 33.333%\n"),
        (99.9999, False, b"seek 100%\n"),
        (1e-7, False, b"seek 0%\n"),
        (-0.0, False, b"seek 0%\n"),
        ("25", False, b"seek 25%\n"),
        (10, True, b"seek +10%\n"),
        (-10, True, b"seek -10%\n"),
        (0, True, b"seek +0%\n"),
        (-0.0001, True, b"seek +0%\n"),
        (-12.25, True, b"seek -12.25%\n"),
        (100, True, b"seek +100%\n"),
        (-100, True, b"seek -100%\n"),
    ],
)
async def test_seek_percent_command(
    transport: AsyncMock,
    client_connected: Client,
    percent: Any,
    relative: bool,  # noqa: FBT001
    command_line: bytes,
) -> None:
    """Test the seek command with a position in percent."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await client_connected.seek_percent(percent, relative=relative)

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(command_line)
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize(
    ("percent", "relative", "error_message"),
    [
        ("50\nshutdown", False, "Invalid percent parameter: '50\\nshutdown'"),
        ("50%", False, "Invalid percent parameter: '50%'"),
        ("abc", True, "Invalid percent parameter: 'abc'"),
        (None, False, "Invalid percent parameter: None"),
        (10**400, False, f"Invalid percent parameter: {10**400!r}"),
        pytest.param(
            10**5000,
            False,
            "Invalid percent parameter: <int too large to show>",
            id="too_large",
        ),
        (float("inf"), True, "Parameter percent not in -100 to 100: inf"),
        (float("nan"), False, "Parameter percent not in 0 to 100: nan"),
        (-1, False, "Parameter percent not in 0 to 100: -1"),
        (100.5, False, "Parameter percent not in 0 to 100: 100.5"),
        (-100.5, True, "Parameter percent not in -100 to 100: -100.5"),
        (101, True, "Parameter percent not in -100 to 100: 101"),
    ],
)
async def test_seek_percent_command_error(
    transport: AsyncMock,
    client_connected: Client,
    percent: Any,
    relative: bool,  # noqa: FBT001
    error_message: str,
) -> None:
    """Test the seek command with a position in percent refuses invalid values."""
    mock_reader, mock_writer = transport.return_value

    with pytest.raises(CommandParameterError) as err:
        await client_connected.seek_percent(percent, relative=relative)

    assert str(err.value) == error_message
    assert mock_reader.readuntil.call_count == 0
    assert mock_writer.write.call_count == 0


@pytest.mark.parametrize(
    "command",
    ["faster", "fastforward", "frame", "normal", "rewind", "slower"],
)
async def test_rate_and_frame_commands(
    transport: AsyncMock,
    client_connected: Client,
    command: str,
) -> None:
    """Test the playback rate and frame commands without a parameter."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    assert await getattr(client_connected, command)() is None

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(f"{command}\n".encode())
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize(
    ("rate", "command"),
    [
        (2, b"rate 2\n"),
        (0.5, b"rate 0.5\n"),
        (1.0, b"rate 1\n"),
        (1.25, b"rate 1.25\n"),
        ("1.5", b"rate 1.5\n"),
        (1e-3, b"rate 0.001\n"),
        (1e20, b"rate 100000000000000000000\n"),
    ],
)
async def test_set_rate_command(
    transport: AsyncMock,
    client_connected: Client,
    rate: Any,
    command: bytes,
) -> None:
    """Test the set rate command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await client_connected.set_rate(rate)

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(command)
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize(
    ("rate", "error_message"),
    [
        ("fast", "Invalid rate parameter: 'fast'"),
        ("2\nshutdown", "Invalid rate parameter: '2\\nshutdown'"),
        (None, "Invalid rate parameter: None"),
        (0, "Parameter rate must be a finite number above 0: 0.0"),
        (-1, "Parameter rate must be a finite number above 0: -1.0"),
        (float("inf"), "Parameter rate must be a finite number above 0: inf"),
        (float("nan"), "Parameter rate must be a finite number above 0: nan"),
    ],
)
async def test_set_rate_command_error(
    transport: AsyncMock,
    client_connected: Client,
    rate: Any,
    error_message: str,
) -> None:
    """Test the set rate command errors."""
    mock_reader, mock_writer = transport.return_value

    with pytest.raises(CommandParameterError) as err:
        await client_connected.set_rate(rate)

    assert str(err.value) == error_message
    assert mock_reader.readuntil.call_count == 0
    assert mock_writer.write.call_count == 0


@pytest.mark.parametrize("volume", [0, 300, 500])
async def test_set_volume_command(
    transport: AsyncMock,
    client_connected: Client,
    volume: int,
) -> None:
    """Test the set volume command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await client_connected.set_volume(volume)

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(f"volume {volume}\n".encode())
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize(
    ("volume", "error", "error_message"),
    [
        ("bad_volume", CommandParameterError, "Invalid volume parameter: bad_volume"),
        (None, CommandParameterError, "Invalid volume parameter: None"),
        (float("inf"), CommandParameterError, "Invalid volume parameter: inf"),
        (-1, CommandParameterError, f"Parameter volume not in {range(501)}"),
        (501, CommandParameterError, f"Parameter volume not in {range(501)}"),
    ],
)
async def test_set_volume_command_error(
    transport: AsyncMock,
    client_connected: Client,
    volume: Any,
    error: type[Exception],
    error_message: str,
) -> None:
    """Test the set volume command errors."""
    mock_reader, mock_writer = transport.return_value

    with pytest.raises(error) as err:
        await client_connected.set_volume(volume)

    assert str(err.value) == error_message
    assert mock_reader.readuntil.call_count == 0
    assert mock_writer.write.call_count == 0


STATS_OUTPUT = (
    b"+----[ begin of statistical info\r\n"
    b"+-[Incoming]\r\n"
    b"| input bytes read :      228 KiB\r\n"
    b"| input bitrate    :      174 kb/s\r\n"
    b"| demux bytes read :      191 KiB\r\n"
    b"| demux bitrate    :      188 kb/s\r\n"
    b"| demux corrupted  :        0\r\n"
    b"| discontinuities  :        0\r\n"
    b"|\r\n"
    b"+-[Video Decoding]\r\n"
    b"| video decoded    :      190\r\n"
    b"| frames displayed :      164\r\n"
    b"| frames lost      :        0\r\n"
    b"|\r\n"
    b"+-[Audio Decoding]\r\n"
    b"| audio decoded    :      815\r\n"
    b"| buffers played   :      407\r\n"
    b"| buffers lost     :        0\r\n"
    b"+----[ end of statistical info ]\r\n"
)
STATS_RESULT = StatsOutput(
    input_bytes_read=228,
    input_bitrate=174,
    demux_bytes_read=191,
    demux_bitrate=188,
    demux_corrupted=0,
    discontinuities=0,
    video_decoded=190,
    frames_displayed=164,
    frames_lost=0,
    audio_decoded=815,
    buffers_played=407,
    buffers_lost=0,
)


@pytest.mark.parametrize(
    ("read", "stats_result"),
    [
        pytest.param(b"> ", None, id="stopped"),
        pytest.param(STATS_OUTPUT + b"> ", STATS_RESULT, id="playing"),
        pytest.param(
            # VLC 4 adds a line.
            STATS_OUTPUT.replace(
                b"| frames lost ",
                b"| frames late      :        3\r\n| frames lost ",
            )
            + b"> ",
            STATS_RESULT,
            id="unknown_line",
        ),
        pytest.param(
            b"".join(reversed(STATS_OUTPUT.splitlines(keepends=True))) + b"> ",
            STATS_RESULT,
            id="other_order",
        ),
    ],
)
async def test_stats_command(
    transport: AsyncMock,
    client_connected: Client,
    read: bytes,
    stats_result: StatsOutput | None,
) -> None:
    """Test the stats command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = read

    output = await client_connected.stats()

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"stats\n")
    assert mock_reader.readuntil.call_count == 1
    assert output == stats_result


@pytest.mark.parametrize(
    ("read", "error_message"),
    [
        pytest.param(
            STATS_OUTPUT.replace(b"| buffers lost     :        0\r\n", b"") + b"> ",
            "Could not get stats: missing buffers_lost.",
            id="missing_field",
        ),
        pytest.param(
            STATS_OUTPUT.replace(b"      815", b"      bad") + b"> ",
            "Could not get stats: invalid value for audio_decoded: bad",
            id="bad_number",
        ),
        pytest.param(
            STATS_OUTPUT.replace(b"      815", b"") + b"> ",
            "Could not get stats: invalid value for audio_decoded: ",
            id="missing_number",
        ),
        pytest.param(
            b"unexpected\r\n> ",
            "Could not get stats: missing input_bytes_read.",
            id="unexpected_output",
        ),
    ],
)
async def test_stats_command_error(
    transport: AsyncMock,
    client_connected: Client,
    read: bytes,
    error_message: str,
) -> None:
    """Test the stats command errors."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = read

    with pytest.raises(CommandParseError) as err:
        await client_connected.stats()

    assert str(err.value) == error_message
    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"stats\n")
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize(
    "key",
    ["id", "title", "artist", "genre", "random", "duration", "album"],
)
async def test_sort_command(
    transport: AsyncMock,
    client_connected: Client,
    key: Literal["id", "title", "artist", "genre", "random", "duration", "album"],
) -> None:
    """Test the sort command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await client_connected.sort(key)

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(f"sort {key}\n".encode())
    assert mock_reader.readuntil.call_count == 1


class InjectingKey(str):
    """Represent a key that is equal to a valid key, with other text."""

    __slots__ = ()

    def __str__(self) -> str:
        """Return the key with a second command."""
        return "title\nplay"

    def __format__(self, format_spec: str) -> str:
        """Return the key with a second command."""
        return str(self)


async def test_sort_command_str_subclass(
    transport: AsyncMock,
    client_connected: Client,
) -> None:
    """Test that the sort command sends the valid key, not a str subclass text."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    key: Any = InjectingKey("title")

    await client_connected.sort(key)

    assert mock_writer.write.call_args == call(b"sort title\n")


@pytest.mark.parametrize("key", ["bogus", "TITLE", None, "title\nplay", "title extra"])
async def test_sort_command_error(
    transport: AsyncMock,
    client_connected: Client,
    key: Any,
) -> None:
    """Test the sort command errors."""
    mock_reader, mock_writer = transport.return_value

    with pytest.raises(CommandParameterError) as err:
        await client_connected.sort(key)

    assert str(err.value) == (
        "Parameter key not in "
        "('id', 'title', 'artist', 'genre', 'random', 'duration', 'album')"
    )
    assert mock_reader.readuntil.call_count == 0
    assert mock_writer.write.call_count == 0


@pytest.mark.parametrize(
    ("read", "audio_volume", "state", "input_loc"),
    [
        (b"( audio volume: 0 )\r\n( state stopped )\r\n> ", 0, "stopped", None),
        (b"( audio volume: 0.0 )\r\n( state stopped )\r\n> ", 0, "stopped", None),
        (b"( audio volume: 0,0 )\r\n( state stopped )\r\n> ", 0, "stopped", None),
        (
            (
                b"( new input: file:///path/to/music.mp3 )\r\n"
                b"( audio volume: 128.0 )\r\n( state paused )\r\n> "
            ),
            128,
            "paused",
            "file:///path/to/music.mp3",
        ),
        (
            (
                b"( new input: file:///home/felix/Musik/Madonna - Jump.ogg )\r\n"
                b"( audio volume: 256.0 )\r\n( state playing )\r\n> "
            ),
            256,
            "playing",
            "file:///home/felix/Musik/Madonna%20-%20Jump.ogg",
        ),
        pytest.param(
            b"( new input:  )\r\n( audio volume: 0 )\r\n( state stopped )\r\n> ",
            0,
            "stopped",
            "",
            id="empty_input",
        ),
        pytest.param(
            (
                b"( new input: file:///music/a ) b.ogg )\r\n"
                b"( audio volume: 256 )\r\n( state playing )\r\n> "
            ),
            256,
            "playing",
            "file:///music/a%20)%20b.ogg",
            id="suffix_in_input",
        ),
        pytest.param(
            (
                b"( new input: file:///music/line\r\nbreak.ogg )\r\n"
                b"( audio volume: 256 )\r\n( state playing )\r\n> "
            ),
            256,
            "playing",
            "file:///music/line\r\nbreak.ogg",
            id="line_break_in_input",
        ),
        pytest.param(
            (
                b"( new input: file:///music/a\r\n\r\n> b c\r\n"
                b"( audio volume: 1 )\r\n( state paused ).ogg )\r\n"
                b"( audio volume: 256 )\r\n( state playing )\r\n> "
            ),
            256,
            "playing",
            (
                "file:///music/a\r\n\r\n>%20b%20c\r\n"
                "(%20audio%20volume:%201%20)\r\n(%20state%20paused%20).ogg"
            ),
            id="status_lines_in_input",
        ),
    ],
)
async def test_status_command(
    transport: AsyncMock,
    client_connected: Client,
    read: list[bytes],
    audio_volume: int,
    state: str,
    input_loc: str | None,
) -> None:
    """Test the status command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = read

    output = await client_connected.status()

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"status\n")
    assert mock_reader.readuntil.call_count == 1
    assert output
    assert output.audio_volume == audio_volume
    assert output.state == state
    assert output.input_loc == input_loc


@pytest.mark.parametrize(
    "read",
    [
        pytest.param(
            b"( audio volume: inf )\r\n( state stopped )\r\n> ",
            id="infinite_volume",
        ),
        pytest.param(
            b"( audio volume: bad )\r\n( state stopped )\r\n> ",
            id="bad_volume",
        ),
        pytest.param(b"( audio volume: 0 )\r\n( state\r\n> ", id="short_state"),
        pytest.param(b"( audio )\r\n( state stopped )\r\n> ", id="short_volume"),
        pytest.param(b"( state stopped )\r\n> ", id="missing_line"),
        pytest.param(
            b"other\r\n( audio volume: 0 )\r\n( state stopped )\r\n> ",
            id="input_without_prefix",
        ),
        pytest.param(
            (
                b"( new input: file:///a.ogg\r\n"
                b"( audio volume: 0 )\r\n( state stopped )\r\n> "
            ),
            id="input_without_suffix",
        ),
    ],
)
async def test_status_command_error(
    transport: AsyncMock,
    client_connected: Client,
    read: bytes,
) -> None:
    """Test the status command errors."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = read

    with pytest.raises(CommandParseError) as err:
        await client_connected.status()

    assert str(err.value) == "Could not get status."
    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"status\n")
    assert mock_reader.readuntil.call_count == 1


async def test_stop_command(
    transport: AsyncMock,
    client_connected: Client,
) -> None:
    """Test the stop command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await client_connected.stop()

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"stop\n")
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize(
    ("read", "audio_volume"),
    [
        (b"0\r\n> ", 0),
        (b"0.0\r\n> ", 0),
        (b"0,0\r\n> ", 0),
        (b"128.0\r\n> ", 128),
    ],
)
async def test_volume_command(
    transport: AsyncMock,
    client_connected: Client,
    read: list[bytes],
    audio_volume: int,
) -> None:
    """Test the volume command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = read

    output = await client_connected.volume()

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"volume\n")
    assert mock_reader.readuntil.call_count == 1
    assert output
    assert output.audio_volume == audio_volume


@pytest.mark.parametrize(
    "read",
    [
        pytest.param(b"> ", id="missing_line"),
        pytest.param(b"bad\r\n> ", id="bad_volume"),
        pytest.param(b"inf\r\n> ", id="infinite_volume"),
    ],
)
async def test_volume_command_error(
    transport: AsyncMock,
    client_connected: Client,
    read: bytes,
) -> None:
    """Test the volume command errors."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = read

    with pytest.raises(CommandParseError) as err:
        await client_connected.volume()

    assert str(err.value) == "Could not get volume."
    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"volume\n")
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize(
    ("delta", "command_line"),
    [
        (10, b"volume +10\n"),
        (-10, b"volume -10\n"),
        (0, b"volume +0\n"),
        ("25", b"volume +25\n"),
    ],
)
async def test_change_volume_command(
    transport: AsyncMock,
    client_connected: Client,
    delta: Any,
    command_line: bytes,
) -> None:
    """Test the volume command with a relative change."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await client_connected.change_volume(delta)

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(command_line)
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize(
    ("delta", "error_message"),
    [
        ("10\nshutdown", "Invalid delta parameter: '10\\nshutdown'"),
        ("abc", "Invalid delta parameter: 'abc'"),
        (None, "Invalid delta parameter: None"),
        (float("inf"), "Invalid delta parameter: inf"),
        pytest.param(
            10**5000,
            "Invalid delta parameter: <int too large to show>",
            id="too_large",
        ),
    ],
)
async def test_change_volume_command_error(
    transport: AsyncMock,
    client_connected: Client,
    delta: Any,
    error_message: str,
) -> None:
    """Test the volume command with a relative change refuses invalid values."""
    mock_reader, mock_writer = transport.return_value

    with pytest.raises(CommandParameterError) as err:
        await client_connected.change_volume(delta)

    assert str(err.value) == error_message
    assert mock_reader.readuntil.call_count == 0
    assert mock_writer.write.call_count == 0


@pytest.mark.parametrize(
    ("steps", "command_line", "read", "audio_volume"),
    [
        (None, b"1\n", b"( audio volume: 13 )\r\n> ", 13),
        (2, b"2\n", b"( audio volume: 26 )\r\n> ", 26),
        ("3", b"3\n", b"( audio volume: 38.4 )\r\n> ", 38),
        (1, b"1\n", b"( audio volume: 0,0 )\r\n> ", 0),
    ],
)
@pytest.mark.parametrize("command", ["volup", "voldown"])
async def test_volume_step_command(
    transport: AsyncMock,
    client_connected: Client,
    command: Literal["volup", "voldown"],
    steps: Any,
    command_line: bytes,
    read: bytes,
    audio_volume: int,
) -> None:
    """Test the volup and voldown commands."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = read
    method = getattr(client_connected, command)

    output = await (method() if steps is None else method(steps))

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(command.encode() + b" " + command_line)
    assert mock_reader.readuntil.call_count == 1
    assert output.audio_volume == audio_volume


@pytest.mark.parametrize(
    ("steps", "error_message"),
    [
        ("1\nshutdown", "Invalid steps parameter: '1\\nshutdown'"),
        ("x", "Invalid steps parameter: 'x'"),
        (None, "Invalid steps parameter: None"),
        (float("inf"), "Invalid steps parameter: inf"),
        (0, "Parameter steps must be 1 or more: 0"),
        (-1, "Parameter steps must be 1 or more: -1"),
        (0.5, "Parameter steps must be 1 or more: 0.5"),
        pytest.param(
            10**5000,
            "Invalid steps parameter: <int too large to show>",
            id="too_large",
        ),
    ],
)
@pytest.mark.parametrize("command", ["volup", "voldown"])
async def test_volume_step_command_error(
    transport: AsyncMock,
    client_connected: Client,
    command: Literal["volup", "voldown"],
    steps: Any,
    error_message: str,
) -> None:
    """Test the volup and voldown commands refuse invalid values."""
    mock_reader, mock_writer = transport.return_value

    with pytest.raises(CommandParameterError) as err:
        await getattr(client_connected, command)(steps)

    assert str(err.value) == error_message
    assert mock_reader.readuntil.call_count == 0
    assert mock_writer.write.call_count == 0


@pytest.mark.parametrize(
    "read",
    [
        pytest.param(b"> ", id="missing_line"),
        pytest.param(b"13\r\n> ", id="volume_only"),
        pytest.param(b"( audio volume: bad )\r\n> ", id="bad_volume"),
        pytest.param(b"( audio volume: inf )\r\n> ", id="infinite_volume"),
        pytest.param(b"( audio volume: )\r\n> ", id="short_line"),
    ],
)
@pytest.mark.parametrize("command", ["volup", "voldown"])
async def test_volume_step_command_parse_error(
    transport: AsyncMock,
    client_connected: Client,
    command: Literal["volup", "voldown"],
    read: bytes,
) -> None:
    """Test the volup and voldown commands with output that can not be parsed."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = read

    with pytest.raises(CommandParseError) as err:
        await getattr(client_connected, command)()

    assert str(err.value) == "Could not get volume."
    assert mock_writer.write.call_count == 1
    assert mock_reader.readuntil.call_count == 1


LIST_VALUE_COMMANDS = [
    "atrack",
    "vtrack",
    "strack",
    "achan",
    "vratio",
    "vcrop",
    "vzoom",
    "vdeinterlace",
    "vdeinterlace_mode",
]


@pytest.mark.parametrize(
    ("read", "choices"),
    [
        pytest.param(b"> ", [], id="empty"),
        pytest.param(
            b"+----[ stereo-mode ]\r\n+----[ end of stereo-mode ]\r\n> ",
            [],
            id="no_choices",
        ),
        pytest.param(
            b"+----[ audio-es ]\r\n"
            b"| -1 - Disable\r\n"
            b"| 1 - Track 1 - [English] *\r\n"
            b"| 2 - Track 2 - [Swedish]\r\n"
            b"+----[ end of audio-es ]\r\n> ",
            [
                ListValueChoice(value="-1", label="Disable", current=False),
                ListValueChoice(value="1", label="Track 1 - [English]", current=True),
                ListValueChoice(value="2", label="Track 2 - [Swedish]", current=False),
            ],
            id="tracks",
        ),
        pytest.param(
            b"+----[ aspect-ratio ]\r\n"
            b"|  - Default *\r\n"
            b"| 16:9 - 16:9\r\n"
            b"| 4:3 - 4:3\r\n"
            b"+----[ end of aspect-ratio ]\r\n> ",
            [
                ListValueChoice(value="", label="Default", current=True),
                ListValueChoice(value="16:9", label="16:9", current=False),
                ListValueChoice(value="4:3", label="4:3", current=False),
            ],
            id="empty_value",
        ),
        pytest.param(
            b"+----[ zoom ]\r\n| 1 -  *\r\n\r\n+----[ end of zoom ]\r\n> ",
            [ListValueChoice(value="1", label="", current=True)],
            id="empty_label_and_empty_line",
        ),
    ],
)
@pytest.mark.parametrize("command", LIST_VALUE_COMMANDS)
async def test_list_value_command(
    transport: AsyncMock,
    client_connected: Client,
    command: str,
    read: bytes,
    choices: list[ListValueChoice],
) -> None:
    """Test the list value commands."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = read

    output = await getattr(client_connected, command)()

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(f"{command}\n".encode())
    assert mock_reader.readuntil.call_count == 1
    assert output.choices == choices


@pytest.mark.parametrize(
    ("read", "line"),
    [
        pytest.param(b"16:9 - 16:9\r\n> ", "16:9 - 16:9", id="no_prefix"),
        pytest.param(b"| Disable\r\n> ", "| Disable", id="no_separator"),
        pytest.param(b"|\r\n> ", "|", id="empty_value_line"),
    ],
)
@pytest.mark.parametrize("command", LIST_VALUE_COMMANDS)
async def test_list_value_command_parse_error(
    transport: AsyncMock,
    client_connected: Client,
    command: str,
    read: bytes,
    line: str,
) -> None:
    """Test the list value commands with a line that can not be parsed."""
    mock_reader, _ = transport.return_value
    mock_reader.readuntil.return_value = read

    with pytest.raises(CommandParseError) as err:
        await getattr(client_connected, command)()

    assert str(err.value) == f"Unexpected line in list value output: {line}"


@pytest.mark.parametrize(
    ("method", "value", "command_line"),
    [
        ("set_atrack", 2, b"atrack 2\n"),
        ("set_atrack", -1, b"atrack -1\n"),
        ("set_atrack", "3", b"atrack 3\n"),
        ("set_vtrack", 0, b"vtrack 0\n"),
        ("set_strack", -1, b"strack -1\n"),
        ("set_achan", 1, b"achan 1\n"),
        ("set_vdeinterlace", -1, b"vdeinterlace -1\n"),
        ("set_vratio", "16:9", b"vratio 16:9\n"),
        ("set_vcrop", "185:100", b"vcrop 185:100\n"),
        ("set_vdeinterlace_mode", "yadif2x", b"vdeinterlace_mode yadif2x\n"),
        ("set_vzoom", 0.25, b"vzoom 0.25\n"),
        ("set_vzoom", 2, b"vzoom 2\n"),
        ("set_vzoom", 2.0, b"vzoom 2\n"),
        ("set_vzoom", "1.5", b"vzoom 1.5\n"),
        ("set_vzoom", 1e-5, b"vzoom 0.00001\n"),
        ("set_vzoom", 1e16, b"vzoom 10000000000000000\n"),
    ],
)
async def test_set_list_value_command(
    transport: AsyncMock,
    client_connected: Client,
    method: str,
    value: Any,
    command_line: bytes,
) -> None:
    """Test the commands that set a list value."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await getattr(client_connected, method)(value)

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(command_line)
    assert mock_reader.readuntil.call_count == 1


async def test_set_list_value_command_str_subclass(
    transport: AsyncMock,
    client_connected: Client,
) -> None:
    """Test that a text value is sent as a str, not as a str subclass."""

    class Ratio(str):
        __slots__ = ()

        def __str__(self) -> str:
            return "16:9\nshutdown"

    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await client_connected.set_vratio(Ratio("4:3"))

    assert mock_writer.write.call_args == call(b"vratio 4:3\n")


async def test_set_list_value_command_str_subclass_encode(
    transport: AsyncMock,
    client_connected: Client,
) -> None:
    """Test that a str subclass can not override the UTF-8 check of a value."""

    class Ratio(str):
        __slots__ = ()

        def encode(self, *_args: object, **_kwargs: object) -> bytes:
            return b"16:9"

    mock_reader, mock_writer = transport.return_value

    with pytest.raises(CommandParameterError) as err:
        await client_connected.set_vratio(Ratio("16:9\ud800"))

    assert str(err.value) == "Invalid ratio parameter: '16:9\\ud800'"
    assert mock_writer.write.call_count == 0
    assert mock_reader.readuntil.call_count == 0
    assert client_connected.connected


@pytest.mark.parametrize(
    ("method", "value", "error_message"),
    [
        ("set_atrack", "1\nshutdown", "Invalid track_id parameter: '1\\nshutdown'"),
        ("set_atrack", "x", "Invalid track_id parameter: 'x'"),
        ("set_vtrack", None, "Invalid track_id parameter: None"),
        ("set_strack", float("nan"), "Invalid track_id parameter: nan"),
        ("set_achan", "", "Invalid mode parameter: ''"),
        pytest.param(
            "set_vdeinterlace",
            10**5000,
            "Invalid mode parameter: <int too large to show>",
            id="too_large",
        ),
        ("set_vratio", "", "Invalid ratio parameter: ''"),
        ("set_vratio", "16:9\nshutdown", "Invalid ratio parameter: '16:9\\nshutdown'"),
        ("set_vratio", "16:9\rshutdown", "Invalid ratio parameter: '16:9\\rshutdown'"),
        ("set_vcrop", "4:3 x", "Invalid crop parameter: '4:3 x'"),
        ("set_vcrop", "4:3\t", "Invalid crop parameter: '4:3\\t'"),
        ("set_vcrop", 4, "Invalid crop parameter: 4"),
        pytest.param(
            "set_vratio",
            "16:9\ud800",
            "Invalid ratio parameter: '16:9\\ud800'",
            id="ratio_lone_surrogate",
        ),
        pytest.param(
            "set_vcrop",
            "\udcff",
            "Invalid crop parameter: '\\udcff'",
            id="crop_lone_surrogate",
        ),
        pytest.param(
            "set_vdeinterlace_mode",
            "blend\ud800",
            "Invalid mode parameter: 'blend\\ud800'",
            id="mode_lone_surrogate",
        ),
        ("set_vdeinterlace_mode", None, "Invalid mode parameter: None"),
        ("set_vzoom", "x", "Invalid zoom parameter: 'x'"),
        ("set_vzoom", None, "Invalid zoom parameter: None"),
        pytest.param(
            "set_vzoom",
            10**5000,
            "Invalid zoom parameter: <int too large to show>",
            id="zoom_too_large",
        ),
        (
            "set_vzoom",
            0,
            "Parameter zoom must be a finite number more than 0: 0",
        ),
        (
            "set_vzoom",
            -1.5,
            "Parameter zoom must be a finite number more than 0: -1.5",
        ),
        (
            "set_vzoom",
            float("inf"),
            "Parameter zoom must be a finite number more than 0: inf",
        ),
        (
            "set_vzoom",
            "nan",
            "Parameter zoom must be a finite number more than 0: 'nan'",
        ),
    ],
)
async def test_set_list_value_command_error(
    transport: AsyncMock,
    client_connected: Client,
    method: str,
    value: Any,
    error_message: str,
) -> None:
    """Test the commands that set a list value refuse invalid values."""
    mock_reader, mock_writer = transport.return_value

    with pytest.raises(CommandParameterError) as err:
        await getattr(client_connected, method)(value)

    assert str(err.value) == error_message
    assert mock_reader.readuntil.call_count == 0
    assert mock_writer.write.call_count == 0
    assert client_connected.connected


@pytest.mark.parametrize(
    ("mode", "command_line"),
    [(None, b"fullscreen\n"), ("on", b"fullscreen on\n"), ("off", b"fullscreen off\n")],
)
async def test_fullscreen_command(
    transport: AsyncMock,
    client_connected: Client,
    mode: Literal["on", "off"] | None,
    command_line: bytes,
) -> None:
    """Test the fullscreen command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await client_connected.fullscreen(mode)

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(command_line)
    assert mock_reader.readuntil.call_count == 1


@pytest.mark.parametrize("mode", ["bogus", "on\nshutdown", ""])
async def test_fullscreen_command_error(
    transport: AsyncMock,
    client_connected: Client,
    mode: Any,
) -> None:
    """Test the fullscreen command refuses invalid modes."""
    mock_reader, mock_writer = transport.return_value

    with pytest.raises(CommandParameterError):
        await client_connected.fullscreen(mode)

    assert mock_reader.readuntil.call_count == 0
    assert mock_writer.write.call_count == 0


async def test_fullscreen_command_no_video_output(
    stream_client_logged_in: Client,
) -> None:
    """Test that the fullscreen command raises CommandError without video output."""
    with pytest.raises(CommandError, match=r"^Error in `fullscreen' "):
        await stream_client_logged_in.fullscreen()
    with pytest.raises(CommandError, match=r"^Error in `fullscreen on' "):
        await stream_client_logged_in.fullscreen("on")

    assert (await stream_client_logged_in.status()).state == "stopped"


async def test_snapshot_command(
    transport: AsyncMock,
    client_connected: Client,
) -> None:
    """Test the snapshot command."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"> "

    await client_connected.snapshot()

    assert mock_writer.write.call_count == 1
    assert mock_writer.write.call_args == call(b"snapshot\n")
    assert mock_reader.readuntil.call_count == 1


async def test_failed_command(stream_client_logged_in: Client) -> None:
    """Test that the client can be used after a command that fails in VLC."""
    command = AddWithoutItem()

    with pytest.raises(CommandError) as err:
        await command.send(stream_client_logged_in)

    assert str(err.value) == (
        "Error in `add' lua/intf/cli.lua:185: bad argument #1 to 'gmatch' "
        "(string expected, got nil)"
    )
    assert (await stream_client_logged_in.status()).state == "stopped"


class VolumeUpText(NoOutputCommand):
    """Represent the volup command with a text argument."""

    prefix = "volup x"


async def test_failed_command_with_argument(
    stream_client_logged_in: Client,
) -> None:
    """Test that an error line with the command line and argument raises."""
    with pytest.raises(CommandError) as err:
        await VolumeUpText().send(stream_client_logged_in)

    assert str(err.value).startswith("Error in `volup x' lua/intf/cli.lua:442:")
    assert (await stream_client_logged_in.status()).state == "stopped"


@pytest.mark.parametrize(
    "read",
    [
        pytest.param(b"Error in `get_title' x\r\n> ", id="error_in"),
        pytest.param(b"Error in `get_title x' x\r\n> ", id="error_in_argument"),
        pytest.param(b"Unknown command `get_title'. x\r\n> ", id="unknown_command"),
    ],
)
async def test_get_title_error_line(
    transport: AsyncMock,
    client_connected: Client,
    read: bytes,
) -> None:
    """Test the limit: a title that is an error line of get_title raises."""
    mock_reader, _ = transport.return_value
    mock_reader.readuntil.return_value = read

    with pytest.raises(CommandError) as err:
        await client_connected.get_title()

    assert str(err.value) == read.decode().removesuffix("\r\n> ")


@pytest.mark.parametrize(
    ("line", "command_line", "expected"),
    [
        ("Error in `add' lua/intf/cli.lua:185: x", "add\n", True),
        ("Error in `volume abc' lua/modules/common.lua:207: x", "volume abc\n", True),
        ("Unknown command `nope'. Type `help' for help.", "nope arg\n", True),
        ("Error in `add' x", "volume\n", False),
        ("Error in `addx' x", "add\n", False),
        ("Unknown command `nope'.", "nopex\n", False),
        ("Error in x.wav", "get_title\n", False),
        ("Unknown command `x.wav", "get_title\n", False),
        ("", "get_title\n", False),
    ],
)
def test_is_error_line_free_text(
    line: str,
    command_line: str,
    expected: bool,  # noqa: FBT001
) -> None:
    """Test that only an error line that names the command is an error."""
    assert is_error_line(line, command_line, free_text=True) is expected


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        # VLC names the main command for the alias gotoitem.
        ("Error in `goto x' lua/modules/common.lua:16: x", True),
        ("Unknown command `x'. Type `help' for help.", True),
        ("Error in x", True),
        ("x", False),
        ("", False),
    ],
)
def test_is_error_line(line: str, expected: bool) -> None:  # noqa: FBT001
    """Test that any error line is an error for a command without free text."""
    assert is_error_line(line, "gotoitem x\n") is expected


async def test_unknown_command(stream_client_logged_in: Client) -> None:
    """Test that the client can be used after an unknown command."""
    command = Bogus()

    with pytest.raises(
        CommandError,
        match=r"^Unknown command `bogus'\. Type `help' for help\.$",
    ):
        await command.send(stream_client_logged_in)

    assert (await stream_client_logged_in.status()).state == "stopped"


@pytest.mark.parametrize(
    ("name", "reply"),
    [("logout", b"Bye-bye!\r\n"), ("shutdown", b"Shutting down.\r\n")],
)
async def test_closing_command(
    transport: AsyncMock,
    client_connected: Client,
    name: Literal["logout", "shutdown"],
    reply: bytes,
) -> None:
    """Test the commands after which VLC closes the connection."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.read.side_effect = [reply, b""]

    await getattr(client_connected, name)()

    assert mock_writer.write.call_args_list == [call(f"{name}\n".encode())]
    assert mock_reader.read.call_count == 2
    assert mock_reader.readuntil.call_count == 0
    assert mock_writer.close.call_count == 1
    assert not client_connected.connected


CLOSING_REPLIES = {"logout": "Bye-bye!", "shutdown": "Shutting down."}


@pytest.mark.parametrize("name", ["logout", "shutdown"])
@pytest.mark.parametrize(
    ("reads", "message"),
    [
        (
            [b"Unknown command `{name}'. Type `help' for help.\r\n> "],
            "Unknown command `{name}'. Type `help' for help.",
        ),
        (
            [b"Error in `{name}' failed\r\n", b""],
            "Error in `{name}' failed",
        ),
        ([b"> "], "Unexpected {name} response: ['> ']"),
        ([b"\r\n> "], "Unexpected {name} response: ['', '> ']"),
        ([b"{reply}\r\n> "], "Unexpected {name} response: ['{reply}', '> ']"),
        ([b"Bye", b"\r\nnow\r\n", b""], "Unexpected {name} response: ['Bye', 'now']"),
        ([b"x" * 1024], f"Unexpected {{name}} response: ['{'x' * 1024}']"),
    ],
)
async def test_closing_command_unexpected_reply(
    transport: AsyncMock,
    client_connected: Client,
    name: Literal["logout", "shutdown"],
    reads: list[bytes],
    message: str,
) -> None:
    """Test that an unexpected reply raises an error and closes the connection.

    The read stops at a prompt and after the read limit.
    """
    mock_reader, mock_writer = transport.return_value
    reply = CLOSING_REPLIES[name]
    mock_reader.read.side_effect = [
        read.replace(b"{name}", name.encode()).replace(b"{reply}", reply.encode())
        for read in reads
    ]

    with pytest.raises(CommandError) as err:
        await getattr(client_connected, name)()

    assert str(err.value) == message.format(name=name, reply=reply)
    assert mock_reader.read.call_count == len(reads)
    assert mock_writer.close.call_count == 1
    assert not client_connected.connected


@pytest.mark.parametrize("name", ["logout", "shutdown"])
async def test_closing_command_no_reply(
    transport: AsyncMock,
    client_connected: Client,
    name: Literal["logout", "shutdown"],
) -> None:
    """Test that a connection that ends with no reply raises a connect error."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.read.side_effect = [b""]

    with pytest.raises(ConnectError, match=r"^Connection closed with no reply$"):
        await getattr(client_connected, name)()

    assert mock_writer.close.call_count == 1
    assert not client_connected.connected


@pytest.mark.parametrize("name", ["logout", "shutdown"])
async def test_closing_command_write_error(
    transport: AsyncMock,
    client_connected: Client,
    name: Literal["logout", "shutdown"],
) -> None:
    """Test that a failed write raises an error and closes the connection."""
    mock_reader, mock_writer = transport.return_value
    mock_writer.drain.side_effect = ConnectionResetError("reset")

    with pytest.raises(ConnectError, match=r"^Failed to write: reset$"):
        await getattr(client_connected, name)()

    assert mock_reader.read.call_count == 0
    # write() closes the connection, and then the closing command again.
    assert mock_writer.close.call_count == 2
    assert not client_connected.connected


@pytest.mark.parametrize("name", ["logout", "shutdown"])
async def test_closing_command_read_error(
    transport: AsyncMock,
    client_connected: Client,
    name: Literal["logout", "shutdown"],
) -> None:
    """Test that a failed read raises an error and closes the connection."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.read.side_effect = ConnectionResetError("reset")

    with pytest.raises(ConnectError, match=r"^Failed to read: reset$"):
        await getattr(client_connected, name)()

    assert mock_writer.close.call_count == 1
    assert not client_connected.connected


@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("add", ("file:///a.wav",)),
        ("chapter_next", ()),
        ("chapter_prev", ()),
        ("change_volume", (10,)),
        ("clear", ()),
        ("enqueue", ("file:///a.wav",)),
        ("faster", ()),
        ("fastforward", ()),
        ("frame", ()),
        ("fullscreen", ("on",)),
        ("hotkey", ("vol-up",)),
        ("loop", ("on",)),
        ("next", ()),
        ("normal", ()),
        ("pause", ()),
        ("play", ()),
        ("prev", ()),
        ("random", ("on",)),
        ("repeat", ("on",)),
        ("rewind", ()),
        ("seek", (10,)),
        ("seek_percent", (10,)),
        ("seek_relative", (-5,)),
        ("set_achan", (1,)),
        ("set_atrack", (1,)),
        ("set_chapter", (1,)),
        ("set_rate", (1.5,)),
        ("set_strack", (-1,)),
        ("set_title", (1,)),
        ("set_vcrop", ("4:3",)),
        ("set_vdeinterlace", (1,)),
        ("set_vdeinterlace_mode", ("yadif",)),
        ("set_volume", (100,)),
        ("set_vratio", ("16:9",)),
        ("set_vtrack", (1,)),
        ("set_vzoom", (0.5,)),
        ("slower", ()),
        ("snapshot", ()),
        ("sort", ("id",)),
        ("stop", ()),
        ("title_next", ()),
        ("title_prev", ()),
    ],
)
async def test_no_output_command_with_output(
    transport: AsyncMock,
    client_connected: Client,
    mock_sync: AsyncMock,
    caplog: pytest.LogCaptureFixture,
    method: str,
    args: tuple[Any, ...],
) -> None:
    """Test that output of a command without output syncs the stream.

    VLC prints nothing for these commands. The output is the rest of another
    response that ended early, so the client syncs the stream. VLC ran the
    command, so no error is raised.
    """
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"( audio volume: 0 )\r\n> "

    with caplog.at_level(logging.DEBUG, logger="aiovlc"):
        assert await getattr(client_connected, method)(*args) is None

    assert mock_writer.write.call_count == 1
    assert mock_sync.call_count == 1
    assert client_connected.connected
    assert re.search(
        r"Command \w+ was sent when out of step: "
        r"Unexpected output of command \w+: '\( audio volume: 0 \)'$",
        caplog.text,
        re.MULTILINE,
    )


async def test_no_output_command_long_output(
    transport: AsyncMock,
    client_connected: Client,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that the message shows only the start of a long output line."""
    mock_reader, _ = transport.return_value
    mock_reader.readuntil.return_value = b"\x1b" + b"a" * 200 + b"\r\n> "

    with caplog.at_level(logging.DEBUG, logger="aiovlc"):
        await client_connected.pause()

    assert f"Unexpected output of command pause: '\\x1b{'a' * 99}'\n" in caplog.text


async def test_hotkey_command_error_no_sync(
    transport: AsyncMock,
    client_connected: Client,
    mock_sync: AsyncMock,
) -> None:
    """Test that a hotkey error text of VLC is a full response, with no sync."""
    mock_reader, mock_writer = transport.return_value
    mock_reader.readuntil.return_value = b"Unknown hotkey 'foo'\r\n> "

    with pytest.raises(CommandError, match=r"^Unknown hotkey 'foo'$"):
        await client_connected.hotkey("foo")

    assert mock_sync.call_count == 0
    assert client_connected.connected
    assert mock_writer.close.call_count == 0

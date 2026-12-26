"""Provide a fake VLC telnet server.

The byte sequences are the ones that VLC 3.0.20 sends.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Self

GREETING = b"VLC media player 3.0.20 Vetinari\n"
PASSWORD_PROMPT = b"Password: "
PROMPT = b"> "
WILL_ECHO = b"\xff\xfb\x01"
WONT_ECHO = b"\xff\xfc\x01"
# VLC closes the connection after these replies and sends no prompt.
LOGOUT_REPLY = b"Bye-bye!\r\n"
SHUTDOWN_REPLY = b"Shutting down.\r\n"
# The seconds to wait between the parts of a split response.
SPLIT_WAIT = 0.02

# The responses of a VLC player that is stopped and has an empty playlist.
# A command line with an argument has no output, for example "add <item>",
# except volup and voldown with a number of steps.
DEFAULT_RESPONSES = {
    # The list value commands list nothing when nothing plays, except achan.
    "achan": b"+----[ stereo-mode ]\r\n+----[ end of stereo-mode ]\r\n",
    "add": (
        b"Error in `add' lua/intf/cli.lua:185: bad argument #1 to 'gmatch' "
        b"(string expected, got nil)\r\n"
    ),
    "atrack": b"",
    "chapter": (
        b"Error in `chapter' lua/intf/cli.lua:462: bad argument #1 to 'get' "
        b"(vlc_object expected, got nil)\r\n"
    ),
    "chapter_n": (
        b"Error in `chapter_n' lua/intf/cli.lua:470: bad argument #1 to 'get' "
        b"(vlc_object expected, got nil)\r\n"
    ),
    "chapter_p": (
        b"Error in `chapter_p' lua/intf/cli.lua:470: bad argument #1 to 'get' "
        b"(vlc_object expected, got nil)\r\n"
    ),
    "clear": b"",
    "enqueue": (
        b"Error in `enqueue' lua/intf/cli.lua:185: bad argument #1 to 'gmatch' "
        b"(string expected, got nil)\r\n"
    ),
    "faster": b"",
    "fastforward": b"",
    "frame": (
        b"Error in `frame' lua/intf/cli.lua:516: bad argument #1 to "
        b"'trigger_callback' (vlc_object expected, got nil)\r\n"
    ),
    # VLC gives an error when there is no video output.
    "fullscreen": (
        b"Error in `fullscreen' lua/modules/common.lua:16: VLC lua error in file "
        b"lua/libs/video.c line 51 (function vlclua_fullscreen)\r\n"
    ),
    "get_length": b"\r\n",
    "get_time": b"\r\n",
    "get_title": b"\r\n",
    "hotkey": b"Please specify a hotkey (ie key-quit or quit)\r\n",
    "info": b"",
    "is_playing": b"0\r\n",
    "loop": b"",
    "next": b"",
    "normal": b"",
    "pause": b"",
    "play": b"",
    "prev": b"",
    "random": b"",
    "rate": (
        b"Error in `rate' lua/modules/common.lua:52: bad argument #1 to 'match' "
        b"(string expected, got nil)\r\n"
    ),
    "repeat": b"",
    "rewind": b"",
    "seek": b"",
    "slower": b"",
    "snapshot": b"",
    "sort": (
        b"Valid sort keys are: id, title, artist, genre, random, duration, album.\r\n"
    ),
    "stats": b"",
    "status": b"( audio volume: 0 )\r\n( state stopped )\r\n",
    "stop": b"",
    "strack": b"",
    "title": (
        b"Error in `title' lua/intf/cli.lua:462: bad argument #1 to 'get' "
        b"(vlc_object expected, got nil)\r\n"
    ),
    "title_n": (
        b"Error in `title_n' lua/intf/cli.lua:470: bad argument #1 to 'get' "
        b"(vlc_object expected, got nil)\r\n"
    ),
    "title_p": (
        b"Error in `title_p' lua/intf/cli.lua:470: bad argument #1 to 'get' "
        b"(vlc_object expected, got nil)\r\n"
    ),
    "vcrop": b"",
    "vdeinterlace": b"",
    "vdeinterlace_mode": b"",
    "volume": b"0\r\n",
    # The dummy audio output of the tests gives these volumes.
    "voldown": b"( audio volume: 0 )\r\n",
    "volup": b"( audio volume: 13 )\r\n",
    "vratio": b"",
    "vtrack": b"",
    "vzoom": b"",
}

# The volume step of VLC (256 / 20). With the dummy audio output of the tests,
# "volup N" gives N steps from volume 0, max 512, and "voldown N" gives 0.
VOLUME_STEP = 12.8
VOLUME_MAX = 512
VOLUME_STEP_COMMANDS = ("volup", "voldown")

# The responses to command lines with an argument that have other output.
# VLC gives the error of "title 1" and "chapter 1" for each argument when
# nothing plays, but the fake server only for these lines.
ARGUMENT_RESPONSES = {
    "chapter 1": (
        b"Error in `chapter 1' lua/intf/cli.lua:460: bad argument #1 to 'set' "
        b"(vlc_object expected, got nil)\r\n"
    ),
    # VLC gives this error for each name that is not an action name.
    "hotkey foo": b"Unknown hotkey 'foo'\r\n",
    "title 1": (
        b"Error in `title 1' lua/intf/cli.lua:460: bad argument #1 to 'set' "
        b"(vlc_object expected, got nil)\r\n"
    ),
    "fullscreen on": (
        b"Error in `fullscreen on' lua/modules/common.lua:16: VLC lua error in file "
        b"lua/libs/video.c line 51 (function vlclua_fullscreen)\r\n"
    ),
    "fullscreen off": (
        b"Error in `fullscreen off' lua/modules/common.lua:16: VLC lua error in file "
        b"lua/libs/video.c line 51 (function vlclua_fullscreen)\r\n"
    ),
    "volup x": (
        b"Error in `volup x' lua/intf/cli.lua:442: bad argument #1 to 'foo' "
        b"(number expected, got string)\r\n"
    ),
}


class FakeVLCServer:
    """Represent a fake VLC telnet server.

    Change the attributes in a test to control the server:

    - responses: The output for each command line, without the prompt. A command
      line with an argument has no output if it is not in the responses.
    - delays: The seconds to wait before the response, for each command name.
    - close_on: The command names that make the server close the connection.
    - welcome: The line that the server sends after the correct password.
    - splits: For each command name, the byte offsets where the server splits
      the response with the prompt, with a short wait after each part.

    The commands logout and shutdown are not in the responses, because VLC
    sends no prompt after them. logout closes the connection. shutdown sends
    its reply to all connections, also those that are not logged in, closes
    them and stops the server, so that new connections are refused.

    The received command lines are in commands. Passwords are not included.
    The number of lines received at the password prompt is in password_lines.
    The number of client connections that are open is in open_connections.
    Use wait_for to wait for a change of commands or open_connections.
    """

    def __init__(self, password: str) -> None:
        """Set up the server."""
        self.password = password
        self.responses = DEFAULT_RESPONSES | ARGUMENT_RESPONSES
        self.delays: dict[str, float] = {}
        self.close_on: set[str] = set()
        self.splits: dict[str, tuple[int, ...]] = {}
        self.welcome = b"Welcome, Master"
        self.commands: list[str] = []
        self.password_lines = 0
        self.open_connections = 0
        self._writers: set[asyncio.StreamWriter] = set()
        self._changed = asyncio.Condition()
        self._server: asyncio.Server | None = None
        self._port = 0

    async def __aenter__(self) -> Self:
        """Start the server with context manager."""
        await self.start()
        return self

    async def __aexit__(self, *_: object) -> None:
        """Stop the server with context manager."""
        await self.stop()

    async def start(self) -> None:
        """Start the server on a free port."""
        self._server = await asyncio.start_server(
            self._handle_client,
            host="127.0.0.1",
            port=0,
        )
        # The sockets are gone when the server stops, for example after shutdown.
        self._port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        """Stop the server and close the connections."""
        assert self._server is not None
        self._server.close()
        self._server.close_clients()
        await self._server.wait_closed()

    async def wait_for(self, predicate: Callable[[], bool]) -> None:
        """Wait until the predicate is true, at most one second."""
        async with asyncio.timeout(1), self._changed:
            await self._changed.wait_for(predicate)

    async def _notify_changed(self) -> None:
        """Wake the tasks that wait for a change."""
        async with self._changed:
            self._changed.notify_all()

    @property
    def port(self) -> int:
        """Return the port of the server."""
        return self._port

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        """Handle a client connection."""
        self.open_connections += 1
        self._writers.add(writer)
        await self._notify_changed()
        try:
            if await self._login(reader, writer):
                await self._handle_commands(reader, writer)
        except ConnectionError:
            pass
        finally:
            self.open_connections -= 1
            self._writers.discard(writer)
            writer.close()
            await self._notify_changed()

    async def _login(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> bool:
        """Ask for the password until it is correct.

        Return False if the client closes the connection.
        """
        writer.write(GREETING + PASSWORD_PROMPT + WILL_ECHO)
        await writer.drain()

        while line := await reader.readline():
            self.password_lines += 1
            if line.decode().rstrip("\n") == self.password:
                writer.write(WONT_ECHO + b"\r\n" + self.welcome + b"\r\n" + PROMPT)
                await writer.drain()
                return True
            writer.write(b"\r\nWrong password\r\n" + PASSWORD_PROMPT)
            await writer.drain()

        return False

    async def _handle_commands(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        """Respond to commands until the connection is closed."""
        while line := await reader.readline():
            command = line.decode().rstrip("\n")
            self.commands.append(command)
            await self._notify_changed()
            name = command.split(" ", maxsplit=1)[0]

            if name in self.close_on:
                return
            if delay := self.delays.get(name):
                await asyncio.sleep(delay)
            if command == "logout":
                writer.write(LOGOUT_REPLY)
                await writer.drain()
                return
            if command == "shutdown":
                self._shutdown()
                return

            response = self._get_output(command, name) + PROMPT
            start = 0
            for offset in self.splits.get(name, ()):
                writer.write(response[start:offset])
                await writer.drain()
                # Wait, so that the client reads the part before the rest comes.
                await asyncio.sleep(SPLIT_WAIT)
                start = offset
            writer.write(response[start:])
            await writer.drain()

    def _shutdown(self) -> None:
        """Send the shutdown reply to all connections and stop the server.

        Closing a writer sends the data that it holds first.
        """
        assert self._server is not None
        self._server.close()
        for writer in self._writers:
            writer.write(SHUTDOWN_REPLY)
            writer.close()

    def _get_output(self, command: str, name: str) -> bytes:
        """Return the output for a command line."""
        if not command:
            return b"\r\n"
        if command in self.responses:
            return self.responses[command]
        steps = command.removeprefix(f"{name} ")
        if name in VOLUME_STEP_COMMANDS and steps.isdigit():
            volume = (
                min(round(int(steps) * VOLUME_STEP), VOLUME_MAX)
                if name == "volup"
                else 0
            )
            return f"( audio volume: {volume} )\r\n".encode()
        if name in self.responses:
            # A command with an argument has no output, for example "volume 300".
            return b""
        return f"Unknown command `{name}'. Type `help' for help.\r\n".encode()

"""Provide a client for aiovlc."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
import contextlib
import re
import secrets
from types import TracebackType
from typing import Literal, Self

from .const import LOGGER
from .exceptions import CommandParseError, ConnectError, ConnectReadError
from .model.command import (
    Add,
    AudioChannel,
    AudioTrack,
    ChangeVolume,
    Chapter,
    ChapterNext,
    ChapterOutput,
    ChapterPrev,
    Clear,
    Enqueue,
    Faster,
    FastForward,
    Frame,
    Fullscreen,
    GetLength,
    GetLengthOutput,
    GetTime,
    GetTimeOutput,
    GetTitle,
    GetTitleOutput,
    Hotkey,
    Info,
    InfoOutput,
    IsPlaying,
    IsPlayingOutput,
    ListValueOutput,
    Logout,
    Loop,
    Next,
    Normal,
    Password,
    PasswordOutput,
    Pause,
    Play,
    Prev,
    Random,
    Repeat,
    Rewind,
    Seek,
    SeekPercent,
    SeekRelative,
    SetAudioChannel,
    SetAudioTrack,
    SetChapter,
    SetRate,
    SetSubtitleTrack,
    SetTitle,
    SetVideoCrop,
    SetVideoDeinterlace,
    SetVideoDeinterlaceMode,
    SetVideoRatio,
    SetVideoTrack,
    SetVideoZoom,
    SetVolume,
    Shutdown,
    Slower,
    Snapshot,
    Sort,
    SortKey,
    Stats,
    StatsOutput,
    Status,
    StatusOutput,
    Stop,
    SubtitleTrack,
    Title,
    TitleNext,
    TitleOutput,
    TitlePrev,
    VideoCrop,
    VideoDeinterlace,
    VideoDeinterlaceMode,
    VideoRatio,
    VideoTrack,
    VideoZoom,
    Volume,
    VolumeDown,
    VolumeOutput,
    VolumeUp,
)

# A telnet echo option command: IAC ("Interpret As Command"), then a negotiation
# byte (0xFB or 0xFC), then the echo option byte 0x01. VLC sends only these two:
# ff fb 01 after the password prompt and ff fc 01 before the welcome line.
# VLC does not escape a 0xFF byte in its output, so the same three bytes in a
# file name are removed too. A file name with the control byte 0x01 is unusual.
TELNET_COMMAND = re.compile(rb"\xff[\xfb\xfc]\x01")
TERMINATOR = "\n"
PROMPT = "> "
# The largest response that the client reads. A response must end with the
# prompt before this size, so that a server that never sends the prompt can
# not fill the memory.
MAX_RESPONSE_SIZE = 2**16
# The most bytes that are read of the reply to a command after which VLC
# closes the connection. The replies of VLC are much shorter.
CLOSING_REPLY_LIMIT = 1024


class Client:
    """Represent a client for aiovlc."""

    def __init__(
        self,
        password: str,
        host: str = "localhost",
        port: int = 4212,
        timeout: float = 10,
    ) -> None:
        """Set up the client client."""
        self.host = host
        self.password = password
        self.port = port
        self.timeout = timeout
        self.command_lock = asyncio.Lock()
        self._connection_lock = asyncio.Lock()
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        # The login state of the current connection.
        self._logged_in = False

    async def __aenter__(self) -> Self:
        """Connect the client with context manager."""
        await self.connect()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Disconnect the client with context manager."""
        await self.disconnect()

    @property
    def connected(self) -> bool:
        """Return True if the client has a connection.

        The client closes the connection when a read or a write fails, times
        out or is cancelled, because the stream could then hold a response that
        the next command would read.
        """
        return self._writer is not None

    @property
    def logged_in(self) -> bool:
        """Return True if the current connection is logged in.

        A new connection is not logged in until login succeeds.
        """
        return self._logged_in

    async def connect(self) -> None:
        """Connect the client.

        Close the connection first, if there is one.
        """
        async with self._connection_lock:
            if (writer := self._writer) is not None:
                self._close(writer)
            self._logged_in = False
            try:
                self._reader, self._writer = await asyncio.wait_for(
                    asyncio.open_connection(
                        host=self.host,
                        port=self.port,
                    ),
                    timeout=self.timeout,
                )
            except OSError as err:
                raise ConnectError(
                    self._error_message("Failed to connect", err),
                ) from err

    async def disconnect(self) -> None:
        """Disconnect the client. Do nothing if the client is not connected."""
        async with self._connection_lock:
            if (writer := self._writer) is None:
                return
            self._close(writer)
            with contextlib.suppress(OSError):
                await asyncio.wait_for(writer.wait_closed(), timeout=self.timeout)

    def _close(self, writer: asyncio.StreamWriter) -> None:
        """Close a connection without waiting for it to close.

        Clear the reader and the writer only if they are of this connection,
        because a new connection could have been made during the read or write.
        """
        writer.close()
        if self._writer is writer:
            self._reader = self._writer = None
            self._logged_in = False

    def _set_logged_in(self, writer: asyncio.StreamWriter | None) -> None:
        """Set the connection of the writer as logged in.

        Do nothing if the connection is not the current connection, because
        connect could have made a new connection during the login.
        """
        if writer is not None and self._writer is writer:
            self._logged_in = True

    def _error_message(self, action: str, err: OSError) -> str:
        """Return the message for an error of an action.

        A timeout of asyncio.wait_for has no text, unlike a timeout of the
        operating system, which has an error number.
        """
        if isinstance(err, TimeoutError) and err.errno is None:
            return f"{action}: timed out after {self.timeout} seconds"
        return f"{action}: {err}"

    async def read(self, read_until: str = TERMINATOR) -> str:
        """Return a decoded message.

        Close the connection if the read fails, times out or is cancelled.
        The telnet echo option commands are removed. A byte that is not valid
        UTF-8 becomes the replacement character U+FFFD, so such a value can not
        be sent back to VLC as it is.
        """
        separator = read_until.encode("utf-8")
        read = await self._read_bytes(lambda reader: reader.readuntil(separator))
        return _decode(read)

    async def _read_bytes(
        self,
        read_function: Callable[[asyncio.StreamReader], Awaitable[bytes]],
    ) -> bytes:
        """Read bytes with the read function and return them.

        Close the connection if the read fails, times out or is cancelled.
        """
        reader, writer = self._reader, self._writer
        if reader is None or writer is None:
            raise ConnectError("Client is not connected")

        try:
            try:
                read = await asyncio.wait_for(
                    read_function(reader),
                    timeout=self.timeout,
                )
            except BaseException:
                self._close(writer)
                raise
        except asyncio.LimitOverrunError as err:
            raise ConnectReadError(err) from err
        except asyncio.IncompleteReadError as err:
            raise ConnectReadError(err, err.partial) from err
        except OSError as err:
            raise ConnectError(self._error_message("Failed to read", err)) from err

        LOGGER.debug("Bytes read: %s", read)
        return read

    async def _read_response(self, end: bytes | None = None) -> str:
        """Read a command response to the prompt at the end of the received data.

        If end is given, read until the received data ends with end instead.

        VLC prints file names, URLs and metadata as they are, so a value can
        contain the prompt at the start of a line. No sequence of bytes can show
        the end of a response. But the client sends one command at a time, and
        VLC sends nothing after the prompt until the next command. Thus the
        response is complete when the data that was received is the prompt
        alone, or ends with a line break and the prompt.

        The limit: if the network splits a response exactly after a prompt at
        the start of a line in a value, the response ends early, and the rest of
        it stays in the stream. VLC sends a response in one write, so this needs
        a split at one exact byte of a long response. If the response that ended
        early, or the rest that the next command reads, can not be parsed, the
        client gets the stream in step again, see _sync. Commands with free text
        output, as get_title and info, can accept a response that ended early.
        Commands without output get the stream in step again for any output.
        If the rest is received before the next command is sent, the client gets
        the stream in step again before it sends that command, see _send_command.
        """
        data = b""

        async def read_available(reader: asyncio.StreamReader) -> bytes:
            """Read the bytes that are available, at least one byte.

            Read at most to the size limit, so that the limit does not depend
            on how the network splits the response.
            """
            if not (read := await reader.read(MAX_RESPONSE_SIZE - len(data))):
                raise asyncio.IncompleteReadError(data, None)
            return read

        prompt = PROMPT.encode("utf-8")
        line_break_prompt = b"\r\n" + prompt
        try:
            # One timeout for the full response, also when it comes in parts.
            async with asyncio.timeout(self.timeout):
                while True:
                    data += await self._read_bytes(read_available)
                    # Remove the telnet commands before the test,
                    # because they can be between the line break and the prompt.
                    response = TELNET_COMMAND.sub(b"", data)
                    if (
                        response.endswith(end)
                        if end is not None
                        else response == prompt or response.endswith(line_break_prompt)
                    ):
                        # Decode the full response, because a part can end
                        # in the middle of a character.
                        return response.decode("utf-8", errors="replace")
                    if len(data) >= MAX_RESPONSE_SIZE:
                        raise ConnectReadError(
                            asyncio.LimitOverrunError(
                                f"No prompt at the end of {len(data)} bytes",
                                len(data),
                            ),
                            data,
                        )
        except TimeoutError as err:
            raise ConnectError(self._error_message("Failed to read", err)) from err

    async def _read_to_end(self, reader: asyncio.StreamReader) -> str:
        """Return the decoded data up to the end of the stream.

        Stop also at a prompt, which a server sends if it does not close the
        connection, or after CLOSING_REPLY_LIMIT bytes. The whole read has one
        timeout. The caller closes the connection.
        """
        prompt = PROMPT.encode("utf-8")
        data = b""
        try:
            async with asyncio.timeout(self.timeout):
                while (
                    data != prompt
                    and not data.endswith(b"\r\n" + prompt)
                    and len(data) < CLOSING_REPLY_LIMIT
                    and (chunk := await reader.read(CLOSING_REPLY_LIMIT))
                ):
                    data += chunk
        except OSError as err:
            raise ConnectError(self._error_message("Failed to read", err)) from err

        LOGGER.debug("Bytes read: %s", data)
        return _decode(data)

    async def write(self, command: str) -> None:
        """Write a command to the connection.

        Close the connection if the write fails, times out or is cancelled.
        A command that can not be encoded as UTF-8, for example a text with a
        lone surrogate, raises UnicodeEncodeError before anything is written.
        A direct call then keeps the connection open. The commands check their
        text parameters before they are sent.
        """
        if (writer := self._writer) is None:
            raise ConnectError("Client is not connected")

        data = command.encode("utf-8")
        try:
            try:
                writer.write(data)
                await asyncio.wait_for(writer.drain(), timeout=self.timeout)
            except BaseException:
                self._close(writer)
                raise
        except OSError as err:
            raise ConnectError(self._error_message("Failed to write", err)) from err

    async def _send_command[T](
        self,
        command: str,
        parse: Callable[[str], T],
        *,
        log_command: bool = True,
    ) -> T:
        """Send one command and return the parsed response.

        The response is read to the prompt at the end of the received data,
        see _read_response, and parsed with parse under the command lock.

        Close the connection if the command fails before the response is read,
        because the rest of the response would stay in the stream.

        If parse raises CommandParseError, the response could be cut, or be the
        rest of another response, so the stream could be out of step. Then get
        the stream in step again before the next command is sent, see _sync.

        VLC sends nothing between the prompt and the next command. If data was
        received before the command is sent, it is the rest of a response that
        ended early, and its parser accepted the cut response, for example a
        title. Then get the stream in step again before the command is sent.

        The command is for the connection that the client has when the command
        is called. If connect() makes a new connection while the command waits
        for its turn, the command is not sent, because the new connection is not
        logged in yet. VLC would read the command as a password.

        Raise ConnectError if the connection is not logged in, and keep the
        connection, so that login can still be done.
        """
        if (writer := self._writer) is None:
            raise ConnectError("Client is not connected")
        async with self.command_lock:
            if (reader := self._reader) is None or self._writer is None:
                raise ConnectError("Client is not connected")
            if self._writer is not writer:
                raise ConnectError(
                    "Client connection was replaced while the command waited",
                )
            if not self._logged_in:
                raise ConnectError("Client is not logged in")
            if received := await self._read_received(reader, writer):
                await self._sync(writer)
                if self._writer is not writer:
                    raise ConnectReadError(
                        ConnectError(
                            "the stream could not be put in step again "
                            "after data that was received before the command",
                        ),
                        received,
                    )
            if log_command:
                LOGGER.debug("Sending command: %s", command.strip())
            try:
                await self.write(command)
                response = await self._read_response()
            except BaseException:
                self._close(writer)
                raise
            try:
                return parse(response)
            except CommandParseError:
                await self._sync(writer)
                raise

    async def _read_received(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> bytes:
        """Read and return the data that was received, without waiting for more.

        A read that has to wait is cancelled, and no data is lost then. The
        event loop runs once during that read, so data that was at the socket
        but not yet in the reader is then in the reader: read a second time.
        Close the connection if the read fails.
        """
        received = b""
        try:
            for _ in range(2):
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(0):
                        received = await reader.read(MAX_RESPONSE_SIZE)
                    break
        except OSError as err:
            self._close(writer)
            raise ConnectError(self._error_message("Failed to read", err)) from err
        if received:
            LOGGER.debug("Data received before the command: %s", received)
        return received

    async def _sync(self, writer: asyncio.StreamWriter) -> None:
        """Get the stream in step again after output that can not be parsed.

        Send an unknown command with a random name, and drop the received data
        up to the reply of VLC for it. The rest of a response that ended early
        is then dropped too. Close the connection if the sync fails, if the
        dropped data is larger than the response size limit, or if the
        connection was replaced. The caller holds the command lock.
        """
        if self._writer is not writer:
            self._close(writer)
            return
        name = f"aiovlc-sync-{secrets.token_hex(8)}"
        reply = f"Unknown command `{name}'. Type `help' for help.\r\n{PROMPT}"
        LOGGER.debug("Sending sync command: %s", name)
        try:
            await self.write(f"{name}\n")
            await self._read_response(reply.encode("utf-8"))
        except Exception as err:  # noqa: BLE001
            LOGGER.debug("Failed to sync, the connection is closed: %s", err)
            self._close(writer)
        except BaseException:
            self._close(writer)
            raise

    async def _send_closing_command(self, command: str) -> str:
        """Send a command after which VLC closes the connection.

        Return the reply. VLC sends no prompt after the reply, so the reply is
        read to the end of the stream. A server that does not close the
        connection, for example one that does not know the command, sends a
        prompt, which is then at the end of the reply.

        Close the connection, also when the command fails. The client is then
        not connected, as after disconnect, and connect works again. Raise
        ConnectError if the connection ends with no reply, or if the client
        connection is closed or replaced during the read. Raise ConnectError
        and keep the connection if the connection is not logged in.

        The write, the read and the wait for the close each have the timeout.
        """
        if (writer := self._writer) is None:
            raise ConnectError("Client is not connected")
        async with self.command_lock:
            if (reader := self._reader) is None or self._writer is None:
                raise ConnectError("Client is not connected")
            if self._writer is not writer:
                raise ConnectError(
                    "Client connection was replaced while the command waited",
                )
            if not self._logged_in:
                raise ConnectError("Client is not logged in")
            LOGGER.debug("Sending command: %s", command.strip())
            try:
                await self.write(command)
                response = await self._read_to_end(reader)
                if self._writer is not writer:
                    raise ConnectError(
                        "Client connection was closed or replaced during the command",
                    )
                if not response:
                    raise ConnectError("Connection closed with no reply")
            finally:
                self._close(writer)
        with contextlib.suppress(OSError):
            await asyncio.wait_for(writer.wait_closed(), timeout=self.timeout)
        return response

    async def login(self) -> PasswordOutput:
        """Login."""
        return await Password(self.password).send(self)

    async def add(
        self,
        playlist_item: str,
        options: Sequence[str] | None = None,
    ) -> None:
        """Send the add command.

        Each option is sent as " :option" after the item, for example
        "start-time=10". An option must not contain white space.
        VLC cuts the item at the first " :", so an item that contains
        " :" can not be added.
        """
        await Add(playlist_item, options).send(self)

    async def chapter(self) -> ChapterOutput:
        """Send the chapter command to get the current chapter.

        The value is the chapter that VLC stored last. After a set, a next or
        a previous chapter, it can be a chapter that does not exist or a negative value.
        Raise CommandError when nothing plays.
        """
        return await Chapter().send(self)

    async def chapter_next(self) -> None:
        """Send the chapter_n command to go to the next chapter.

        Raise CommandError when nothing plays.
        """
        await ChapterNext().send(self)

    async def chapter_prev(self) -> None:
        """Send the chapter_p command to go to the previous chapter.

        Raise CommandError when nothing plays.
        """
        await ChapterPrev().send(self)

    async def clear(self) -> None:
        """Send the clear command."""
        await Clear().send(self)

    async def enqueue(
        self,
        playlist_item: str,
        options: Sequence[str] | None = None,
    ) -> None:
        """Send the enqueue command.

        The options are sent as for the add command.
        """
        await Enqueue(playlist_item, options).send(self)

    async def faster(self) -> None:
        """Send the faster command to make the playback rate faster."""
        await Faster().send(self)

    async def fastforward(self) -> None:
        """Send the fastforward command to make an extra short jump forward."""
        await FastForward().send(self)

    async def frame(self) -> None:
        """Send the frame command to pause and show the next frame."""
        await Frame().send(self)

    async def get_length(self) -> GetLengthOutput:
        """Send the get_length command."""
        return await GetLength().send(self)

    async def get_time(self) -> GetTimeOutput:
        """Send the get_time command."""
        return await GetTime().send(self)

    async def get_title(self) -> GetTitleOutput:
        """Send the get_title command."""
        return await GetTitle().send(self)

    async def hotkey(self, name: str) -> None:
        """Send the hotkey command to run a VLC action.

        The name is a VLC action name, with or without the prefix "key-",
        for example "vol-up" or "key-vol-up". The action runs as if the user
        pressed its key. It gives the VLC actions that have no command,
        for example "vol-mute" or "audiodelay-up". An action such as "quit"
        stops VLC, and VLC closes the connection. VLC can close it before or
        after the response, so the call can return or raise ConnectReadError.
        """
        await Hotkey(name).send(self)

    async def info(self) -> InfoOutput:
        """Send the info command."""
        return await Info().send(self)

    async def is_playing(self) -> IsPlayingOutput:
        """Send the is_playing command.

        VLC says that the stream is playing also when it is paused.
        """
        return await IsPlaying().send(self)

    async def next(self) -> None:
        """Send the next command."""
        await Next().send(self)

    async def normal(self) -> None:
        """Send the normal command to set the playback rate to normal."""
        await Normal().send(self)

    async def pause(self) -> None:
        """Send the pause command."""
        await Pause().send(self)

    async def play(self) -> None:
        """Send the play command."""
        await Play().send(self)

    async def prev(self) -> None:
        """Send the prev command."""
        await Prev().send(self)

    async def random(self, mode: Literal["on", "off"] | None = None) -> None:
        """Send the random command."""
        await Random(mode).send(self)

    async def repeat(self, mode: Literal["on", "off"] | None = None) -> None:
        """Send the repeat command."""
        await Repeat(mode).send(self)

    async def logout(self) -> None:
        """Send the logout command to end the session.

        VLC closes the connection. The client is then not connected, and
        connect works again. The connection is closed also when the command
        fails. Raise CommandError if the reply is not the one of VLC, and
        ConnectError if the connection ends with no reply or is closed or
        replaced during the command.
        """
        await Logout().send(self)

    async def loop(self, mode: Literal["on", "off"] | None = None) -> None:
        """Send the loop command."""
        await Loop(mode).send(self)

    async def rewind(self) -> None:
        """Send the rewind command to make an extra short jump back."""
        await Rewind().send(self)

    async def seek(self, seconds: int) -> None:
        """Send the seek command to go to a position in seconds.

        The seconds are an absolute position, 0 or more.
        Use seek_relative to move forward or back.
        """
        await Seek(seconds).send(self)

    async def seek_relative(self, seconds: int) -> None:
        """Send the seek command to move seconds forward, or back if negative."""
        await SeekRelative(seconds).send(self)

    async def seek_percent(self, percent: float, *, relative: bool = False) -> None:
        """Send the seek command with a position in percent of the length.

        The percent is from 0 to 100, or from -100 to 100 if relative is True.
        It is sent with max 3 decimals.
        """
        await SeekPercent(percent, relative=relative).send(self)

    async def change_volume(self, delta: int) -> None:
        """Send the volume command to change the volume by delta."""
        await ChangeVolume(delta).send(self)

    async def volup(self, steps: int = 1) -> VolumeOutput:
        """Send the volup command and return the new volume."""
        return await VolumeUp(steps).send(self)

    async def voldown(self, steps: int = 1) -> VolumeOutput:
        """Send the voldown command and return the new volume."""
        return await VolumeDown(steps).send(self)

    async def set_chapter(self, chapter: int) -> None:
        """Send the chapter command with a parameter to set the chapter.

        Raise CommandError when nothing plays. VLC gives no error for a
        chapter that does not exist.
        """
        await SetChapter(chapter).send(self)

    async def set_rate(self, rate: float) -> None:
        """Send the rate command to set the playback rate."""
        await SetRate(rate).send(self)

    async def set_title(self, title: int) -> None:
        """Send the title command with a parameter to set the title.

        Raise CommandError when nothing plays. VLC gives no error for a
        title that does not exist.
        """
        await SetTitle(title).send(self)

    async def set_volume(self, volume: int) -> None:
        """Send the volume command with a parameter to set volume."""
        await SetVolume(volume).send(self)

    async def shutdown(self) -> None:
        """Send the shutdown command to stop VLC.

        VLC stops, and all other clients of VLC lose their connection too,
        also the ones that are not logged in. VLC then refuses new
        connections. The client is not connected after the command, also when
        the command fails. Raise CommandError if the reply is not the one of
        VLC, and ConnectError if the connection ends with no reply or is
        closed or replaced during the command.
        """
        await Shutdown().send(self)

    async def slower(self) -> None:
        """Send the slower command to make the playback rate slower."""
        await Slower().send(self)

    async def sort(self, key: SortKey) -> None:
        """Send the sort command to sort the playlist by the key."""
        await Sort(key).send(self)

    async def stats(self) -> StatsOutput | None:
        """Send the stats command. Return None when nothing plays."""
        return await Stats().send(self)

    async def status(self) -> StatusOutput:
        """Send the status command."""
        return await Status().send(self)

    async def stop(self) -> None:
        """Send the stop command."""
        await Stop().send(self)

    async def title(self) -> TitleOutput:
        """Send the title command to get the current title.

        A title is a part of a disc, for example a DVD. Use get_title for the
        title in the metadata. The value is the title that VLC stored last.
        After a set, a next or a previous title, it can be a title that does
        not exist or a negative value. Raise CommandError when nothing plays.
        """
        return await Title().send(self)

    async def title_next(self) -> None:
        """Send the title_n command to go to the next title.

        Raise CommandError when nothing plays.
        """
        await TitleNext().send(self)

    async def title_prev(self) -> None:
        """Send the title_p command to go to the previous title.

        Raise CommandError when nothing plays.
        """
        await TitlePrev().send(self)

    async def volume(self) -> VolumeOutput:
        """Send the volume command."""
        return await Volume().send(self)

    async def atrack(self) -> ListValueOutput:
        """Send the atrack command and return the audio tracks."""
        return await AudioTrack().send(self)

    async def set_atrack(self, track_id: int) -> None:
        """Send the atrack command to set the audio track. -1 disables audio."""
        await SetAudioTrack(track_id).send(self)

    async def vtrack(self) -> ListValueOutput:
        """Send the vtrack command and return the video tracks."""
        return await VideoTrack().send(self)

    async def set_vtrack(self, track_id: int) -> None:
        """Send the vtrack command to set the video track. -1 disables video."""
        await SetVideoTrack(track_id).send(self)

    async def strack(self) -> ListValueOutput:
        """Send the strack command and return the subtitle tracks."""
        return await SubtitleTrack().send(self)

    async def set_strack(self, track_id: int) -> None:
        """Send the strack command to set the subtitle track. -1 disables subtitles."""
        await SetSubtitleTrack(track_id).send(self)

    async def achan(self) -> ListValueOutput:
        """Send the achan command and return the audio channel modes."""
        return await AudioChannel().send(self)

    async def set_achan(self, mode: int) -> None:
        """Send the achan command to set the audio channel mode."""
        await SetAudioChannel(mode).send(self)

    async def vratio(self) -> ListValueOutput:
        """Send the vratio command and return the aspect ratios."""
        return await VideoRatio().send(self)

    async def set_vratio(self, ratio: str) -> None:
        """Send the vratio command to set the aspect ratio, for example "16:9".

        The Default choice has an empty value and can not be set.
        """
        await SetVideoRatio(ratio).send(self)

    async def vcrop(self) -> ListValueOutput:
        """Send the vcrop command and return the crop ratios."""
        return await VideoCrop().send(self)

    async def set_vcrop(self, crop: str) -> None:
        """Send the vcrop command to set the crop ratio, for example "4:3".

        The Default choice has an empty value and can not be set.
        """
        await SetVideoCrop(crop).send(self)

    async def vzoom(self) -> ListValueOutput:
        """Send the vzoom command and return the zoom factors."""
        return await VideoZoom().send(self)

    async def set_vzoom(self, zoom: float) -> None:
        """Send the vzoom command to set the zoom factor, for example 0.5."""
        await SetVideoZoom(zoom).send(self)

    async def vdeinterlace(self) -> ListValueOutput:
        """Send the vdeinterlace command and return the deinterlace states."""
        return await VideoDeinterlace().send(self)

    async def set_vdeinterlace(self, mode: int) -> None:
        """Send the vdeinterlace command to set deinterlace.

        0 is off, 1 is on and -1 is automatic.
        """
        await SetVideoDeinterlace(mode).send(self)

    async def vdeinterlace_mode(self) -> ListValueOutput:
        """Send the vdeinterlace_mode command and return the deinterlace modes."""
        return await VideoDeinterlaceMode().send(self)

    async def set_vdeinterlace_mode(self, mode: str) -> None:
        """Send the vdeinterlace_mode command to set the mode, for example "yadif"."""
        await SetVideoDeinterlaceMode(mode).send(self)

    async def fullscreen(self, mode: Literal["on", "off"] | None = None) -> None:
        """Send the fullscreen command to turn fullscreen on, off or toggle it.

        Raise CommandError when there is no video output.
        """
        await Fullscreen(mode).send(self)

    async def snapshot(self) -> None:
        """Send the snapshot command.

        VLC writes the snapshot file on its host and does not return the path.
        """
        await Snapshot().send(self)


def _decode(read: bytes) -> str:
    """Remove the telnet commands and decode the bytes.

    VLC prints file names and metadata as they are, so the output can
    contain bytes that are not UTF-8, also a lone 0xFF byte.
    Remove only full telnet commands and replace the invalid bytes.
    """
    return TELNET_COMMAND.sub(b"", read).decode("utf-8", errors="replace")

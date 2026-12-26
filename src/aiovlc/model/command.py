"""Provide commands for aiovlc."""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
import re
from typing import TYPE_CHECKING, Literal, TypeVar

from aiovlc.const import LOGGER
from aiovlc.exceptions import (
    AuthError,
    CommandError,
    CommandParameterError,
    CommandParseError,
)

if TYPE_CHECKING:
    from aiovlc.client import Client

T = TypeVar("T")
DEFAULT_COMMAND_READ_TERMINATOR = "> "
LINE_BREAKS = ("\r", "\n")


def has_line_break(value: str) -> bool:
    """Return True if the value contains a line break.

    VLC runs each line as a command, so a line break in a parameter
    would let the text after it run as another command.
    """
    return any(line_break in value for line_break in LINE_BREAKS)


def check_no_line_break(name: str, value: object) -> str:
    """Raise if a string parameter contains a line break."""
    string_value = str(value)
    if has_line_break(string_value):
        raise CommandParameterError(f"Parameter {name} must not contain line breaks")
    return string_value


def check_password(password: object) -> str:
    """Raise AuthError if the password contains a line break.

    The error message does not contain the password.
    """
    string_password = str(password)
    if has_line_break(string_password):
        raise AuthError("The password must not contain line breaks.")
    return string_password


@dataclass
class Command[T]:
    """Represent a VLC command."""

    log_command: bool = field(init=False, default=True)
    prefix: str = field(init=False)
    # Only Password uses it. Client reads each command response to the prompt.
    read_terminator: str = field(init=False, default=DEFAULT_COMMAND_READ_TERMINATOR)

    async def send(self, client: Client) -> T:
        """Send the command."""
        return await self._send_command(client)

    async def _send_command(self, client: Client) -> T:
        """Send the command."""
        raw_output = await client._send_command(  # noqa: SLF001
            self.build_command(),
            log_command=self.log_command,
        )

        command_output = raw_output.split("\r\n")[:-1]
        LOGGER.debug("Command output: %s", command_output)

        if command_output:
            if re.match(
                r"Unknown command `.*'\. Type `help' for help\.",
                command_output[0],
            ):
                raise CommandError("Unknown Command")
            if command_error := re.match(r"Error in.*", command_output[0]):
                raise CommandError(command_error.group())

        return self.parse_output(command_output)

    def build_command(self) -> str:
        """Return the full command string."""
        return f"{self.prefix}\n"

    def parse_output(self, output: list[str]) -> T:  # noqa: ARG002
        """Parse command output."""
        # Disable mypy to have cleaner code in child classes.
        return None  # ty: ignore[invalid-explicit-return]


@dataclass
class CommandOutput:
    """Represent a command output."""


@dataclass
class Add(Command[None]):
    """Represent the add command."""

    prefix = "add"
    playlist_item: str

    def build_command(self) -> str:
        """Return the full command string."""
        playlist_item = check_no_line_break("playlist_item", self.playlist_item)
        return f"{self.prefix} {playlist_item}\n"


@dataclass
class Clear(Command[None]):
    """Represent the clear command."""

    prefix = "clear"


@dataclass
class Enqueue(Command[None]):
    """Represent the enqueue command."""

    prefix = "enqueue"
    playlist_item: str

    def build_command(self) -> str:
        """Return the full command string."""
        playlist_item = check_no_line_break("playlist_item", self.playlist_item)
        return f"{self.prefix} {playlist_item}\n"


@dataclass
class GetLengthOutput(CommandOutput):
    """Represent the get length command output."""

    length: int


@dataclass
class GetLength(Command[GetLengthOutput]):
    """Represent the get length command."""

    prefix = "get_length"

    def parse_output(self, output: list[str]) -> GetLengthOutput:
        """Parse command output."""
        try:
            if not (length_string := output[0]):
                return GetLengthOutput(length=0)
            length = int(length_string)
        except (IndexError, ValueError) as err:
            raise CommandParseError("Could not get length.") from err
        return GetLengthOutput(length=length)


@dataclass
class GetTimeOutput(CommandOutput):
    """Represent the get time command output."""

    time: int


@dataclass
class GetTime(Command[GetTimeOutput]):
    """Represent the get time command."""

    prefix = "get_time"

    def parse_output(self, output: list[str]) -> GetTimeOutput:
        """Parse command output."""
        try:
            if not (time_string := output[0]):
                return GetTimeOutput(time=0)
            time = int(time_string)
        except (IndexError, ValueError) as err:
            raise CommandParseError("Could not get time.") from err
        return GetTimeOutput(time=time)


@dataclass
class InfoOutput(CommandOutput):
    """Represent the info command output."""

    data: dict[str | int, dict[str, str | int | float]] = field(default_factory=dict)


@dataclass
class Info(Command[InfoOutput]):
    """Represent the info command."""

    prefix = "info"

    def parse_output(self, output: list[str]) -> InfoOutput:
        """Parse command output."""
        data: dict[str | int, dict[str, str | int | float]] = {}
        section: int | str = "unknown"
        # The key and the raw value of the last value line,
        # so that a value with a line break can be joined.
        last_value: tuple[str, str] | None = None
        # Output with no info line at all is not info output,
        # for example the late response of another command.
        has_info_line = False
        unexpected_line: str | None = None
        for line in output:
            has_info_line = has_info_line or line.startswith(("+----[", "|"))
            if line.startswith("+----[") and "end of stream info" in line:
                last_value = None
            elif line.startswith("+----["):
                # Example: "+----[ Stream 5 ]" or "+----[ Meta data ]"  # noqa: ERA001
                last_value = None
                section = _parse_info_section(line)
                data.setdefault(section, {})
            elif line.startswith("|"):
                # Example: "| Description: Closed captions 4"  # noqa: ERA001
                last_value = None
                key, separator, raw_value = line[2:].partition(":")
                if not separator:
                    continue
                key = key.strip()
                last_value = (key, raw_value)
                data.setdefault(section, {})[key] = _parse_info_value(raw_value)
            elif last_value is not None:
                # The line is a continuation of a value with a line break.
                key, raw_value = last_value
                raw_value = f"{raw_value}\n{line}"
                last_value = (key, raw_value)
                data[section][key] = _parse_info_value(raw_value)
            elif line:
                LOGGER.debug("Skipping unexpected line in info output: %s", line)
                if unexpected_line is None:
                    unexpected_line = line
        if not has_info_line and unexpected_line is not None:
            raise CommandParseError(
                f"Unexpected line in info output: {unexpected_line}",
            )
        return InfoOutput(data=data)


def _parse_info_section(line: str) -> int | str:
    """Parse the section name of an info section line.

    Use the second word of the name, for example "0" in "Stream 0",
    or the full name if it has one word.
    """
    words = line.removeprefix("+----[").replace("]", "").split()
    if not words:
        raise CommandParseError(f"Unexpected section in info output: {line}")
    section: int | str = words[1] if len(words) > 1 else words[0]
    with contextlib.suppress(ValueError):
        section = int(section)
    return section


def _parse_info_value(value: str) -> int | float | str:
    """Parse an info value."""
    try:
        return int(value)
    except ValueError:
        try:
            return float(value)
        except ValueError:
            return value.strip()


@dataclass
class PasswordOutput(CommandOutput):
    """Represent the password command output."""

    response: str


@dataclass
class Password(Command[PasswordOutput]):
    """Represent the password command."""

    log_command = False
    prefix = ""
    password: str
    read_terminator = "\n"

    def build_command(self) -> str:
        """Return the full command string."""
        password = check_password(self.password)
        return f"{self.prefix}{password}\n"

    def parse_output(self, output: list[str]) -> PasswordOutput:
        """Parse command output."""
        response: str = ""
        for line in output:
            if not line:
                continue
            response = line
            parsed_output = response.lower()
            if "wrong password" in parsed_output:
                raise AuthError("Failed to login to VLC.")
            if "welcome" not in parsed_output:
                raise CommandError(f"Unexpected password response: {response}")

        if not response:
            raise CommandError("Empty password response")
        return PasswordOutput(response)

    async def send(self, client: Client) -> PasswordOutput:
        """Send the command.

        Read the password prompt, write the password and read the response in
        one locked step. Skip the empty lines before the response line. After a
        wrong password, the new password prompt stays in the stream for the next
        login.

        Close the connection if the login fails for another reason than a wrong
        password, because the stream could then hold the rest of a reply that
        the next login or command would read.
        """
        # Check the password before the prompt is read,
        # so that a refused password does not consume the prompt.
        check_password(self.password)
        async with client.command_lock:
            writer = client._writer  # noqa: SLF001
            try:
                password_output = await self._login(client)
            except AuthError:
                raise
            except BaseException:
                if writer is not None:
                    client._close(writer)  # noqa: SLF001
                raise
        return password_output

    async def _login(self, client: Client) -> PasswordOutput:
        """Read the prompt, write the password and read the response."""
        await client.read("Password: ")
        await client.write(self.build_command())
        response = ""
        while not response.strip():
            response = await client.read(self.read_terminator)
        password_output = self.parse_output([response.rstrip("\r\n")])
        if DEFAULT_COMMAND_READ_TERMINATOR in password_output.response:
            # Older VLC versions put the command prompt on the welcome line.
            password_output.response = password_output.response.strip(
                DEFAULT_COMMAND_READ_TERMINATOR,
            )
        else:
            await client.read(DEFAULT_COMMAND_READ_TERMINATOR)
        return password_output


@dataclass
class Next(Command[None]):
    """Represent the next command."""

    prefix = "next"


@dataclass
class Pause(Command[None]):
    """Represent the pause command."""

    prefix = "pause"


@dataclass
class Play(Command[None]):
    """Represent the play command."""

    prefix = "play"


@dataclass
class Prev(Command[None]):
    """Represent the prev command."""

    prefix = "prev"


@dataclass
class Random(Command[None]):
    """Represent the random command."""

    prefix = "random"
    mode: Literal["on", "off"] | None = None
    VALID_MODES = (None, "on", "off")

    def build_command(self) -> str:
        """Return the full command string."""
        if self.mode not in self.VALID_MODES:
            raise CommandParameterError(f"Parameter mode not in {self.VALID_MODES}")
        mode = "" if self.mode is None else f" {self.mode}"
        return f"{self.prefix}{mode}\n"


@dataclass
class Repeat(Command[None]):
    """Represent the repeat command."""

    prefix = "repeat"
    mode: Literal["on", "off"] | None = None
    VALID_MODES = (None, "on", "off")

    def build_command(self) -> str:
        """Return the full command string."""
        if (_mode := self.mode) not in self.VALID_MODES:
            raise CommandParameterError(f"Parameter mode not in {self.VALID_MODES}")
        mode = "" if _mode is None else f" {_mode}"
        return f"{self.prefix}{mode}\n"


@dataclass
class Loop(Command[None]):
    """Represent the loop command."""

    prefix = "loop"
    mode: Literal["on", "off"] | None = None
    VALID_MODES = (None, "on", "off")

    def build_command(self) -> str:
        """Return the full command string."""
        if (_mode := self.mode) not in self.VALID_MODES:
            raise CommandParameterError(f"Parameter mode not in {self.VALID_MODES}")
        mode = "" if _mode is None else f" {_mode}"
        return f"{self.prefix}{mode}\n"


@dataclass
class Seek(Command[None]):
    """Represent the seek command."""

    prefix = "seek"
    seconds: int

    def build_command(self) -> str:
        """Return the full command string."""
        try:
            seconds = int(self.seconds)
        except (OverflowError, TypeError, ValueError) as err:
            raise CommandParameterError(
                f"Invalid seconds parameter: {self.seconds!r}",
            ) from err
        return f"{self.prefix} {seconds}\n"


@dataclass
class StatusOutput(CommandOutput):
    """Represent the status command output."""

    audio_volume: int
    state: str
    input_loc: str | None = None


@dataclass
class Status(Command[StatusOutput]):
    """Represent the status command."""

    prefix = "status"

    def parse_output(self, output: list[str]) -> StatusOutput:
        """Parse command output."""
        input_loc: str | None = None
        if len(output) == 3:
            input_loc_item = output.pop(0)
            input_loc = "%20".join(input_loc_item.split(" ")[3:-1])
        if len(output) != 2:
            raise CommandParseError("Could not get status.")
        try:
            audio_volume = int(float(output[0].split(" ")[3].replace(",", ".")))
            state = output[1].split(" ")[2]
        except (IndexError, OverflowError, ValueError) as err:
            raise CommandParseError("Could not get status.") from err
        return StatusOutput(audio_volume=audio_volume, state=state, input_loc=input_loc)


@dataclass
class Stop(Command[None]):
    """Represent the stop command."""

    prefix = "stop"


@dataclass
class VolumeOutput(CommandOutput):
    """Represent the volume command output."""

    audio_volume: int


@dataclass
class Volume(Command[VolumeOutput]):
    """Represent the volume command."""

    prefix = "volume"

    def parse_output(self, output: list[str]) -> VolumeOutput:
        """Parse command output."""
        try:
            audio_volume = int(float(output[0].replace(",", ".")))
        except (IndexError, OverflowError, ValueError) as err:
            raise CommandParseError("Could not get volume.") from err
        return VolumeOutput(audio_volume=audio_volume)


@dataclass
class SetVolume(Command[None]):
    """Represent the set volume command."""

    prefix = "volume"
    volume: int
    VALID_VOLUME = range(501)

    def build_command(self) -> str:
        """Return the full command string."""
        try:
            volume = int(self.volume)
        except (OverflowError, TypeError, ValueError) as err:
            raise CommandParameterError(
                f"Invalid volume parameter: {self.volume}",
            ) from err
        if volume not in self.VALID_VOLUME:
            raise CommandParameterError(f"Parameter volume not in {self.VALID_VOLUME}")
        return f"{self.prefix} {volume}\n"

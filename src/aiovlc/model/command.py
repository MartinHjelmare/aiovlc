"""Provide commands for aiovlc."""

from __future__ import annotations

from abc import ABC, abstractmethod
import asyncio
from collections.abc import Sequence
import contextlib
from dataclasses import dataclass, field
from decimal import Decimal
import math
from typing import TYPE_CHECKING, ClassVar, Literal, get_args

from aiovlc.const import LOGGER
from aiovlc.exceptions import (
    AuthError,
    CommandError,
    CommandParameterError,
    CommandParseError,
    ConnectError,
)

if TYPE_CHECKING:
    from aiovlc.client import Client

DEFAULT_COMMAND_READ_TERMINATOR = "> "
LINE_BREAKS = ("\r", "\n")
# The characters of an output line that an error message shows at most.
OUTPUT_LINE_LOG_LIMIT = 100
# VLC sends this reply to all connections when it shuts down.
SHUTDOWN_REPLY = "Shutting down."
SortKey = Literal["id", "title", "artist", "genre", "random", "duration", "album"]


def has_line_break(value: str) -> bool:
    """Return True if the value contains a line break.

    VLC runs each line as a command, so a line break in a parameter
    would let the text after it run as another command.
    """
    return any(line_break in value for line_break in LINE_BREAKS)


def is_utf8_text(value: str) -> bool:
    """Return True if the text can be encoded as UTF-8.

    A str can hold a lone surrogate, for example from os.fsdecode of a file
    name that is not valid UTF-8. Such a text can not be sent to VLC.
    """
    try:
        # Call str.encode, so that a str subclass can not override the check.
        str.encode(value, "utf-8")
    except UnicodeEncodeError:
        return False
    return True


def check_text(name: str, value: object) -> str:
    """Raise if a string parameter has a line break or is not valid UTF-8 text."""
    string_value = str(value)
    if has_line_break(string_value):
        raise CommandParameterError(f"Parameter {name} must not contain line breaks")
    if not is_utf8_text(string_value):
        raise CommandParameterError(f"Parameter {name} must be valid UTF-8 text")
    return string_value


def check_int(name: str, value: int) -> int:
    """Return the value as an integer, or raise if it can not be converted.

    The value can be of another type at runtime, for example text or None.
    """
    try:
        int_value = int(value)
        # An integer with too many digits can not be formatted as text.
        str(int_value)
    except (OverflowError, TypeError, ValueError) as err:
        raise CommandParameterError(
            f"Invalid {name} parameter: {_short_repr(value)}",
        ) from err
    return int_value


def _short_repr(value: object) -> str:
    """Return the repr of a value, or its type if the repr fails.

    The repr of an integer with too many digits raises ValueError.
    """
    try:
        return repr(value)
    except ValueError:
        return f"<{type(value).__name__} too large to show>"


def check_options(options: object) -> list[str]:
    """Return the playlist item options without the colon at the start.

    The options must be a sequence of strings, for example a list.
    VLC reads each option up to the next space, so an option must not
    contain white space. White space includes the line breaks. An option
    must also be valid UTF-8 text.
    """
    if options is None:
        return []
    if not isinstance(options, Sequence) or isinstance(
        options,
        (str, bytes, bytearray),
    ):
        raise CommandParameterError(
            f"Parameter options must be a sequence of strings: {_short_repr(options)}",
        )
    checked_options = []
    for option in options:
        if not isinstance(option, str):
            raise CommandParameterError(
                f"Invalid option parameter: {_short_repr(option)}",
            )
        string_option = option.removeprefix(":")
        if (
            not string_option
            or any(char.isspace() for char in string_option)
            or not is_utf8_text(string_option)
        ):
            raise CommandParameterError(
                f"Invalid option parameter: {_short_repr(option)}",
            )
        checked_options.append(string_option)
    return checked_options


def check_password(password: object) -> str:
    """Raise AuthError if the password has a line break or is not valid UTF-8.

    The error message does not contain the password.
    """
    string_password = str(password)
    if has_line_break(string_password):
        raise AuthError("The password must not contain line breaks.")
    if not is_utf8_text(string_password):
        raise AuthError("The password must be valid UTF-8 text.")
    return string_password


def is_error_line(line: str, command_line: str, *, free_text: bool = False) -> bool:
    """Return True if the line is an error line of VLC.

    VLC names the command in an error line, for example
    "Error in `add' lua/intf/cli.lua:185: ..." for a command without an argument,
    "Error in `volume abc' lua/modules/common.lua:207: ..." for a command with
    an argument, and "Unknown command `nope'. Type `help' for help." for an
    unknown command. VLC uses the main name of the command, also when the
    command line has an alias of it, for example "goto" for "gotoitem".

    If the first output line of the command is free text, for example a title,
    the line is an error only if it names the command that was sent. A title
    that starts with "Error in" is then output. The limit: a title that starts
    with an error line for the command, for example "Error in `get_title' x",
    is taken as an error.
    """
    if not free_text:
        return line.startswith(("Unknown command `", "Error in"))
    name = command_line.split(" ", maxsplit=1)[0].strip()
    return line.startswith(
        (
            f"Error in `{name}'",
            f"Error in `{name} ",
            f"Unknown command `{name}'",
        ),
    )


@dataclass
class Command[T](ABC):
    """Represent a VLC command."""

    log_command: ClassVar[bool] = True
    prefix: ClassVar[str]
    # True if the first output line can be any text, for example a title.
    # The prefix must then be the main name of the command, not an alias.
    free_text_output: ClassVar[bool] = False
    # Only Password uses it. Client reads each command response to the prompt.
    read_terminator: ClassVar[str] = DEFAULT_COMMAND_READ_TERMINATOR

    async def send(self, client: Client) -> T:
        """Send the command."""
        return await self._send_command(client)

    async def _send_command(self, client: Client) -> T:
        """Send the command.

        If the output can not be parsed, the client gets the stream in step
        again before the next command, see Client._send_command.
        """
        command_line = self.build_command()

        def parse(raw_output: str) -> T:
            """Raise CommandError for an error line, else parse the output."""
            command_output = raw_output.split("\r\n")[:-1]
            LOGGER.debug("Command output: %s", command_output)

            if command_output and is_error_line(
                command_output[0],
                command_line,
                free_text=self.free_text_output,
            ):
                raise CommandError(command_output[0])

            return self.parse_output(command_output)

        return await client._send_command(  # noqa: SLF001
            command_line,
            parse,
            log_command=self.log_command,
        )

    def build_command(self) -> str:
        """Return the full command string."""
        return f"{self.prefix}\n"

    @abstractmethod
    def parse_output(self, output: list[str]) -> T:
        """Parse command output."""


@dataclass
class CommandOutput:
    """Represent a command output."""


@dataclass
class NoOutputCommand(Command[None]):
    """Represent a VLC command without output."""

    async def send(self, client: Client) -> None:
        """Send the command.

        Output means that the client was out of step with VLC: the parser raises
        CommandParseError, and the client gets the stream in step again. VLC got
        the command, so the error is not raised, and a caller does not send the
        command again, for example a pause that toggles. The sync drops the
        reply of VLC to the command, so an error line of VLC for it, for example
        when nothing plays, is not raised then.
        """
        try:
            await self._send_command(client)
        except CommandParseError as err:
            LOGGER.debug("Command %s was sent when out of step: %s", self.prefix, err)

    def parse_output(self, output: list[str]) -> None:
        """Parse command output.

        VLC prints nothing for these commands, except an error line, which is
        raised before the parser. Output is then the rest of another response,
        which ended early, so the client is out of step with VLC.
        """
        if output:
            raise CommandParseError(
                f"Unexpected output of command {self.prefix}: "
                f"{output[0][:OUTPUT_LINE_LOG_LIMIT]!r}",
            )


@dataclass
class ClosingCommand(Command[None]):
    """Represent a command after which VLC closes the connection.

    VLC sends the reply and then closes the connection, with no prompt.
    """

    reply: ClassVar[str]

    async def send(self, client: Client) -> None:
        """Send the command and close the connection."""
        raw_output = await client._send_closing_command(  # noqa: SLF001
            self.build_command(),
        )
        command_output = raw_output.split("\r\n")
        # The reply of VLC ends with a line break. A prompt at the end, from a
        # server that does not close the connection, stays in the output, so
        # that the output is not the reply.
        if command_output[-1] == "":
            command_output.pop()
        LOGGER.debug("Command output: %s", command_output)
        self.parse_output(command_output)

    def parse_output(self, output: list[str]) -> None:
        """Raise CommandError if the output is not the reply.

        Raise with the first line if it is an error or the unknown command
        text, as for the other commands.
        """
        if output == [self.reply]:
            return
        if output and output[0].startswith(("Unknown command `", "Error in")):
            raise CommandError(output[0])
        raise CommandError(f"Unexpected {self.prefix} response: {output}")


@dataclass
class PlaylistItemCommand(NoOutputCommand):
    """Represent a command that adds a playlist item.

    Each option is sent as " :option" after the item, for example
    "start-time=10" or ":no-video". VLC cuts the item at the first " :",
    a space and a colon, so an item that contains " :" can not be added.
    """

    playlist_item: str
    options: Sequence[str] | None = None

    def build_command(self) -> str:
        """Return the full command string."""
        playlist_item = check_text("playlist_item", self.playlist_item)
        options = "".join(f" :{option}" for option in check_options(self.options))
        return f"{self.prefix} {playlist_item}{options}\n"


@dataclass
class ModeCommand(NoOutputCommand):
    """Represent a command that turns a mode on, off or toggles it."""

    VALID_MODES: ClassVar[tuple[str | None, ...]] = (None, "on", "off")
    mode: Literal["on", "off"] | None = None

    def build_command(self) -> str:
        """Return the full command string."""
        if self.mode not in self.VALID_MODES:
            raise CommandParameterError(f"Parameter mode not in {self.VALID_MODES}")
        mode = "" if self.mode is None else f" {self.mode}"
        return f"{self.prefix}{mode}\n"


@dataclass
class Add(PlaylistItemCommand):
    """Represent the add command."""

    prefix = "add"


def _parse_index_output(output: list[str], name: str) -> int:
    """Parse output with one line that is an integer index.

    Unlike _parse_integer_output, empty output is an error, because VLC
    always gives the index while something plays.
    """
    match output:
        case [value_string]:
            try:
                return int(value_string)
            except ValueError as err:
                raise CommandParseError(f"Could not get {name}.") from err
    raise CommandParseError(f"Could not get {name}.")


# VLC keeps a title or chapter index in 32 bits.
MAX_INDEX = 2**31 - 1


def _check_index(name: str, value: int) -> int:
    """Convert an index parameter to an integer from 0 to MAX_INDEX."""
    try:
        index = int(value)
    except (OverflowError, TypeError, ValueError) as err:
        raise CommandParameterError(f"Invalid {name} parameter: {value!r}") from err
    if not 0 <= index <= MAX_INDEX:
        raise CommandParameterError(
            f"Parameter {name} not in range(0, {MAX_INDEX + 1})",
        )
    return index


@dataclass
class ChapterOutput(CommandOutput):
    """Represent the chapter command output."""

    chapter: int


@dataclass
class Chapter(Command[ChapterOutput]):
    """Represent the chapter command, which gets the current chapter.

    The value is the chapter that VLC stored last. After a set, a next or a
    previous chapter, it can be a chapter that does not exist or a negative value.

    VLC gives an error when nothing plays.
    """

    prefix = "chapter"

    def parse_output(self, output: list[str]) -> ChapterOutput:
        """Parse command output."""
        return ChapterOutput(chapter=_parse_index_output(output, "chapter"))


@dataclass
class SetChapter(NoOutputCommand):
    """Represent the chapter command with a parameter to set the chapter.

    VLC gives no error for a chapter that does not exist.
    """

    prefix = "chapter"
    chapter: int

    def build_command(self) -> str:
        """Return the full command string."""
        chapter = _check_index("chapter", self.chapter)
        return f"{self.prefix} {chapter}\n"


@dataclass
class ChapterNext(NoOutputCommand):
    """Represent the chapter_n command, which goes to the next chapter."""

    prefix = "chapter_n"


@dataclass
class ChapterPrev(NoOutputCommand):
    """Represent the chapter_p command, which goes to the previous chapter."""

    prefix = "chapter_p"


@dataclass
class Clear(NoOutputCommand):
    """Represent the clear command."""

    prefix = "clear"


@dataclass
class Enqueue(PlaylistItemCommand):
    """Represent the enqueue command."""

    prefix = "enqueue"


@dataclass
class Faster(NoOutputCommand):
    """Represent the faster command, which makes the playback rate faster."""

    prefix = "faster"


@dataclass
class FastForward(NoOutputCommand):
    """Represent the fastforward command.

    The command makes an extra short jump forward in the stream.
    It does not change the playback rate, which the VLC help text says.
    """

    prefix = "fastforward"


@dataclass
class Frame(NoOutputCommand):
    """Represent the frame command.

    The command pauses the stream. Each more call shows the next frame.
    VLC returns an error when there is no input.
    """

    prefix = "frame"


@dataclass
class Fullscreen(ModeCommand):
    """Represent the fullscreen command.

    VLC gives an error when there is no video output.
    """

    prefix = "fullscreen"


def _parse_integer_output(output: list[str], name: str) -> int:
    """Parse output with one integer. Empty output is zero."""
    try:
        return int(value_string) if (value_string := output[0]) else 0
    except (IndexError, ValueError) as err:
        raise CommandParseError(f"Could not get {name}.") from err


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
        return GetLengthOutput(length=_parse_integer_output(output, "length"))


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
        return GetTimeOutput(time=_parse_integer_output(output, "time"))


@dataclass
class GetTitleOutput(CommandOutput):
    """Represent the get title command output."""

    title: str


@dataclass
class GetTitle(Command[GetTitleOutput]):
    """Represent the get title command.

    The title is the title in the metadata of the current item, or the file
    name. It is an empty string when nothing plays.
    """

    prefix = "get_title"
    free_text_output = True

    def parse_output(self, output: list[str]) -> GetTitleOutput:
        """Parse command output.

        VLC sends a line break in a title as it is. A line feed stays in
        the line. A title with a carriage return and a line feed is on more
        than one output line, and the lines are joined with a line feed.
        """
        if not output:
            raise CommandParseError("Could not get title.")
        return GetTitleOutput(title="\n".join(output))


@dataclass
class Hotkey(NoOutputCommand):
    """Represent the hotkey command, which runs a VLC action.

    The name is a VLC action name, with or without the prefix "key-",
    for example "vol-up" or "key-vol-up". The action runs as if the user
    pressed its key.
    """

    prefix = "hotkey"
    name: str
    ERROR_PREFIXES: ClassVar[tuple[str, ...]] = (
        "Unknown hotkey",
        "Please specify a hotkey",
    )

    def build_command(self) -> str:
        """Return the full command string.

        VLC reads the rest of the line as the name, so the name must not
        contain white space. White space includes the line breaks.
        VLC action names are printable ASCII text.
        """
        if not isinstance(self.name, str):
            raise CommandParameterError(
                f"Invalid name parameter: {_short_repr(self.name)}",
            )
        # Send the checked text, not the parameter, which could be a str subclass.
        name = str.__str__(self.name)
        if (
            not name
            or not name.isascii()
            or not name.isprintable()
            or any(char.isspace() for char in name)
        ):
            raise CommandParameterError(f"Invalid name parameter: {name!r}")
        return f"{self.prefix} {name}\n"

    def parse_output(self, output: list[str]) -> None:
        """Parse command output.

        VLC returns an error text without "Error in" for a name that it does
        not know and for a missing name.
        """
        if output and output[0].startswith(self.ERROR_PREFIXES):
            raise CommandError(output[0])
        super().parse_output(output)


@dataclass
class InfoOutput(CommandOutput):
    """Represent the info command output."""

    data: dict[str | int, dict[str, str]] = field(default_factory=dict)


@dataclass
class Info(Command[InfoOutput]):
    """Represent the info command."""

    prefix = "info"

    def parse_output(self, output: list[str]) -> InfoOutput:
        """Parse command output."""
        data: dict[str | int, dict[str, str]] = {}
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
                data.setdefault(section, {})[key] = raw_value.strip()
            elif last_value is not None:
                # The line is a continuation of a value with a line break.
                key, raw_value = last_value
                raw_value = f"{raw_value}\n{line}"
                last_value = (key, raw_value)
                data[section][key] = raw_value.strip()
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


@dataclass
class IsPlayingOutput(CommandOutput):
    """Represent the is playing command output."""

    is_playing: bool


@dataclass
class IsPlaying(Command[IsPlayingOutput]):
    """Represent the is playing command.

    VLC says that the stream is playing also when it is paused.
    """

    prefix = "is_playing"

    def parse_output(self, output: list[str]) -> IsPlayingOutput:
        """Parse command output."""
        match output:
            case ["1"]:
                return IsPlayingOutput(is_playing=True)
            case ["0"]:
                return IsPlayingOutput(is_playing=False)
        raise CommandParseError("Could not get is playing.")


@dataclass
class ListValueChoice:
    """Represent a choice of a list value command.

    The value is the text that VLC prints. It can be empty, for example
    for the default aspect ratio.

    The current choice is the one with " *" at the end of the line, so a
    label that ends with " *" also makes a choice current. A list can have no
    current choice, for example after a value that is not a choice was set.
    """

    value: str
    label: str
    current: bool


@dataclass
class ListValueOutput(CommandOutput):
    """Represent the output of a list value command.

    The list is empty when nothing plays or when the output, for example
    the video output, does not exist.
    """

    choices: list[ListValueChoice] = field(default_factory=list)


def _parse_list_value_output(output: list[str]) -> ListValueOutput:
    """Parse the output of a list value command.

    Example output:
    "+----[ audio-es ]"
    "| -1 - Disable"
    "| 1 - Track 1 - [English] *"
    "+----[ end of audio-es ]"

    The current choice ends with " *". The label can contain " - ",
    so the line is split on the first " - ".
    """
    choices: list[ListValueChoice] = []
    for line in output:
        if not line or line.startswith("+----["):
            continue
        if not line.startswith("| "):
            raise CommandParseError(f"Unexpected line in list value output: {line}")
        text = line[2:]
        current = text.endswith(" *")
        text = text.removesuffix(" *")
        value, separator, label = text.partition(" - ")
        if not separator:
            raise CommandParseError(f"Unexpected line in list value output: {line}")
        choices.append(ListValueChoice(value=value, label=label, current=current))
    return ListValueOutput(choices=choices)


@dataclass
class ListValueCommand(Command[ListValueOutput]):
    """Represent a command that lists the choices of a VLC setting."""

    def parse_output(self, output: list[str]) -> ListValueOutput:
        """Parse command output."""
        return _parse_list_value_output(output)


@dataclass
class SetListValueCommand[V](NoOutputCommand):
    """Represent a command that sets a VLC setting to a value.

    VLC gives no error for a value that is not a choice of the setting.
    """

    parameter: ClassVar[str]
    value: V

    def build_command(self) -> str:
        """Return the full command string."""
        return f"{self.prefix} {self.format_value()}\n"

    @abstractmethod
    def format_value(self) -> str:
        """Check the value and return it as text."""


@dataclass
class SetIntListValueCommand(SetListValueCommand[int]):
    """Represent a command that sets a VLC setting to an integer."""

    def format_value(self) -> str:
        """Check the value and return it as text."""
        return str(check_int(self.parameter, self.value))


@dataclass
class SetFloatListValueCommand(SetListValueCommand[float]):
    """Represent a command that sets a VLC setting to a number more than zero."""

    def format_value(self) -> str:
        """Check the value and return it as text.

        The text has a dot, no exponent and no trailing zeros.
        """
        try:
            value = float(self.value)
        except (OverflowError, TypeError, ValueError) as err:
            raise CommandParameterError(
                f"Invalid {self.parameter} parameter: {_short_repr(self.value)}",
            ) from err
        if not math.isfinite(value) or value <= 0:
            raise CommandParameterError(
                f"Parameter {self.parameter} must be a finite number more than 0: "
                f"{_short_repr(self.value)}",
            )
        text = format(Decimal(repr(value)), "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return text


@dataclass
class SetTextListValueCommand(SetListValueCommand[str]):
    """Represent a command that sets a VLC setting to a text value.

    VLC reads the value to the end of the line, but the values of these
    settings have no white space, so a value with white space is refused.
    A value that is not valid UTF-8 text is also refused.
    """

    def format_value(self) -> str:
        """Check the value and return it."""
        if (
            not isinstance(self.value, str)
            or not self.value
            or any(char.isspace() for char in self.value)
            or not is_utf8_text(self.value)
        ):
            raise CommandParameterError(
                f"Invalid {self.parameter} parameter: {_short_repr(self.value)}",
            )
        # Send a str, not the parameter, which could be a str subclass.
        return str.__str__(self.value)


@dataclass
class AudioTrack(ListValueCommand):
    """Represent the atrack command, which lists the audio tracks."""

    prefix = "atrack"


@dataclass
class SetAudioTrack(SetIntListValueCommand):
    """Represent the atrack command, which sets the audio track. -1 disables it."""

    prefix = "atrack"
    parameter = "track_id"


@dataclass
class VideoTrack(ListValueCommand):
    """Represent the vtrack command, which lists the video tracks."""

    prefix = "vtrack"


@dataclass
class SetVideoTrack(SetIntListValueCommand):
    """Represent the vtrack command, which sets the video track. -1 disables it."""

    prefix = "vtrack"
    parameter = "track_id"


@dataclass
class SubtitleTrack(ListValueCommand):
    """Represent the strack command, which lists the subtitle tracks."""

    prefix = "strack"


@dataclass
class SetSubtitleTrack(SetIntListValueCommand):
    """Represent the strack command, which sets the subtitle track. -1 disables it."""

    prefix = "strack"
    parameter = "track_id"


@dataclass
class AudioChannel(ListValueCommand):
    """Represent the achan command, which lists the audio channel modes."""

    prefix = "achan"


@dataclass
class SetAudioChannel(SetIntListValueCommand):
    """Represent the achan command, which sets the audio channel mode."""

    prefix = "achan"
    parameter = "mode"


@dataclass
class VideoRatio(ListValueCommand):
    """Represent the vratio command, which lists the aspect ratios."""

    prefix = "vratio"


@dataclass
class SetVideoRatio(SetTextListValueCommand):
    """Represent the vratio command, which sets the aspect ratio, for example 16:9.

    The Default choice has an empty value and can not be set with this command.
    """

    prefix = "vratio"
    parameter = "ratio"


@dataclass
class VideoCrop(ListValueCommand):
    """Represent the vcrop command, which lists the crop ratios."""

    prefix = "vcrop"


@dataclass
class SetVideoCrop(SetTextListValueCommand):
    """Represent the vcrop command, which sets the crop ratio, for example 4:3.

    The Default choice has an empty value and can not be set with this command.
    """

    prefix = "vcrop"
    parameter = "crop"


@dataclass
class VideoZoom(ListValueCommand):
    """Represent the vzoom command, which lists the zoom factors."""

    prefix = "vzoom"


@dataclass
class SetVideoZoom(SetFloatListValueCommand):
    """Represent the vzoom command, which sets the zoom factor, for example 0.5."""

    prefix = "vzoom"
    parameter = "zoom"


@dataclass
class VideoDeinterlace(ListValueCommand):
    """Represent the vdeinterlace command, which lists the deinterlace states."""

    prefix = "vdeinterlace"


@dataclass
class SetVideoDeinterlace(SetIntListValueCommand):
    """Represent the vdeinterlace command, which sets deinterlace.

    0 is off, 1 is on and -1 is automatic.
    """

    prefix = "vdeinterlace"
    parameter = "mode"


@dataclass
class VideoDeinterlaceMode(ListValueCommand):
    """Represent the vdeinterlace_mode command, which lists the deinterlace modes."""

    prefix = "vdeinterlace_mode"


@dataclass
class SetVideoDeinterlaceMode(SetTextListValueCommand):
    """Represent the vdeinterlace_mode command, which sets the deinterlace mode.

    Example modes: auto, blend, yadif.
    """

    prefix = "vdeinterlace_mode"
    parameter = "mode"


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
            if response == SHUTDOWN_REPLY:
                raise ConnectError("VLC is shutting down")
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

        The login is for the connection that the client has when login is
        called. connect() and disconnect() do not wait for the command lock. If
        one of them replaces or closes the connection while the login waits for
        its turn or during the login, raise ConnectError and do no more steps,
        so that the password is not written to a new connection and its replies
        are not read.

        Close the connection if the login fails for another reason than a wrong
        password, because the stream could then hold the rest of a reply that
        the next login or command would read. A new connection stays open.
        After a correct login, the connection is logged in, and the client can
        send commands.

        Raise ConnectError if VLC replies that it is shutting down, because VLC
        then closes the connection.

        The login has one time limit, the client timeout, from when it gets the
        command lock. Raise ConnectError and close the connection if the login
        takes longer, for example when the server sends empty lines without end.
        """
        # Check the password before the prompt is read,
        # so that a refused password does not consume the prompt.
        check_password(self.password)
        if (writer := client._writer) is None:  # noqa: SLF001
            raise ConnectError("Client is not connected")
        async with client.command_lock:
            if client._writer is None:  # noqa: SLF001
                raise ConnectError("Client is not connected")
            if client._writer is not writer:  # noqa: SLF001
                raise ConnectError(
                    "Client connection was replaced while the login waited",
                )
            try:
                # One time limit for the full login, as for a command response,
                # so that a server that sends empty lines can not keep the login
                # and the command lock without end. The reads and the write
                # turn their own timeouts into ConnectError, so a TimeoutError
                # here is the time limit of the login.
                async with asyncio.timeout(client.timeout):
                    password_output = await self._login(client, writer)
            except AuthError:
                raise
            except TimeoutError as err:
                client._close(writer)  # noqa: SLF001
                raise ConnectError(
                    client._error_message("Failed to login", err),  # noqa: SLF001
                ) from err
            except BaseException:
                client._close(writer)  # noqa: SLF001
                raise
            client._set_logged_in()  # noqa: SLF001
        return password_output

    async def _login(
        self,
        client: Client,
        writer: asyncio.StreamWriter,
    ) -> PasswordOutput:
        """Read the prompt, write the password and read the response.

        Check after each step that the client has the same connection.
        """

        def check_connection() -> None:
            """Raise ConnectError if the connection of the login is not current."""
            if client._writer is not writer:  # noqa: SLF001
                raise ConnectError(
                    "Client connection was closed or replaced during the login",
                )

        await client.read("Password: ")
        check_connection()
        await client.write(self.build_command())
        check_connection()
        response = ""
        while not response.strip():
            response = await client.read(self.read_terminator)
            check_connection()
        password_output = self.parse_output([response.rstrip("\r\n")])
        if DEFAULT_COMMAND_READ_TERMINATOR in password_output.response:
            # Older VLC versions put the command prompt on the welcome line.
            password_output.response = password_output.response.strip(
                DEFAULT_COMMAND_READ_TERMINATOR,
            )
        else:
            await client.read(DEFAULT_COMMAND_READ_TERMINATOR)
            check_connection()
        return password_output


@dataclass
class Next(NoOutputCommand):
    """Represent the next command."""

    prefix = "next"


@dataclass
class Normal(NoOutputCommand):
    """Represent the normal command, which sets the playback rate to normal."""

    prefix = "normal"


@dataclass
class Pause(NoOutputCommand):
    """Represent the pause command."""

    prefix = "pause"


@dataclass
class Play(NoOutputCommand):
    """Represent the play command."""

    prefix = "play"


@dataclass
class Prev(NoOutputCommand):
    """Represent the prev command."""

    prefix = "prev"


@dataclass
class Random(ModeCommand):
    """Represent the random command."""

    prefix = "random"


@dataclass
class Repeat(ModeCommand):
    """Represent the repeat command."""

    prefix = "repeat"


@dataclass
class Logout(ClosingCommand):
    """Represent the logout command, after which VLC closes the connection."""

    prefix = "logout"
    reply = "Bye-bye!"


@dataclass
class Loop(ModeCommand):
    """Represent the loop command."""

    prefix = "loop"


@dataclass
class Rewind(NoOutputCommand):
    """Represent the rewind command.

    The command makes an extra short jump back in the stream.
    It does not change the playback rate, which the VLC help text says.
    """

    prefix = "rewind"


@dataclass
class Seek(NoOutputCommand):
    """Represent the seek command with an absolute position in seconds.

    VLC reads a negative value as a relative seek, so it is refused.
    Use SeekRelative to move relative to the current time.
    """

    prefix = "seek"
    seconds: int

    def build_command(self) -> str:
        """Return the full command string."""
        seconds = check_int("seconds", self.seconds)
        # Check the value before int() cuts it, so -0.5 is refused too.
        try:
            negative = bool(self.seconds < 0)
        except TypeError:
            negative = seconds < 0
        if negative:
            raise CommandParameterError(
                f"Parameter seconds must be 0 or more: {_short_repr(self.seconds)}",
            )
        return f"{self.prefix} {seconds}\n"


@dataclass
class SeekRelative(NoOutputCommand):
    """Represent the seek command with seconds relative to the current time."""

    prefix = "seek"
    seconds: int

    def build_command(self) -> str:
        """Return the full command string."""
        seconds = check_int("seconds", self.seconds)
        return f"{self.prefix} {seconds:+d}\n"


@dataclass
class SeekPercent(NoOutputCommand):
    """Represent the seek command with a position in percent of the length.

    The position is relative to the current position if relative is True.
    """

    prefix = "seek"
    percent: float
    relative: bool = False

    def build_command(self) -> str:
        """Return the full command string."""
        try:
            percent = float(self.percent)
        except (OverflowError, TypeError, ValueError) as err:
            raise CommandParameterError(
                f"Invalid percent parameter: {_short_repr(self.percent)}",
            ) from err
        minimum = -100 if self.relative else 0
        if not math.isfinite(percent) or not minimum <= percent <= 100:
            raise CommandParameterError(
                f"Parameter percent not in {minimum} to 100: {self.percent!r}",
            )
        # Send max 3 decimals, with no exponent, no trailing zeros and no -0.
        percent = round(percent, 3) + 0.0
        text = f"{abs(percent):.3f}".rstrip("0").rstrip(".")
        if self.relative:
            text = f"{'-' if percent < 0 else '+'}{text}"
        return f"{self.prefix} {text}%\n"


def _parse_audio_volume_line(line: str) -> int:
    """Parse a line like "( audio volume: 13 )".

    Raise IndexError, OverflowError or ValueError if the line can not be parsed.
    """
    return int(float(line.split(" ")[3].replace(",", ".")))


@dataclass
class SetRate(NoOutputCommand):
    """Represent the rate command, which sets the playback rate.

    The rate is a setting of the playlist. It stays for the next items,
    until the normal command or another rate. VLC 3 can not return the rate.
    VLC limits the rate that it plays at, so a very high or low rate plays
    at the limit.
    """

    prefix = "rate"
    rate: float

    def build_command(self) -> str:
        """Return the full command string."""
        try:
            rate = float(self.rate)
        except (OverflowError, TypeError, ValueError) as err:
            raise CommandParameterError(
                f"Invalid rate parameter: {_short_repr(self.rate)}",
            ) from err
        if not math.isfinite(rate) or rate <= 0:
            raise CommandParameterError(
                f"Parameter rate must be a finite number above 0: {rate}",
            )
        return f"{self.prefix} {_format_decimal(rate)}\n"


def _format_decimal(value: float) -> str:
    """Format a float with a dot, with no exponent and no trailing zeros.

    VLC reads a number with a dot as the decimal separator,
    and does not read an exponent.
    """
    text = format(Decimal(repr(value)), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


@dataclass
class Shutdown(ClosingCommand):
    """Represent the shutdown command, which stops VLC.

    VLC sends the reply to all connections and closes them.
    """

    prefix = "shutdown"
    reply = SHUTDOWN_REPLY


@dataclass
class Slower(NoOutputCommand):
    """Represent the slower command, which makes the playback rate slower."""

    prefix = "slower"


@dataclass
class Sort(NoOutputCommand):
    """Represent the sort command, which sorts the playlist by a key."""

    prefix = "sort"
    key: SortKey
    VALID_KEYS: ClassVar[tuple[SortKey, ...]] = get_args(SortKey)

    def build_command(self) -> str:
        """Return the full command string."""
        if self.key not in self.VALID_KEYS:
            raise CommandParameterError(f"Parameter key not in {self.VALID_KEYS}")
        # Send the valid key, not the parameter, which could be a str subclass.
        key = self.VALID_KEYS[self.VALID_KEYS.index(self.key)]
        return f"{self.prefix} {key}\n"


@dataclass
class Snapshot(NoOutputCommand):
    """Represent the snapshot command.

    VLC writes the snapshot file on its host and does not give the path.
    """

    prefix = "snapshot"


@dataclass
class StatsOutput(CommandOutput):
    """Represent the stats command output."""

    input_bytes_read: int  # KiB
    input_bitrate: int  # kb/s
    demux_bytes_read: int  # KiB
    demux_bitrate: int  # kb/s
    demux_corrupted: int
    discontinuities: int
    video_decoded: int
    frames_displayed: int
    frames_lost: int
    audio_decoded: int
    buffers_played: int
    buffers_lost: int


@dataclass
class Stats(Command[StatsOutput | None]):
    """Represent the stats command.

    The output is None when nothing plays.
    """

    prefix = "stats"
    # The labels of the output lines and the fields that they give.
    # Lines with other labels are skipped, for example the lines that
    # other VLC versions add.
    FIELDS: ClassVar[dict[str, str]] = {
        "input bytes read": "input_bytes_read",
        "input bitrate": "input_bitrate",
        "demux bytes read": "demux_bytes_read",
        "demux bitrate": "demux_bitrate",
        "demux corrupted": "demux_corrupted",
        "discontinuities": "discontinuities",
        "video decoded": "video_decoded",
        "frames displayed": "frames_displayed",
        "frames lost": "frames_lost",
        "audio decoded": "audio_decoded",
        "buffers played": "buffers_played",
        "buffers lost": "buffers_lost",
    }

    def parse_output(self, output: list[str]) -> StatsOutput | None:
        """Parse command output.

        Example line: "| input bytes read :      228 KiB"
        """
        if not output:
            return None
        values: dict[str, int] = {}
        for line in output:
            if not line.startswith("| "):
                continue
            label, separator, raw_value = line[2:].partition(":")
            if not separator or (name := self.FIELDS.get(label.strip())) is None:
                continue
            try:
                values[name] = int(raw_value.split()[0])
            except (IndexError, ValueError) as err:
                raise CommandParseError(
                    f"Could not get stats: invalid value for {name}: "
                    f"{raw_value.strip()}",
                ) from err
        for name in self.FIELDS.values():
            if name not in values:
                raise CommandParseError(f"Could not get stats: missing {name}.")
        return StatsOutput(**values)


_STATUS_INPUT_PREFIX = "( new input: "
_STATUS_INPUT_SUFFIX = " )"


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
        """Parse command output.

        VLC writes the input location first, if there is an input, then the
        audio volume and the state. The location is the URI without
        percent-encoding, so a line break in a file name splits it over more
        lines. The last two lines are the audio volume and the state, and the
        lines before them are the input location. Only the spaces in the
        location are encoded, as %20. A line break stays as it is.
        """
        if len(output) < 2:
            raise CommandParseError("Could not get status.")
        *input_lines, audio_volume_line, state_line = output
        input_loc: str | None = None
        if input_lines:
            input_item = "\r\n".join(input_lines)
            if not (
                input_item.startswith(_STATUS_INPUT_PREFIX)
                and input_item.endswith(_STATUS_INPUT_SUFFIX)
            ):
                raise CommandParseError("Could not get status.")
            input_loc = input_item[
                len(_STATUS_INPUT_PREFIX) : -len(_STATUS_INPUT_SUFFIX)
            ].replace(" ", "%20")
        try:
            audio_volume = _parse_audio_volume_line(audio_volume_line)
            state = state_line.split(" ")[2]
        except (IndexError, OverflowError, ValueError) as err:
            raise CommandParseError("Could not get status.") from err
        return StatusOutput(audio_volume=audio_volume, state=state, input_loc=input_loc)


@dataclass
class Stop(NoOutputCommand):
    """Represent the stop command."""

    prefix = "stop"


@dataclass
class TitleOutput(CommandOutput):
    """Represent the title command output."""

    title: int


@dataclass
class Title(Command[TitleOutput]):
    """Represent the title command, which gets the current title.

    The value is the title that VLC stored last. After a set, a next or a
    previous title, it can be a title that does not exist or a negative value.

    A title is a part of a disc, for example a DVD. This is not the
    title in the metadata, which the get_title command gives.
    VLC gives an error when nothing plays.
    """

    prefix = "title"

    def parse_output(self, output: list[str]) -> TitleOutput:
        """Parse command output."""
        return TitleOutput(title=_parse_index_output(output, "title"))


@dataclass
class SetTitle(NoOutputCommand):
    """Represent the title command with a parameter to set the title.

    VLC gives no error for a title that does not exist.
    """

    prefix = "title"
    title: int

    def build_command(self) -> str:
        """Return the full command string."""
        title = _check_index("title", self.title)
        return f"{self.prefix} {title}\n"


@dataclass
class TitleNext(NoOutputCommand):
    """Represent the title_n command, which goes to the next title."""

    prefix = "title_n"


@dataclass
class TitlePrev(NoOutputCommand):
    """Represent the title_p command, which goes to the previous title."""

    prefix = "title_p"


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
class SetVolume(NoOutputCommand):
    """Represent the set volume command."""

    prefix = "volume"
    volume: int
    VALID_VOLUME: ClassVar[range] = range(501)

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


@dataclass
class ChangeVolume(NoOutputCommand):
    """Represent the volume command with a change relative to the current volume."""

    prefix = "volume"
    delta: int

    def build_command(self) -> str:
        """Return the full command string."""
        delta = check_int("delta", self.delta)
        return f"{self.prefix} {delta:+d}\n"


@dataclass
class VolumeStepCommand(Command[VolumeOutput]):
    """Represent a command that changes the volume in steps.

    VLC changes the volume by the volume step of its configuration for each
    step, 12.8 (256 / 20) by default, and prints the new volume.
    """

    steps: int = 1

    def build_command(self) -> str:
        """Return the full command string."""
        steps = check_int("steps", self.steps)
        if steps < 1:
            raise CommandParameterError(
                f"Parameter steps must be 1 or more: {self.steps!r}",
            )
        return f"{self.prefix} {steps}\n"

    def parse_output(self, output: list[str]) -> VolumeOutput:
        """Parse command output."""
        try:
            line = output[0]
            if not line.startswith("( audio volume: "):
                raise ValueError(line)  # noqa: TRY301
            audio_volume = _parse_audio_volume_line(line)
        except (IndexError, OverflowError, ValueError) as err:
            raise CommandParseError("Could not get volume.") from err
        return VolumeOutput(audio_volume=audio_volume)


@dataclass
class VolumeUp(VolumeStepCommand):
    """Represent the volup command."""

    prefix = "volup"


@dataclass
class VolumeDown(VolumeStepCommand):
    """Represent the voldown command."""

    prefix = "voldown"

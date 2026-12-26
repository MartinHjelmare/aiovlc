"""Test the CLI."""

from collections.abc import Generator
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from typer.testing import CliRunner

from aiovlc.cli import app
from aiovlc.const import LOGGER
from aiovlc.exceptions import AIOVLCError

runner = CliRunner(env={"TERM": "dumb", "COLUMNS": "200"})


@pytest.fixture(name="logger_level")
def logger_level_fixture() -> Generator[None]:
    """Restore the level of the aiovlc logger after the test."""
    level = LOGGER.level
    with patch("aiovlc.cli.logging.basicConfig"):
        yield
    LOGGER.setLevel(level)


@pytest.fixture(name="vlc_client")
def vlc_client_fixture() -> Generator[MagicMock]:
    """Mock the client that the CLI uses."""
    vlc_client = MagicMock()
    vlc_client.__aenter__ = AsyncMock(return_value=vlc_client)
    vlc_client.__aexit__ = AsyncMock(return_value=None)
    vlc_client.login = AsyncMock()
    with patch("aiovlc.cli.Client", return_value=vlc_client):
        yield vlc_client


def test_help() -> None:
    """The help message shows the options and the client command."""
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "--debug" in result.stdout
    assert "client" in result.stdout
    assert "Start a client." in result.stdout


def test_no_args_shows_help() -> None:
    """The CLI shows the help message when no command is given."""
    result = runner.invoke(app, [])
    assert "Usage:" in result.output
    assert "client" in result.output


def test_client_help() -> None:
    """The client command has a help message."""
    result = runner.invoke(app, ["--debug", "client", "--help"])
    assert result.exit_code == 0
    assert "--password" in result.stdout
    assert "--host" in result.stdout
    assert "--port" in result.stdout


@pytest.mark.usefixtures("logger_level")
@pytest.mark.parametrize(
    ("args", "level"),
    [
        (["--debug"], logging.DEBUG),
        ([], logging.NOTSET),
    ],
)
def test_debug(
    vlc_client: MagicMock,
    args: list[str],
    level: int,
) -> None:
    """The debug option sets the level of the aiovlc logger."""
    LOGGER.setLevel(logging.NOTSET)
    vlc_client.login.side_effect = AIOVLCError("boom")

    result = runner.invoke(app, [*args, "client", "--password", "test-password"])

    assert result.exit_code == 0
    assert LOGGER.level == level

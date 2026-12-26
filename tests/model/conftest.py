"""Provide fixtures for the command tests."""

from __future__ import annotations

from collections.abc import Generator
from unittest.mock import AsyncMock, patch

import pytest

from aiovlc.client import Client


@pytest.fixture(autouse=True)
def mock_sync() -> Generator[AsyncMock]:
    """Mock the sync that the client sends after output that can not be parsed.

    The command tests test the parsing of the output, with one command and one
    response. The sync is tested in tests/test_client.py.
    """
    with patch.object(Client, "_sync", autospec=True) as mock:
        yield mock

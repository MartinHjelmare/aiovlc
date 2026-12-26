"""Control VLC over telnet connection using asyncio."""

from .client import Client
from .exceptions import (
    AIOVLCError,
    AuthError,
    CommandError,
    CommandParameterError,
    CommandParseError,
    ConnectError,
    ConnectReadError,
)

__all__ = [
    "AIOVLCError",
    "AuthError",
    "Client",
    "CommandError",
    "CommandParameterError",
    "CommandParseError",
    "ConnectError",
    "ConnectReadError",
    "__version__",
]

__version__ = "0.15.0"

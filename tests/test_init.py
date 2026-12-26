"""Test the aiovlc package exports."""

import aiovlc
from aiovlc import client, exceptions


def test_exports() -> None:
    """Test that the package exports the client and the exceptions."""
    assert aiovlc.Client is client.Client
    assert aiovlc.AIOVLCError is exceptions.AIOVLCError
    assert aiovlc.AuthError is exceptions.AuthError
    assert aiovlc.CommandError is exceptions.CommandError
    assert aiovlc.CommandParameterError is exceptions.CommandParameterError
    assert aiovlc.CommandParseError is exceptions.CommandParseError
    assert aiovlc.ConnectError is exceptions.ConnectError
    assert aiovlc.ConnectReadError is exceptions.ConnectReadError


def test_all() -> None:
    """Test that __all__ names the client, every exception and the version."""
    exception_names = {
        name
        for name, value in vars(exceptions).items()
        if isinstance(value, type) and issubclass(value, exceptions.AIOVLCError)
    }
    assert set(aiovlc.__all__) == {"Client", "__version__", *exception_names}
    assert len(aiovlc.__all__) == len(set(aiovlc.__all__))
    for name in aiovlc.__all__:
        assert hasattr(aiovlc, name)

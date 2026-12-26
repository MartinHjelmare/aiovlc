"""Run a real VLC with the telnet interface for the tests."""

from __future__ import annotations

from collections.abc import Generator
import contextlib
from dataclasses import dataclass
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import tempfile
import time

import pytest

READY_TIMEOUT = 10
# Set this environment variable to fail, and not skip, when VLC is not installed.
REQUIRE_VLC_ENV = "AIOVLC_REQUIRE_VLC"
# VLC refuses to run as root.
ROOT_VLC_USER = "nobody"
# The only environment variables that VLC gets from the tests.
ENV_KEEP = ("PATH", "LANG", "LC_ALL")


@dataclass(frozen=True)
class RealVLC:
    """Represent a running VLC with the telnet interface."""

    host: str
    port: int
    password: str
    # A directory that VLC can read, for media files of the tests.
    media_dir: Path
    process: subprocess.Popen[bytes]


def _get_free_port() -> int:
    """Return a free TCP port."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_for_port(process: subprocess.Popen[bytes], port: int) -> None:
    """Wait until VLC accepts a connection on the port."""
    deadline = time.monotonic() + READY_TIMEOUT
    while time.monotonic() < deadline:
        if process.poll() is not None:
            pytest.fail(f"VLC stopped with exit code {process.returncode}")
        with contextlib.suppress(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            return
        time.sleep(0.1)
    pytest.fail(f"VLC did not accept a connection in {READY_TIMEOUT} seconds")


@contextlib.contextmanager
def run_real_vlc() -> Generator[RealVLC]:
    """Start VLC with the telnet interface and stop it at the end.

    Skip the test if VLC is not installed, or fail it if REQUIRE_VLC_ENV is set.
    """
    if (cvlc := shutil.which("cvlc")) is None:
        message = "cvlc is not installed"
        if os.environ.get(REQUIRE_VLC_ENV):
            pytest.fail(f"{message} and {REQUIRE_VLC_ENV} is set")
        pytest.skip(message)

    port = _get_free_port()
    # Do not use a known password for a VLC that listens during the tests.
    password = secrets.token_hex(16)
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / "home"
        media_dir = Path(tmp) / "media"
        home.mkdir()
        media_dir.mkdir()
        # The password is in the configuration file, not visible in the process list.
        config = home / ".config" / "vlc" / "vlcrc"
        config.parent.mkdir(parents=True)
        config.touch(mode=0o600)
        config.write_text(f"[lua]\ntelnet-password={password}\n")
        command = [
            cvlc,
            "--intf",
            "telnet",
            "--telnet-host",
            # VLC binds all interfaces if the host has no scheme.
            "telnet://127.0.0.1",
            "--telnet-port",
            str(port),
            "--aout",
            "dummy",
            "--vout",
            "dummy",
        ]
        uid: int | None = None
        gid: int | None = None
        extra_groups: list[int] | None = None
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            import pwd  # noqa: PLC0415  # Not available on Windows.

            entry = pwd.getpwnam(ROOT_VLC_USER)
            uid, gid, extra_groups = entry.pw_uid, entry.pw_gid, []
            # VLC can only write in its home, and can read the media files.
            Path(tmp).chmod(0o755)
            media_dir.chmod(0o755)
            for path in (home, *home.rglob("*")):
                shutil.chown(path, uid, gid)

        process = subprocess.Popen(  # noqa: S603
            command,
            # Keep VLC away from the configuration, data and secrets of the user.
            env={
                **{key: os.environ[key] for key in ENV_KEEP if key in os.environ},
                "HOME": str(home),
                "XDG_CACHE_HOME": str(home / ".cache"),
                "XDG_CONFIG_HOME": str(home / ".config"),
                "XDG_DATA_HOME": str(home / ".local" / "share"),
            },
            user=uid,
            group=gid,
            extra_groups=extra_groups,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            _wait_for_port(process, port)
            yield RealVLC("127.0.0.1", port, password, media_dir, process)
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

"""Where SuperFlow keeps its files, and how it writes them safely.

Every part of the app asks here, so there is one answer to "where does that
live?". This module uses only built-in Python, because the pill runs on the
system's own Python, which has no extra packages.
"""

from __future__ import annotations

import fcntl
import os
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


def _base(variable: str, default: str) -> Path:
    """Return a standard Linux folder, for example ~/.config."""
    chosen = os.environ.get(variable, "")
    return Path(chosen) if os.path.isabs(chosen) else Path.home() / default


def private_folder(path: Path) -> Path:
    """Create a folder that only this user can open, and return it."""
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.stat().st_mode & 0o077:
        path.chmod(0o700)
    return path


def config_home() -> Path:
    """Return the folder where all apps keep their settings."""
    return _base("XDG_CONFIG_HOME", ".config")


def data_home() -> Path:
    """Return the folder where all apps keep their data."""
    return _base("XDG_DATA_HOME", ".local/share")


def config_file() -> Path:
    """Return the settings file."""
    return config_home() / "superflow" / "config.json"


def data_dir() -> Path:
    """Return the folder for history, meetings, notes and models."""
    folder = data_home() / "superflow"
    if not folder.exists() and "XDG_STATE_HOME" in os.environ:
        # Versions up to 0.4.0 used this folder when the variable was set.
        old = _base("XDG_STATE_HOME", ".local/state") / "superflow"
        if old.exists():
            folder = old
    return private_folder(folder)


def parts_dir() -> Path:
    """Return where `superflow add` puts optional parts when SuperFlow came as a download with its own Python."""
    return data_home() / "superflow" / "parts" / f"python{sys.version_info.major}.{sys.version_info.minor}"


def meetings_dir() -> Path:
    """Return the folder for meeting notes and their recordings."""
    return private_folder(data_dir() / "meetings")


def runtime_dir() -> Path:
    """Return the folder for things that only matter while the app runs."""
    base = os.environ.get("XDG_RUNTIME_DIR", "")
    return Path(base) if os.path.isdir(base) else data_dir()


def socket_file() -> Path:
    """Return the private socket that controls the running app."""
    return runtime_dir() / "superflow.sock"


def write_private(path: Path, text: str) -> None:
    """Replace a file in one step, readable only by this user.

    The new text goes to a temporary file first, which then takes the place of
    the old one. A crash, a full disk or another reader sees either the old
    file or the new one, never half of one.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


@contextmanager
def locked(path: Path) -> Iterator[None]:
    """Hold the lock that belongs to a file while changing it.

    It works between programs and between threads. The lock is a small file of
    its own, because the real file is replaced on every change.
    """
    private_folder(path.parent)
    with path.with_name(f".{path.name}.lock").open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield

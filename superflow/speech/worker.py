"""The speech worker: a separate program that runs one model on one device.

It is separate for three reasons. A crash in a graphics driver cannot take the
app with it. All of its memory is free again as soon as it ends. And it can be
locked away from the user's files and the internet, see lock.py.

It talks to the app through one pipe. Every message is JSON, and sound follows as
plain numbers. Neither can carry code.

    python -m superflow.speech.worker <pipe> <JSON with what to start>
    python -m superflow.speech.worker --graphics     which engines can use a graphics card
"""

from __future__ import annotations

import json
import os
import sys
import sysconfig
import time
from multiprocessing.connection import Connection
from pathlib import Path

from .lock import lock_down

LIBRARIES = ("/usr", "/lib", "/lib64", "/opt", "/etc/ld.so.cache", "/etc/ld.so.conf.d", "/etc/localtime")
COMPUTER = ("/proc/cpuinfo", "/proc/meminfo", "/proc/stat", "/sys/devices", "/sys/class", "/dev/null", "/dev/urandom")

# Graphics drivers talk to the card through these. Never allow all of /dev: it holds the virtual keyboard.
GRAPHICS_DEVICES = ("nvidia*", "dri", "kfd", "dxg")
GRAPHICS_FACTS = ("/sys", "/proc/driver", "/proc/devices", "/proc/modules", "/etc/vulkan", "/etc/OpenCL", "/etc/nvidia")


def _python_folders() -> list[Path]:
    """Return where Python and its packages live."""
    package = Path(__file__).resolve().parents[1]
    known = {sys.base_prefix, sys.exec_prefix, sysconfig.get_path("purelib"), sysconfig.get_path("platlib")}
    return [package, *(Path(folder) for folder in known), *(Path(folder) for folder in sys.path if folder)]


def _places(start: dict[str, str]) -> tuple[list[Path], list[Path]]:
    """Return what the worker may read, and where it may write."""
    readable = [Path(start["folder"]), Path(start["detector"]), *_python_folders()]
    readable += [Path(path) for path in (*LIBRARIES, *COMPUTER, f"/proc/{os.getpid()}")]
    writable: list[Path] = []
    if start["device"] != "processor":
        readable += [Path(path) for path in GRAPHICS_FACTS]
        writable = [device for name in GRAPHICS_DEVICES for device in Path("/dev").glob(name)]
        writable.append(Path(start["cache"]))  # Drivers keep prepared programs there.
    return readable, writable


def main() -> int:
    """Lock this process, start the engine, and answer until the app hangs up."""
    if sys.argv[1:] == ["--graphics"]:
        from .engines import graphics_cards

        print("\n" + json.dumps(graphics_cards()))
        return 0

    pipe = Connection(int(sys.argv[1]))
    start = json.loads(sys.argv[2])
    began = time.monotonic()
    try:
        # The lock comes before the engines, because their threads only inherit it if it exists.
        locked = lock_down(*_places(start))
        from .engines import start_engine

        engine = start_engine(start["engine"], Path(start["folder"]), start["device"], Path(start["detector"]))
    except Exception as error:  # noqa: BLE001 - The app gets every error, and decides.
        _send(pipe, error=str(error) or type(error).__name__, kind=type(error).__name__)
        return 1
    _send(pipe, runs_on=engine.runs_on, locked=locked, seconds=time.monotonic() - began)

    import numpy as np

    while True:
        try:
            request = json.loads(pipe.recv_bytes())
            sound = np.frombuffer(pipe.recv_bytes(), dtype="<i2").astype(np.float32) / 32768
        except EOFError:
            return 0  # The app closed the pipe, or it ended or crashed.
        began = time.monotonic()
        try:
            text, language = engine.hear(sound, request["language"], request["words"])
        except Exception as error:  # noqa: BLE001 - The same.
            _send(pipe, error=str(error) or type(error).__name__, kind=type(error).__name__)
        else:
            _send(pipe, text=text, language=language, seconds=time.monotonic() - began)


def _send(pipe: Connection, **message: object) -> None:
    pipe.send_bytes(json.dumps(message).encode())


if __name__ == "__main__":
    raise SystemExit(main())

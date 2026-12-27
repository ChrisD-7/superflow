"""How other programs control the running app: one private socket.

A program sends one line of JSON, such as {"cmd": "toggle"}, and gets one line
back. After {"cmd": "watch"} it gets a new line whenever something changes, until
it hangs up. The pill uses that, so nobody has to ask again and again.

This module only uses built-in Python, because the pill runs on the system's own
Python.
"""

from __future__ import annotations

import fcntl
import json
import logging
import socket
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, TextIO

from .paths import runtime_dir, socket_file

log = logging.getLogger(__name__)

PATIENCE = 2.0  # Seconds that a program may take to say what it wants.
LONGEST_REQUEST = 65_536  # Bytes.

Answer = dict[str, Any]


# --------------------------------------------------------------------------
# For programs that want something
# --------------------------------------------------------------------------
def ask(command: str, timeout: float = PATIENCE, **details: Any) -> Answer | None:
    """Send a command to the running app. Return None if the app is not running."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(timeout)
        try:
            connection.connect(str(socket_file()))
            connection.sendall(json.dumps({"cmd": command, **details}).encode() + b"\n")
            with connection.makefile("rb") as answers:
                return dict(json.loads(answers.readline()))
        except (OSError, ValueError):
            return None


def watch() -> Iterator[Answer]:
    """Return the state of the app now, and again after every change. Ends when the app ends."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        try:
            connection.connect(str(socket_file()))
            connection.sendall(b'{"cmd": "watch"}\n')
            with connection.makefile("rb") as answers:
                for line in answers:
                    yield json.loads(line)
        except (OSError, ValueError):
            return


# --------------------------------------------------------------------------
# For the app
# --------------------------------------------------------------------------
@contextmanager
def only_one_app() -> Iterator[bool]:
    """Say whether this is the only running app. Two would fight over the microphone.

    The kernel releases the lock when the app ends, even after a crash.
    """
    with (runtime_dir() / "superflow.lock").open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


class ControlServer:
    """Answers the programs that ask."""

    def __init__(
        self,
        commands: dict[str, Callable[[Answer], Answer | None]],
        status: Callable[[], Answer],
        wait_for_change: Callable[[int, float], int],
    ):
        self._commands = commands
        self._status = status
        self._wait_for_change = wait_for_change
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)

    def start(self) -> None:
        """Open the socket and answer in the background."""
        path = socket_file()
        path.unlink(missing_ok=True)  # Left over from a crash. only_one_app() made sure nobody uses it.
        self._socket.bind(str(path))
        path.chmod(0o600)
        self._socket.listen(16)
        threading.Thread(target=self._serve, daemon=True, name="control").start()

    def close(self) -> None:
        """Close the socket and remove it."""
        self._socket.shutdown(socket.SHUT_RDWR)  # Wakes the thread that waits for the next program.
        self._socket.close()
        socket_file().unlink(missing_ok=True)

    def _serve(self) -> None:
        while True:
            try:
                connection, _ = self._socket.accept()
            except OSError:
                return  # The app is closing.
            threading.Thread(target=self._answer, args=(connection,), daemon=True, name="control").start()

    def _answer(self, connection: socket.socket) -> None:
        with connection, connection.makefile("r", encoding="utf-8") as lines:
            connection.settimeout(PATIENCE)
            try:
                request = self._read(lines)
                if request.get("cmd") == "watch":
                    self._stream(connection)
                else:
                    _send(connection, self._carry_out(request))
            except OSError:
                pass  # The other side hung up, or said nothing.

    @staticmethod
    def _read(lines: TextIO) -> Answer:
        try:
            request = json.loads(lines.readline(LONGEST_REQUEST))
        except ValueError:
            return {}
        return request if isinstance(request, dict) else {}

    def _carry_out(self, request: Answer) -> Answer:
        name = request.get("cmd")
        if name == "status":
            return self._status()
        command = self._commands.get(str(name))
        if command is None:
            return {"ok": False, "error": f"Unknown command: {name}"}
        try:
            return {"ok": True} | (command(request) or {})
        except Exception as error:
            log.exception("Could not carry out %s", name)
            return {"ok": False, "error": str(error)}

    def _stream(self, connection: socket.socket) -> None:
        seen = -1
        while True:
            seen = self._wait_for_change(seen, 30)
            status = self._status()
            _send(connection, status)
            if not status["running"]:
                return


def _send(connection: socket.socket, answer: Answer) -> None:
    connection.sendall(json.dumps(answer).encode() + b"\n")

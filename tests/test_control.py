"""The private socket that the pill, the hotkey and the command line use."""

import socket
import stat
import threading
import time

import pytest
from conftest import until

from superflow import control
from superflow.control import ControlServer, ask, only_one_app, watch
from superflow.paths import socket_file


class App:
    """A tiny app: a number that can go up."""

    def __init__(self):
        self.number, self.running, self.changed = 0, True, threading.Condition()

    def add(self, request):
        with self.changed:
            self.number += int(request.get("by", 1))
            self.changed.notify_all()
        return {"number": self.number}

    def end(self, _):
        with self.changed:
            self.running = False
            self.changed.notify_all()

    def wait_for_change(self, seen, timeout):
        with self.changed:
            self.changed.wait_for(lambda: self.number != seen or not self.running, timeout)
            return self.number


@pytest.fixture
def app():
    app = App()
    commands = {"add": app.add, "end": app.end, "fail": lambda _: 1 / 0}
    server = ControlServer(commands, lambda: {"running": app.running, "number": app.number}, app.wait_for_change)
    server.start()
    yield app
    app.end({})
    server.close()


def test_commands_and_answers(app):
    assert ask("add", by=2) == {"ok": True, "number": 2}
    assert ask("status") == {"running": True, "number": 2}
    assert ask("fly") == {"ok": False, "error": "Unknown command: fly"}
    assert ask("fail") == {"ok": False, "error": "division by zero"}


def test_nobody_answers_if_the_app_is_not_running():
    assert ask("status") is None
    assert list(watch()) == []


def test_only_this_user_can_open_the_socket(app):
    assert stat.S_IMODE(socket_file().stat().st_mode) == 0o600


def test_watching(app):
    seen = []
    thread = threading.Thread(target=lambda: seen.extend(watch()))
    thread.start()
    until(lambda: len(seen) == 0 and threading.active_count() > 1)
    time.sleep(0.1)
    ask("add")
    time.sleep(0.1)
    ask("add")
    time.sleep(0.1)
    ask("end")
    thread.join(5)
    assert not thread.is_alive()
    assert [state["number"] for state in seen] == [0, 1, 2, 2]
    assert [state["running"] for state in seen] == [True, True, True, False]


@pytest.mark.parametrize("words", [b"\n", b"hello\n", b"[1]\n", b'{"cmd": 5}\n', b"\xff\xfe\n", b"x" * 100_000 + b"\n"])
def test_nonsense_gets_an_answer_and_does_no_harm(app, words):
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(5)
        connection.connect(str(socket_file()))
        connection.sendall(words)
        assert b'"ok": false' in connection.recv(1000)
    assert ask("status")["running"]


def test_a_program_that_says_nothing_blocks_nobody(app, monkeypatch):
    monkeypatch.setattr(control, "PATIENCE", 0.2)
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(5)
        connection.connect(str(socket_file()))
        assert ask("status")["running"]
        assert connection.recv(1000) == b""  # The app has hung up.


def test_a_socket_from_a_crash_is_replaced():
    left_over = socket.socket(socket.AF_UNIX)
    left_over.bind(str(socket_file()))
    left_over.close()
    assert ask("status") is None
    server = ControlServer({}, lambda: {"running": True}, lambda seen, timeout: 0)
    server.start()
    assert ask("status") == {"running": True}
    server.close()
    assert not socket_file().exists()


def test_the_app_runs_only_once():
    with only_one_app() as first, only_one_app() as second:
        assert first
        assert not second
    with only_one_app() as again:
        assert again

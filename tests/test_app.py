"""Starting and ending the whole app."""

import logging
import threading
from unittest import mock

import pytest
from conftest import until

from superflow import app, cli
from superflow.control import ask
from superflow.paths import socket_file

PILL = "import os, sys, time\nprint('PYTHONPATH' in os.environ, file=open('{}', 'a'))\n"


@pytest.fixture
def pills(fake_program, home, monkeypatch):
    """Return a function that replaces the pill, and a list of the pills that were started."""
    started = home / "pills.txt"
    monkeypatch.setattr(app, "open_hub", mock.Mock())
    monkeypatch.setattr("superflow.hub_api.PORT", 0)

    def replace(behaviour: str) -> None:
        program = fake_program("system-python", PILL.format(started) + behaviour)
        monkeypatch.setattr(app, "SYSTEM_PYTHON", str(program))

    replace.started = lambda: started.read_text().splitlines() if started.exists() else []
    yield replace
    logging.getLogger("superflow").handlers.clear()


def run_until_quit(meanwhile) -> int:
    """Run the app here, and do something in the background before it ends."""
    problems = []

    def work():
        try:
            until(lambda: ask("ping"))
            meanwhile()
        except BaseException as error:
            problems.append(error)
        finally:
            ask("quit")

    threading.Thread(target=work).start()
    code = app.run()
    if problems:
        raise problems[0]
    return code


def test_the_app_starts_answers_and_ends(pills, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "/nowhere")
    pills("time.sleep(60)")

    def meanwhile():
        until(pills.started)
        assert pills.started() == ["False"]  # Our own packages do not fit the system's Python.
        until(lambda: app.open_hub.called)
        app.open_hub.assert_called_once_with(mock.ANY, "models")  # A new user needs a model first.
        assert ask("status")["model_state"] == "missing"
        assert app.run() == 0  # A second start only shows the Hub of the first.
        until(lambda: app.open_hub.call_args.args[1] == "")
        assert len(pills.started()) == 1
        assert cli.main(["settings"]) == 0
        assert app.open_hub.call_args.args[1] == "settings"
        assert cli.main(["screen", "2"]) == 0
        assert ask("status")["edge_monitor"] == 2

    assert run_until_quit(meanwhile) == 0
    assert ask("ping") is None
    assert not socket_file().exists()
    assert app.log_file().stat().st_mode & 0o777 == 0o600


def test_a_pill_that_cannot_start_is_reported_and_the_rest_still_works(pills):
    """It used to hide its spare window at once, so the user saw nothing at all (finding H2)."""
    pills("sys.exit('no GTK here')")

    def meanwhile():
        until(lambda: any("pill cannot be shown" in notice["text"] for notice in ask("status")["notices"]))
        assert len(pills.started()) == app.PILL_TRIES
        assert ask("toggle")["ok"]

    run_until_quit(meanwhile)
    assert "no GTK here" in app.log_file().read_text()


@pytest.mark.parametrize("ending", ["sys.exit(1)", "sys.exit(0)"])
def test_the_app_ends_when_the_user_logs_out(pills, monkeypatch, home, ending):
    """It would be in the way at the next login, because only one SuperFlow can run."""
    desktop = socket_file().parent / "wayland-7"
    desktop.write_text("")
    monkeypatch.setenv("WAYLAND_DISPLAY", desktop.name)
    pills(f"while os.path.exists({str(desktop)!r}): time.sleep(0.05)\n{ending}")

    def log_out():
        until(pills.started)
        desktop.unlink()
        until(lambda: ask("ping") is None)

    assert run_until_quit(log_out) == 0
    assert "The user has logged out" in app.log_file().read_text()


def test_problems_reach_the_command_line(pills, capsys):
    """ "file" used to say "Sent", also when nothing happened (finding M23)."""
    pills("time.sleep(60)")

    def meanwhile():
        assert cli.main(["file", "/nowhere.wav"]) == 1
        assert "There is no file called /nowhere.wav" in capsys.readouterr().err
        assert cli.main(["status"]) == 0
        assert '"running": true' in capsys.readouterr().out

    run_until_quit(meanwhile)
    assert cli.main(["toggle"]) == 1
    assert "not running" in capsys.readouterr().err

"""The running app: the engine, the ways to control it, and the pill."""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import settings
from .checks import can_type
from .control import Answer, ControlServer, ask, only_one_app
from .engine import Engine
from .hub_api import HubError, HubServer, open_hub
from .paths import data_dir

log = logging.getLogger(__name__)

SYSTEM_PYTHON = "/usr/bin/python3"  # GTK for Python comes from the system's packages.
PILL_TRIES = 3

# Our folder goes last, so the system's Python never picks up a package that was made for another version.
_START_PILL = "import sys; sys.path.append(sys.argv.pop()); from superflow.edge_pill import main; sys.exit(main())"


def log_file() -> Path:
    """Return the file with the app's own messages. It never holds what the user said."""
    return data_dir() / "superflow.log"


def _start_logging() -> None:
    log_file().touch(mode=0o600)
    ours = logging.getLogger("superflow")
    ours.setLevel(logging.INFO)
    to_file = RotatingFileHandler(log_file(), maxBytes=1_000_000, backupCount=1, encoding="utf-8")
    for handler in (to_file, logging.StreamHandler()):  # The second one reaches the system's journal.
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        ours.addHandler(handler)


class App:
    """Starts all parts, and ends them together."""

    def __init__(self) -> None:
        self.engine = Engine()
        self.hub = HubServer(self.engine)
        self._ended = threading.Event()
        self._pill: subprocess.Popen[bytes] | None = None
        engine = self.engine
        self._control = ControlServer(
            {
                "ping": lambda _: None,
                "toggle": lambda _: engine.toggle(),
                "stop": lambda _: engine.stop(),
                "cancel": lambda _: engine.cancel(),
                "retry": lambda _: engine.retry(),
                "paste": lambda _: engine.paste(),
                "meeting": lambda _: engine.toggle_meeting(),
                "file": lambda request: engine.transcribe_file(Path(str(request.get("path")))),
                "pin": lambda _: engine.toggle_pin(),
                "move": lambda request: engine.move_pill(int(request["screen"]), request.get("height")),
                "settings_changed": lambda _: engine.reload_settings(),
                "hotkey_changed": lambda _: engine.look_up_hotkey(),
                "hub": self._open_hub,
                "quit": lambda _: self._ended.set(),
            },
            engine.status,
            engine.wait_for_change,
        )

    def _open_hub(self, request: Answer) -> None:
        self.show_hub(str(request.get("page") or ""))

    def show_hub(self, page: str = "") -> None:
        """Open the Hub's window."""
        try:
            open_hub(self.hub, page)
        except HubError as error:
            self.engine.tell(str(error), problem=True)

    def run(self, show_hub: bool) -> None:
        """Run until the user quits."""
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(number, lambda *_: self._ended.set())
        self.engine.start()
        self.hub.start()
        self._control.start()
        threading.Thread(target=self._look_after_pill, daemon=True, name="pill").start()
        if show_hub:
            self.show_hub()
        else:
            threading.Thread(target=self._help_new_user, daemon=True, name="help").start()
        log.info("SuperFlow is running")
        self._ended.wait()
        self._close()

    def _help_new_user(self) -> None:
        """Open the welcome page until SuperFlow can work, or the models if there is none. Nothing works without one."""
        seen = -1
        while self.engine.status()["model_state"] == "loading" and not self.engine.closed:
            seen = self.engine.wait_for_change(seen, 5)
        missing = self.engine.status()["model_state"] == "missing"
        if not settings.load()["welcome_done"] and (missing or not can_type()):
            self.show_hub("welcome")
        elif missing:
            self.show_hub("models")

    def _close(self) -> None:
        log.info("SuperFlow is closing")
        self.engine.close()
        self._control.close()
        self.hub.shutdown()
        self.hub.server_close()
        if self._pill:
            self._pill.terminate()

    def _look_after_pill(self) -> None:
        """Show the pill, and start it again if it crashes. Without it, the Hub and the hotkey still work."""
        tries = 0
        while tries < PILL_TRIES:
            started = time.monotonic()
            problem = self._run_pill()
            if _desktop_has_ended():
                log.info("The user has logged out")
                self._ended.set()
            if self._ended.is_set() or not problem:
                return
            log.error("The pill stopped: %s", problem)
            tries = 1 if time.monotonic() - started > 60 else tries + 1  # It worked for a while, so begin again.
            self._ended.wait(1)
        self.engine.tell("The pill cannot be shown. Run: superflow doctor", problem=True)

    def _run_pill(self) -> str:
        """Show the pill until it ends. Return what went wrong, or ""."""
        folder = str(Path(__file__).resolve().parents[1])
        environment = {name: value for name, value in os.environ.items() if not name.startswith("PYTHON")}
        try:
            self._pill = subprocess.Popen(
                [SYSTEM_PYTHON, "-c", _START_PILL, folder], env=environment, cwd="/", stderr=subprocess.PIPE
            )
        except OSError as error:
            return str(error)
        _, messages = self._pill.communicate()
        return messages.decode(errors="replace")[-2000:] or "no reason given" if self._pill.returncode else ""


def _desktop_has_ended() -> bool:
    """Return whether the desktop is gone. An app that stays would be in the way at the next login."""
    display, folder = os.environ.get("WAYLAND_DISPLAY", ""), os.environ.get("XDG_RUNTIME_DIR", "")
    return bool(display and folder) and not Path(folder, display).exists()


def run(show_hub: bool = False) -> int:
    """Start SuperFlow. If it is running already, show the Hub instead."""
    with only_one_app() as alone:
        if not alone:
            ask("hub")
            print("SuperFlow is already running.")
            return 0
        _start_logging()
        App().run(show_hub)
    return 0

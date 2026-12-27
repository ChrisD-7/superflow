"""What SuperFlow needs from the computer, and how to get what is missing.

This module only uses built-in Python and looks for everything else, so it can
also explain why nothing else works.
"""

from __future__ import annotations

import getpass
import grp
import os
import platform
import shlex
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import desktop, insert, settings
from .speech import catalogue, store
from .speech.lock import file_lock_version

SYSTEM_PYTHON = "/usr/bin/python3"  # GTK belongs to the system's Python, and not to ours.
KEYBOARD_RULE = Path(__file__).with_name("60-superflow.rules")
_RULE_IN_PLACE = Path("/etc/udev/rules.d/60-superflow.rules")
PACKAGED_RULE = Path("/usr/lib/udev/rules.d/60-superflow.rules")  # Installed by the .deb package.
_OLD_RULE = Path("/etc/udev/rules.d/99-uinput.rules")
PRIVATE_KEYBOARD = "Private keyboard"
_MAKERS = {"0x10de": "NVIDIA", "0x1002": "AMD"}


@dataclass(frozen=True)
class Check:
    """One thing that SuperFlow needs or can use."""

    name: str
    fine: bool
    detail: str
    needed: bool = True
    packages: tuple[str, ...] = ()  # The Ubuntu packages that would help.
    commands: tuple[tuple[str, ...], ...] = ()  # What else would help.

    def advice(self) -> list[str]:
        """Return the commands that would help, ready to be copied."""
        install = [f"sudo apt install {' '.join(self.packages)}"] if self.packages else []
        return install + [shlex.join(command) for command in self.commands]


def check_everything() -> list[Check]:
    """Look at everything. This takes a second or two."""
    return [
        _python(),
        _recorder(),
        _microphone(),
        _pill(),
        _keyboard(),
        _clipboard(),
        _browser(),
        _model(),
        _hotkey(),
        _graphics_card(),
        _engine_lock(),
        _private_keys(),
    ]


def _python() -> Check:
    missing = [library for library in ("numpy", "onnxruntime", "onnx_asr") if not catalogue.has_library(library)]
    if missing:
        detail = f"These parts are missing: {', '.join(missing)}."
        return Check("Python", False, detail, commands=(our_command("add", "onnx"),))
    return Check("Python", True, platform.python_version())


def _recorder() -> Check:
    if found := shutil.which("pw-record"):
        return Check("Recording", True, found)
    return Check("Recording", False, "The program pw-record is missing.", packages=("pipewire-bin",))


def _microphone() -> Check:
    try:
        from .audio import microphones
    except ImportError:
        return Check("Microphone", False, "Not checked, because a part of Python is missing.", needed=False)
    names = [found["name"] for found in microphones() if found["id"]]
    if names:
        return Check("Microphone", True, ", ".join(names))
    return Check("Microphone", False, "None was found. Is one connected?", needed=False)


def _pill() -> Check:
    look = "import gi; gi.require_version('Gtk', '4.0'); from gi.repository import Gtk"
    if not _works([SYSTEM_PYTHON, "-I", "-c", look]):
        return Check("Pill", False, "GTK 4 is missing.", packages=("python3-gi", "gir1.2-gtk-4.0"))
    if not os.environ.get("DISPLAY"):
        return Check("Pill", False, "This desktop does not support X11 apps (XWayland).", needed=False)
    return Check("Pill", True, "GTK 4")


def _keyboard() -> Check:
    if can_type():
        return Check("Writing text", True, "allowed")
    commands = _allow_keyboard()
    if not Path(insert.KEYBOARD_DEVICE).exists():
        commands.insert(0, ("sudo", "modprobe", "uinput"))
    return Check("Writing text", False, "SuperFlow may not press keys for you yet.", commands=tuple(commands))


def can_type() -> bool:
    """Return whether SuperFlow may create its virtual keyboard."""
    return os.access(insert.KEYBOARD_DEVICE, os.W_OK)


def _allow_keyboard() -> list[tuple[str, ...]]:
    """Return the commands that let the person at the computer use a virtual keyboard, and nothing more."""
    install = (
        [] if PACKAGED_RULE.exists() else [("sudo", "install", "-m", "644", str(KEYBOARD_RULE), str(_RULE_IN_PLACE))]
    )
    return [
        *install,
        ("sudo", "udevadm", "control", "--reload-rules"),
        ("sudo", "udevadm", "trigger", "--name-match=uinput"),
    ]


def _clipboard() -> Check:
    if tool := insert.clipboard_tool():
        return Check("Clipboard", True, tool.write[0])
    return Check("Clipboard", False, "A clipboard program is missing.", packages=(insert.clipboard_package(),))


def _browser() -> Check:
    if found := desktop.app_browser():
        return Check("Hub", True, found)
    if shutil.which("xdg-open"):
        return Check("Hub", True, "opens in your normal browser. With Chromium it gets a window of its own")
    return Check("Hub", False, "No web browser was found. Install Chromium or Firefox.")


def _model() -> Check:
    chosen = settings.load()["model"]
    try:
        model = store.find(chosen)
    except store.StoreError as error:
        return Check("Speech model", False, str(error))
    if store.is_installed(model):
        return Check("Speech model", True, model.name)
    detail = f"{model.name} is not downloaded yet."
    return Check("Speech model", False, detail, commands=(our_command("models", "pull", model.id),))


def _hotkey() -> Check:
    if keys := desktop.hotkey():
        return Check("Hotkey", True, keys)
    if not desktop.can_set_hotkey():
        return Check("Hotkey", False, desktop.how_to_set_it_by_hand(), needed=False)
    return Check("Hotkey", False, "None is set.", needed=False, commands=(our_command("shortcut", "install"),))


def _graphics_card() -> Check:
    try:
        from .speech.service import graphics_cards

        used = [engine for engine, found in graphics_cards().items() if found]
    except ImportError:
        used = []
    if used:
        return Check("Graphics card", True, f"used by: {', '.join(used)}", needed=False)
    vendors = [file.read_text().strip() for file in Path("/sys/class/drm").glob("card?/device/vendor")]
    if maker := next((_MAKERS[vendor] for vendor in vendors if vendor in _MAKERS), ""):
        detail = f"{maker}. It is not used yet. This may be quicker than your processor."
        return Check("Graphics card", False, detail, needed=False, commands=(our_command("add", "graphics"),))
    return Check("Graphics card", True, "not needed. The processor does the work", needed=False)


def _engine_lock() -> Check:
    if file_lock_version():
        return Check("Engine lock", True, "complete", needed=False)
    return Check("Engine lock", False, "Only the network is locked, because this Linux is too old.", needed=False)


def _private_keys() -> Check:
    """Older instructions let every program read the keyboard (finding H12)."""
    user = getpass.getuser()
    try:
        reads_keys = user in grp.getgrnam("input").gr_mem
    except KeyError:
        reads_keys = False
    if not reads_keys and not _OLD_RULE.exists():
        return Check(PRIVATE_KEYBOARD, True, "other programs may not read the keyboard device", needed=False)
    # Without the new rule, SuperFlow could not write any more after this.
    commands = [] if _RULE_IN_PLACE.exists() or PACKAGED_RULE.exists() else _allow_keyboard()
    if reads_keys:
        commands.append(("sudo", "gpasswd", "-d", user, "input"))
    if _OLD_RULE.exists():
        commands.append(("sudo", "rm", str(_OLD_RULE)))
    detail = "Every program can read all that you type, also passwords. SuperFlow no longer needs this."
    return Check(PRIVATE_KEYBOARD, False, detail, needed=False, commands=tuple(commands))


def our_command(*arguments: str) -> tuple[str, ...]:
    """Return one of our own commands, in a form that works in the user's terminal."""
    return ("superflow" if shutil.which("superflow") else str(desktop.program()), *arguments)


def _works(command: list[str]) -> bool:
    try:
        return subprocess.run(command, capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def report(checks: list[Check], show: Callable[[str], None] = print) -> bool:
    """Show the results in plain words. Return whether everything that is needed is there."""
    width = max(len(check.name) for check in checks)
    for check in checks:
        mark = "ok     " if check.fine else "MISSING" if check.needed else "note   "
        show(f"{mark}  {check.name.ljust(width)}  {check.detail}")
        for line in [] if check.fine else check.advice():
            show(f"{'':{width + 11}}{line}")
    return all(check.fine for check in checks if check.needed)

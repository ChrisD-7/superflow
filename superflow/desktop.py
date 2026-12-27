"""SuperFlow's place on the desktop: the hotkey, the app menu, and starting at login.

No app can watch the keyboard on a modern Linux desktop, and that is a good
thing. Instead, the desktop itself runs a command when the hotkey is pressed.
Every desktop keeps its hotkeys somewhere else, so each one needs its own part here.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .errors import UserError
from .paths import config_home, data_home, write_private

NAME = "SuperFlow dictation"  # Older versions used this name too, so their hotkey is found.


class DesktopError(UserError):
    """The desktop could not be changed. The message is for the user."""


def program() -> Path:
    """Return the program that starts SuperFlow, with its full path."""
    if bundled := os.environ.get("SUPERFLOW_PROGRAM"):  # Set by the downloaded app's own starter.
        return Path(bundled)
    in_folder = Path(__file__).resolve().parents[1] / "bin" / "superflow"
    installed = Path(sys.executable).with_name("superflow")
    return in_folder if in_folder.exists() else installed


# --------------------------------------------------------------------------
# Keys
# --------------------------------------------------------------------------
_HELD = {"super": "Super", "meta": "Super", "ctrl": "Ctrl", "control": "Ctrl", "primary": "Ctrl"}
_HELD |= {"alt": "Alt", "shift": "Shift"}
_WRITING_KEYS = {"space", "return", "enter", "tab", "backspace", "delete", "escape", "left", "right", "up", "down"}


@dataclass(frozen=True)
class Keys:
    """A combination of keys, such as Super+Alt+F."""

    held: frozenset[str]
    last: str

    @classmethod
    def read(cls, text: str) -> Keys:
        """Read "Super+Alt+F", or the way GNOME writes it: "<Super><Alt>f"."""
        *held, last = [part for part in re.split(r"[<>+\s]+", text) if part] or [""]
        if not re.fullmatch(r"\w+", last) or last.lower() in _HELD or any(key.lower() not in _HELD for key in held):
            raise DesktopError(f"SuperFlow does not understand these keys: {text}. Write them like this: Super+Alt+F")
        return cls(frozenset(_HELD[key.lower()] for key in held), last.lower())

    def in_order(self) -> list[str]:
        """Return the keys that are held, always in the same order."""
        return [key for key in ("Super", "Ctrl", "Alt", "Shift") if key in self.held]

    def __str__(self) -> str:
        return "+".join([*self.in_order(), self.last.upper() if len(self.last) == 1 else self.last.title()])


NORMAL_KEYS = Keys.read("Super+Alt+F")


# --------------------------------------------------------------------------
# The hotkey
# --------------------------------------------------------------------------
class _Desktop(Protocol):
    """Where one desktop keeps its hotkeys."""

    def keys(self) -> Keys | None:
        """Return the hotkey that starts SuperFlow, or None."""

    def install(self, keys: Keys, command: str) -> None:
        """Set the hotkey, and replace the one that was there."""

    def remove(self) -> None:
        """Remove the hotkey."""


class _Gnome:
    """GNOME, which is also the desktop of Ubuntu. The user can change the hotkey in the system settings, too."""

    LIST = ("org.gnome.settings-daemon.plugins.media-keys", "custom-keybindings")
    OURS = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/superflow/"

    @staticmethod
    def _run(*command: str) -> str:
        try:
            done = subprocess.run(["gsettings", *command], capture_output=True, text=True, timeout=10, check=True)
        except (OSError, subprocess.SubprocessError) as error:
            detail = getattr(error, "stderr", "") or error
            raise DesktopError(f"GNOME's settings could not be used: {detail}") from None
        return done.stdout.strip()

    def _entry(self, path: str) -> str:
        return f"{self.LIST[0]}.custom-keybinding:{path}"

    def _paths(self) -> list[str]:
        answer = self._run("get", *self.LIST).removeprefix("@as ")
        try:
            return [str(path) for path in ast.literal_eval(answer)]
        except (ValueError, SyntaxError):
            raise DesktopError(f"GNOME gave a strange answer: {answer}") from None

    def keys(self) -> Keys | None:
        if self.OURS not in self._paths():
            return None
        binding = self._run("get", self._entry(self.OURS), "binding").strip("'\"")
        try:
            return Keys.read(binding)
        except DesktopError:
            return None  # The user has switched it off, or uses a key that we have no name for.

    def install(self, keys: Keys, command: str) -> None:
        paths = self._paths()
        if owner := self._owner(keys, [path for path in paths if path != self.OURS]):
            raise DesktopError(
                f'{keys} is already used for "{owner}". Choose other keys: superflow shortcut install Super+Alt+D'
            )
        binding = "".join(f"<{key}>" for key in keys.in_order()) + keys.last
        # The list comes last, because GNOME reads the entry as soon as it is in the list.
        for name, value in (("name", NAME), ("command", command), ("binding", binding)):
            self._run("set", self._entry(self.OURS), name, json.dumps(value))
        if self.OURS not in paths:
            self._run("set", *self.LIST, str([*paths, self.OURS]))

    def remove(self) -> None:
        paths = self._paths()
        if self.OURS in paths:
            self._run("set", *self.LIST, str([path for path in paths if path != self.OURS]))
            self._run("reset-recursively", self._entry(self.OURS))

    def _owner(self, keys: Keys, paths: list[str]) -> str:
        """Return what these keys already do, or "". If two actions share keys, only one of them works."""
        for path in paths:
            if _means(self._run("get", self._entry(path), "binding"), keys):
                return self._run("get", self._entry(path), "name").strip("'\"")
        for line in self._run("list-recursively").splitlines():
            schema, _, rest = line.partition(" ")
            if "keybindings" in schema or "media-keys" in schema:
                name, _, value = rest.partition(" ")
                if _means(value, keys):
                    return name.replace("-", " ")
        return ""


def _means(value: str, keys: Keys) -> bool:
    """Return whether one of the quoted key combinations in a setting is this one."""
    for text in re.findall(r"['\"]([^'\"]+)['\"]", value):
        try:
            if Keys.read(text) == keys:
                return True
        except DesktopError:
            continue
    return False


class _Cosmic:
    """COSMIC, the desktop of Pop!_OS. It keeps all hotkeys of the user in one file."""

    _TEXT = r'"(?:[^"\\]|\\.)*"'
    _INSIDE = rf'(?:{_TEXT}|[^()"])*'
    _ENTRY = re.compile(
        rf"[ \t]*\((?:{_TEXT}|[^()\"]|\({_INSIDE}\))*\)\s*:\s*\w+(?:\({_INSIDE}\))?\s*,?[ \t]*\n?",
    )

    @property
    def _file(self) -> Path:
        return config_home() / "cosmic/com.system76.CosmicSettings.Shortcuts/v1/custom"

    def _read(self) -> str:
        return self._file.read_text(encoding="utf-8") if self._file.exists() else "{\n}\n"

    def _ours(self) -> str:
        entries = (match[0] for match in self._ENTRY.finditer(self._read()))
        return next((entry for entry in entries if NAME in entry), "")

    def keys(self) -> Keys | None:
        if not (entry := self._ours()):
            return None
        held = re.search(r"modifiers\s*:\s*\[([^\]]*)\]", entry)
        last = re.search(r'key\s*:\s*(?:Some\()?"([^"]+)"', entry)
        try:
            return Keys.read("+".join([*re.findall(r"\w+", held[1] if held else ""), last[1] if last else ""]))
        except DesktopError:
            return None

    def install(self, keys: Keys, command: str) -> None:
        text = self._read().replace(self._ours() or "\0", "")
        before, brace, after = text.partition("{")
        if not brace:
            raise DesktopError(f"The file with COSMIC's hotkeys looks damaged: {self._file}")
        entry = (
            f"    (\n        modifiers: [{', '.join(keys.in_order())}],\n        key: {json.dumps(keys.last)},\n"
            f"        description: Some({json.dumps(NAME)}),\n"
            f"    ): Spawn({json.dumps(command, ensure_ascii=False)}),\n"
        )
        # Ours comes first, so it does not matter whether the last entry ends with a comma.
        self._write(f"{before}{{\n{entry}{after.lstrip(chr(10))}")

    def remove(self) -> None:
        if ours := self._ours():
            self._write(self._read().replace(ours, ""))

    def _write(self, text: str) -> None:
        backup = self._file.with_name(self._file.name + ".superflow.bak")
        if self._file.exists() and not backup.exists():
            shutil.copy2(self._file, backup)
        write_private(self._file.resolve(), text)


def _desktop() -> _Desktop | None:
    """Return the part for the desktop that is running, or None if there is none for it yet."""
    running = os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
    if "COSMIC" in running:
        return _Cosmic()
    if "GNOME" in running:
        return _Gnome()
    return None


def _command() -> str:
    return f"{shlex.quote(str(program()))} toggle"


def can_set_hotkey() -> bool:
    """Return whether SuperFlow knows how to set a hotkey on this desktop."""
    return _desktop() is not None


def hotkey() -> str:
    """Return the hotkey that is really set, such as "Super+Alt+F", or "" if there is none."""
    try:
        keys = desktop.keys() if (desktop := _desktop()) else None
    except (DesktopError, OSError):
        return ""
    return str(keys or "")


def set_hotkey(keys: str = "") -> str:
    """Set the hotkey, and return it."""
    wanted = Keys.read(keys) if keys else NORMAL_KEYS
    if wanted.held <= {"Shift"} and (len(wanted.last) == 1 or wanted.last in _WRITING_KEYS):
        raise DesktopError(f"You need {wanted} for writing. Add a key that is held, such as Super+Alt+{wanted}.")
    if not (desktop := _desktop()):
        raise DesktopError(how_to_set_it_by_hand())
    desktop.install(wanted, _command())
    return str(wanted)


def remove_hotkey() -> None:
    """Remove the hotkey."""
    if desktop := _desktop():
        desktop.remove()


def how_to_set_it_by_hand() -> str:
    """Return what the user can do on a desktop that SuperFlow does not know."""
    return f"SuperFlow cannot set a hotkey on this desktop. In your system settings, add one that runs: {_command()}"


# --------------------------------------------------------------------------
# A window for the Hub
# --------------------------------------------------------------------------
def app_browser() -> str:
    """Return a browser that can show a page as an app of its own, without tabs, or ""."""
    names = ("google-chrome", "chromium", "chromium-browser", "brave-browser", "microsoft-edge")
    return next(filter(None, map(shutil.which, names)), "")


# --------------------------------------------------------------------------
# The app menu, and starting at login
# --------------------------------------------------------------------------
_FILE = """\
[Desktop Entry]
Type=Application
Name=SuperFlow
Comment=Private dictation and meeting notes
Exec={command}
Icon={icon}
Terminal=false
Categories=Utility;Accessibility;
Keywords=dictation;speech;voice;microphone;meeting;
StartupWMClass=SuperFlowHub
"""


def _entry(action: str) -> str:
    path = re.sub(r'(["`$\\])', r"\\\1", str(program())).replace("\\", "\\\\").replace("%", "%%")
    return _FILE.format(command=f'"{path}" {action}', icon=Path(__file__).with_name("icon.svg"))


def _menu_file() -> Path:
    return data_home() / "applications/superflow.desktop"


def _login_file() -> Path:
    return config_home() / "autostart/superflow.desktop"


def add_to_menu() -> None:
    """Show SuperFlow among the user's apps."""
    write_private(_menu_file(), _entry("app"))


def starts_at_login() -> bool:
    """Return whether SuperFlow starts when the user logs in."""
    if not _login_file().exists():
        return False
    text = _login_file().read_text(encoding="utf-8")  # Some desktops switch it off with a line in the file.
    return "Hidden=true" not in text and "X-GNOME-Autostart-enabled=false" not in text


def start_at_login(wanted: bool) -> None:
    """Start SuperFlow when the user logs in, or stop doing that."""
    if wanted:
        write_private(_login_file(), _entry("run"))
    else:
        _login_file().unlink(missing_ok=True)


def remove_everything() -> None:
    """Remove all traces from the desktop. The user's words stay."""
    remove_hotkey()
    start_at_login(False)
    _menu_file().unlink(missing_ok=True)

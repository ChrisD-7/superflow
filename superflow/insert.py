"""Putting the text where the cursor is.

The text is pasted: it goes into the clipboard, a virtual keyboard presses the
paste keys, and the clipboard gets its old content back. Pasting is quick, and
it works for every language and every keyboard layout. Typing letter by letter
sends key positions, which mean different letters on different keyboards, so it
is only used when there is no clipboard program, or when the user asks for it.
"""

from __future__ import annotations

import fcntl
import logging
import os
import shutil
import struct
import subprocess
import threading
import time
from dataclasses import dataclass

from .errors import UserError

log = logging.getLogger(__name__)

# How long an app may take to fetch the pasted text. If the old clipboard came
# back sooner, a slow app would paste that instead.
PASTE_SECONDS = 0.8


class InsertError(UserError):
    """The text could not be written. The message is for the user."""


# --------------------------------------------------------------------------
# The virtual keyboard
# --------------------------------------------------------------------------
# Key positions, from linux/input-event-codes.h.
ENTER, CTRL, SHIFT, V, INSERT = 28, 29, 42, 47, 110
_ROWS = {2: "1234567890-=", 16: "qwertyuiop[]", 30: "asdfghjkl;'`", 43: "\\zxcvbnm,./", 57: " "}
_ROWS_WITH_SHIFT = {2: "!@#$%^&*()_+", 16: "QWERTYUIOP{}", 30: 'ASDFGHJKL:"~', 43: "|ZXCVBNM<>?"}
_KEYS = {char: (first + i,) for first, row in _ROWS.items() for i, char in enumerate(row)}
_KEYS |= {char: (SHIFT, first + i) for first, row in _ROWS_WITH_SHIFT.items() for i, char in enumerate(row)}
_KEYS["\n"] = (SHIFT, ENTER)  # Enter alone would send the message in most chat apps.
_SIMPLER = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", "…": "...", "\t": " "})

# udev's input_id requires keys 1..31 (KEY_ESC..KEY_S) to tag a virtual device as ID_INPUT_KEYBOARD=1.
_SUPPORTED_KEYS = frozenset(range(1, 32)) | {key for keys in _KEYS.values() for key in keys} | {CTRL, INSERT}

KEYBOARD_DEVICE = "/dev/uinput"
_EVENT = struct.Struct("llHHi")
_KEY_EVENT, _END_OF_EVENT = 1, 0
_ALLOW_KIND, _ALLOW_KEY, _DESCRIBE, _CREATE = 0x40045564, 0x40045565, 0x405C5503, 0x5501


class Keyboard:
    """A keyboard made of software. It stays connected while the app runs."""

    def __init__(self) -> None:
        self._device: int | None = None

    def connect(self) -> None:
        """Create the keyboard, unless it is already there."""
        if self._device is not None:
            return
        try:
            device = os.open(KEYBOARD_DEVICE, os.O_WRONLY | os.O_CLOEXEC)
        except OSError as error:
            log.warning("No virtual keyboard: %s", error)
            raise InsertError("SuperFlow is not allowed to type for you yet. Run: superflow setup") from None
        try:
            fcntl.ioctl(device, _ALLOW_KIND, _KEY_EVENT)
            for key in sorted(_SUPPORTED_KEYS):
                fcntl.ioctl(device, _ALLOW_KEY, key)
            fcntl.ioctl(device, _DESCRIBE, struct.pack("HHHH80sI", 3, 0x1209, 2, 1, b"SuperFlow Keyboard", 0))
            fcntl.ioctl(device, _CREATE)
        except OSError as error:
            os.close(device)
            raise InsertError(f"The virtual keyboard does not work: {error.strerror}") from None
        self._device = device
        time.sleep(0.3)  # The desktop needs a moment to notice a new keyboard.

    def close(self) -> None:
        """Remove the keyboard."""
        if self._device is not None:
            os.close(self._device)
            self._device = None

    def press(self, *keys: int) -> None:
        """Press keys together, and let go of them in the opposite order."""
        self.connect()
        try:
            for key in keys:
                self._send(key, 1)
            for key in reversed(keys):
                self._send(key, 0)
        except OSError as error:
            self.close()  # So that the next try starts with a new one.
            raise InsertError(f"The virtual keyboard stopped: {error.strerror}") from None

    def _send(self, key: int, down: int) -> None:
        assert self._device is not None
        os.write(self._device, _EVENT.pack(0, 0, _KEY_EVENT, key, down) + _EVENT.pack(0, 0, _END_OF_EVENT, 0, 0))
        time.sleep(0.005)  # Some apps lose keys that arrive faster than this.

    def type(self, text: str) -> None:
        """Type a text on a US keyboard, or type nothing if a character is not on it."""
        text = text.translate(_SIMPLER)
        if missing := sorted(set(text) - set(_KEYS)):
            raise InsertError(f"The keyboard cannot type {' '.join(missing[:5])}. {_clipboard_advice()}")
        for char in text:
            self.press(*_KEYS[char])


# --------------------------------------------------------------------------
# The clipboard
# --------------------------------------------------------------------------
TEXT = "text/plain;charset=utf-8"


@dataclass(frozen=True)
class _Tool:
    """The commands of one clipboard program. Linux has two clipboards.

    One is for copy and paste. The other always holds the text that was marked
    last, and it is the one that terminals use for Shift+Insert.
    """

    read: tuple[str, ...]
    write: tuple[str, ...]
    clear: tuple[str, ...]
    kinds: tuple[str, ...]
    marked: tuple[str, ...]  # Added to a command to use the second clipboard.
    text: str  # The program's own name for plain text.


_WAYLAND = _Tool(
    read=("wl-paste", "--no-newline", "--type"),
    write=("wl-copy", "--type"),
    clear=("wl-copy", "--clear"),
    kinds=("wl-paste", "--list-types"),
    marked=("--primary",),
    text=TEXT,
)
_X11 = _Tool(
    read=("xclip", "-o", "-t"),
    write=("xclip", "-i", "-t"),
    clear=("xclip", "-i", "/dev/null"),
    kinds=("xclip", "-o", "-t", "TARGETS"),
    marked=("-selection", "primary"),
    text="UTF8_STRING",
)


def _on_gnome() -> bool:
    return "GNOME" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper()


def clipboard_package() -> str:
    """Return the name of the clipboard program that suits this desktop."""
    return "xclip" if _on_gnome() or not os.environ.get("WAYLAND_DISPLAY") else "wl-clipboard"


def _clipboard_advice() -> str:
    return "Install a clipboard program. Run: superflow setup"


def clipboard_tool() -> _Tool | None:
    """Return the clipboard program that suits this desktop, or None."""
    usable = []
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy") and shutil.which("wl-paste"):
        usable.append(_WAYLAND)
    if os.environ.get("DISPLAY") and shutil.which("xclip"):
        usable.append(_X11)
    if _on_gnome():
        # On GNOME, wl-copy has to open a window for a moment, which takes the cursor
        # away from the user's app. xclip does not, and GNOME shares its clipboard.
        usable.reverse()
    return usable[0] if usable else None


class _Clipboard:
    """One of the two clipboards."""

    def __init__(self, tool: _Tool, marked: bool):
        self._tool = tool
        self._which = tool.marked if marked else (("-selection", "clipboard") if tool is _X11 else ())

    def _run(self, *command: str, content: bytes | None = None) -> bytes:
        # The writing programs stay in the background to serve the content, and they
        # keep every open pipe. So their output must never be a pipe we wait for.
        output = subprocess.PIPE if content is None else subprocess.DEVNULL
        full = [command[0], *self._which, *command[1:]]
        source = {"input": content} if content is not None else {"stdin": subprocess.DEVNULL}
        done = subprocess.run(full, stdout=output, stderr=subprocess.DEVNULL, timeout=2, check=True, **source)
        return done.stdout or b""

    def read(self) -> tuple[str, bytes] | None:
        """Return what kind of content is there and the content, or None if it is empty."""
        try:
            kinds = self._run(*self._tool.kinds).decode(errors="replace").split("\n")
            pictures = (kind for kind in kinds if kind.startswith("image/"))
            kind = self._tool.text if self._tool.text in kinds else next(pictures, "")
            if not kind and any(name.startswith(("text/", "STRING")) for name in kinds):
                kind = self._tool.text
            return (kind, self._run(*self._tool.read, kind)) if kind else None
        except subprocess.SubprocessError:
            return None  # Both programs report an empty clipboard as an error.

    def write(self, content: tuple[str, bytes] | None) -> None:
        """Replace the content, or remove it."""
        if content is None:
            self._run(*self._tool.clear, content=b"")
        else:
            self._run(*self._tool.write, content[0], content=content[1])


# --------------------------------------------------------------------------
# Inserting
# --------------------------------------------------------------------------
_keyboard = Keyboard()
_one_at_a_time = threading.Lock()


def insert(text: str, mode: str = "auto") -> None:
    """Write a text at the cursor. Raises InsertError if that is not possible.

    Modes: "auto" pastes with Shift+Insert, which also works in terminals.
    "clipboard" pastes with Ctrl+V, which does not, but it always replaces marked
    text. "uinput" types letter by letter on a US keyboard.
    """
    if not text:
        return
    with _one_at_a_time:
        tool = clipboard_tool() if mode != "uinput" else None
        if tool:
            _paste(text, tool, in_terminals=mode == "auto")
        elif mode == "clipboard":
            raise InsertError(_clipboard_advice())
        else:
            _keyboard.type(text)


def _paste(text: str, tool: _Tool, in_terminals: bool) -> None:
    _keyboard.connect()  # First, so that the clipboard stays untouched if it fails.
    ours = (tool.text, text.encode())
    clipboards = [_Clipboard(tool, marked) for marked in ([False, True] if in_terminals else [False])]
    before = [clipboard.read() for clipboard in clipboards]
    try:
        for clipboard in clipboards:
            clipboard.write(ours)
        _keyboard.press(*((SHIFT, INSERT) if in_terminals else (CTRL, V)))
        time.sleep(PASTE_SECONDS)
    except (subprocess.SubprocessError, OSError) as error:
        log.exception("Could not paste")
        raise InsertError("The clipboard does not answer. Open the Hub to copy the text.") from error
    finally:
        for clipboard, content in zip(clipboards, before, strict=True):
            _give_back(clipboard, content, ours)


def _give_back(clipboard: _Clipboard, content: tuple[str, bytes] | None, ours: tuple[str, bytes]) -> None:
    """Restore a clipboard, unless the user has copied something new in the meantime."""
    try:
        if clipboard.read() == ours:
            clipboard.write(content)
    except (subprocess.SubprocessError, OSError):
        log.exception("Could not restore the clipboard")

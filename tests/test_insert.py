"""Text must arrive whole, and the clipboard must come back (findings H6, H7, H8)."""

import os
import subprocess

import pytest

from superflow import insert
from superflow.insert import CTRL, ENTER, INSERT, SHIFT, InsertError, V

# Works like xclip, but keeps each clipboard and its kind in a file.
XCLIP = """
import os, sys
from pathlib import Path
args = sys.argv[1:]
which = args[args.index("-selection") + 1] if "-selection" in args else "primary"
kind = args[args.index("-t") + 1] if "-t" in args else "STRING"
store = Path(os.environ["CLIPBOARDS"]) / which
if "-i" in args:
    if os.environ.get("CLIPBOARD_FAILS") == which:
        sys.exit(1)
    content = Path("/dev/null").read_bytes() if args[-1] == "/dev/null" else sys.stdin.buffer.read()
    store.write_bytes(kind.encode() + b"|" + content)
elif not store.exists():
    sys.exit("Error: target not available")
else:
    owned, content = store.read_bytes().split(b"|", 1)
    if kind == "TARGETS":
        print("TARGETS", owned.decode(), sep="\\n")
    elif kind == owned.decode():
        sys.stdout.buffer.write(content)
    else:
        sys.exit("Error: target not available")
"""


@pytest.fixture
def pressed(monkeypatch):
    """Record the keys, and never touch a real keyboard."""
    keys = []
    monkeypatch.setattr(insert._keyboard, "connect", lambda: None)
    monkeypatch.setattr(insert._keyboard, "press", lambda *pressed: keys.append(pressed))
    monkeypatch.setattr(insert, "PASTE_SECONDS", 0)
    return keys


@pytest.fixture
def clipboards(fake_program, tmp_path, monkeypatch):
    fake_program("xclip", XCLIP)
    folder = tmp_path / "clipboards"
    folder.mkdir()
    monkeypatch.setenv("CLIPBOARDS", str(folder))
    monkeypatch.setenv("DISPLAY", ":99")
    return folder


def test_pasting_works_in_terminals_and_restores_both_clipboards(pressed, clipboards, monkeypatch):
    (clipboards / "clipboard").write_bytes(b"UTF8_STRING|old copy")
    seen = {}

    def press(*keys):
        pressed.append(keys)
        seen.update({path.name: path.read_bytes() for path in clipboards.iterdir()})

    monkeypatch.setattr(insert._keyboard, "press", press)
    insert.insert("Grüße, 世界 👋\nLine two")
    assert pressed == [(SHIFT, INSERT)]
    ours = "UTF8_STRING|Grüße, 世界 👋\nLine two".encode()
    assert seen == {"clipboard": ours, "primary": ours}
    assert (clipboards / "clipboard").read_bytes() == b"UTF8_STRING|old copy"
    assert (clipboards / "primary").read_bytes() == b"STRING|"  # It was empty before.


def test_a_copied_picture_comes_back(pressed, clipboards):
    picture = b"image/png|\x89PNG\x00\xff|binary"
    (clipboards / "clipboard").write_bytes(picture)
    insert.insert("hello")
    assert (clipboards / "clipboard").read_bytes() == picture


def test_the_clipboard_comes_back_even_if_pasting_fails(pressed, clipboards, monkeypatch):
    """Before this was fixed, the old content was lost."""
    (clipboards / "clipboard").write_bytes(b"UTF8_STRING|old copy")

    def fail(*keys):
        raise InsertError("no keyboard")

    monkeypatch.setattr(insert._keyboard, "press", fail)
    with pytest.raises(InsertError, match="no keyboard"):
        insert.insert("hello")
    assert (clipboards / "clipboard").read_bytes() == b"UTF8_STRING|old copy"


def test_a_clipboard_that_fails_half_way_is_reported_and_restored(pressed, clipboards, monkeypatch):
    (clipboards / "clipboard").write_bytes(b"UTF8_STRING|old copy")
    monkeypatch.setenv("CLIPBOARD_FAILS", "primary")
    with pytest.raises(InsertError, match="Hub"):
        insert.insert("hello")
    assert pressed == []
    assert (clipboards / "clipboard").read_bytes() == b"UTF8_STRING|old copy"


def test_something_the_user_copies_meanwhile_is_not_overwritten(pressed, clipboards, monkeypatch):
    (clipboards / "clipboard").write_bytes(b"UTF8_STRING|old copy")
    new = b"UTF8_STRING|new copy"
    monkeypatch.setattr(insert._keyboard, "press", lambda *_: (clipboards / "clipboard").write_bytes(new))
    insert.insert("hello")
    assert (clipboards / "clipboard").read_bytes() == new


def test_the_ctrl_v_mode_leaves_marked_text_alone(pressed, clipboards):
    (clipboards / "primary").write_bytes(b"UTF8_STRING|marked")
    insert.insert("hello", "clipboard")
    assert pressed == [(CTRL, V)]
    assert (clipboards / "primary").read_bytes() == b"UTF8_STRING|marked"


def test_without_a_clipboard_program_simple_text_is_typed(pressed, monkeypatch):
    monkeypatch.setenv("PATH", "")
    insert.insert("Hi!\nOK")
    typed = [keys[-1] for keys in pressed]
    assert len(typed) == 6
    assert pressed[3] == (SHIFT, ENTER)
    assert (ENTER,) not in pressed  # Enter alone would send the message.


def test_nothing_is_typed_if_one_letter_is_impossible(pressed, monkeypatch):
    """Before this was fixed, "é" pressed Enter and could send a half-finished message."""
    monkeypatch.setenv("PATH", "")
    with pytest.raises(InsertError, match=r"cannot type é.*superflow setup"):
        insert.insert("café")
    assert pressed == []


@pytest.mark.parametrize(
    ("desktop", "display", "programs", "expected"),
    [
        ("ubuntu:GNOME", {"WAYLAND_DISPLAY", "DISPLAY"}, {"xclip", "wl-copy", "wl-paste"}, "xclip"),
        ("ubuntu:GNOME", {"WAYLAND_DISPLAY", "DISPLAY"}, {"wl-copy", "wl-paste"}, "wl-copy"),
        ("COSMIC", {"WAYLAND_DISPLAY", "DISPLAY"}, {"xclip", "wl-copy", "wl-paste"}, "wl-copy"),
        ("KDE", {"WAYLAND_DISPLAY", "DISPLAY"}, {"xclip"}, "xclip"),
        ("XFCE", {"DISPLAY"}, {"xclip", "wl-copy", "wl-paste"}, "xclip"),
        ("KDE", {"WAYLAND_DISPLAY"}, {"xclip"}, None),
        ("KDE", {"WAYLAND_DISPLAY"}, {"wl-copy"}, None),
    ],
)
def test_the_clipboard_program_suits_the_desktop(monkeypatch, desktop, display, programs, expected):
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", desktop)
    for name in display:
        monkeypatch.setenv(name, "x")
    monkeypatch.setattr(insert.shutil, "which", lambda name: name if name in programs else None)
    tool = insert.clipboard_tool()
    assert (tool.write[0] if tool else None) == expected


def test_a_missing_permission_is_explained():
    with pytest.raises(InsertError, match="superflow setup"):
        insert.Keyboard().connect()


def test_the_keyboard_presses_and_releases_in_order(tmp_path):
    device = tmp_path / "device"
    keyboard = insert.Keyboard()
    keyboard._device = os.open(device, os.O_WRONLY | os.O_CREAT)
    keyboard.press(SHIFT, INSERT)
    keyboard.close()
    content = device.read_bytes()
    size = insert._EVENT.size
    events = [insert._EVENT.unpack(content[i : i + size])[2:] for i in range(0, len(content), size)]
    assert size == 24
    assert events[::2] == [(1, SHIFT, 1), (1, INSERT, 1), (1, INSERT, 0), (1, SHIFT, 0)]
    assert set(events[1::2]) == {(0, 0, 0)}


def test_all_programs_get_time_limits(monkeypatch, clipboards, pressed):
    limits = []
    real = subprocess.run
    monkeypatch.setattr(insert.subprocess, "run", lambda *a, **k: limits.append(k.get("timeout")) or real(*a, **k))
    insert.insert("hello")
    assert limits
    assert all(limits)


def test_virtual_keyboard_registers_udev_keyboard_keys():
    assert set(range(1, 32)).issubset(insert._SUPPORTED_KEYS)

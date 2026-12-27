"""The hotkey, the app menu and starting at login (findings H1, M15).

GNOME's settings are replaced by a stand-in program that keeps them in a file.
"""

import json
import shlex
import subprocess

import pytest

from superflow import cli, desktop
from superflow.desktop import DesktopError, Keys
from superflow.paths import config_home, data_home

GSETTINGS = """
import json, pathlib, sys
file = pathlib.Path({file!r})
saved = json.loads(file.read_text()) if file.exists() else {{}}
command, *rest = sys.argv[1:]
if command == "get":
    print(saved.get(" ".join(rest), "@as []" if rest[1] == "custom-keybindings" else "''"))
elif command == "set":
    saved[" ".join(rest[:2])] = rest[2]
elif command == "reset-recursively":
    saved = {{name: value for name, value in saved.items() if not name.startswith(rest[0] + " ")}}
elif command == "list-recursively":
    print("org.gnome.desktop.wm.keybindings close ['<Alt>F4']")
    print("org.gnome.desktop.wm.keybindings show-desktop ['<Primary><Super>d', '<Alt><Super>d']")
    print("org.gnome.shell.keybindings show-screenshot-ui ['Print', 'F9']")
    print("org.gnome.desktop.interface clock-format '<Super><Alt>f'")
file.write_text(json.dumps(saved))
"""
LIST = " ".join(desktop._Gnome.LIST)
OURS = f"{desktop._Gnome.LIST[0]}.custom-keybinding:{desktop._Gnome.OURS}"


@pytest.fixture
def gnome(home, fake_program, monkeypatch):
    """Run on a GNOME desktop. Return a function that reads its settings."""
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "ubuntu:GNOME")
    file = home / "gsettings.json"
    fake_program("gsettings", GSETTINGS.format(file=str(file)))
    return lambda: json.loads(file.read_text())


@pytest.fixture
def cosmic(home, monkeypatch):
    """Run on a COSMIC desktop. Return the file with the hotkeys."""
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "COSMIC")
    file = home / ".config/cosmic/com.system76.CosmicSettings.Shortcuts/v1/custom"
    file.parent.mkdir(parents=True)
    return file


@pytest.mark.parametrize(
    ("text", "keys"),
    [
        ("Super+Alt+F", "Super+Alt+F"),
        ("alt + super + f", "Super+Alt+F"),
        ("<Primary><Shift>space", "Ctrl+Shift+Space"),
        ("<Super><Alt>F", "Super+Alt+F"),
        ("F9", "F9"),
    ],
)
def test_reading_keys(text, keys):
    assert str(Keys.read(text)) == keys


@pytest.mark.parametrize("text", ["", "Super", "Super+Alt", "Hyper+F", "F+Super", 'Super+"'])
def test_nonsense_is_no_hotkey(text):
    with pytest.raises(DesktopError, match=r"Super\+Alt\+F"):
        Keys.read(text)


# ---- GNOME ----
def test_the_hotkey_on_gnome(gnome):
    assert desktop.hotkey() == ""
    assert desktop.set_hotkey() == "Super+Alt+F"
    assert desktop.hotkey() == "Super+Alt+F"
    assert gnome()[LIST] == str([desktop._Gnome.OURS])
    assert gnome()[f"{OURS} binding"] == '"<Super><Alt>f"'
    program, action = shlex.split(json.loads(gnome()[f"{OURS} command"]))
    assert (program, action) == (str(desktop.program()), "toggle")

    desktop.set_hotkey("Ctrl+Space")  # A second time changes it, and adds nothing.
    assert desktop.hotkey() == "Ctrl+Space"
    assert gnome()[LIST] == str([desktop._Gnome.OURS])
    desktop.remove_hotkey()
    assert desktop.hotkey() == ""
    assert not any("superflow" in f"{name} {value}" for name, value in gnome().items())


def test_other_hotkeys_on_gnome_stay(gnome, home):
    other = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom0/"
    entry = f"{desktop._Gnome.LIST[0]}.custom-keybinding:{other}"
    before = {LIST: str([other]), f"{entry} name": "'Terminal'", f"{entry} binding": "'<Super><Alt>t'"}
    (home / "gsettings.json").write_text(json.dumps(before))
    desktop.set_hotkey()
    assert gnome()[LIST] == str([other, desktop._Gnome.OURS])
    desktop.remove_hotkey()
    assert gnome() == before


@pytest.mark.parametrize(
    ("keys", "owner"), [("Super+Alt+D", "show desktop"), ("Alt+Super+T", "Terminal"), ("F9", "show screenshot ui")]
)
def test_keys_that_do_something_else_are_refused(gnome, home, keys, owner):
    """If two actions share keys, only one of them works, and nobody knows which."""
    test_other_hotkeys_on_gnome_stay(gnome, home)
    with pytest.raises(DesktopError, match=owner):
        desktop.set_hotkey(keys)
    assert desktop.hotkey() == ""


@pytest.mark.parametrize("keys", ["f", "Shift+F", "Space"])
def test_keys_for_writing_are_refused(gnome, keys):
    with pytest.raises(DesktopError, match="for writing"):
        desktop.set_hotkey(keys)
    assert desktop.hotkey() == ""
    assert desktop.set_hotkey("F8") == "F8"


def test_a_hotkey_that_was_deleted_in_the_system_settings(gnome, home):
    """Only entries on the list count, whatever else is left behind."""
    desktop.set_hotkey()
    (home / "gsettings.json").write_text(json.dumps(gnome() | {LIST: "@as []"}))
    assert desktop.hotkey() == ""


def test_a_problem_with_gnome_is_explained(gnome, fake_program):
    fake_program("gsettings", "import sys; sys.exit('no such schema')")
    assert desktop.hotkey() == ""
    with pytest.raises(DesktopError, match="no such schema"):
        desktop.set_hotkey()


# ---- COSMIC ----
OTHERS = """{
    (
        modifiers: [Super],
        key: "t",
        description: Some("A (strange) \\"name\\" }"),
    ): Spawn("terminal (new)"),
    (modifiers: [Ctrl, Alt], key: "Left"): Focus(Left),
    (modifiers: [Super], key: "q"): Disable%s
}
"""


@pytest.mark.parametrize("comma", ["", ","])
def test_the_hotkey_on_cosmic(cosmic, comma):
    """Without a comma after the last entry, the file used to become invalid (finding M15)."""
    cosmic.write_text(OTHERS % comma)
    desktop.set_hotkey()
    assert desktop.hotkey() == "Super+Alt+F"
    text = cosmic.read_text()
    assert text.startswith('{\n    (\n        modifiers: [Super, Alt],\n        key: "f",')
    assert text.endswith(OTHERS[2:] % comma)
    assert f'Spawn("{desktop.program()} toggle"),\n' in text

    desktop.set_hotkey("Super+Space")
    assert (desktop.hotkey(), cosmic.read_text().count("SuperFlow")) == ("Super+Space", 1)
    desktop.remove_hotkey()
    assert desktop.hotkey() == ""
    assert cosmic.read_text() == OTHERS % comma
    assert cosmic.with_name("custom.superflow.bak").read_text() == OTHERS % comma


def test_the_first_hotkey_on_cosmic(cosmic):
    desktop.set_hotkey()
    assert desktop.hotkey() == "Super+Alt+F"
    desktop.remove_hotkey()
    assert cosmic.read_text() == "{\n}\n"


def test_the_hotkey_of_older_versions_is_replaced(cosmic):
    old = (
        "    (\n        modifiers: [\n            Super,\n            Alt,\n        ],\n"
        '        key: "f",\n        description: Some("SuperFlow dictation"),\n    ): Spawn("/old/superflow toggle"),\n'
    )
    cosmic.write_text(f"{{\n{old}}}\n")
    assert desktop.hotkey() == "Super+Alt+F"
    desktop.set_hotkey()
    assert "/old/" not in cosmic.read_text()
    assert cosmic.read_text().count("Spawn") == 1


def test_a_damaged_file_is_left_alone(cosmic):
    cosmic.write_text("???")
    with pytest.raises(DesktopError, match="damaged"):
        desktop.set_hotkey()
    assert cosmic.read_text() == "???"


# ---- other desktops ----
def test_an_unknown_desktop_gets_instructions(capsys, monkeypatch):
    """The old version said "Installed" on every desktop (finding H1)."""
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    assert (desktop.can_set_hotkey(), desktop.hotkey()) == (False, "")
    assert cli.main(["shortcut", "install"]) == 1
    assert f"runs: {desktop.program()} toggle" in capsys.readouterr().err


# ---- the app menu, and starting at login ----
def test_the_app_menu_and_starting_at_login(monkeypatch, tmp_path):
    strange = tmp_path / 'a "b" $c %d' / "superflow"
    strange.parent.mkdir()
    strange.write_text("")
    monkeypatch.setattr(desktop, "program", lambda: strange)
    desktop.add_to_menu()
    desktop.start_at_login(True)
    files = [data_home() / "applications/superflow.desktop", config_home() / "autostart/superflow.desktop"]
    for file, action in zip(files, ("app", "run"), strict=True):
        assert f'Exec="{tmp_path}/a \\\\"b\\\\" \\\\$c %%d/superflow" {action}\n' in file.read_text()
    assert desktop.starts_at_login()
    files[1].write_text(files[1].read_text() + "Hidden=true\n")  # This is how some desktops switch it off.
    assert not desktop.starts_at_login()

    desktop.remove_everything()
    assert not any(file.exists() for file in files)


def test_the_menu_entry_is_valid():
    desktop.add_to_menu()
    file = data_home() / "applications/superflow.desktop"
    try:
        done = subprocess.run(["desktop-file-validate", str(file)], capture_output=True, text=True)
    except FileNotFoundError:
        pytest.skip("desktop-file-validate is not installed")
    assert done.stdout + done.stderr == ""

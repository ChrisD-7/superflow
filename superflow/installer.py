"""Setting SuperFlow up, step by step, in the terminal.

Everything that changes the computer is shown first and only happens after a
yes. SuperFlow never asks for a password itself: `sudo` does that.
"""

from __future__ import annotations

import re
import shlex
import shutil
import subprocess
import sys
import time
from importlib import metadata
from pathlib import Path

from . import desktop
from .checks import KEYBOARD_RULE, PRIVATE_KEYBOARD, Check, can_type, check_everything, report
from .errors import UserError
from .paths import parts_dir

# The optional parts, from pyproject.toml.
PARTS = {
    "onnx": "The normal speech engine",
    "whisper": "Whisper models",
    "nvidia": "NVIDIA's libraries, so Whisper can use an NVIDIA graphics card. 1.3 GB",
    "graphics": "Graphics cards of all makers, for the normal speech engine. 7 MB",
    "transformers": "Other speech models from Hugging Face. Several GB",
}


def project_folder() -> Path | None:
    """Return SuperFlow's own project folder, or None for the downloaded app."""
    folder = Path(__file__).resolve().parents[1]
    return folder if (folder / "pyproject.toml").exists() else None


def add_parts(names: list[str]) -> int:
    """Install optional parts into the Python that runs SuperFlow."""
    folder = project_folder()
    extras = [name for name in names if name != "onnx"]  # That one is always installed.
    if folder:
        wanted = f"{folder}[{','.join(extras)}]" if extras else str(folder)
        command = [sys.executable, "-m", "pip", "install", "--editable", wanted]
    elif not extras:
        print("Nothing to add.")
        return 0
    else:  # The downloaded app: its own Python may belong to root, so the parts go into the user's folder.
        command = [sys.executable, "-m", "pip", "install", "--upgrade", "--target", str(parts_dir())]
        command += part_requirements(extras)
    print(shlex.join(command))
    code = subprocess.run(command).returncode
    if code == 0:
        print("Done. If SuperFlow is running, end it and start it again.")
    return code


# Run by pkexec as root. The rule's path comes as $1, so no path is ever part of the script.
_ALLOW_TYPING = (
    "modprobe uinput 2>/dev/null; "
    "{ [ -e /usr/lib/udev/rules.d/60-superflow.rules ] || "  # The .deb package brings it.
    'install -m 644 "$1" /etc/udev/rules.d/60-superflow.rules; } && '
    "udevadm control --reload-rules && udevadm trigger --name-match=uinput"
)
PKEXEC_DISMISSED = (126, 127)  # The user closed the password window, or is not allowed.


def allow_typing() -> None:
    """Install the rule that lets the person at the computer use a virtual keyboard.

    The desktop asks for the password in a window of its own (polkit). Raises UserError if it did not work.
    """
    if can_type():
        return
    if not shutil.which("pkexec"):
        raise UserError("This computer cannot ask for your password here. Run: superflow setup")
    command = ["pkexec", "/bin/sh", "-c", _ALLOW_TYPING, "sh", str(KEYBOARD_RULE)]
    try:
        code = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=300).returncode
    except subprocess.TimeoutExpired:
        raise UserError("Nobody answered the password window.") from None
    if code in PKEXEC_DISMISSED:
        raise UserError("SuperFlow was not allowed to type for you. You can try again at any time.")
    for _ in range(20):  # udev needs a moment to change the device.
        if can_type():
            return
        time.sleep(0.1)
    if code:
        raise UserError("The permission could not be set. Run: superflow setup")
    raise UserError("The permission is set. Log out and in again, so it is used.")


def part_requirements(extras: list[str]) -> list[str]:
    """Return what the optional parts need, as pip understands it, from SuperFlow's own package data."""
    wanted = []
    for line in metadata.requires("superflow") or []:
        requirement, _, condition = line.partition(";")
        if any(re.search(rf"""extra\s*==\s*["']{re.escape(extra)}["']""", condition) for extra in extras):
            wanted.append(requirement.strip())
    return wanted


class _Questions:
    """Asks yes or no questions, or answers them itself."""

    def __init__(self, always_yes: bool):
        self.always_yes = always_yes

    def ask(self, question: str) -> bool:
        """Return whether the user agrees. Enter means yes."""
        if self.always_yes:
            print(f"{question} yes")
            return True
        try:
            return input(f"{question} [Y/n] ").strip().lower() in ("", "y", "yes")
        except EOFError:  # Nobody is there to answer.
            print("no")
            return False


def set_up(always_yes: bool = False) -> int:
    """Get everything ready. It can be repeated at any time, and only does what is still missing."""
    questions = _Questions(always_yes)
    print("Looking at your computer ...\n")
    checks = check_everything()
    report(checks)
    _fix(checks, questions)
    _add_to_desktop(questions)
    left = [check for check in check_everything() if check.needed and not check.fine and check.name != "Speech model"]
    if left:
        print("\nThese things still need your help:")
        report(left)
        return 1
    print("\nSuperFlow is ready. Start it with: superflow run")
    print("At the first start, choose a speech model in the window that opens.")
    return 0


def _fix(checks: list[Check], questions: _Questions) -> None:
    """Install what is missing in the system, and close an old gap, after asking for each."""
    missing = [check for check in checks if not check.fine and check.name != PRIVATE_KEYBOARD]
    commands = []
    if packages := sorted({package for check in missing for package in check.packages}):
        if shutil.which("apt"):
            commands.append(("sudo", "apt", "install", *(["--yes"] if questions.always_yes else []), *packages))
        else:
            print(f"\nPlease install these with your package manager: {', '.join(packages)}")
            print("The names are from Ubuntu. On your system, they may be a little different.")
    commands += _for_administrators(missing)
    _run("These commands get what is missing.", commands, questions)

    # A question of its own, because another program on this computer may still need the old way.
    old_gap = [check for check in checks if not check.fine and check.name == PRIVATE_KEYBOARD]
    title = "An older guide let every program read what you type. These commands end that after a restart."
    _run(title, _for_administrators(old_gap), questions)


def _for_administrators(checks: list[Check]) -> list[tuple[str, ...]]:
    return [command for check in checks for command in check.commands if command[0] == "sudo"]


def _run(title: str, commands: list[tuple[str, ...]], questions: _Questions) -> None:
    """Show the commands, ask, and run them one after another."""
    if not commands:
        return
    print(f"\n{title} They may ask for your password:\n")
    for command in commands:
        print(f"  {shlex.join(command)}")
    print()
    if not questions.ask("Run them now?"):
        return
    for command in commands:
        print(f"\n> {shlex.join(command)}")
        try:
            worked = subprocess.run(command).returncode == 0
        except OSError as error:
            print(error)
            worked = False
        if not worked:
            print("That did not work, so the rest is left out.")
            return


def _add_to_desktop(questions: _Questions) -> None:
    desktop.add_to_menu()
    print("\nSuperFlow is in your app menu.")
    if keys := desktop.hotkey():
        desktop.set_hotkey(keys)  # The folder of SuperFlow may have changed.
        print(f"Your hotkey is {keys}.")
    elif not desktop.can_set_hotkey():
        print(desktop.how_to_set_it_by_hand())
    elif questions.ask(f"Use {desktop.NORMAL_KEYS} to start and finish a dictation?"):
        try:
            print(f"Your hotkey is {desktop.set_hotkey()}.")
        except desktop.DesktopError as error:
            print(error)
    if not desktop.starts_at_login() and questions.ask("Start SuperFlow when you log in?"):
        desktop.start_at_login(True)

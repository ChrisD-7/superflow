"""Setting SuperFlow up, step by step, in the terminal.

Everything that changes the computer is shown first and only happens after a
yes. SuperFlow never asks for a password itself: `sudo` does that.
"""

from __future__ import annotations

import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from . import desktop
from .checks import PRIVATE_KEYBOARD, Check, check_everything, report

# The optional parts, from pyproject.toml.
PARTS = {
    "onnx": "The normal speech engine",
    "whisper": "Whisper models",
    "nvidia": "NVIDIA's libraries, so Whisper can use an NVIDIA graphics card. 1.3 GB",
    "graphics": "Graphics cards of all makers, for the normal speech engine. 7 MB",
    "transformers": "Other speech models from Hugging Face. Several GB",
}


def add_parts(names: list[str]) -> int:
    """Install optional parts into the Python that runs SuperFlow."""
    folder = Path(__file__).resolve().parents[1]
    if not (folder / "pyproject.toml").exists():
        print("SuperFlow was not installed from its own folder, so it cannot add parts.", file=sys.stderr)
        return 1
    extras = ",".join(name for name in names if name != "onnx")  # That one is always installed.
    command = [sys.executable, "-m", "pip", "install", "--editable", f"{folder}[{extras}]" if extras else str(folder)]
    print(shlex.join(command))
    code = subprocess.run(command).returncode
    if code == 0:
        print("Done. If SuperFlow is running, end it and start it again.")
    return code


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

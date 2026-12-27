"""The command line.

Pressing the hotkey runs `superflow toggle`, so that has to be quick. Everything
that is slow to load is only imported by the commands that need it.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from . import __version__
from .control import ask
from .errors import UserError

if TYPE_CHECKING:
    from .speech.service import Heard, Speech


def cmd_run(_args) -> int:
    """Start the app."""
    from .app import run

    return run()


def cmd_app(_args) -> int:
    """Open the Hub, and start the app first if necessary."""
    from .app import run

    return run(show_hub=True)


def _tell_app(command: str, **details: object) -> int:
    """Send a command to the running app."""
    answer = ask(command, **details)
    if answer is None:
        print("SuperFlow is not running. Start it with: superflow run", file=sys.stderr)
        return 1
    if not answer["ok"]:
        print(answer["error"], file=sys.stderr)
        return 1
    return 0


def cmd_simple(args) -> int:
    """Carry out a command that needs nothing but its name."""
    return _tell_app(args.command)


def cmd_settings(_args) -> int:
    """Open the settings in the Hub."""
    return _tell_app("hub", page="settings")


def cmd_screen(args) -> int:
    """Move the pill to another screen."""
    return _tell_app("move", screen=args.index)


def _hear(args) -> tuple[Path, Speech, Heard]:
    """Turn a sound file into text without the app."""
    from . import settings
    from .audio import read_audio
    from .speech import store
    from .speech.service import Speech

    chosen = settings.load()
    path = Path(args.path).expanduser().resolve()
    sound = read_audio(path)
    speech = Speech(store.find(args.model or chosen["model"]), chosen["device"])
    print(f"Loading {speech.model.name} ...", file=sys.stderr)
    try:
        speech.start()
        heard = speech.hear(sound, chosen["language"])
        print(f"{heard.seconds:.1f} s of sound in {heard.took:.1f} s on: {speech.runs_on}", file=sys.stderr)
    finally:
        speech.stop()
    return path, speech, heard


def cmd_meeting_file(args) -> int:
    """Transcribe a sound file and save it as a meeting, without the app."""
    from .meetings import new_meeting

    path, speech, heard = _hear(args)
    meeting = new_meeting()
    if path.suffix.lower() == ".wav":
        shutil.copyfile(path, meeting.audio)
        meeting.audio.chmod(0o600)
    meeting = meeting.save(
        status="", transcript=heard.text, duration=heard.seconds, language=heard.language, model=speech.model.name
    )
    print(f"Saved: {meeting.note}\n\n{heard.text}")
    return 0


def cmd_status(_args) -> int:
    """Print what the app is doing."""
    status = ask("status") or {"running": False}
    print(json.dumps(status, indent=2))
    return 0 if status["running"] else 1


def cmd_file(args) -> int:
    """Let the running app transcribe a sound file, and write the text into the user's app."""
    return _tell_app("file", path=str(Path(args.path).expanduser().resolve()))


def cmd_transcribe(args) -> int:
    """Transcribe a sound file and print the text, without the app."""
    from . import settings
    from .text import clean_text

    _, _, heard = _hear(args)
    print(heard.text if args.no_format else clean_text(heard.text, settings.load(), heard.language))
    return 0


def cmd_doctor(_args) -> int:
    """Check everything that SuperFlow needs."""
    from .checks import check_everything, our_command, report
    from .paths import config_file, data_dir

    fine = report(check_everything())
    print(f"\nSuperFlow is {'running' if ask('ping') else 'not running'}.")
    print(f"Settings: {config_file()}\nYour words, notes and models: {data_dir()}")
    if not fine:
        print(f"\nTo get what is missing, run: {shlex.join(our_command('setup'))}")
    return 0 if fine else 1


def cmd_setup(args) -> int:
    """Get everything that is missing, step by step."""
    from .installer import set_up

    return set_up(args.yes)


def cmd_add(args) -> int:
    """Install optional parts."""
    from .installer import PARTS, add_parts

    if unknown := set(args.parts) - set(PARTS):
        raise UserError(f"There is no part called {', '.join(sorted(unknown))}. To see all of them, run: superflow add")
    if args.parts:
        return add_parts(args.parts)
    for name, meaning in PARTS.items():
        print(f"{name:<14}{meaning}")
    return 0


def cmd_models(args) -> int:
    """List, search, download, choose or delete models."""
    from . import settings
    from .speech import fit, store
    from .speech.service import graphics_cards, measured_speeds

    chosen, name = settings.load(), " ".join(args.target)
    if args.action == "list":
        computer, speeds, cards = fit.this_computer(), measured_speeds(), graphics_cards()
        for model in store.all_models():
            graphics = cards[model.engine] and chosen["device"] != "cpu"
            mark = "*" if model.id == chosen["model"] else "+" if store.is_installed(model) else " "
            size = sum(file.size for file in model.files_for(graphics)) / 1e6
            rating = fit.rate(model, computer, speeds, graphics)
            print(f"{mark} {model.id:<28}{size:>6.0f} MB  {rating.rating:<11} {rating.why}")
        print("\n* in use   + downloaded")
        return 0
    if args.action == "search":
        for found in store.search(name):
            print(f"{found['id']:<60}{found['downloads']:>12} downloads")
        return 0
    if not name:
        print(f"Usage: superflow models {args.action} <model>", file=sys.stderr)
        return 2
    if args.action == "pull":
        try:
            model = store.find(name)
        except store.StoreError:
            if not chosen["unchecked_models"]:
                print("This model is not in the list, so SuperFlow has not checked it.", file=sys.stderr)
                print("To allow such models, open the Hub and choose Models.", file=sys.stderr)
                return 1
            model = store.look_up(name)
        store.fetch(model, graphics_cards()[model.engine] and chosen["device"] != "cpu", _show_progress)
        print(f"\n{model.name} is ready.")
        return 0
    model = store.find(name)
    if args.action == "use":
        if not store.is_installed(model) and not store.adopt(model):
            print(f"{model.name} is not downloaded yet. Run: superflow models pull {model.id}", file=sys.stderr)
            return 1
        settings.update({"model": model.id})
        ask("settings_changed")
        print(f"SuperFlow now uses {model.name}.")
        return 0
    if model.id == chosen["model"]:
        print(f"{model.name} is in use. Choose another model first.", file=sys.stderr)
        return 1
    store.delete(model)
    print(f"{model.name} is deleted.")
    return 0


def _show_progress(done: int, total: int) -> None:
    print(f"\r{done / 1e6:.0f} of {total / 1e6:.0f} MB", end="", flush=True)


def cmd_shortcut(args) -> int:
    """Set, remove or show the hotkey."""
    from . import desktop

    if args.action == "install":
        print(f"{desktop.set_hotkey(args.keys)} now starts and finishes a dictation.")
    elif args.action == "remove":
        desktop.remove_hotkey()
        print("The hotkey is removed.")
    else:
        print(desktop.hotkey() or "No hotkey is set.")
    if args.action != "status":
        ask("hotkey_changed")
    return 0


def cmd_uninstall(_args) -> int:
    """Take SuperFlow off the desktop."""
    from . import desktop
    from .paths import config_file, data_dir

    ask("quit")
    desktop.remove_everything()
    print("SuperFlow is no longer in your app menu, has no hotkey, and does not start at login.")
    print("Your words, your settings and the models are still here. To delete them, remove these folders:")
    print(f"  {data_dir()}\n  {config_file().parent}")
    program = os.environ.get("SUPERFLOW_PROGRAM", "")  # Set by the downloaded app.
    if program.startswith("/opt/"):
        print("To remove the program itself, and its permission to use a virtual keyboard: sudo apt remove superflow")
    else:
        print("To allow no virtual keyboard any more: sudo rm /etc/udev/rules.d/60-superflow.rules")
        if program:
            print(f"To remove the program itself: rm -r {Path(program).parents[1]} ~/.local/bin/superflow")
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="superflow", description="Private dictation and meeting notes.")
    p.add_argument("--version", action="version", version=f"SuperFlow {__version__}")
    sub = p.add_subparsers(dest="command")
    for name, fn, help_text in (
        ("run", cmd_run, "Start SuperFlow"),
        ("toggle", cmd_simple, "Start a dictation, or finish it"),
        ("stop", cmd_simple, "Finish the dictation"),
        ("cancel", cmd_simple, "Throw the dictation away"),
        ("retry", cmd_simple, "Try again to turn failed recordings into text"),
        ("paste", cmd_simple, "Write the last dictation again"),
        ("meeting", cmd_simple, "Start recording a meeting, or finish it"),
        ("pin", cmd_simple, "Fix the pill in its place, or let it move again"),
        ("settings", cmd_settings, "Open the settings"),
        ("status", cmd_status, "Show what SuperFlow is doing, as JSON"),
        ("quit", cmd_simple, "End SuperFlow"),
        ("doctor", cmd_doctor, "Check what SuperFlow needs"),
        ("uninstall", cmd_uninstall, "Remove SuperFlow from the desktop. Your words stay"),
    ):
        sub.add_parser(name, help=help_text).set_defaults(func=fn)
    sub.add_parser("app", aliases=["hub"], help="Open the SuperFlow Hub").set_defaults(func=cmd_app)
    pf = sub.add_parser("file", help="Transcribe a file and insert the text")
    pf.add_argument("path")
    pf.set_defaults(func=cmd_file)
    pt = sub.add_parser("transcribe", help="Turn a sound file into text")
    pt.add_argument("path")
    pt.add_argument("--model")
    pt.add_argument("--no-format", action="store_true")
    pt.set_defaults(func=cmd_transcribe)
    pm = sub.add_parser("meeting-file", help="Turn a sound file into a meeting with text")
    pm.add_argument("path")
    pm.add_argument("--model")
    pm.set_defaults(func=cmd_meeting_file)
    pmod = sub.add_parser("models", help="List, search, download, choose or delete speech models")
    pmod.add_argument("action", choices=["list", "search", "pull", "use", "rm"])
    pmod.add_argument("target", nargs="*")
    pmod.set_defaults(func=cmd_models)
    pse = sub.add_parser("setup", help="Get everything ready, step by step")
    pse.add_argument("--yes", action="store_true", help="answer every question with yes")
    pse.set_defaults(func=cmd_setup)
    pa = sub.add_parser("add", help="Install optional parts, or list them")
    pa.add_argument("parts", nargs="*", metavar="part")
    pa.set_defaults(func=cmd_add)
    ps = sub.add_parser("shortcut", help="Set, remove or show the hotkey")
    ps.add_argument("action", choices=["install", "remove", "status"])
    ps.add_argument("keys", nargs="?", default="", help="for example Super+Alt+D")
    ps.set_defaults(func=cmd_shortcut)
    psc = sub.add_parser("screen", help="Move the pill to screen N (1-based)")
    psc.add_argument("index", type=int)
    psc.set_defaults(func=cmd_screen)
    return p


def main(argv=None) -> int:
    args = parser().parse_args(argv if argv is not None else sys.argv[1:])
    if not args.command:
        args.command = "run"
        args.func = cmd_run
    try:
        return args.func(args) or 0
    except UserError as error:
        print(error, file=sys.stderr)
        return 1
    except ModuleNotFoundError as error:
        print(
            f"A part of SuperFlow is missing: {error.name}. To see how to get it, run: superflow doctor",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())

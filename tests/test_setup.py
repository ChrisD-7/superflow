"""Checking the computer and getting what is missing (finding H2).

Every program that could change something is replaced by a stand-in that writes down what it was asked to do.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from superflow import checks, cli, desktop, installer
from superflow.checks import Check
from superflow.speech.store import StoreError

ROOT = Path(__file__).parents[1]


@pytest.fixture
def asked(home, fake_program, monkeypatch):
    """Replace all programs that change the computer. Return a function with what they were asked to do."""
    diary = home / "asked.txt"
    note = f"import sys; print(*sys.argv[1:], file=open({str(diary)!r}, 'a'))"
    fake_program("sudo", note)
    fake_program("apt", "")
    ours = SimpleNamespace(executable=str(fake_program("python", note)), stderr=sys.stderr)
    monkeypatch.setattr(installer, "sys", ours)
    monkeypatch.setattr(checks, "_OLD_RULE", home / "no-old-rule")
    return lambda: diary.read_text().splitlines() if diary.exists() else []


@pytest.fixture
def bare_computer(monkeypatch):
    """Hide everything that may be installed on the computer that runs the tests."""
    real = checks.shutil.which
    hidden = {"pw-record", "superflow", "xdg-open", "xclip", "wl-copy"}
    monkeypatch.setattr(checks.shutil, "which", lambda name: None if name in hidden else real(name))
    monkeypatch.setattr(checks, "_works", lambda command: False)
    monkeypatch.setattr(desktop, "app_browser", lambda: "")


def by_name() -> dict[str, Check]:
    return {check.name: check for check in checks.check_everything()}


def test_a_bare_computer_gets_exact_advice(bare_computer, monkeypatch, home):
    monkeypatch.setattr(checks, "_OLD_RULE", home / "no-old-rule")
    found = by_name()
    advice = {name: check.advice() for name, check in found.items() if check.needed and not check.fine}
    assert advice["Recording"] == ["sudo apt install pipewire-bin"]
    assert advice["Pill"] == ["sudo apt install python3-gi gir1.2-gtk-4.0"]
    assert advice["Clipboard"] == ["sudo apt install xclip"]
    assert advice["Hub"] == []
    assert advice["Speech model"][0].endswith("superflow models pull cohere-transcribe-2-nano")
    assert advice["Writing text"][-1] == "sudo udevadm trigger --name-match=uinput"
    assert Path(advice["Writing text"][1].split()[4]).read_text().count('TAG+="uaccess"') == 1


def test_doctor_shows_the_advice(bare_computer, capsys):
    assert cli.main(["doctor"]) == 1
    text = capsys.readouterr().out
    assert "MISSING  Recording" in text
    assert "sudo apt install pipewire-bin" in text
    assert f"run: {desktop.program()} setup" in text  # The short name does not work yet.
    assert "SuperFlow is not running" in text


def test_doctor_works_without_any_of_our_parts(home):
    """It used to crash with a Python error if numpy was missing."""
    code = (
        "import sys\nfor name in ('numpy', 'onnxruntime', 'onnx_asr'): sys.modules[name] = None\n"
        "sys.path.insert(0, sys.argv[1])\nfrom superflow.cli import main\nsys.exit(main(['doctor']))"
    )
    done = subprocess.run([sys.executable, "-c", code, str(ROOT)], capture_output=True, text=True, timeout=60)
    assert "These parts are missing: numpy, onnxruntime, onnx_asr." in done.stdout, done.stderr
    assert done.returncode == 1
    assert "Traceback" not in done.stderr


def test_a_missing_part_is_explained_without_a_traceback(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "numpy", None)
    monkeypatch.delitem(sys.modules, "superflow.audio", raising=False)
    monkeypatch.delattr("superflow.audio")
    assert cli.main(["transcribe", "x.wav"]) == 1
    assert "superflow doctor" in capsys.readouterr().err


def test_the_old_keyboard_rule_is_reported(monkeypatch, tmp_path):
    """It let every program read all passwords that were typed (finding H12)."""
    rule = tmp_path / "99-uinput.rules"
    rule.write_text("")
    monkeypatch.setattr(checks, "_OLD_RULE", rule)
    monkeypatch.setattr(checks, "_RULE_IN_PLACE", tmp_path / "60-superflow.rules")
    check = by_name()["Private keyboard"]
    assert (check.fine, check.needed) == (False, False)
    assert "60-superflow.rules" in check.advice()[0]  # First the new rule, or SuperFlow could not write any more.
    assert check.advice()[-1] == f"sudo rm {rule}"


# ---- setup ----
def test_setup_does_everything_after_a_yes(bare_computer, asked, monkeypatch, capsys):
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "COSMIC")
    monkeypatch.setattr("builtins.input", lambda question: "")
    installer.set_up()
    first, *others = asked()
    assert first == "apt install gir1.2-gtk-4.0 pipewire-bin python3-gi xclip"
    assert [line.split()[0] for line in others] == ["modprobe", "install", "udevadm", "udevadm"]
    assert desktop.hotkey() == "Super+Alt+F"
    assert desktop.starts_at_login()
    text = capsys.readouterr().out
    assert text.index("sudo apt install") < text.index("> sudo apt install")  # Shown before it happens.


def test_setup_does_nothing_after_a_no(bare_computer, asked, monkeypatch):
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "COSMIC")
    monkeypatch.setattr("builtins.input", lambda question: "n")
    assert installer.set_up() == 1
    assert (asked(), desktop.hotkey(), desktop.starts_at_login()) == ([], "", False)


def test_the_old_keyboard_rule_has_a_question_of_its_own(asked, monkeypatch):
    """Another program may still need it."""
    missing = Check("Clipboard", False, "missing", packages=("xclip",))
    gap = Check(checks.PRIVATE_KEYBOARD, False, "open", needed=False, commands=(("sudo", "rm", "old"),))
    monkeypatch.setattr(installer, "check_everything", lambda: [missing, gap])
    questions = []

    def answer(question):
        questions.append(question)
        return "y" if len(questions) == 1 else "n"

    monkeypatch.setattr("builtins.input", answer)
    installer.set_up()
    assert questions[:2] == ["Run them now? [Y/n] "] * 2
    assert asked() == ["apt install xclip"]


def test_setup_changes_nothing_if_nobody_answers(bare_computer, asked, monkeypatch):
    def nobody(question):
        raise EOFError

    monkeypatch.setattr("builtins.input", nobody)
    assert installer.set_up() == 1
    assert (asked(), desktop.starts_at_login()) == ([], False)


def test_setup_stops_at_the_first_problem(bare_computer, asked, fake_program, capsys):
    fake_program("sudo", "import sys; sys.exit(1)")
    assert installer.set_up(always_yes=True) == 1
    assert capsys.readouterr().out.count("\n> sudo") == 1


def test_setup_on_another_linux_names_the_packages(bare_computer, asked, monkeypatch, capsys):
    hidden = installer.shutil.which
    monkeypatch.setattr(installer.shutil, "which", lambda name: None if name == "apt" else hidden(name))
    installer.set_up(always_yes=True)
    assert "with your package manager: gir1.2-gtk-4.0, pipewire-bin" in capsys.readouterr().out
    assert not any(line.startswith("apt") for line in asked())


def test_setup_is_happy_when_only_the_model_is_missing(asked, monkeypatch, capsys):
    """The model is chosen in the Hub, where the user sees how big it is."""
    model = Check("Speech model", False, "missing", commands=(("superflow", "models", "pull", "x"),))
    monkeypatch.setattr(installer, "check_everything", lambda: [Check("Python", True, "3.12"), model])
    assert installer.set_up(always_yes=True) == 0
    assert "SuperFlow is ready" in capsys.readouterr().out
    assert asked() == []


# ---- optional parts, and the end ----
def test_adding_parts(asked, capsys):
    assert cli.main(["add"]) == 0
    assert "whisper" in capsys.readouterr().out
    assert cli.main(["add", "whisper", "nvidia"]) == 0
    assert cli.main(["add", "onnx"]) == 0
    assert asked() == [f"-m pip install --editable {ROOT}[whisper,nvidia]", f"-m pip install --editable {ROOT}"]
    assert cli.main(["add", "whisper", "nonsense"]) == 1
    assert "no part called nonsense" in capsys.readouterr().err


def test_every_part_exists_in_the_project_file():
    import tomllib

    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert set(installer.PARTS) - {"onnx"} == set(project["optional-dependencies"]) - {"dev"}


def test_uninstall_keeps_the_words(home, monkeypatch, capsys):
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "COSMIC")
    history = checks.store.data_dir() / "history.jsonl"
    history.write_text("words")
    desktop.add_to_menu()
    desktop.start_at_login(True)
    desktop.set_hotkey()
    assert cli.main(["uninstall"]) == 0
    assert (desktop.hotkey(), desktop.starts_at_login(), history.read_text()) == ("", False, "words")
    assert str(history.parent) in capsys.readouterr().out


# ---- the scripts ----
SCRIPTS = ["install.sh", "bin/superflow", "packaging/build.sh", "packaging/install.sh", "packaging/superflow"]


@pytest.mark.parametrize("script", [*SCRIPTS, "packaging/deb/postinst", "packaging/deb/postrm"])
def test_scripts_are_programs(script):
    assert os.access(ROOT / script, os.X_OK)
    assert subprocess.run(["bash", "-n", str(ROOT / script)]).returncode == 0


@pytest.fixture
def installation(home, fake_program):
    """Copy the scripts into a folder of their own, with a stand-in for Python that notes its orders."""
    folder = home / "my apps" / "superflow"
    (folder / "bin").mkdir(parents=True)
    for name in ("install.sh", "bin/superflow"):
        shutil.copy2(ROOT / name, folder / name)
    diary = home / "orders.txt"
    stand_in = f"""import os, pathlib, sys
if sys.argv[1] == "-c": sys.exit()
print(pathlib.Path(sys.argv[0]).name, *sys.argv[1:], file=open({str(diary)!r}, "a"))
if "venv" in sys.argv:
    if os.environ.get("NO_VENV"): os.mkdir(".venv"); sys.exit(1)
    os.makedirs(".venv/bin")
    for name in ("pip", "python"): os.link(sys.argv[0], ".venv/bin/" + name)
"""
    fake_program("python3", stand_in)

    def run(*arguments, **environment):
        settings = {"PATH": os.environ["PATH"], "HOME": str(home)} | environment
        command = [str(folder / "install.sh"), *arguments]
        return subprocess.run(command, env=settings, capture_output=True, text=True, timeout=30)

    run.folder, run.orders = folder, lambda: diary.read_text().splitlines()
    return run


def test_the_install_script(installation, home):
    for _ in range(2):  # It can be repeated.
        done = installation("--yes")
        assert (done.returncode, done.stderr) == (0, "")
    pip = "pip install --quiet --disable-pip-version-check --editable ."
    setup = "python -m superflow setup --yes"
    assert installation.orders() == ["python3 -m venv .venv", pip, setup, pip, setup]
    assert (home / ".local/bin/superflow").resolve() == installation.folder / "bin/superflow"
    assert "after you log in the next time" in done.stdout


def test_the_install_script_without_venv(installation):
    done = installation(NO_VENV="1")
    assert done.returncode == 1
    assert "sudo apt install python3-venv" in done.stderr
    assert not (installation.folder / ".venv").exists()


def test_the_install_script_leaves_a_foreign_folder_alone(installation):
    mine = installation.folder / ".venv/mine"
    mine.mkdir(parents=True)
    assert installation().returncode == 1
    assert mine.exists()


def test_the_launcher_finds_our_python(home, fake_program):
    python = fake_program("chosen", "import os, sys; print(sys.argv[1:], os.environ['PYTHONPATH'].split(':')[0])")
    link = home / "superflow"
    link.symlink_to(ROOT / "bin/superflow")
    environment = os.environ | {"SUPERFLOW_PYTHON": str(python)}
    done = subprocess.run([str(link), "file", "a b.wav"], env=environment, capture_output=True, text=True)
    assert done.stdout == f"['-m', 'superflow', 'file', 'a b.wav'] {ROOT}\n"


def test_the_hotkey_command_loads_nothing_slow(home):
    """People press it and begin to speak at once."""
    code = (
        "import sys; from superflow.cli import main; main(['toggle']); print('numpy' in sys.modules, len(sys.modules))"
    )
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    numpy, modules = done.stdout.split()
    assert numpy == "False"
    assert int(modules) < 200


def test_errors_for_the_user_have_one_kind():
    from superflow.errors import UserError

    assert issubclass(StoreError, UserError)


# ---- allowing SuperFlow to type, from the Hub's welcome page ----
@pytest.fixture
def pkexec(fake_program, tmp_path, monkeypatch):
    """A stand-in for pkexec that notes its arguments and ends with a chosen code."""
    log = tmp_path / "pkexec.log"

    def create(code: int, allows: bool) -> Path:
        allowed = tmp_path / "allowed"
        script = f"import sys, pathlib; pathlib.Path({str(log)!r}).write_text(repr(sys.argv[1:]))"
        if allows:
            script += f"; pathlib.Path({str(allowed)!r}).touch()"
        fake_program("pkexec", f"{script}; sys.exit({code})")
        monkeypatch.setattr(installer, "can_type", allowed.exists)
        monkeypatch.setattr(installer.time, "sleep", lambda _: None)
        return log

    return create


def test_allowing_typing_asks_the_desktop_for_the_password(pkexec):
    log = pkexec(0, allows=True)
    installer.allow_typing()
    arguments = eval(log.read_text())
    assert arguments[:3] == ["/bin/sh", "-c", installer._ALLOW_TYPING]
    assert arguments[-1] == str(checks.KEYBOARD_RULE)  # The path is an argument, never part of the script.
    assert "60-superflow.rules" in installer._ALLOW_TYPING


@pytest.mark.parametrize("code", installer.PKEXEC_DISMISSED)
def test_a_closed_password_window_is_explained(pkexec, code):
    pkexec(code, allows=False)
    with pytest.raises(installer.UserError, match="not allowed"):
        installer.allow_typing()


def test_a_rule_that_does_not_work_at_once_asks_for_a_new_login(pkexec):
    pkexec(0, allows=False)
    with pytest.raises(installer.UserError, match="Log out"):
        installer.allow_typing()


def test_allowing_typing_does_nothing_if_it_is_allowed(monkeypatch):
    monkeypatch.setattr(installer, "can_type", lambda: True)
    monkeypatch.setattr(installer.subprocess, "run", None)  # Would fail if it were used.
    installer.allow_typing()


def test_without_pkexec_the_user_is_sent_to_the_terminal(monkeypatch):
    monkeypatch.setattr(installer, "can_type", lambda: False)
    monkeypatch.setattr(installer.shutil, "which", lambda name: None)
    with pytest.raises(installer.UserError, match="superflow setup"):
        installer.allow_typing()


# ---- the downloaded app ----
def test_the_downloaded_app_adds_parts_into_the_users_folder(asked, monkeypatch, home):
    monkeypatch.setattr(installer, "project_folder", lambda: None)
    monkeypatch.setattr(installer, "part_requirements", lambda extras: [f"{extra}-package" for extra in extras])
    assert cli.main(["add", "whisper"]) == 0
    (line,) = asked()
    assert line == f"-m pip install --upgrade --target {installer.parts_dir()} whisper-package"
    assert str(installer.parts_dir()).startswith(str(home))
    assert cli.main(["add", "onnx"]) == 0  # Always there, so nothing to do.
    assert len(asked()) == 1


def test_the_parts_come_from_the_package_data(monkeypatch):
    requires = ["numpy>=1.26", 'faster-whisper>=1.1.0; extra == "whisper"', "torch>=2.2; extra == 'transformers'"]
    monkeypatch.setattr(installer.metadata, "requires", lambda name: requires)
    assert installer.part_requirements(["whisper"]) == ["faster-whisper>=1.1.0"]
    assert installer.part_requirements(["whisper", "transformers"]) == ["faster-whisper>=1.1.0", "torch>=2.2"]
    assert installer.part_requirements(["graphics"]) == []


def test_the_downloaded_app_names_its_own_starter(monkeypatch, tmp_path):
    monkeypatch.setenv("SUPERFLOW_PROGRAM", str(tmp_path / "bin/superflow"))
    assert desktop.program() == tmp_path / "bin/superflow"


@pytest.mark.parametrize(
    ("program", "advice"),
    [
        ("/opt/superflow/bin/superflow", "sudo apt remove superflow"),
        ("/home/me/.local/share/superflow-app/bin/superflow", "rm -r /home/me/.local/share/superflow-app"),
    ],
)
def test_uninstall_says_how_to_remove_the_downloaded_app(home, monkeypatch, capsys, program, advice):
    monkeypatch.setenv("SUPERFLOW_PROGRAM", program)
    assert cli.main(["uninstall"]) == 0
    assert advice in capsys.readouterr().out


def test_the_packaged_rule_is_not_installed_twice(monkeypatch, tmp_path):
    monkeypatch.setattr(checks, "PACKAGED_RULE", tmp_path / "60-superflow.rules")
    assert any("install" in command for command in checks._allow_keyboard())
    (tmp_path / "60-superflow.rules").write_text("rule")
    assert not any("install" in command for command in checks._allow_keyboard())

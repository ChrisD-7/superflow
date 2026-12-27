"""The user's own program that changes a dictation before it is written."""

import sys

import pytest

from superflow import hook
from superflow.hook import apply_hook, hook_file


def install(python: str, executable: bool = True) -> None:
    path = hook_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\nimport sys\n{python}\n")
    path.chmod(0o755 if executable else 0o644)


def test_without_a_hook_the_text_stays():
    assert apply_hook("Hello there.") == "Hello there."


def test_the_hook_changes_the_text():
    install("print('# ' + sys.stdin.read().upper())")
    assert apply_hook("hello") == "# HELLO"  # print() adds one newline, and it is removed.


def test_a_hook_that_prints_nothing_means_nothing_is_written():
    install("sys.stdin.read()")
    assert apply_hook("hello") == ""


@pytest.mark.parametrize("python", ["sys.exit(3)", "raise SystemExit('broken')"])
def test_a_failing_hook_leaves_the_text_alone(python, caplog):
    install(python)
    assert apply_hook("secret words") == "secret words"
    assert "secret words" not in caplog.text  # The log never holds the user's words.


def test_a_slow_hook_leaves_the_text_alone(monkeypatch):
    monkeypatch.setattr(hook, "LONGEST", 0.2)
    install("import time; time.sleep(5)")
    assert apply_hook("hello") == "hello"


def test_a_hook_that_is_not_executable_is_ignored():
    install("print('changed')", executable=False)
    assert apply_hook("hello") == "hello"


def test_empty_text_never_reaches_the_hook():
    install("print('invented')")
    assert apply_hook("") == ""

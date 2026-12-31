"""The settings file: reading it, checking it, and changing it safely.

Three rules protect the user's dictionary, snippets and choices:

* A change is made under a lock, so two parts of the app cannot undo each other.
* The file is replaced in one step, so nobody can read half of it.
* If a file cannot be understood, a copy is kept before anything is written.

This module uses only built-in Python, because the pill needs it too.
"""

from __future__ import annotations

import copy
import json
import logging
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from .errors import UserError
from .paths import config_file, locked, write_private
from .speech.catalogue import DEFAULT_MODEL

log = logging.getLogger(__name__)

THEMES = ("light", "dark")
DEVICES = ("auto", "cpu")
INSERT_MODES = ("auto", "clipboard", "uinput")
POLISH_MODES = ("off", "clean", "prompt")
LONGEST_TEXT = 20_000  # Characters in one snippet. Stops an accident from filling the file.


class SettingsError(UserError):
    """A setting has a value that cannot be used. The message is for the user."""


# --------------------------------------------------------------------------
# What each setting may contain
# --------------------------------------------------------------------------
def _yes_or_no(value: Any) -> bool:
    if not isinstance(value, bool):
        raise SettingsError("must be on or off")
    return value


def _text(value: Any) -> str:
    if not isinstance(value, str) or len(value) > LONGEST_TEXT:
        raise SettingsError("must be a short piece of text")
    return value.strip()


def _name(value: Any) -> str:
    if not (name := _text(value)):
        raise SettingsError("must not be empty")
    return name


def _local_url(value: Any) -> str:
    """Allow only localhost HTTP endpoints so speech and notes never leave this computer."""
    text = _text(value).rstrip("/")
    if not text:
        return ""
    from urllib.parse import urlsplit

    parts = urlsplit(text)
    try:
        _ = parts.port
    except ValueError:
        raise SettingsError("must have a valid port number") from None
    if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise SettingsError("must be a localhost URL (http://127.0.0.1 or http://localhost)")
    return text


def _one_of(*choices: str) -> Callable[[Any], str]:
    def check(value: Any) -> str:
        if value not in choices:
            raise SettingsError(f"must be one of: {', '.join(choices)}")
        return value

    return check


def _device(value: Any) -> str:
    # Versions up to 0.4.0 also had "cuda". A graphics card is now always tried first.
    return _one_of(*DEVICES)("auto" if value == "cuda" else value)


def _number(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SettingsError("must be a number")
    return int(value)


def _number_or_nothing(value: Any) -> int | None:
    return None if value is None else _number(value)


def _days(value: Any) -> int | None:
    days = _number_or_nothing(value)
    if days is not None and days < 0:
        raise SettingsError("must not be below zero")
    return days


def _word_list(value: Any) -> dict[str, str]:
    """Check a list of "when I say this, write that" pairs."""
    if not isinstance(value, dict):
        raise SettingsError("must be a list of words")
    for spoken, written in value.items():
        if not isinstance(written, str) or len(spoken) > LONGEST_TEXT or len(written) > LONGEST_TEXT:
            raise SettingsError("must be a list of words")
    return dict(value)


# Each setting: its starting value, and the check that every new value must pass.
SCHEMA: dict[str, tuple[Any, Callable[[Any], Any]]] = {
    "model": (DEFAULT_MODEL, _name),
    "keep_days": (None, _days),  # How long to keep dictations. None means forever, 0 means not at all.
    "unchecked_models": (False, _yes_or_no),  # Whether models outside the catalogue are allowed.
    "device": ("auto", _device),
    "language": ("auto", _name),
    "insert_text": (True, _yes_or_no),
    "insert_mode": ("auto", _one_of(*INSERT_MODES)),
    "remove_fillers": (True, _yes_or_no),
    "spoken_punctuation": (False, _yes_or_no),
    "replacements": ({}, _word_list),
    "snippets": ({}, _word_list),
    "theme": ("light", _one_of(*THEMES)),
    "user_name": ("", _text),
    "input_source": ("", _text),
    "meeting_system_audio": (True, _yes_or_no),
    "meeting_diarize": (False, _yes_or_no),
    "meeting_call_detect": (False, _yes_or_no),
    "meeting_auto_stop": (True, _yes_or_no),
    "polish_mode": ("off", _one_of(*POLISH_MODES)),
    "llm_url": ("http://127.0.0.1:11434", _local_url),
    "llm_model": ("qwen3:0.6b", _text),
    "mcp_enabled": (False, _yes_or_no),
    "edge_monitor": (1, _number),
    "edge_x": (None, _number_or_nothing),
    "edge_y": (None, _number_or_nothing),
    "pinned": (False, _yes_or_no),
}


def defaults() -> dict[str, Any]:
    """Return a fresh copy of the starting settings."""
    return {name: copy.deepcopy(start) for name, (start, _) in SCHEMA.items()}


# --------------------------------------------------------------------------
# Reading and changing the file
# --------------------------------------------------------------------------
def _read_file() -> tuple[dict[str, Any], dict[str, Any]]:
    """Return the checked settings, and everything the file held."""
    path = config_file()
    settings = defaults()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return settings, {}

    problems = []
    try:
        stored = json.loads(text)
        if not isinstance(stored, dict):
            raise ValueError("it does not hold a list of settings")
    except ValueError as error:
        stored = {}
        problems.append(f"it cannot be read ({error})")
    for name, value in stored.items():
        if name in SCHEMA:
            try:
                settings[name] = SCHEMA[name][1](value)
            except SettingsError as error:
                problems.append(f"'{name}' {error}")

    if problems:
        # Named after the file's own time, so one bad file makes one copy.
        spare = path.with_name(f"config.broken-{path.stat().st_mtime_ns}.json")
        if not spare.exists():
            write_private(spare, text)
            log.warning("Settings problem: %s. A copy was kept in %s", "; ".join(problems), spare)
    return settings, stored


def load() -> dict[str, Any]:
    """Return the current settings. Missing or unusable values get their defaults."""
    return _read_file()[0]


@contextmanager
def editing() -> Iterator[dict[str, Any]]:
    """Change settings safely.

    with editing() as settings:
        settings["snippets"]["my email"] = "me@example.com"

    Nothing is saved if the block fails or a value is not allowed.
    """
    with locked(config_file()):
        settings, stored = _read_file()
        yield settings
        for name, (_, check) in SCHEMA.items():
            try:
                settings[name] = check(settings[name])
            except SettingsError as error:
                raise SettingsError(f"'{name}' {error}") from None
        # Only real choices are written, so a better default can still reach the user later.
        # Settings from a newer version are kept, so going back loses nothing.
        start = defaults()
        chosen = {name: value for name, value in settings.items() if name in stored or value != start[name]}
        write_private(config_file(), json.dumps(stored | chosen, indent=2, ensure_ascii=False) + "\n")


def update(changes: Mapping[str, Any]) -> dict[str, Any]:
    """Save several settings at once and return all of them. Unknown names are ignored."""
    with editing() as settings:
        settings.update({name: value for name, value in changes.items() if name in SCHEMA})
    return settings

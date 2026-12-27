"""The scratchpad: short notes the user keeps in the Hub."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from .paths import data_dir, locked, write_private

log = logging.getLogger(__name__)


def _file() -> Path:
    return data_dir() / "scratchpad.json"


def _newest_first(notes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(notes, key=lambda note: str(note.get("updated_at", "")), reverse=True)


def read_notes() -> list[dict[str, Any]]:
    """Return all notes, the most recently changed first."""
    path = _file()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    try:
        notes = json.loads(text)
        return _newest_first([note for note in notes if isinstance(note, dict)])
    except (ValueError, TypeError):
        spare = path.with_name(f"scratchpad.broken-{path.stat().st_mtime_ns}.json")
        if not spare.exists():
            write_private(spare, text)
            log.warning("The scratchpad cannot be read. A copy was kept in %s", spare)
        return []


def _save(notes: list[dict[str, Any]]) -> None:
    write_private(_file(), json.dumps(notes, indent=2, ensure_ascii=False) + "\n")


def save_note(note_id: str, title: str, body: str) -> dict[str, Any]:
    """Create a note, or replace the one with this id."""
    note = {
        "id": note_id or uuid.uuid4().hex[:12],
        "title": title.strip() or "Untitled note",
        "body": body,
        "updated_at": datetime.now().astimezone().isoformat(timespec="milliseconds"),
    }
    with locked(_file()):
        others = [other for other in read_notes() if other.get("id") != note["id"]]
        _save([note, *others])
    return note


def delete_note(note_id: str) -> bool:
    """Remove a note. Return False if it is not there."""
    with locked(_file()):
        notes = read_notes()
        others = [note for note in notes if note.get("id") != note_id]
        if len(others) == len(notes):
            return False
        _save(others)
    return True

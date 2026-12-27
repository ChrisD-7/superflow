"""Everything the user has dictated: one line of JSON for each dictation.

A plain text file is easy to read, back up and move. The app keeps a copy in
memory, so the Hub can ask for it as often as it likes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .paths import data_dir, locked, write_private

log = logging.getLogger(__name__)


def count_words(text: str) -> int:
    """Count the words in a text."""
    return len(text.split())


class History:
    """The list of past dictations. Safe to use from several threads and programs."""

    def __init__(self, path: Path | None = None):
        self._path = path
        self._rows: list[dict[str, Any]] = []
        self._seen: tuple[Any, ...] = ()
        self._guard = threading.Lock()

    @property
    def path(self) -> Path:
        """Return the file. It is looked up each time, so tests can move it."""
        return self._path or data_dir() / "history.jsonl"

    def add(self, text: str, **details: Any) -> dict[str, Any]:
        """Save one dictation and return its row."""
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        row = {"id": uuid.uuid4().hex[:12], "ts": now, "text": text, **details}
        with self._guard, locked(self.path):
            handle = os.open(self.path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(handle, "r+b") as file:
                # After a power cut the last line can be half written. Start a fresh one.
                size = file.seek(0, os.SEEK_END)
                broken = bool(size) and os.pread(handle, 1, size - 1) != b"\n"
                line = json.dumps(row, ensure_ascii=False) + "\n"
                file.write(("\n" * broken + line).encode())
                file.flush()
                os.fsync(file.fileno())
        return row

    def rows(self) -> list[dict[str, Any]]:
        """Return all dictations, newest first."""
        with self._guard:
            path = self.path
            try:
                info = path.stat()
            except FileNotFoundError:
                return []
            seen = (path, info.st_ino, info.st_mtime_ns, info.st_size)
            if seen != self._seen:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
                self._rows = [row for line in reversed(lines) if (row := _parse(line))]
                self._seen = seen
            return list(self._rows)

    def delete(self, row_id: str) -> bool:
        """Remove one dictation. Return False if it is not there."""
        return self._keep(lambda row: row["id"] != row_id) > 0

    def delete_older_than(self, days: int) -> int:
        """Remove dictations older than this many days, and return how many went."""
        limit = (datetime.now().astimezone() - timedelta(days=days)).isoformat()
        return self._keep(lambda row: not row["ts"] or row["ts"] >= limit)

    def _keep(self, wanted: Any) -> int:
        """Keep the wanted rows, and lines nobody can read. Return how many were removed."""
        with self._guard, locked(self.path):
            if not self.path.exists():
                return 0
            lines = self.path.read_text(encoding="utf-8").splitlines()
            kept = [line for line in lines if not (row := _parse(line)) or wanted(row)]
            if len(kept) < len(lines):
                write_private(self.path, "".join(f"{line}\n" for line in kept))
            return len(lines) - len(kept)

    def stats(self) -> dict[str, Any]:
        """Return the numbers for the Hub's Home and Insights pages."""
        today = date.today()
        daily: defaultdict[str, int] = defaultdict(int)
        total = timed_words = 0
        seconds = 0.0
        for row in self.rows():
            total += row["words"]
            daily[row["ts"][:10]] += row["words"]
            if row["duration"] > 0:
                timed_words += row["words"]
                seconds += row["duration"]
        daily.pop("", None)

        # A streak still counts in the morning, before today's first dictation.
        day = today if daily.get(today.isoformat()) else today - timedelta(days=1)
        streak = 0
        while daily.get(day.isoformat()):
            streak += 1
            day -= timedelta(days=1)
        return {
            "total_words": total,
            "today_words": daily.get(today.isoformat(), 0),
            "daily_words": dict(daily),
            "streak_days": streak,
            "avg_wpm": round(timed_words / seconds * 60) if seconds else 0,
        }


def _parse(line: str) -> dict[str, Any] | None:
    """Turn one line into a row, or None if it is damaged."""
    try:
        row = json.loads(line)
        text = str(row["text"])
        return {
            # Very old rows have no id. A fingerprint of the line is a stable one.
            "id": str(row.get("id") or f"line-{hashlib.sha256(line.encode()).hexdigest()[:12]}"),
            "ts": str(row.get("ts") or ""),
            "text": text,
            "words": count_words(text),
            "duration": float(row.get("duration") or 0),
            "elapsed": float(row.get("elapsed") or 0),
            "language": str(row.get("language") or ""),
            "model": str(row.get("model") or ""),
        }
    except (ValueError, TypeError, KeyError, AttributeError):
        return None

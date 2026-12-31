"""Meeting notes: one Markdown file for each meeting, next to its recording.

The order of work is what keeps a meeting safe. The note is written first and
the sound goes straight into the meetings folder. Transcribing comes last. If
anything fails on the way, the recording is still there and can be tried again.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from .paths import meetings_dir, write_private

# What a note says about itself until its text is ready. A finished note says nothing.
RECORDING = "recording"
WAITING = "waiting for transcription"

_STEM = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]*")
_STARTED = re.compile(r"meeting-(\d{8}-\d{6})")
_SPEAKER = re.compile(r"^\[\d+:\d{2}(?::\d{2})?\] \*\*([^*:\n]+):\*\*", re.MULTILINE)
_SUMMARY_HEADING = re.compile(r"^## Summary[ \t]*$", re.MULTILINE)
_TRANSCRIPT_HEADING = re.compile(r"^## Transcript[ \t]*$", re.MULTILINE)
_RESERVED_HEADING = re.compile(r"^## (Summary|Transcript)[ \t]*$", re.MULTILINE | re.IGNORECASE)
_EMPTY = "(No speech recognized)"


def _sanitize_summary(summary: str) -> str:
    """Demote reserved section headings inside an AI summary so they cannot split the note."""
    return _RESERVED_HEADING.sub(r"### \1", summary).strip()


@dataclass(frozen=True)
class Meeting:
    """One meeting. `stem` is its file name without the ending."""

    stem: str
    title: str
    started: datetime
    duration: float = 0.0
    language: str = ""
    model: str = ""
    status: str = ""
    problem: str = ""
    transcript: str = ""
    ai_summary: str = ""

    @property
    def note(self) -> Path:
        """Return the Markdown file."""
        return meetings_dir() / f"{self.stem}.md"

    @property
    def audio(self) -> Path:
        """Return the recording, which may no longer exist."""
        return meetings_dir() / f"{self.stem}.wav"

    @property
    def system_audio(self) -> Path:
        """Return the system-audio loopback recording, if captured."""
        return meetings_dir() / f"{self.stem}.system.wav"

    def markdown(self) -> str:
        """Return the note as text."""
        details = {
            "Duration": f"{self.duration:.1f} s",
            "Language": self.language or "unknown",
            "Model": self.model,
            "Status": self.status,
            "Problem": self.problem,
        }
        lines = "\n".join(f"- {name}: {value}" for name, value in details.items() if value)
        summary_clean = _sanitize_summary(self.ai_summary)
        summary_block = f"## Summary\n\n{summary_clean}\n\n" if summary_clean else ""
        text = self.transcript.strip() or ("" if self.status else _EMPTY)
        return f"# {self.title}\n\n{lines}\n\n{summary_block}## Transcript\n\n{text}\n"

    def save(self, **changes: object) -> Meeting:
        """Write the note, with these changes, and return the new version."""
        if "ai_summary" in changes and isinstance(changes["ai_summary"], str):
            changes["ai_summary"] = _sanitize_summary(changes["ai_summary"])
        updated = replace(self, **changes)  # type: ignore[arg-type]
        write_private(updated.note, updated.markdown())
        return updated

    def summary(self) -> dict[str, object]:
        """Return the short form for the Hub's list."""
        return {
            "stem": self.stem,
            "title": self.title,
            "ts": self.started.isoformat(timespec="seconds"),
            "duration": self.duration,
            "language": self.language,
            "model": self.model,
            "status": self.status,
            "problem": self.problem,
            "preview": " ".join(self.transcript.split())[:160],
            "has_audio": self.audio.exists(),
            "has_summary": bool(self.ai_summary.strip()),
        }


def new_meeting() -> Meeting:
    """Create and save an empty note for a meeting that starts now."""
    started = datetime.now().astimezone()
    stem = first = f"meeting-{started:%Y%m%d-%H%M%S}"
    number = 1
    while (meetings_dir() / f"{stem}.md").exists():
        number += 1
        stem = f"{first}-{number}"
    title = f"Meeting, {started.day} {started:%B %Y %H:%M}"
    return Meeting(stem, title, started, status=RECORDING).save()


def read_meeting(stem: str) -> Meeting | None:
    """Return one meeting, or None if there is no such note."""
    if not _STEM.fullmatch(stem):
        return None  # Keeps names like "../secret" out.
    path = meetings_dir() / f"{stem}.md"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None

    transcript_match = _TRANSCRIPT_HEADING.search(text)
    if transcript_match:
        head = text[: transcript_match.start()]
        transcript = text[transcript_match.end() :]
    else:
        head = text
        transcript = ""

    ai_summary = ""
    summary_match = _SUMMARY_HEADING.search(head)
    if summary_match:
        ai_summary = head[summary_match.end() :].strip()
        head = head[: summary_match.start()]

    found = dict(re.findall(r"^- (\w+): *(.*)$", head, re.MULTILINE))
    title = re.search(r"^# (.+)$", head, re.MULTILINE)
    seconds = re.match(r"\d+(?:\.\d+)?", found.get("Duration", ""))
    if name := _STARTED.match(stem):
        started = datetime.strptime(name[1], "%Y%m%d-%H%M%S").astimezone()
    else:
        started = datetime.fromtimestamp(path.stat().st_mtime).astimezone()
    return Meeting(
        stem=stem,
        title=title[1].strip() if title else stem,
        started=started,
        duration=float(seconds[0]) if seconds else 0.0,
        language=found.get("Language", ""),
        model=found.get("Model", ""),
        status=found.get("Status", ""),
        problem=found.get("Problem", ""),
        transcript=transcript.strip() if transcript_match else head.strip(),
        ai_summary=ai_summary,
    )


def list_meetings() -> list[Meeting]:
    """Return all meetings, newest first."""
    stems = (path.stem for path in meetings_dir().glob("*.md"))
    found = [meeting for stem in stems if (meeting := read_meeting(stem))]
    return sorted(found, key=lambda meeting: meeting.started, reverse=True)


def unfinished_meetings(except_for: str = "") -> list[Meeting]:
    """Return meetings that still need their text, oldest first.

    `except_for` is the meeting that is being recorded right now. Any other note
    that still says "recording" belongs to an app that crashed.
    """
    found = []
    for meeting in reversed(list_meetings()):
        if meeting.stem == except_for:
            continue
        if meeting.status and (meeting.audio.exists() or meeting.system_audio.exists()):
            found.append(meeting.save(status=WAITING))
        elif meeting.status:
            meeting.save(status="", problem="The recording is missing.")
    return found


def delete_meeting(stem: str) -> bool:
    """Remove a note and its recording. Return False if it is not there."""
    meeting = read_meeting(stem)
    if meeting is None:
        return False
    meeting.audio.unlink(missing_ok=True)
    meeting.system_audio.unlink(missing_ok=True)
    meeting.note.unlink()
    return True


def speakers_in(transcript: str) -> list[str]:
    """Return unique speaker names found in a transcript, in order of first appearance."""
    seen: list[str] = []
    for name in _SPEAKER.findall(transcript):
        if name not in seen:
            seen.append(name)
    return seen


def rename_speaker(stem: str, old_name: str, new_name: str) -> Meeting | None:
    """Rename a speaker label across a meeting's transcript. Return None if invalid or missing."""
    old = old_name.strip()
    new = new_name.strip()
    if not old or not new or "*" in new or "\n" in new or "\r" in new or ":" in new:
        return None
    meeting = read_meeting(stem)
    if meeting is None:
        return None
    updated = meeting.transcript.replace(f"] **{old}:** ", f"] **{new}:** ")
    if updated == meeting.transcript:
        return meeting
    return meeting.save(transcript=updated)

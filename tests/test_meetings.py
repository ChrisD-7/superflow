"""Meetings must survive a crash and a second meeting in the same second (findings C2, M20)."""

import shutil
import stat
from datetime import datetime

import pytest
from conftest import SAMPLE

from superflow import meetings
from superflow.paths import meetings_dir


def waiting_meeting() -> meetings.Meeting:
    meeting = meetings.new_meeting()
    shutil.copy(SAMPLE, meeting.audio)
    return meeting.save(status=meetings.WAITING)


def test_two_meetings_in_the_same_second_get_their_own_files():
    first, second = meetings.new_meeting(), meetings.new_meeting()
    assert first.note != second.note
    assert first.audio != second.audio
    assert stat.S_IMODE(first.note.stat().st_mode) == 0o600


def test_a_note_can_be_read_back():
    saved = meetings.new_meeting().save(
        status="", transcript="Line one.\n\n## A heading", duration=61.25, language="en"
    )
    read = meetings.read_meeting(saved.stem)
    assert read.transcript == "Line one.\n\n## A heading"
    assert (read.duration, read.language, read.status, read.title) == (61.2, "en", "", saved.title)
    assert read.started == saved.started.replace(microsecond=0)


def test_an_empty_finished_note_says_so():
    note = meetings.new_meeting().save(status="").note
    assert "(No speech recognized)" in note.read_text()


def test_notes_from_older_versions_are_still_shown():
    old = "# Weekly Sync\n\n- Duration: 42.5 s\n- Language: en\n- Model: large-v3\n\n## Transcript\nWe shipped it.\n"
    (meetings_dir() / "meeting-20261222-090000.md").write_text(old)
    (meetings_dir() / "my own note.md").write_text("ignored: this name was not made by SuperFlow")
    (meeting,) = meetings.list_meetings()
    assert (meeting.title, meeting.duration, meeting.transcript) == ("Weekly Sync", 42.5, "We shipped it.")
    assert meeting.started.replace(tzinfo=None) == datetime(2026, 12, 22, 9)


@pytest.mark.parametrize("stem", ["../secret", "..", "", "a/b", ".hidden", "a\x00b"])
def test_names_cannot_leave_the_folder(stem):
    assert meetings.read_meeting(stem) is None
    assert not meetings.delete_meeting(stem)


def test_a_meeting_that_was_cut_off_by_a_crash_is_picked_up():
    meeting = meetings.new_meeting()  # Its note still says "recording".
    shutil.copy(SAMPLE, meeting.audio)
    assert meetings.unfinished_meetings(except_for=meeting.stem) == []
    assert meetings.read_meeting(meeting.stem).status == meetings.RECORDING
    assert [found.stem for found in meetings.unfinished_meetings()] == [meeting.stem]
    assert meetings.read_meeting(meeting.stem).status == meetings.WAITING


def test_a_lost_recording_is_reported_once_and_not_tried_for_ever():
    meeting = meetings.new_meeting()
    assert meetings.unfinished_meetings() == []
    assert meetings.read_meeting(meeting.stem).problem == "The recording is missing."


def test_deleting_removes_the_note_and_the_sound():
    meeting = waiting_meeting()
    shutil.copy(SAMPLE, meeting.system_audio)
    assert meetings.delete_meeting(meeting.stem)
    assert not meeting.note.exists()
    assert not meeting.audio.exists()
    assert not meeting.system_audio.exists()


def test_speakers_in_and_rename_speaker():
    transcript = "[0:00] **You:** Hi team.\n\n[0:05] **Speaker 1:** Hello!\n\n[0:12] **Speaker 1:** Let's start."
    meeting = meetings.new_meeting().save(status="", transcript=transcript)
    assert meetings.speakers_in(meeting.transcript) == ["You", "Speaker 1"]
    renamed = meetings.rename_speaker(meeting.stem, "Speaker 1", "Alex")
    assert renamed is not None
    assert meetings.speakers_in(renamed.transcript) == ["You", "Alex"]
    assert "**Alex:** Hello!" in renamed.transcript
    assert "**Alex:** Let's start." in renamed.transcript
    assert "**You:** Hi team." in renamed.transcript
    assert meetings.rename_speaker(meeting.stem, "You", "Bad:Name") is None


def test_ai_summary_with_reserved_headings_round_trips_cleanly():
    transcript = "[0:00] **You:** Ship Friday."
    tricky_summary = (
        "Overview mentioning ## Transcript inline.\n\n"
        "## Transcript\n- Quoted section\n\n"
        "## Summary\n- Nested summary"
    )
    saved = meetings.new_meeting().save(status="", transcript=transcript, ai_summary=tricky_summary)
    reloaded = meetings.read_meeting(saved.stem)
    assert reloaded is not None
    assert reloaded.transcript == transcript
    assert "### Transcript" in reloaded.ai_summary
    assert "### Summary" in reloaded.ai_summary
    assert "\n## Transcript\n" not in reloaded.ai_summary
    assert "\n## Summary\n" not in reloaded.ai_summary
    assert "Overview mentioning ## Transcript inline." in reloaded.ai_summary

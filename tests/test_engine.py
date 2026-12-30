"""What happens between pressing the hotkey and seeing the text (findings C1, C4, H13, H15, M17, M21, M23)."""

import os
import shutil
import signal
import threading
import time

import numpy as np
import pytest
from conftest import RECORDER, SAMPLE, until
from test_audio import tone, write_wav

from superflow import engine as engine_module
from superflow import meetings, settings
from superflow.engine import Engine
from superflow.insert import InsertError
from superflow.paths import data_dir
from superflow.speech import catalogue, store
from superflow.speech.service import SpeechError


@pytest.fixture
def written(monkeypatch):
    """Collect what is written into the user's app."""
    texts = []
    monkeypatch.setattr(engine_module, "insert", lambda text, mode: texts.append(text))
    return texts


@pytest.fixture
def start(stand_in_model, fake_program, monkeypatch, written):
    """Return a function that starts an engine with a stand-in model and microphone."""
    running = []

    def create(act: str = "measure", recorder: str = RECORDER, **chosen) -> Engine:
        fake_program("pw-record", recorder)
        model = stand_in_model(act)
        monkeypatch.setitem(catalogue.MODELS, model.id, model)
        settings.update({"model": model.id, "language": "en", **chosen})
        running.append(Engine())
        running[-1].start()
        return running[-1]

    yield create
    for engine in running:
        engine.close()


def change_model(act: str) -> None:
    """Let the stand-in model behave differently from its next start on."""
    (data_dir() / "models/stand-in/act.txt").write_text(act.ljust(20))


def unfinished() -> list:
    return sorted((data_dir() / "unfinished").glob("*.wav"))


def dictate(engine: Engine, seconds: float = 0.3) -> None:
    engine.toggle()
    assert engine.status()["state"] == "recording"
    time.sleep(seconds)
    engine.toggle()


def last_notice(engine: Engine) -> dict:
    return engine.status()["notices"][-1]


def is_idle(engine: Engine) -> bool:
    return engine.status()["state"] == "idle"


# ---- the normal way ----
def test_from_the_hotkey_to_the_text(start, written):
    engine = start()
    engine.toggle()
    until(lambda: engine.status()["level"] > 0.5)
    assert engine.status()["seconds"] > 0
    (recording,) = unfinished()
    assert recording.stat().st_mode & 0o777 == 0o600
    before = engine.status()["changes"]["history"]
    engine.toggle()
    until(lambda: is_idle(engine))

    (row,) = engine.history.rows()
    assert written == [row["text"]]
    assert row["text"].endswith("s in en.")
    assert (row["language"], row["model"]) == ("en", "Stand-in")
    status = engine.status()
    assert status["changes"]["history"] == before + 1
    assert (last_notice(engine)["text"], last_notice(engine)["problem"]) == ("4 words", False)
    assert (status["model_state"], status["runs_on"], status["unfinished"]) == ("ready", "Processor", 0)
    assert unfinished() == []  # No sound is left behind.


def test_the_log_never_holds_the_words(start, written, caplog):
    caplog.set_level("DEBUG")
    engine = start()
    dictate(engine)
    until(lambda: written and is_idle(engine))
    assert "Ready after" in caplog.text  # The log works.
    assert written[0] not in caplog.text


def test_the_text_can_be_written_again(start, written):
    engine = start()
    engine.paste()
    assert last_notice(engine)["text"] == "There is nothing to write yet."
    dictate(engine)
    until(lambda: is_idle(engine))
    engine.paste()
    until(lambda: len(written) == 2)
    assert written[0] == written[1]


def test_nothing_is_kept_if_the_user_wants_that(start, written):
    engine = start(keep_days=0)
    dictate(engine)
    until(lambda: len(written) == 1 and is_idle(engine))
    assert engine.history.rows() == []
    engine.paste()
    until(lambda: len(written) == 2)


def test_old_dictations_are_forgotten(start):
    path = data_dir() / "history.jsonl"
    path.write_text('{"id": "a", "ts": "2020-01-01T10:00:00", "text": "old"}\n')
    engine = start(keep_days=30)
    until(lambda: engine.history.rows() == [])
    assert "old" not in path.read_text()


def test_a_sound_file_becomes_text_and_stays_where_it_is(start, written, tmp_path):
    engine = start()
    path = shutil.copy(SAMPLE, tmp_path / "talk.wav")
    engine.transcribe_file(path)
    with pytest.raises(SpeechError, match="busy"):  # It used to say "Sent", and do nothing.
        engine.transcribe_file(path)
    until(lambda: written == ["9.8 s in en."])
    assert path.exists()
    until(lambda: is_idle(engine))
    with pytest.raises(SpeechError, match=r"no file called .*nothing\.wav"):
        engine.transcribe_file(tmp_path / "nothing.wav")


# ---- changing your mind ----
def test_a_dictation_can_be_thrown_away(start, written):
    engine = start()
    engine.toggle()
    engine.cancel()
    until(lambda: is_idle(engine))
    assert (written, engine.history.rows(), unfinished()) == ([], [], [])
    assert last_notice(engine)["text"] == "Thrown away."
    dictate(engine)  # The next one works as usual.
    until(lambda: len(written) == 1)


def test_it_is_not_too_late_while_the_model_is_working(start, written):
    engine = start("be_slow")
    until(lambda: engine.status()["model_state"] == "ready")
    dictate(engine)
    time.sleep(0.4)
    assert engine.status()["state"] == "transcribing"
    engine.cancel()
    until(lambda: is_idle(engine))
    assert (written, engine.history.rows(), unfinished()) == ([], [], [])


def test_the_hotkey_waits_for_the_last_dictation(start, written):
    engine = start("be_slow")
    dictate(engine)
    engine.toggle()
    assert engine.status()["state"] == "transcribing"
    until(lambda: written == ["Done."])


# ---- when something goes wrong ----
def test_a_microphone_that_goes_away_ends_the_recording_but_keeps_the_words(start, written):
    engine = start()
    engine.toggle()
    time.sleep(0.3)
    os.kill(engine._recorder._process.pid, signal.SIGKILL)
    until(lambda: len(written) == 1)
    assert "s in en" in written[0]


def test_a_silent_microphone_is_noticed(start, monkeypatch):
    monkeypatch.setattr(engine_module, "SILENCE_WARNING", 0.3)
    engine = start(recorder=RECORDER.replace("8000", "0"))
    engine.toggle()
    assert not engine.status()["silent"]
    until(lambda: engine.status()["silent"])
    engine.cancel()
    assert not engine.status()["silent"]


# PipeWire's recorder does not end when the microphone is unplugged. It waits for another one.
UNPLUGGED = RECORDER.replace("while True:", "for turn in range(10000):").replace(
    "time.sleep(0.02)", "time.sleep(0.02 if turn != 20 else PAUSE)"
)


def test_a_microphone_that_is_unplugged_ends_the_dictation(start, written, monkeypatch):
    monkeypatch.setattr(engine_module, "MICROPHONE_GONE", 0.8)
    engine = start(recorder=UNPLUGGED.replace("PAUSE", "60"))
    engine.toggle()
    until(lambda: engine.status()["level"] > 0.5)
    until(lambda: engine.status()["level"] == 0)
    assert engine.status()["state"] == "recording"  # The bars must not stand still as if all was well.
    until(lambda: written)
    assert "The microphone is gone. Your words up to then are kept." in [
        notice["text"] for notice in engine.status()["notices"]
    ]


def test_a_meeting_waits_for_the_microphone(start, monkeypatch):
    """A headset may lose its connection for a moment. The rest of the meeting must not be lost."""
    monkeypatch.setattr(engine_module, "MICROPHONE_GONE", 0.8)
    engine = start(recorder=UNPLUGGED.replace("PAUSE", "4"))
    engine.toggle_meeting()
    until(lambda: engine.status()["notices"])
    assert "Please connect a microphone" in last_notice(engine)["text"]
    size = meetings.list_meetings()[0].audio.stat().st_size
    until(lambda: meetings.list_meetings()[0].audio.stat().st_size > size)
    assert engine.status()["meeting"] == "recording"
    assert len(engine.status()["notices"]) == 1


def test_no_microphone(start):
    engine = start(recorder="import sys; sys.exit('no microphone')")
    engine.toggle()
    status = engine.status()
    assert (status["state"], last_notice(engine)["problem"], unfinished()) == ("idle", True, [])
    assert "no microphone" in last_notice(engine)["text"]
    engine.toggle_meeting()
    assert engine.status()["meeting"] == "idle"
    assert meetings.list_meetings() == []


def test_a_forgotten_recording_ends_by_itself(start, written, monkeypatch):
    monkeypatch.setattr(engine_module, "LONGEST_DICTATION", 0.5)
    engine = start()
    engine.toggle()
    until(lambda: len(written) == 1)


def test_failed_dictations_are_kept_and_the_next_one_does_not_replace_them(start, written):
    engine = start("fail")
    for number in (1, 2):
        dictate(engine)
        until(lambda: is_idle(engine))
        assert engine.status()["unfinished"] == number
    assert last_notice(engine)["text"].endswith("Your recording is kept, so you can try again.")

    change_model("measure")
    engine._speech.stop()
    engine.retry()
    until(lambda: is_idle(engine))
    assert len(engine.history.rows()) == 2
    assert (written, unfinished()) == ([], [])  # Minutes later, another app may be in front.


def test_failed_dictations_can_be_deleted(start):
    engine = start("fail")
    dictate(engine)
    until(lambda: is_idle(engine))
    engine.discard()
    assert (engine.status()["unfinished"], unfinished()) == (0, [])


@pytest.mark.parametrize("content", ["b''", "b'RIFF' + bytes(4) + b'WAVE'"])
def test_an_empty_recording_is_not_kept(start, written, content):
    """Otherwise it would be tried again at every start, for ever."""
    engine = start(recorder=f"import sys, time\nopen(sys.argv[-1], 'wb').write({content})\ntime.sleep(9)")
    dictate(engine)
    until(lambda: is_idle(engine))
    assert last_notice(engine)["problem"]
    assert (written, unfinished()) == ([], [])


def test_the_words_are_saved_even_if_they_cannot_be_written(start, monkeypatch):
    def fail(text, mode):
        raise InsertError("There is no keyboard.")

    engine = start()
    monkeypatch.setattr(engine_module, "insert", fail)
    dictate(engine)
    until(lambda: is_idle(engine))
    assert last_notice(engine)["text"] == "There is no keyboard."
    assert len(engine.history.rows()) == 1


def test_a_dictation_survives_a_crash_of_the_app(start, written):
    folder = data_dir() / "unfinished"
    folder.mkdir()
    shutil.copy(SAMPLE, folder / "20261224-100000-000001.wav")
    engine = start()
    until(lambda: [row["text"] for row in engine.history.rows()] == ["9.8 s in en."])
    until(lambda: is_idle(engine))
    assert (written, unfinished()) == ([], [])


def test_without_a_model_nobody_speaks_for_nothing(start):
    engine = start()
    settings.update({"model": "tiny"})
    engine.reload_settings()
    until(lambda: engine.status()["model_state"] == "missing")
    engine.toggle()
    status = engine.status()
    assert (status["state"], unfinished()) == ("idle", [])
    assert "needs a speech model" in last_notice(engine)["text"]
    until(lambda: "Whisper Tiny is not downloaded yet" in engine.status()["model_problem"])


def test_a_new_model_finishes_what_was_waiting(start, monkeypatch):
    """A new user may record a meeting before the model is here."""
    engine = start()
    settings.update({"model": "tiny"})
    engine.reload_settings()
    until(lambda: engine.status()["model_state"] == "missing")
    engine.toggle_meeting()
    time.sleep(0.3)
    engine.toggle_meeting()
    until(lambda: meetings.list_meetings()[0].problem)
    settings.update({"model": "stand-in"})
    monkeypatch.setattr(store, "fetch", lambda *_: None)
    engine.downloads.start(catalogue.MODELS["stand-in"], False)
    until(lambda: "s in en" in meetings.list_meetings()[0].transcript)


# ---- meetings ----
def waiting_meeting(seconds: float = 0) -> meetings.Meeting:
    meeting = meetings.new_meeting()
    if seconds:
        write_wav(meeting.audio, (tone(seconds) * 32767).astype(np.int16).tobytes())
    else:
        shutil.copy(SAMPLE, meeting.audio)
    return meeting.save(status=meetings.WAITING)


def test_a_meeting_from_start_to_finish(start, written):
    engine = start()
    engine.toggle_meeting()
    until(lambda: engine.status()["meeting"] == "recording")
    (meeting,) = meetings.list_meetings()
    assert meeting.status == meetings.RECORDING
    time.sleep(0.3)
    engine.toggle_meeting()
    until(lambda: engine.status()["meeting"] == "idle")
    (meeting,) = meetings.list_meetings()
    assert meeting.transcript.startswith("[0:00] ")
    assert (meeting.status, meeting.problem, meeting.model, meeting.language) == ("", "", "Stand-in", "en")
    assert meeting.audio.exists()
    assert written == []


def test_a_long_meeting_has_times(start):
    meeting = waiting_meeting(70)
    engine = start()
    until(lambda: not meetings.read_meeting(meeting.stem).status)
    text = meetings.read_meeting(meeting.stem).transcript
    first, second, *_ = text.split("\n\n")
    assert first.startswith("[0:00] ")
    assert second.startswith("[0:")
    assert engine.status()["meeting_progress"] is None


def test_times_after_an_hour():
    text = engine_module._with_times(((0.0, "a"), (61.5, "uh"), (3725.9, "b")), lambda text: text.replace("uh", ""))
    assert text == "[0:00] a\n\n[1:02:05] b"


def test_dictation_goes_before_a_running_meeting(start, written):
    meeting = waiting_meeting(170)  # At least six pieces, half a second each.
    engine = start("be_slow")
    until(lambda: (engine.status()["meeting_progress"] or 0) > 0)
    dictate(engine)
    until(lambda: written == ["Done."])
    assert meetings.read_meeting(meeting.stem).status == meetings.WAITING  # The meeting is not finished yet.
    until(lambda: not meetings.read_meeting(meeting.stem).status)


def test_a_deleted_meeting_does_not_come_back(start):
    meeting = waiting_meeting(100)
    engine = start("be_slow")
    until(lambda: engine.status()["meeting"] == "transcribing" and engine.status()["model_state"] == "ready")
    meetings.delete_meeting(meeting.stem)
    until(lambda: engine.status()["meeting"] == "idle")
    assert meetings.list_meetings() == []


def test_a_failed_meeting_says_why_and_can_be_tried_again(start):
    meeting = waiting_meeting(12)
    engine = start("fail_later")
    until(lambda: meetings.read_meeting(meeting.stem).problem.endswith("This sound is strange."))
    until(lambda: engine.status()["meeting"] == "idle")
    change_model("measure")
    engine._speech.stop()
    engine.retry_meeting(meeting.stem)
    until(lambda: meetings.read_meeting(meeting.stem).transcript == "[0:00] 12.0 s in en.")
    assert not meetings.read_meeting(meeting.stem).problem
    with pytest.raises(SpeechError, match="no recording"):
        engine.retry_meeting("meeting-20200101-000000")


def test_a_meeting_is_not_transcribed_twice_at_once(start):
    engine = start()
    until(lambda: engine.status()["model_state"] == "ready")
    meeting = waiting_meeting(100)
    engine.retry_meeting(meeting.stem)
    engine.retry_meeting(meeting.stem)  # An impatient second click.
    until(lambda: engine.status()["meeting"] == "idle")
    time.sleep(0.2)
    assert [notice["text"] for notice in engine.status()["notices"]] == ["The meeting notes are ready."]


def test_a_meeting_that_is_deleted_at_the_last_moment_stays_deleted(start):
    engine = start("be_slow")
    until(lambda: engine.status()["model_state"] == "ready")
    meeting = waiting_meeting(5)
    engine.retry_meeting(meeting.stem)
    time.sleep(0.3)  # The model has begun with the only piece.
    meetings.delete_meeting(meeting.stem)
    until(lambda: engine.status()["meeting"] == "idle")
    assert meetings.list_meetings() == []


def test_a_meeting_uses_the_dictionary_but_not_the_snippets(start):
    """A snippet such as "my address" is for the user, and not for what others say."""
    meeting = waiting_meeting(12)
    start(replacements={"s": "seconds"}, snippets={"in en": "SNIPPET"})
    until(lambda: meetings.read_meeting(meeting.stem).transcript)
    assert meetings.read_meeting(meeting.stem).transcript == "[0:00] 12.0 seconds in en."


def test_a_dictation_goes_before_the_rest_of_a_meeting(start):
    waiting_meeting(100)
    engine = start("be_slow")
    until(lambda: (engine.status()["meeting_progress"] or 0) > 0)
    engine._no_dictation.clear()  # A dictation is waiting for its text.
    time.sleep(0.7)  # Let the current piece end.
    before = engine.status()["meeting_progress"]
    time.sleep(1.2)
    assert engine.status()["meeting_progress"] == before
    engine._no_dictation.set()
    until(lambda: engine.status()["meeting"] == "idle")


def test_a_late_problem_does_not_stop_the_next_dictation(start):
    engine = start()
    engine.toggle()
    old = engine._recorder
    engine.cancel()
    until(lambda: is_idle(engine))
    engine.toggle()
    engine._stop_if_current(old)
    assert engine.status()["state"] == "recording"


def test_a_meeting_whose_microphone_goes_away_is_finished(start):
    engine = start()
    engine.toggle_meeting()
    time.sleep(0.3)
    os.kill(engine._meeting_recorder._process.pid, signal.SIGKILL)
    until(lambda: "s in en" in meetings.list_meetings()[0].transcript)


# ---- the model, and the end ----
def test_a_model_can_be_changed_in_the_middle_of_a_meeting(start):
    meeting = waiting_meeting(100)
    engine = start("be_slow")
    until(lambda: (engine.status()["meeting_progress"] or 0) > 0)
    old = engine._speech
    engine.change_settings({"model": "tiny"})
    until(lambda: not meetings.read_meeting(meeting.stem).status)
    assert meetings.read_meeting(meeting.stem).model == "Stand-in"
    until(lambda: not old.running)
    assert engine.status()["model"] == "tiny"


def test_closing_is_quick_and_loses_nothing(start, written):
    engine = start("be_slow")
    meeting = waiting_meeting(170)
    engine.retry_meeting(meeting.stem)
    until(lambda: (engine.status()["meeting_progress"] or 0) > 0)
    engine.toggle()
    time.sleep(0.2)
    began = time.monotonic()
    engine.close()
    assert time.monotonic() - began < 3
    assert engine.status()["running"] is False
    assert len(unfinished()) == 1
    assert meetings.read_meeting(meeting.stem).status == meetings.WAITING
    assert not meetings.read_meeting(meeting.stem).problem
    assert written == []


def test_recordings_wait_for_a_model_that_works(start, written):
    """A model that cannot be loaded is not the fault of the recordings, so they are not marked as failed."""
    meeting = waiting_meeting()
    engine = start("fail")
    until(lambda: engine.status()["model_state"] == "failed")
    assert "This sound is strange" in engine.status()["model_problem"]
    assert not meetings.read_meeting(meeting.stem).problem
    dictate(engine)
    until(lambda: is_idle(engine))
    assert (len(unfinished()), engine.history.rows()) == (1, [])
    change_model("measure")
    engine._load_model()
    until(lambda: len(engine.history.rows()) == 1 and not unfinished())
    until(lambda: meetings.read_meeting(meeting.stem).transcript)
    assert written == []  # The app the user works in now is another one.


def test_everybody_who_watches_is_woken(start):
    engine = start()
    until(lambda: engine.status()["model_state"] == "ready" and not engine._loading)
    time.sleep(0.1)
    seen = engine.wait_for_change(-1, 0)
    assert engine.wait_for_change(seen, 0.05) == seen
    threading.Timer(0.05, engine.tell, ["Hello"]).start()
    began = time.monotonic()
    assert engine.wait_for_change(seen, 5) > seen
    assert time.monotonic() - began < 2


def test_dual_track_meeting_labels_you_and_other(start):
    engine = start(meeting_system_audio=True)
    until(lambda: engine.status()["model_state"] == "ready")
    engine.toggle_meeting()
    time.sleep(0.35)
    engine.toggle_meeting()
    until(lambda: engine.status()["meeting"] == "idle")
    (meeting,) = meetings.list_meetings()
    assert "**You:**" in meeting.transcript
    assert "**Other:**" in meeting.transcript
    assert meeting.audio.exists()
    assert meeting.system_audio.exists()


def test_mic_only_meeting_omits_speaker_labels(start):
    engine = start(meeting_system_audio=False)
    until(lambda: engine.status()["model_state"] == "ready")
    engine.toggle_meeting()
    time.sleep(0.35)
    engine.toggle_meeting()
    until(lambda: engine.status()["meeting"] == "idle")
    (meeting,) = meetings.list_meetings()
    assert meeting.transcript.startswith("[0:00] ")
    assert "**You:**" not in meeting.transcript
    assert not meeting.system_audio.exists()


def test_rolling_transcription_updates_note_while_recording(start, monkeypatch):
    monkeypatch.setattr(engine_module, "ROLLING_INTERVAL", 0.1)
    monkeypatch.setattr(engine_module, "ROLLING_MIN_SECONDS", 0.25)
    engine = start(meeting_system_audio=True)
    until(lambda: engine.status()["model_state"] == "ready")
    engine.toggle_meeting()
    until(lambda: (found := meetings.list_meetings()) and "**You:**" in found[0].transcript, timeout=5)
    live_note = meetings.list_meetings()[0]
    assert live_note.status == meetings.RECORDING
    engine.toggle_meeting()
    until(lambda: engine.status()["meeting"] == "idle")
    finished = meetings.read_meeting(live_note.stem)
    assert finished.status == ""
    assert "**You:**" in finished.transcript
    assert "**Other:**" in finished.transcript


def test_closing_during_rolling_meeting_preserves_live_transcript(start, monkeypatch):
    monkeypatch.setattr(engine_module, "ROLLING_INTERVAL", 0.1)
    monkeypatch.setattr(engine_module, "ROLLING_MIN_SECONDS", 0.25)
    engine = start(meeting_system_audio=True)
    until(lambda: engine.status()["model_state"] == "ready")
    engine.toggle_meeting()
    until(lambda: (found := meetings.list_meetings()) and "**You:**" in found[0].transcript, timeout=5)
    engine.close()
    saved = meetings.list_meetings()[0]
    assert saved.status == meetings.WAITING
    assert "**You:**" in saved.transcript


def test_diarized_dual_track_meeting_splits_other_speakers(start, monkeypatch):
    monkeypatch.setattr(engine_module.diarize, "is_available", lambda: True)
    monkeypatch.setattr(
        engine_module.diarize,
        "diarize",
        lambda samples: [(0.0, 0.2, "Speaker 1"), (0.2, 0.4, "Speaker 2")],
    )
    engine = start(meeting_system_audio=True, meeting_diarize=True)
    until(lambda: engine.status()["model_state"] == "ready")
    engine.toggle_meeting()
    time.sleep(0.45)
    engine.toggle_meeting()
    until(lambda: engine.status()["meeting"] == "idle")
    (meeting,) = meetings.list_meetings()
    assert "**You:**" in meeting.transcript
    assert "**Speaker 1:**" in meeting.transcript
    assert "**Speaker 2:**" in meeting.transcript
    assert "**Other:**" not in meeting.transcript


def test_diarized_mic_only_meeting_labels_speakers(start, monkeypatch):
    monkeypatch.setattr(engine_module.diarize, "is_available", lambda: True)
    monkeypatch.setattr(
        engine_module.diarize,
        "diarize",
        lambda samples: [(0.0, 0.2, "Speaker 1"), (0.2, 0.4, "Speaker 2")],
    )
    engine = start(meeting_system_audio=False, meeting_diarize=True)
    until(lambda: engine.status()["model_state"] == "ready")
    engine.toggle_meeting()
    time.sleep(0.45)
    engine.toggle_meeting()
    until(lambda: engine.status()["meeting"] == "idle")
    (meeting,) = meetings.list_meetings()
    assert "**Speaker 1:**" in meeting.transcript
    assert "**Speaker 2:**" in meeting.transcript

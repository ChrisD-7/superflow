"""The heart of SuperFlow: it records, turns speech into text, and writes the text.

The engine has no window. The pill, the Hub, the hotkey and the command line all
do the same two things: they call a command, such as `toggle()`, and they show
what `status()` says. `wait_for_change()` tells them when to look again.

Two things can happen at once: a dictation, and a meeting in the background. When
both need the speech model, the dictation goes first.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from . import call_detect, call_speakers, echo, settings
from .audio import (
    RATE,
    AudioError,
    NoSound,
    Recorder,
    append_wav,
    choose_mic_return,
    microphones,
    read_audio,
    read_audio_slice,
    split_at_pauses,
)
from .desktop import hotkey
from .history import History, count_words
from .insert import InsertError, insert
from .llm import polish_text
from .meetings import WAITING, Meeting, new_meeting, read_meeting, unfinished_meetings
from .paths import data_dir, private_folder
from .speech import diarize, store
from .speech.catalogue import DEFAULT_MODEL, MODELS, Model
from .speech.service import Speech, SpeechError, Stopped
from .text import clean_text

log = logging.getLogger(__name__)

LONGEST_DICTATION = 15 * 60  # Seconds. Somebody forgot to stop.
SILENCE = 0.12  # Below this level, nobody is speaking.
SILENCE_WARNING = 3.0  # Seconds of silence at the start before the user is told.
MICROPHONE_GONE = 4.0  # Seconds without any sound, not even silence. A wireless headset may need a moment.
LOOK_EVERY = 0.1  # Seconds between two looks at a running recording.
MOST_NAMES = 40  # Names from the dictionary that the model is told about.
ROLLING_INTERVAL = 5.0  # Seconds between rolling background checks during a meeting.
ROLLING_MIN_SECONDS = 30.0  # Minimum new audio before transcribing a live meeting chunk.
MIC_RETURN_POLL = 5.0  # Seconds between preferred-mic reconnection polls while on fallback.

# What the dictation is doing.
IDLE, RECORDING, TRANSCRIBING, WRITING = "idle", "recording", "transcribing", "writing"


class Engine:
    """Carries out commands, and knows what is going on."""

    def __init__(self) -> None:
        self.history = History()
        self.downloads = store.Downloads(self._download_changed)
        self._commands = threading.RLock()  # One command at a time.
        self._changed = threading.Condition()  # Guards the state, and wakes everybody who watches it.
        self._version = 0
        self._changes = {"history": 0, "meetings": 0, "models": 0, "settings": 0}

        self._settings = settings.load()
        self._speech = self._make_speech()
        self._model_problem = ""
        self._loading = False
        self._hotkey = ""  # The one that is really set on the desktop, for example "Super+Alt+F".
        self._reveal_pill = 0
        self._work_is_waiting = True  # Recordings from an earlier run may need their text once a model is loaded.

        self._phase = IDLE
        self._recorder: Recorder | None = None
        self._cancelled = threading.Event()
        self._level = 0.0
        self._silent = False
        self._last_text = ""  # Only in memory, so it also works if nothing is kept.
        self._notices: deque[dict[str, Any]] = deque(maxlen=5)  # A window may be busy, so it can catch up.
        self._notice_count = 0

        self._meeting: Meeting | None = None
        self._meeting_recorder: Recorder | None = None
        self._meeting_system_recorder: Recorder | None = None
        self._meeting_rolling_stop: threading.Event | None = None
        self._meeting_rolling_thread: threading.Thread | None = None
        self._meeting_live: dict[str, Any] | None = None
        self._meeting_speaker_watcher: call_speakers.CallSpeakerWatcher | None = None
        self._meeting_preferred_source = ""
        self._meeting_started = 0.0
        self._meeting_session = 0
        self._meeting_audio_segments: list[tuple[Path, float]] = []
        self._meeting_progress: float | None = None  # From 0 to 1 while a meeting becomes text.
        self._queued_meetings: set[str] = set()
        self._call_monitor = call_detect.CallMonitor()
        self._call_monitor_lock = threading.Lock()

        self._closing = threading.Event()
        self._no_dictation = threading.Event()  # A meeting waits for this before each piece.
        self._no_dictation.set()
        self._dictations = ThreadPoolExecutor(1, "dictation")
        self._meetings = ThreadPoolExecutor(1, "meeting")

    # --------------------------------------------------------------------------
    # Starting and ending
    # --------------------------------------------------------------------------
    def start(self) -> None:
        """Get ready, and finish what an earlier run could not."""
        threading.Thread(target=self._look_after, daemon=True, name="engine").start()
        self._load_model()
        threading.Thread(target=self.look_up_hotkey, daemon=True, name="hotkey").start()
        threading.Thread(target=self._watch_calls, daemon=True, name="call-detect").start()

    def look_up_hotkey(self) -> None:
        """Ask the desktop which hotkey is set. The user can change it in the system settings, too."""
        if (keys := hotkey()) != self._hotkey:
            self._update(hotkey=keys)

    def reveal_pill(self) -> None:
        """Pop out and raise the floating pill, for example when the Hub is minimized."""
        with self._changed:
            self._reveal_pill += 1
            self._version += 1
            self._changed.notify_all()

    def _finish_earlier_recordings(self) -> None:
        """Turn everything into text that an earlier run, or a missing model, has left behind."""
        self.retry()
        with self._commands:
            recording = self._meeting.stem if self._meeting else ""
            for meeting in unfinished_meetings(except_for=recording):
                self._queue_meeting(meeting)

    def close(self) -> None:
        """Stop everything. A running recording is saved, and finished at the next start."""
        self._closing.set()
        self._no_dictation.set()
        if self._meeting_rolling_stop:
            self._meeting_rolling_stop.set()
        if self._meeting_speaker_watcher:
            self._meeting_speaker_watcher.stop()
        with self._commands:
            for recorder in (self._recorder, self._meeting_recorder, self._meeting_system_recorder):
                if recorder:
                    recorder.stop()
            if self._meeting:
                _merge_meeting_segments(self._meeting, self._meeting_audio_segments)
                self._meeting.save(status=WAITING)
            self._recorder = self._meeting_recorder = self._meeting_system_recorder = self._meeting = None
            self._meeting_rolling_stop = self._meeting_rolling_thread = self._meeting_live = None
            self._meeting_speaker_watcher = None
            self._meeting_started = 0.0
            self._meeting_audio_segments = []
        self._update()  # Wakes everybody who watches, so they can end too.
        self._speech.close()
        self._dictations.shutdown(cancel_futures=True)
        self._meetings.shutdown(cancel_futures=True)

    def _look_after(self) -> None:
        """Do small regular jobs."""
        minutes = 0
        while True:
            if minutes % 60 == 0:
                self._forget_old_dictations()
            if self._closing.wait(60):
                return
            minutes += 1
            self._speech.rest_if_unused()
            self._update()

    # --------------------------------------------------------------------------
    # What is going on
    # --------------------------------------------------------------------------
    @property
    def closed(self) -> bool:
        """Return whether the engine has ended."""
        return self._closing.is_set()

    def status(self) -> dict[str, Any]:
        """Return everything a window needs to show."""
        with self._changed:
            recorder, meeting, speech = self._recorder, self._meeting_recorder, self._speech
            unfinished = 0 if self._phase in (RECORDING, TRANSCRIBING) else len(_unfinished_dictations())
            return {
                "running": not self.closed,
                "state": self._phase,
                "seconds": round(recorder.seconds, 1) if recorder else 0,
                "level": self._level if recorder else 0,
                "silent": self._silent and recorder is not None,
                "notices": list(self._notices),
                "unfinished": unfinished,  # Dictations that are recorded, but have no text yet.
                "meeting": "recording" if meeting else "transcribing" if self._meeting_progress is not None else IDLE,
                "meeting_seconds": round(
                    (time.monotonic() - self._meeting_started) if self._meeting_started else meeting.seconds, 1
                )
                if meeting
                else 0,
                "meeting_progress": self._meeting_progress,
                "model": speech.model.id,
                "model_name": speech.model.name,
                "model_state": self._model_state(),
                "model_problem": self._model_problem,
                "runs_on": speech.runs_on,
                "pinned": self._settings["pinned"],
                "edge_monitor": self._settings["edge_monitor"],
                "edge_x": self._settings["edge_x"],
                "edge_y": self._settings["edge_y"],
                "theme": self._settings["theme"],
                "user_name": self._settings["user_name"],
                "hotkey": self._hotkey,
                "reveal_pill": self._reveal_pill,
                "changes": dict(self._changes),
            }

    def _model_state(self) -> str:
        if self._speech.running:
            return "ready"
        if self._loading:
            return "loading"
        if not store.is_installed(self._speech.model):
            return "missing"
        return "failed" if self._model_problem else "resting"

    def wait_for_change(self, seen: int, timeout: float) -> int:
        """Wait until something is newer than `seen`, and return the newest number."""
        with self._changed:
            self._changed.wait_for(lambda: self._version != seen or self.closed, timeout)
            return self._version

    def _update(self, *lists: str, **values: Any) -> None:
        """Change the state, and tell everybody. `lists` are the saved things that changed."""
        with self._changed:
            for name, value in values.items():
                setattr(self, f"_{name}", value)
            for name in lists:
                self._changes[name] += 1
            self._version += 1
            self._changed.notify_all()

    def saved_things_changed(self, name: str) -> None:
        """Say that somebody changed the "history" or the "meetings", so every open window reads them again."""
        self._update(name)

    def tell(self, text: str, problem: bool = False) -> None:
        """Show the user a sentence."""
        if problem:
            log.warning("Told the user: %s", text)
        with self._changed:
            self._notice_count += 1
            self._notices.append({"number": self._notice_count, "text": text, "problem": problem, "time": time.time()})
        self._update()

    # --------------------------------------------------------------------------
    # The model
    # --------------------------------------------------------------------------
    def _make_speech(self) -> Speech:
        return Speech(self._chosen_model(), self._settings["device"])

    def _chosen_model(self) -> Model:
        try:
            return store.find(self._settings["model"])
        except store.StoreError:
            log.warning("The chosen model %s is not on this computer", self._settings["model"])
            return MODELS[DEFAULT_MODEL]

    def _load_model(self) -> None:
        """Load the model in the background, so it is ready when the user has finished speaking."""
        with self._changed:
            if self._loading or self._speech.running:
                return
            self._loading, speech = True, self._speech
        self._update()

        def work() -> None:
            problem = ""
            try:
                speech.start()
            except SpeechError as error:
                problem = str(error)
            except Stopped:
                return  # The app is closing.
            except Exception:
                log.exception("Could not load the model")
                problem = "The speech model could not be started. The details are in the log."
            self._update(loading=False, model_problem=problem)
            if speech is not self._speech:  # The user has chosen another model meanwhile.
                speech.stop()
                self._load_model()
            elif problem:
                self._work_is_waiting = True  # What is recorded now gets its text as soon as a model works.
            elif self._work_is_waiting:
                self._work_is_waiting = False
                self._finish_earlier_recordings()

        threading.Thread(target=work, daemon=True, name="load").start()

    @contextmanager
    def _speech_in_use(self) -> Iterator[Speech]:
        """Give one job its model. If the user chooses another one meanwhile, the old one ends with the job."""
        speech = self._speech
        try:
            yield speech
        finally:
            if speech is not self._speech:
                speech.stop()
            self._update()

    def _download_changed(self, state: str) -> None:
        self._update("models")
        if state == "done" and not self.closed:
            self.reload_settings()
            self._load_model()

    def reload_settings(self) -> None:
        """Use the settings that were just saved."""
        with self._commands:
            before, self._settings = self._settings, settings.load()
            self._update("settings", "models")
            if self._chosen_model() != self._speech.model or self._settings["device"] != before["device"]:
                old, self._speech = self._speech, self._make_speech()
                self._model_problem = ""
                threading.Thread(target=old.stop, daemon=True, name="unload").start()
                self._load_model()
        self._forget_old_dictations()

    def change_settings(self, changes: dict[str, Any]) -> dict[str, Any]:
        """Save settings and use them."""
        saved = settings.update(changes)
        self.reload_settings()
        return saved

    # --------------------------------------------------------------------------
    # Dictation
    # --------------------------------------------------------------------------
    def toggle(self) -> None:
        """Start a dictation, or finish the one that is running."""
        with self._commands:
            if self._phase == RECORDING:
                self.stop()
            elif self._phase == IDLE:
                self._start_dictation()

    def _start_dictation(self) -> None:
        if self._model_state() == "missing":
            self.tell("SuperFlow needs a speech model first. Open the Hub and choose Models.", problem=True)
            return
        # Every dictation has a file of its own, so one that failed is never overwritten by the next.
        path = _unfinished_folder() / f"{datetime.now():%Y%m%d-%H%M%S-%f}.wav"
        recorder = Recorder(path, self._settings["input_source"])
        try:
            recorder.start()
        except AudioError as error:
            path.unlink(missing_ok=True)
            self.tell(str(error), problem=True)
            return
        self._cancelled.clear()
        self._update(phase=RECORDING, recorder=recorder, level=0.0, silent=False)
        threading.Thread(target=self._watch_dictation, args=(recorder,), daemon=True, name="watch").start()
        self._load_model()

    def _watch_dictation(self, recorder: Recorder) -> None:
        """Follow the recording: show how loud it is, and notice if something is wrong."""
        heard_something = False
        while self._recorder is recorder and not self._closing.wait(LOOK_EVERY):
            level = recorder.level()
            heard_something = heard_something or level > SILENCE
            self._update(level=round(level, 2), silent=not heard_something and recorder.seconds > SILENCE_WARNING)
            problem = recorder.problem()
            if not problem and recorder.without_sound() > MICROPHONE_GONE:
                problem = "The microphone is gone. Your words up to then are kept."
            if problem:
                self.tell(problem, problem=True)
                self._stop_if_current(recorder)
            elif recorder.seconds > LONGEST_DICTATION:
                self.tell(f"Stopped after {LONGEST_DICTATION // 60} minutes. For longer recordings, use Meeting.")
                self._stop_if_current(recorder)

    def _stop_if_current(self, recorder: Recorder) -> None:
        with self._commands:
            if self._recorder is recorder:
                self.stop()

    def stop(self) -> None:
        """Finish the dictation, turn it into text, and write the text into the user's app."""
        with self._commands:
            recorder = self._recorder
            if recorder is None:
                return
            self._update(phase=TRANSCRIBING, recorder=None)
            self._dictations.submit(self._finish_dictation, recorder)

    def cancel(self) -> None:
        """Throw the dictation away."""
        with self._commands:
            if self._phase in (RECORDING, TRANSCRIBING):
                self._cancelled.set()
                self.stop()

    def retry(self) -> None:
        """Turn the recordings that have no text yet into text. They go to the history, not into an app."""
        with self._commands:
            if self._phase == IDLE and (paths := _unfinished_dictations()):
                self._cancelled.clear()
                self._update(phase=TRANSCRIBING)
                self._dictations.submit(self._transcribe, paths, write=False)

    def discard(self) -> None:
        """Delete the recordings that have no text yet."""
        with self._commands:
            if self._phase == IDLE:
                for path in _unfinished_dictations():
                    path.unlink(missing_ok=True)
                self._update()

    def transcribe_file(self, path: Path) -> None:
        """Turn a sound file into text, and write it into the user's app."""
        with self._commands:
            if self._phase != IDLE:
                raise SpeechError("SuperFlow is busy. Try again in a moment.")
            if not path.is_file():
                raise SpeechError(f"There is no file called {path}.")
            self._cancelled.clear()
            self._update(phase=TRANSCRIBING)
            self._dictations.submit(self._transcribe, [path], write=True, keep=True)

    def _finish_dictation(self, recorder: Recorder) -> None:
        try:
            recorder.stop()
        except Exception:
            log.exception("The recorder did not stop properly")
        self._transcribe([recorder.path], write=True)

    def _transcribe(self, paths: list[Path], write: bool, keep: bool = False) -> None:
        """Do the whole way from recordings to text in the user's app. `keep` leaves the sound files alone."""
        self._no_dictation.clear()
        try:
            for path in paths:
                self._update(phase=TRANSCRIBING)
                self._transcribe_one(path, write, keep)
        finally:
            self._no_dictation.set()
            self._update(phase=IDLE)

    def _transcribe_one(self, path: Path, write: bool, keep: bool) -> None:
        kept = "" if keep else " Your recording is kept, so you can try again."
        try:
            text = self._text_of(path)
            if text and write and self._settings["insert_text"]:
                self._write(text)
            else:
                self.tell(f"{count_words(text)} words" if text else "I did not hear any words.")
        except NoSound as error:
            self.tell(str(error), problem=True)
        except Stopped:
            if not self._cancelled.is_set():
                return  # The app is closing. The next start goes on with this recording.
            self.tell("Thrown away.")
        except (AudioError, SpeechError) as error:
            self.tell(f"{error}{kept}", problem=True)
            return
        except Exception:
            log.exception("The dictation failed")
            self.tell(f"Something went wrong.{kept}", problem=True)
            return
        if not keep:
            path.unlink(missing_ok=True)  # Its text is saved, or nobody wants it.

    def _text_of(self, path: Path) -> str:
        """Return the text of a recording, after saving it to the history."""

        def keep_going(done: float = 0) -> bool:
            return not self._cancelled.is_set() and not self.closed

        chosen = self._settings
        names = list(dict.fromkeys(filter(None, chosen["replacements"].values())))[:MOST_NAMES]
        if not keep_going():
            raise Stopped
        with self._speech_in_use() as speech:
            heard = speech.hear(read_audio(path), chosen["language"], names, keep_going)
        text = clean_text(heard.text, chosen, heard.language)
        if chosen.get("polish_mode", "off") != "off" and not _is_whole_snippet(heard.text, chosen["snippets"]):
            if not keep_going():
                raise Stopped
            text = polish_text(text, chosen)
            if not keep_going():
                raise Stopped
        with self._commands:
            if not keep_going():
                raise Stopped
            self._update(phase=WRITING)  # From here on, it is too late to cancel.
        if text and chosen["keep_days"] != 0:
            self.history.add(
                text,
                duration=round(heard.seconds, 2),
                elapsed=round(heard.took, 2),
                language=heard.language,
                model=speech.model.name,
            )
        if text:
            self._update("history", last_text=text)
        return text

    def _write(self, text: str) -> None:
        self._update(phase=WRITING)
        try:
            insert(text, self._settings["insert_mode"])
            self.tell(f"{count_words(text)} words")
        except InsertError as error:
            self.tell(str(error), problem=True)

    def paste(self) -> None:
        """Write the last dictation again, for example after clicking into the wrong window."""
        with self._commands:
            if self._phase != IDLE:
                return
            rows = [] if self._last_text else self.history.rows()
            text = self._last_text or (rows[0]["text"] if rows else "")
            if not text:
                self.tell("There is nothing to write yet.")
                return

            def work() -> None:
                try:
                    self._write(text)
                finally:
                    self._update(phase=IDLE)

            self._update(phase=WRITING)
            self._dictations.submit(work)

    def _forget_old_dictations(self) -> None:
        if (days := self._settings["keep_days"]) is not None and self.history.delete_older_than(days):
            self._update("history")

    # --------------------------------------------------------------------------
    # Meetings
    # --------------------------------------------------------------------------
    def toggle_meeting(self) -> None:
        """Start recording a meeting, or finish the one that is running."""
        with self._commands:
            if self._meeting_recorder:
                self._stop_meeting()
            else:
                self._start_meeting()

    def _start_meeting(self) -> None:
        meeting = new_meeting()  # The note comes first, so a crash can never leave a recording without one.
        recorder = Recorder(meeting.audio, self._settings["input_source"])
        try:
            recorder.start()
        except AudioError as error:
            meeting.note.unlink(missing_ok=True)
            meeting.audio.unlink(missing_ok=True)
            self.tell(str(error), problem=True)
            return
        sys_recorder: Recorder | None = None
        if self._settings.get("meeting_system_audio", True):
            candidate = Recorder(meeting.system_audio, capture_sink=True)
            try:
                candidate.start()
                sys_recorder = candidate
            except AudioError as error:
                log.warning("Could not record system audio for %s: %s", meeting.stem, error)
                meeting.system_audio.unlink(missing_ok=True)
        timeline = call_speakers.SpeakerTimeline()
        speaker_watcher = call_speakers.CallSpeakerWatcher(timeline, time.monotonic())
        speaker_watcher.start()
        stop_event = threading.Event()
        live: dict[str, Any] = {
            "mic_cursor": 0,
            "sys_cursor": 0,
            "pieces": [],
            "languages": [],
            "dual": sys_recorder is not None,
            "speaker_timeline": timeline,
        }
        with self._call_monitor_lock:
            self._call_monitor.reset_meeting()
        self._meeting_preferred_source = self._settings["input_source"]
        self._meeting_started = time.monotonic()
        self._meeting_session += 1
        session_id = self._meeting_session
        self._meeting_audio_segments = []
        self._meeting_system_recorder = sys_recorder
        self._meeting_rolling_stop = stop_event
        self._meeting_live = live
        self._meeting_speaker_watcher = speaker_watcher
        self._update("meetings", meeting=meeting, meeting_recorder=recorder)
        threading.Thread(target=self._watch_meeting, args=(recorder,), daemon=True, name="watch").start()
        rolling = threading.Thread(
            target=self._rolling_transcribe_meeting,
            args=(meeting, session_id, stop_event, live),
            daemon=True,
            name="meeting-rolling",
        )
        self._meeting_rolling_thread = rolling
        rolling.start()

    def _rolling_transcribe_meeting(
        self,
        meeting: Meeting,
        session_id: int,
        stop_event: threading.Event,
        live: dict[str, Any],
    ) -> None:
        while not stop_event.wait(ROLLING_INTERVAL):
            if (
                self.closed
                or not meeting.note.exists()
                or self._meeting_session != session_id
                or self._meeting_recorder is None
            ):
                return
            self._no_dictation.wait()
            if self.closed or stop_event.is_set() or not meeting.note.exists():
                return
            try:
                added = self._transcribe_live_chunks(meeting, live, stop_event)
            except Stopped:
                return
            except (AudioError, SpeechError) as error:
                log.debug("Rolling meeting transcription skipped: %s", error)
                continue
            except Exception:
                log.exception("Rolling meeting transcription failed for %s", meeting.stem)
                continue
            if (
                added
                and meeting.note.exists()
                and self._meeting_session == session_id
                and self._meeting_recorder is not None
                and not stop_event.is_set()
            ):
                chosen = self._settings | {"snippets": {}, "spoken_punctuation": False}
                lang = _most_common(live["languages"])
                transcript = _format_meeting_pieces(
                    live["pieces"], lambda text, cfg=chosen, code=lang: clean_text(text, cfg, code)
                )
                with self._commands:
                    if (
                        self._meeting_session == session_id
                        and self._meeting_recorder is not None
                        and not stop_event.is_set()
                        and meeting.note.exists()
                    ):
                        elapsed = time.monotonic() - self._meeting_started if self._meeting_started else 0.0
                        updated = meeting.save(status=RECORDING, transcript=transcript, duration=elapsed)
                        self._update("meetings", meeting=updated)

    def _transcribe_live_chunks(
        self, meeting: Meeting, live: dict[str, Any], stop_event: threading.Event
    ) -> bool:
        chosen = self._settings | {"snippets": {}, "spoken_punctuation": False}
        min_samples = max(1, int(ROLLING_MIN_SECONDS * RATE))
        added = False
        tracks = [("mic_cursor", meeting.audio, "You" if live["dual"] else "")]
        if live["dual"]:
            tracks.append(("sys_cursor", meeting.system_audio, "Other"))
        for cursor_key, path, speaker in tracks:
            if stop_event.is_set() or self.closed or not path.exists():
                continue
            samples, _ = read_audio_slice(path, live[cursor_key])
            if samples.size < min_samples or (ROLLING_MIN_SECONDS >= 1.0 and samples.size == min_samples):
                continue
            if samples.size > max(min_samples, RATE):
                _, end = split_at_pauses(samples, max(ROLLING_MIN_SECONDS, 0.8))[0]
            else:
                end = int(samples.size)
            if end <= 0:
                continue
            chunk = samples[:end]
            offset = live[cursor_key] / RATE

            def keep_going(done: float = 0) -> bool:
                self._no_dictation.wait()
                return not self.closed and not stop_event.is_set() and meeting.note.exists()

            with self._speech_in_use() as speech:
                heard = speech.hear(chunk, chosen["language"], keep_going=keep_going)
            live[cursor_key] += end
            for piece_start, text in heard.pieces:
                if text:
                    live["pieces"].append((offset + piece_start, speaker, text))
                    added = True
            if heard.language:
                live["languages"].append(heard.language)
        return added

    def _watch_calls(self) -> None:
        last_check = time.monotonic()
        while not self._closing.wait(1.5 if self._meeting_recorder else 3.0):
            now = time.monotonic()
            dt = now - last_check
            last_check = now
            if not self._settings.get("meeting_call_detect", False):
                continue
            ignore_pids: set[int] = set()
            for rec in (self._recorder, self._meeting_recorder, self._meeting_system_recorder):
                proc = getattr(rec, "_process", None)
                if proc is not None and proc.pid:
                    ignore_pids.add(int(proc.pid))
            apps = call_detect.active_mic_apps(ignore_pids=ignore_pids)
            recording = self._meeting_recorder is not None
            if not recording:
                with self._call_monitor_lock:
                    offer = self._call_monitor.offer_for(apps, recording=False)
                if offer:
                    self.tell(f"{offer} call detected — click Meet on the pill to record.")
                continue
            if not self._settings.get("meeting_auto_stop", True):
                continue
            mic_rec = self._meeting_recorder
            sys_rec = self._meeting_system_recorder
            mic_lvl = mic_rec.level() if mic_rec else 0.0
            sys_lvl = sys_rec.level() if sys_rec else 0.0
            is_silent = max(mic_lvl, sys_lvl) < SILENCE
            with self._call_monitor_lock:
                should_stop = self._call_monitor.update_recording(apps, dt, is_silent=is_silent)
            if should_stop:
                with self._commands:
                    if self._meeting_recorder is mic_rec and mic_rec is not None:
                        self.tell("Call ended — meeting recording stopped.")
                        self._stop_meeting()

    def _switch_meeting_mic(
        self,
        meeting: Meeting,
        current: Recorder,
        target_source: str,
        label: str,
        gap_seconds: float = 0.0,
    ) -> Recorder | None:
        with self._commands:
            if self._meeting is not meeting or self._meeting_recorder is not current:
                return None
            part_path = meeting.audio.with_name(f"{meeting.stem}.part-{len(self._meeting_audio_segments) + 1}.wav")
        replacement = Recorder(part_path, target_source)
        try:
            replacement.start()
        except AudioError as error:
            part_path.unlink(missing_ok=True)
            log.warning("Could not switch meeting mic to %s: %s", label, error)
            return None
        with self._commands:
            if self._meeting is not meeting or self._meeting_recorder is not current:
                try:
                    replacement.stop()
                except Exception:
                    log.debug("Could not stop aborted replacement recorder", exc_info=True)
                part_path.unlink(missing_ok=True)
                return None
            current.stop()
            self._meeting_audio_segments.append((part_path, max(0.0, gap_seconds)))
            self._meeting_recorder = replacement
            self._update("meetings", meeting_recorder=replacement)
        self.tell(f"Switched meeting mic to {label}.")
        return replacement

    def _watch_meeting(self, recorder: Recorder) -> None:
        warned = False
        active = recorder
        last_mic_probe = 0.0
        while self._meeting_recorder is active and not self._closing.wait(1):
            self._update()  # The clock moves on.
            meeting = self._meeting
            preferred = self._meeting_preferred_source
            silence_gap = active.without_sound()
            gone = silence_gap > MICROPHONE_GONE
            if gone and active.source and meeting is not None:
                try:
                    available = {m["id"] for m in microphones()}
                except (OSError, RuntimeError, ValueError):
                    available = set()
                real_available = available - {""}
                if real_available and active.source not in real_available:
                    switched = self._switch_meeting_mic(
                        meeting, active, "", "system default", gap_seconds=silence_gap
                    )
                    if switched is not None:
                        active = switched
                        warned = False
                        last_mic_probe = time.monotonic()
                        continue
            elif not active.source and preferred and meeting is not None:
                now = time.monotonic()
                if now - last_mic_probe >= MIC_RETURN_POLL:
                    last_mic_probe = now
                    try:
                        available = {m["id"] for m in microphones()}
                    except (OSError, RuntimeError, ValueError):
                        available = set()
                    back = choose_mic_return(active.source, preferred, available - {""})
                    if back:
                        switched = self._switch_meeting_mic(meeting, active, back, "preferred microphone")
                        if switched is not None:
                            active = switched
                            warned = False
                            continue
            if gone and not warned:
                self.tell("The meeting hears nothing. Please connect a microphone.", problem=True)
            warned = gone
            if problem := active.problem():
                self.tell(f"{problem} The meeting is saved up to here.", problem=True)
                with self._commands:
                    if self._meeting_recorder is active:
                        self._stop_meeting()

    def _stop_meeting(self) -> None:
        recorder, sys_recorder, meeting = self._meeting_recorder, self._meeting_system_recorder, self._meeting
        stop_event, rolling_thread, live = (
            self._meeting_rolling_stop,
            self._meeting_rolling_thread,
            self._meeting_live,
        )
        speaker_watcher = self._meeting_speaker_watcher
        segments = list(self._meeting_audio_segments)
        assert recorder and meeting
        if stop_event:
            stop_event.set()
        if speaker_watcher:
            speaker_watcher.stop()
        seconds = time.monotonic() - self._meeting_started if self._meeting_started else recorder.seconds
        self._meeting_system_recorder = None
        self._meeting_rolling_stop = None
        self._meeting_rolling_thread = None
        self._meeting_live = None
        self._meeting_speaker_watcher = None
        self._meeting_started = 0.0
        self._meeting_audio_segments = []
        with self._call_monitor_lock:
            self._call_monitor.reset_meeting()
        self._update(meeting=None, meeting_recorder=None, meeting_progress=0.0)
        self._queue_meeting(
            meeting,
            recorder,
            seconds,
            sys_recorder=sys_recorder,
            rolling_thread=rolling_thread,
            live=live,
            segments=segments,
        )

    def retry_meeting(self, stem: str) -> None:
        """Turn the recording of a meeting into text again."""
        with self._commands:
            meeting = read_meeting(stem)
            if meeting is None or (not meeting.audio.exists() and not meeting.system_audio.exists()):
                raise SpeechError("This meeting has no recording.")
            if self._meeting and self._meeting.stem == stem:
                raise SpeechError("This meeting is still being recorded.")
            self._queue_meeting(meeting.save(status=WAITING, problem=""))

    def _queue_meeting(
        self,
        meeting: Meeting,
        recorder: Recorder | None = None,
        seconds: float = 0,
        sys_recorder: Recorder | None = None,
        rolling_thread: threading.Thread | None = None,
        live: dict[str, Any] | None = None,
        segments: list[tuple[Path, float]] | None = None,
    ) -> None:
        if meeting.stem in self._queued_meetings:
            return
        self._queued_meetings.add(meeting.stem)

        def work() -> None:
            waiting = meeting
            active_live = live
            try:
                if recorder:
                    recorder.stop()
                _merge_meeting_segments(meeting, segments)
                if sys_recorder:
                    try:
                        sys_recorder.stop()
                    except Exception:
                        log.exception("The system audio recorder did not stop properly")
                if rolling_thread is not None:
                    rolling_thread.join(timeout=30)
                    if rolling_thread.is_alive():
                        log.warning("Rolling transcription still running for %s; transcribing from disk", meeting.stem)
                        active_live = None
                if recorder:
                    chosen = self._settings | {"snippets": {}, "spoken_punctuation": False}
                    partial = (
                        _format_meeting_pieces(
                            active_live["pieces"],
                            lambda text: clean_text(text, chosen, _most_common(active_live["languages"])),
                        )
                        if active_live and active_live["pieces"]
                        else meeting.transcript
                    )
                    waiting = meeting.save(status=WAITING, duration=seconds, transcript=partial)
                    self._update("meetings")
                self._transcribe_meeting(waiting, live=active_live)
            except Exception:
                log.exception("Could not finish %s", meeting.stem)
            finally:
                self._queued_meetings.discard(meeting.stem)
                self._update("meetings", meeting_progress=None)

        self._meetings.submit(work)

    def _transcribe_meeting(self, meeting: Meeting, live: dict[str, Any] | None = None) -> None:
        """Turn a recording into a note. If it fails, the note says why, and the recording stays."""
        _merge_meeting_segments(meeting)
        chosen = self._settings | {"snippets": {}, "spoken_punctuation": False}
        dual = meeting.system_audio.exists() and meeting.system_audio.stat().st_size > 44
        pieces: list[tuple[float, str, str]] = list(live["pieces"]) if live else []
        languages: list[str] = list(live["languages"]) if live else []
        if live and not live["dual"] and dual:
            # Should not happen, but normalize speakers if needed.
            pieces = [(t, "You", txt) for t, _, txt in pieces]
        elif not dual and pieces:
            pieces = [(t, "", txt) for t, _, txt in pieces]

        def make_keep_going(base: float, span: float) -> Callable[[float], bool]:
            def keep_going(done: float) -> bool:
                self._update(meeting_progress=round(base + span * done, 2))
                self._no_dictation.wait()  # Whoever is dictating is waiting for the text right now.
                return not self.closed and meeting.note.exists()

            return keep_going

        try:
            use_diarize = bool(self._settings.get("meeting_diarize", False)) and diarize.is_available()
            with self._speech_in_use() as speech:
                if not dual:
                    if use_diarize:
                        samples = read_audio(meeting.audio)
                        duration = samples.size / RATE
                        pieces, languages = self._transcribe_diarized_track(
                            speech, samples, chosen, make_keep_going, 0.0, 1.0, fallback_speaker=""
                        )
                    else:
                        mic_cursor = live["mic_cursor"] if live else 0
                        if mic_cursor > 0:
                            tail, total = read_audio_slice(meeting.audio, mic_cursor)
                            duration = total / RATE
                            if tail.size >= RATE * 0.1:
                                heard = speech.hear(tail, chosen["language"], keep_going=make_keep_going(0.0, 1.0))
                                offset = mic_cursor / RATE
                                pieces.extend((offset + start, "", text) for start, text in heard.pieces)
                                if heard.language:
                                    languages.append(heard.language)
                        else:
                            heard = speech.hear(
                                read_audio(meeting.audio), chosen["language"], keep_going=make_keep_going(0.0, 1.0)
                            )
                            duration = heard.seconds
                            pieces = [(start, "", text) for start, text in heard.pieces]
                            if heard.language:
                                languages = [heard.language]
                else:
                    durations: list[float] = []
                    no_sound_errors: list[NoSound] = []
                    if meeting.audio.exists():
                        cursor = live["mic_cursor"] if live else 0
                        if cursor > 0:
                            samples, total = read_audio_slice(meeting.audio, cursor)
                            durations.append(total / RATE)
                            if samples.size >= RATE * 0.1:
                                heard = speech.hear(
                                    samples, chosen["language"], keep_going=make_keep_going(0.0, 0.5)
                                )
                                offset = cursor / RATE
                                pieces.extend((offset + start, "You", text) for start, text in heard.pieces)
                                if heard.language:
                                    languages.append(heard.language)
                        else:
                            try:
                                samples = read_audio(meeting.audio)
                            except NoSound as error:
                                no_sound_errors.append(error)
                            else:
                                durations.append(samples.size / RATE)
                                heard = speech.hear(
                                    samples, chosen["language"], keep_going=make_keep_going(0.0, 0.5)
                                )
                                pieces.extend((start, "You", text) for start, text in heard.pieces)
                                if heard.language:
                                    languages.append(heard.language)
                    if meeting.system_audio.exists():
                        if use_diarize:
                            # Re-cluster Track B globally so speaker labels stay consistent across the whole meeting.
                            pieces = [(t, spk, txt) for t, spk, txt in pieces if spk != "Other"]
                            try:
                                sys_samples = read_audio(meeting.system_audio)
                            except NoSound as error:
                                no_sound_errors.append(error)
                            else:
                                durations.append(sys_samples.size / RATE)
                                sys_pieces, sys_langs = self._transcribe_diarized_track(
                                    speech, sys_samples, chosen, make_keep_going, 0.5, 0.5, fallback_speaker="Other"
                                )
                                pieces.extend(sys_pieces)
                                languages.extend(sys_langs)
                        else:
                            cursor = live["sys_cursor"] if live else 0
                            if cursor > 0:
                                samples, total = read_audio_slice(meeting.system_audio, cursor)
                                durations.append(total / RATE)
                                if samples.size >= RATE * 0.1:
                                    heard = speech.hear(
                                        samples, chosen["language"], keep_going=make_keep_going(0.5, 0.5)
                                    )
                                    offset = cursor / RATE
                                    pieces.extend((offset + start, "Other", text) for start, text in heard.pieces)
                                    if heard.language:
                                        languages.append(heard.language)
                            else:
                                try:
                                    samples = read_audio(meeting.system_audio)
                                except NoSound as error:
                                    no_sound_errors.append(error)
                                else:
                                    durations.append(samples.size / RATE)
                                    heard = speech.hear(
                                        samples, chosen["language"], keep_going=make_keep_going(0.5, 0.5)
                                    )
                                    pieces.extend((start, "Other", text) for start, text in heard.pieces)
                                    if heard.language:
                                        languages.append(heard.language)
                    if not pieces and not durations and no_sound_errors:
                        raise no_sound_errors[0]
                    duration = max(durations, default=meeting.duration)
        except Stopped:
            return  # The app is closing, or the meeting was deleted. If it is still there, the next start goes on.
        except Exception as error:
            known = isinstance(error, (AudioError, SpeechError))
            if not known:
                log.exception("Could not transcribe %s", meeting.stem)
            if meeting.note.exists():
                meeting.save(problem=str(error) if known else "Something went wrong. The details are in the log.")
                self.tell("The meeting is saved, but it has no text yet. Open the Hub to try again.", problem=True)
            return
        if not meeting.note.exists():
            return  # It was deleted meanwhile, and must not come back.
        if dual and meeting.audio.exists() and meeting.system_audio.exists():
            try:
                me_audio = read_audio(meeting.audio)
                them_audio = read_audio(meeting.system_audio)
                report = echo.detect_echo(me_audio, them_audio, rate=RATE)
                if report.has_echo:
                    pieces = echo.drop_echo_pieces(pieces, report)
            except AudioError:
                pass
        timeline = live.get("speaker_timeline") if live else None
        if timeline is not None:
            pieces = timeline.label_pieces(pieces)
        language = _most_common(languages)
        meeting.save(
            status="",
            problem="",
            transcript=_format_meeting_pieces(pieces, lambda text: clean_text(text, chosen, language)),
            duration=duration,
            language=language,
            model=speech.model.name,
        )
        self.tell("The meeting notes are ready.")

    def _transcribe_diarized_track(
        self,
        speech: Speech,
        samples: Any,
        chosen: dict[str, Any],
        make_keep_going: Callable[[float, float], Callable[[float], bool]],
        base: float,
        span: float,
        fallback_speaker: str,
    ) -> tuple[list[tuple[float, str, str]], list[str]]:
        try:
            turns = diarize.diarize(samples)
        except (ImportError, OSError, RuntimeError, ValueError) as error:
            log.warning("Speaker diarization failed (%s); falling back to single track", error)
            turns = []
        if not turns:
            heard = speech.hear(samples, chosen["language"], keep_going=make_keep_going(base, span))
            return (
                [(start, fallback_speaker, text) for start, text in heard.pieces],
                [heard.language] if heard.language else [],
            )
        pieces: list[tuple[float, str, str]] = []
        languages: list[str] = []
        total_turns = max(len(turns), 1)
        for index, (start_s, end_s, speaker) in enumerate(turns):
            seg = samples[int(start_s * RATE) : int(end_s * RATE)]
            if seg.size < int(RATE * 0.1):
                continue
            turn_base = base + span * (index / total_turns)
            turn_span = span / total_turns
            heard = speech.hear(seg, chosen["language"], keep_going=make_keep_going(turn_base, turn_span))
            pieces.extend((start_s + piece_start, speaker, text) for piece_start, text in heard.pieces)
            if heard.language:
                languages.append(heard.language)
        return pieces, languages

    # --------------------------------------------------------------------------
    # The pill
    # --------------------------------------------------------------------------
    def toggle_pin(self) -> None:
        """Fix the pill in its place, or let it be moved again."""
        self.change_settings({"pinned": not self._settings["pinned"]})

    def move_pill(self, screen: int, height: int | None = None, x: int | None = None) -> None:
        """Move the pill to a screen, counted from 1, and to (x, height). None resets x to right edge."""
        self.change_settings({"edge_monitor": screen, "edge_y": height, "edge_x": x})


def _is_whole_snippet(heard: str, snippets: dict[str, str]) -> bool:
    if not snippets:
        return False
    key = " ".join(heard.lower().split()).strip(" .,;:?!…。、")
    return any(" ".join(spoken.lower().split()).strip(" .,;:?!…。、") == key for spoken in snippets)


def _merge_meeting_segments(meeting: Meeting, segments: list[tuple[Path, float]] | None = None) -> None:
    """Append recorded and any orphaned `*.part-*.wav` segments onto `meeting.audio`."""
    seen: set[Path] = set()
    for seg, gap in segments or []:
        seen.add(seg)
        append_wav(meeting.audio, seg, gap_seconds=gap)
    if not meeting.audio.parent.exists():
        return

    def _part_num(path: Path) -> int:
        tail = path.stem.rsplit(".part-", 1)[-1]
        return int(tail) if tail.isdigit() else 0

    orphans = sorted(meeting.audio.parent.glob(f"{meeting.stem}.part-*.wav"), key=_part_num)
    for orphan in orphans:
        if orphan not in seen:
            append_wav(meeting.audio, orphan)


def _most_common(languages: list[str]) -> str:
    return max(languages, key=languages.count) if languages else ""


def _format_meeting_pieces(pieces: list[tuple[float, str, str]], clean: Callable[[str], str]) -> str:
    """Write a transcript with timestamps and optional speaker labels in chronological order."""
    ordered = sorted(pieces, key=lambda item: (item[0], 0 if item[1] in ("", "You") else 1))
    paragraphs = []
    for start, speaker, heard in ordered:
        if text := clean(heard):
            minutes, seconds = divmod(int(start), 60)
            hours, minutes = divmod(minutes, 60)
            clock = f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"
            prefix = f"**{speaker}:** " if speaker else ""
            paragraphs.append(f"[{clock}] {prefix}{text}")
    return "\n\n".join(paragraphs)


def _with_times(pieces: tuple[tuple[float, str], ...], clean: Callable[[str], str]) -> str:
    """Write a transcript with the time in front of each paragraph."""
    return _format_meeting_pieces([(start, "", heard) for start, heard in pieces], clean)


def _unfinished_folder() -> Path:
    return private_folder(data_dir() / "unfinished")


def _unfinished_dictations() -> list[Path]:
    """Return the recordings that have no text yet, oldest first."""
    return sorted(_unfinished_folder().glob("*.wav"))

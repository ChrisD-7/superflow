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

from . import settings
from .audio import AudioError, NoSound, Recorder, read_audio
from .desktop import hotkey
from .history import History, count_words
from .hook import apply_hook
from .insert import InsertError, insert
from .meetings import WAITING, Meeting, new_meeting, read_meeting, unfinished_meetings
from .paths import data_dir, private_folder
from .speech import store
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
HUB_GONE_AFTER = (
    0.8  # Seconds without a visible Hub page before the pill is called. A page that reloads comes back sooner.
)
MOST_HUB_PAGES = 32  # Hub pages that are followed at once. More are ignored.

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
        self._work_is_waiting = True  # Recordings from an earlier run may need their text once a model is loaded.

        self._phase = IDLE
        self._recorder: Recorder | None = None
        self._cancelled = threading.Event()
        self._level = 0.0
        self._silent = False
        self._last_text = ""  # Only in memory, so it also works if nothing is kept.
        self._notices: deque[dict[str, Any]] = deque(maxlen=5)  # A window may be busy, so it can catch up.
        self._notice_count = 0
        self._hub_pages: dict[str, bool] = {}  # Every open Hub page, and whether the user can see it.
        self._pill_calls = 0  # Goes up when the pill must open by itself, for example when the Hub is minimized.

        self._meeting: Meeting | None = None
        self._meeting_recorder: Recorder | None = None
        self._meeting_progress: float | None = None  # From 0 to 1 while a meeting becomes text.
        self._queued_meetings: set[str] = set()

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

    def look_up_hotkey(self) -> None:
        """Ask the desktop which hotkey is set. The user can change it in the system settings, too."""
        if (keys := hotkey()) != self._hotkey:
            self._update(hotkey=keys)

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
        with self._commands:
            for recorder in (self._recorder, self._meeting_recorder):
                if recorder:
                    recorder.stop()
            if self._meeting:
                self._meeting.save(status=WAITING)
            self._recorder = self._meeting_recorder = self._meeting = None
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
                "meeting_seconds": round(meeting.seconds, 1) if meeting else 0,
                "meeting_progress": self._meeting_progress,
                "model": speech.model.id,
                "model_name": speech.model.name,
                "model_state": self._model_state(),
                "model_problem": self._model_problem,
                "runs_on": speech.runs_on,
                "pinned": self._settings["pinned"],
                "edge_monitor": self._settings["edge_monitor"],
                "edge_y": self._settings["edge_y"],
                "theme": self._settings["theme"],
                "user_name": self._settings["user_name"],
                "hotkey": self._hotkey,
                "hub_visible": any(self._hub_pages.values()),
                "pill_calls": self._pill_calls,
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
    # The Hub's windows
    # --------------------------------------------------------------------------
    def hub_page(self, page: str, visible: bool | None) -> None:
        """Note whether the user can see a Hub page. None means that the page is closed.

        When the last visible page is minimized or closed, the pill opens by itself,
        so the user can still dictate with one click.
        """
        with self._changed:
            before = any(self._hub_pages.values())
            if visible is None:
                self._hub_pages.pop(page, None)
            elif page in self._hub_pages or len(self._hub_pages) < MOST_HUB_PAGES:
                self._hub_pages[page] = visible
            gone = before and not any(self._hub_pages.values())
        self._update()
        if gone and not self.closed:
            timer = threading.Timer(HUB_GONE_AFTER, self._call_pill_if_hub_is_gone)
            timer.daemon = True
            timer.start()

    def _call_pill_if_hub_is_gone(self) -> None:
        with self._changed:
            if any(self._hub_pages.values()) or self.closed or not self._settings["pill_when_hub_hides"]:
                return
        self._update(pill_calls=self._pill_calls + 1)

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
        text = apply_hook(clean_text(heard.text, chosen, heard.language))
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
        self._update("meetings", meeting=meeting, meeting_recorder=recorder)
        threading.Thread(target=self._watch_meeting, args=(recorder,), daemon=True, name="watch").start()

    def _watch_meeting(self, recorder: Recorder) -> None:
        warned = False
        while self._meeting_recorder is recorder and not self._closing.wait(1):
            self._update()  # The clock moves on.
            # The meeting goes on, because PipeWire continues as soon as there is a microphone again.
            gone = recorder.without_sound() > MICROPHONE_GONE
            if gone and not warned:
                self.tell("The meeting hears nothing. Please connect a microphone.", problem=True)
            warned = gone
            if problem := recorder.problem():
                self.tell(f"{problem} The meeting is saved up to here.", problem=True)
                with self._commands:
                    if self._meeting_recorder is recorder:
                        self._stop_meeting()

    def _stop_meeting(self) -> None:
        recorder, meeting = self._meeting_recorder, self._meeting
        assert recorder and meeting
        seconds = recorder.seconds
        self._update(meeting=None, meeting_recorder=None, meeting_progress=0.0)
        self._queue_meeting(meeting, recorder, seconds)

    def retry_meeting(self, stem: str) -> None:
        """Turn the recording of a meeting into text again."""
        with self._commands:
            meeting = read_meeting(stem)
            if meeting is None or not meeting.audio.exists():
                raise SpeechError("This meeting has no recording.")
            if self._meeting and self._meeting.stem == stem:
                raise SpeechError("This meeting is still being recorded.")
            self._queue_meeting(meeting.save(status=WAITING, problem=""))

    def _queue_meeting(self, meeting: Meeting, recorder: Recorder | None = None, seconds: float = 0) -> None:
        if meeting.stem in self._queued_meetings:
            return
        self._queued_meetings.add(meeting.stem)

        def work() -> None:
            waiting = meeting
            try:
                if recorder:
                    recorder.stop()
                    waiting = meeting.save(status=WAITING, duration=seconds)
                    self._update("meetings")
                self._transcribe_meeting(waiting)
            except Exception:
                log.exception("Could not finish %s", meeting.stem)
            finally:
                self._queued_meetings.discard(meeting.stem)
                self._update("meetings", meeting_progress=None)

        self._meetings.submit(work)

    def _transcribe_meeting(self, meeting: Meeting) -> None:
        """Turn a recording into a note. If it fails, the note says why, and the recording stays."""

        def keep_going(done: float) -> bool:
            self._update(meeting_progress=round(done, 2))
            self._no_dictation.wait()  # Whoever is dictating is waiting for the text right now.
            return not self.closed and meeting.note.exists()

        # A snippet such as "my address" is for the user's own dictation, not for what others say.
        chosen = self._settings | {"snippets": {}, "spoken_punctuation": False}
        try:
            with self._speech_in_use() as speech:
                heard = speech.hear(read_audio(meeting.audio), chosen["language"], keep_going=keep_going)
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
        meeting.save(
            status="",
            problem="",
            transcript=_with_times(heard.pieces, lambda text: clean_text(text, chosen, heard.language)),
            duration=heard.seconds,
            language=heard.language,
            model=speech.model.name,
        )
        self.tell("The meeting notes are ready.")

    # --------------------------------------------------------------------------
    # The pill
    # --------------------------------------------------------------------------
    def toggle_pin(self) -> None:
        """Fix the pill in its place, or let it be moved again."""
        self.change_settings({"pinned": not self._settings["pinned"]})

    def move_pill(self, screen: int, height: int | None = None) -> None:
        """Move the pill to a screen, counted from 1, and to a height on it. None is a good place in the middle."""
        self.change_settings({"edge_monitor": screen, "edge_y": height})


def _with_times(pieces: tuple[tuple[float, str], ...], clean: Callable[[str], str]) -> str:
    """Write a transcript with the time in front of each paragraph."""
    paragraphs = []
    for start, heard in pieces:
        if text := clean(heard):
            minutes, seconds = divmod(int(start), 60)
            hours, minutes = divmod(minutes, 60)
            clock = f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"
            paragraphs.append(f"[{clock}] {text}")
    return "\n\n".join(paragraphs)


def _unfinished_folder() -> Path:
    return private_folder(data_dir() / "unfinished")


def _unfinished_dictations() -> list[Path]:
    """Return the recordings that have no text yet, oldest first."""
    return sorted(_unfinished_folder().glob("*.wav"))

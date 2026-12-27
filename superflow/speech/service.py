"""The part of the speech engine that the app talks to.

It picks the device, starts the locked worker, cuts long recordings into pieces,
and starts a new worker if one crashes.
"""

from __future__ import annotations

import difflib
import json
import logging
import os
import re
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cache
from multiprocessing import Pipe
from multiprocessing.connection import Connection
from pathlib import Path

import numpy as np

from ..audio import RATE, read_audio, split_at_pauses
from ..errors import UserError
from ..paths import data_dir, locked, private_folder, write_private
from . import store
from .catalogue import SPEECH_DETECTOR, Model

log = logging.getLogger(__name__)

PIECE_SECONDS = 30.0  # Speech models skip words without saying so if they get more than this at once.
START_SECONDS = 180  # A large model on a slow disk needs time.
PIECE_PATIENCE = 600  # Even a slow computer is done with one piece by then.
REST_AFTER = 15 * 60  # Seconds without speech after which the memory is freed.

_OLLAMA = Path("/usr/local/lib/ollama/cuda_v12")

SAMPLE = Path(__file__).with_name("sample.wav")
SAMPLE_TEXT = (
    "Hello, this is a local dictation test. The quick brown fox jumps over the lazy dog. "
    "Please send the report tomorrow morning."
)

# The worker only sees the settings it needs. The rest can hold passwords of other programs.
_SETTINGS_FOR_WORKER = re.compile(
    r"PATH|PYTHONPATH|PYTHONHOME|LD_LIBRARY_PATH|VIRTUAL_ENV|LANG|LC_\w+|OMP_\w+|ORT_\w+"
    r"|CUDA_\w+|NVIDIA_\w+|HSA_\w+|HIP_\w+|ROCM_\w+|VK_\w+|ZE_\w+"
)


class SpeechError(UserError):
    """Speech could not be turned into text. The message is for the user."""


class Stopped(Exception):
    """The caller did not want the rest."""


class _WorkerDied(Exception):
    """The worker ended without an answer."""


@dataclass(frozen=True)
class Heard:
    """What was understood."""

    text: str
    language: str  # "" if the model does not say.
    seconds: float  # How long the sound was.
    took: float
    pieces: tuple[tuple[float, str], ...] = ()  # When each part of the text started, in seconds.


def _nvidia_libraries() -> list[str]:
    """Return the folders with NVIDIA's libraries, which Whisper needs for an NVIDIA graphics card.

    `superflow add nvidia` installs them. Until version 0.4.0, SuperFlow borrowed
    them from Ollama, so that still works for those who have it.
    """
    installed = sorted(Path(sysconfig.get_path("platlib"), "nvidia").glob("*/lib"))
    return [str(folder) for folder in installed or [_OLLAMA] if folder.is_dir()]


def _environment() -> dict[str, str]:
    chosen = {name: value for name, value in os.environ.items() if _SETTINGS_FOR_WORKER.fullmatch(name)}
    if libraries := _nvidia_libraries():
        chosen["LD_LIBRARY_PATH"] = os.pathsep.join(filter(None, [*libraries, chosen.get("LD_LIBRARY_PATH")]))
    package = str(Path(__file__).resolve().parents[2])
    chosen["PYTHONPATH"] = os.pathsep.join(filter(None, [package, chosen.get("PYTHONPATH")]))
    chosen |= {"ORT_DISABLE_TELEMETRY": "1", "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
    # Libraries like to keep settings and caches in the home folder, which the worker cannot see.
    return chosen | {"HOME": str(_cache()), "XDG_CACHE_HOME": str(_cache())}


def _cache() -> Path:
    return private_folder(data_dir() / "worker-cache")


def _command(*arguments: str) -> list[str]:
    return [sys.executable, "-P", "-m", "superflow.speech.worker", *arguments]


@cache
def graphics_cards() -> dict[str, bool]:
    """Return which engines can use a graphics card. The answer is remembered until the app ends."""
    nothing = {"onnx": False, "whisper": False, "transformers": False}
    try:
        done = subprocess.run(
            _command("--graphics"), env=_environment(), cwd="/", capture_output=True, text=True, timeout=60, check=True
        )
        return nothing | json.loads(done.stdout.strip().splitlines()[-1])
    except (subprocess.SubprocessError, OSError, ValueError, IndexError):
        log.warning("Could not look for a graphics card", exc_info=True)
        return nothing


class Speech:
    """One model, and the worker that runs it. Safe to use from several threads."""

    def __init__(self, model: Model, device: str = "auto"):
        self.model = model
        self.runs_on = ""  # For example "Processor". Empty until the worker runs.
        self.locked = False
        self.last_used = time.monotonic()
        self._may_use_graphics = device != "cpu"
        self._closed = False
        self._guard = threading.RLock()
        self._worker: subprocess.Popen[bytes] | None = None
        self._pipe: Connection | None = None
        self._messages = tempfile.TemporaryFile()  # Lives as long as this object.

    @property
    def running(self) -> bool:
        """Return whether the model is in memory and ready."""
        return self._worker is not None and self._worker.poll() is None and bool(self.runs_on)

    # ---- starting and stopping ----
    def start(self) -> None:
        """Load the model, and wait until it is ready. Does nothing if it already is."""
        with self._guard:
            if self._closed:
                raise Stopped
            self.last_used = time.monotonic()
            if self.running:
                return
            devices = self._devices()
            for device in devices:
                try:
                    self._launch(device)
                    self._test(device)
                    return
                except (SpeechError, _WorkerDied) as error:
                    self.stop()
                    if self._closed:
                        raise Stopped from None
                    problem = str(error) or "the engine crashed"
                    log.warning("%s does not run on the %s: %s", self.model.id, device, problem)
                    if device == "graphics":
                        self._may_use_graphics = False  # Until the app starts again.
            raise SpeechError(f"{self.model.name} could not be started: {problem}")

    def _devices(self) -> list[str]:
        speeds = measured_speeds().get(self.model.id, {})
        processor_is_quicker = len(speeds) > 1 and max(speeds, key=lambda device: speeds[device]) == "Processor"
        graphics = self._may_use_graphics and not processor_is_quicker and graphics_cards()[self.model.engine]
        if graphics and store.is_installed(self.model, graphics=True):
            return ["graphics", "processor"]
        if store.is_installed(self.model) or store.adopt(self.model):
            return ["processor"]
        raise SpeechError(f"{self.model.name} is not downloaded yet. Open the Hub and choose Models.")

    def _launch(self, device: str) -> None:
        ours, theirs = Pipe()
        start = {
            "engine": self.model.engine,
            "folder": str(store.folder(self.model)),
            "detector": str(store.folder(SPEECH_DETECTOR)),
            "device": device,
            "cache": str(_cache()),
        }
        self._messages.seek(0)
        self._messages.truncate()
        self._worker = subprocess.Popen(
            _command(str(theirs.fileno()), json.dumps(start)),
            env=_environment(),
            cwd="/",
            pass_fds=[theirs.fileno()],
            stdin=subprocess.DEVNULL,
            stdout=self._messages,
            stderr=self._messages,
        )
        theirs.close()
        self._pipe = ours
        answer = self._receive(START_SECONDS)
        self.runs_on, self.locked = str(answer["runs_on"]), bool(answer["locked"])
        log.info("%s runs on: %s. Ready after %.1f s", self.model.id, self.runs_on, answer["seconds"])

    def _test(self, device: str) -> None:
        """Let the model hear a known sentence.

        On a graphics card this happens at every start. A new driver can make a
        card write nonsense, and the first run prepares the card, so the first
        real dictation is quick. On the processor it only measures the speed, once.
        """
        knows_english = "en" in self.model.languages
        measured = self.runs_on in measured_speeds().get(self.model.id, {})
        if device != "graphics" and (measured or not knows_english):
            return
        sound, language = read_audio(SAMPLE), "en" if knows_english else ""
        self._ask(sound, language, [])
        text, _, took = self._ask(sound, language, [])  # The second time is the honest one.
        if device == "graphics" and knows_english and _similarity(text, SAMPLE_TEXT) < 0.8:
            raise SpeechError(f"the test sentence came out as: {text!r}")
        _remember_speed(self.model.id, self.runs_on, sound.size / RATE / max(took, 0.001))

    def stop(self) -> None:
        """End the worker, and free all of its memory."""
        with self._guard:
            if self._pipe:
                self._pipe.close()
            if self._worker:
                try:
                    self._worker.wait(1)
                except subprocess.TimeoutExpired:
                    self._worker.kill()
                    self._worker.wait()
            self._pipe = self._worker = None
            self.runs_on = ""

    def close(self) -> None:
        """End for good, and do not wait for the end of a sentence. For when the app closes."""
        self._closed = True
        if worker := self._worker:
            worker.kill()
        self.stop()

    def rest_if_unused(self, after: float = REST_AFTER) -> None:
        """Free the memory if nobody has spoken for a while. The next recording loads the model again."""
        if self.running and time.monotonic() - self.last_used > after and self._guard.acquire(blocking=False):
            try:
                self.stop()
            finally:
                self._guard.release()

    # ---- listening ----
    def hear(
        self,
        samples: np.ndarray,
        language: str = "auto",
        words: Sequence[str] = (),
        keep_going: Callable[[float], bool] = lambda done: True,
    ) -> Heard:
        """Turn sound of any length into text.

        `words` are names the model should know. `keep_going` is asked before each
        piece and learns how much is done, from 0 to 1. Stopped is raised if it says no.
        """
        chosen = language if language in self.model.languages else ""
        pieces, languages, took = [], [], 0.0
        for start, end in split_at_pauses(samples, PIECE_SECONDS):
            if not keep_going(start / max(samples.size, 1)):
                raise Stopped
            text, heard_language, seconds = self._hear_piece(samples[start:end], chosen, list(words))
            took += seconds
            if text:
                pieces.append((start / RATE, text))
                languages.append(heard_language)
        most_common = max(languages, key=languages.count) if languages else ""
        whole = " ".join(text for _, text in pieces)
        return Heard(whole, most_common, samples.size / RATE, took, tuple(pieces))

    def _hear_piece(self, piece: np.ndarray, language: str, words: list[str]) -> tuple[str, str, float]:
        with self._guard:
            for _ in range(2):
                self.start()
                try:
                    return self._ask(piece, language, words)
                except _WorkerDied:
                    log.error("The speech worker stopped while it was listening")
                    if self.runs_on != "Processor":
                        self._may_use_graphics = False
                    self.stop()
            raise SpeechError("The speech engine stopped twice. The recording is saved, so you can try again.")

    def _ask(self, piece: np.ndarray, language: str, words: list[str]) -> tuple[str, str, float]:
        assert self._pipe is not None
        try:
            self._pipe.send_bytes(json.dumps({"language": language, "words": words}).encode())
            self._pipe.send_bytes(np.ascontiguousarray(piece, dtype="<i2").data.cast("B"))
        except OSError:
            raise self._death() from None
        answer = self._receive(PIECE_PATIENCE)
        self.last_used = time.monotonic()
        return str(answer["text"]), str(answer["language"]), float(answer["seconds"])

    def _receive(self, patience: float) -> dict[str, object]:
        assert self._pipe is not None
        try:
            if not self._pipe.poll(patience):
                raise SpeechError("The speech engine does not answer.")
            answer = json.loads(self._pipe.recv_bytes())
        except (EOFError, OSError):
            raise self._death() from None
        if "error" in answer:
            log.error("The speech engine reports %s: %s", answer.get("kind"), answer["error"])
            raise SpeechError(str(answer["error"]))
        return answer

    def _death(self) -> _WorkerDied:
        self._messages.seek(0)
        lines = self._messages.read().decode(errors="replace").strip().splitlines()
        log.error("The last words of the speech worker: %s", " | ".join(lines[-5:]) or "none")
        return _WorkerDied(lines[-1] if lines else "")


def _similarity(first: str, second: str) -> float:
    """Return how alike the words of two texts are, from 0 to 1."""
    words = [re.findall(r"\w+", text.lower()) for text in (first, second)]
    return difflib.SequenceMatcher(None, *words).ratio()


# --------------------------------------------------------------------------
# How quick each model is on this computer
# --------------------------------------------------------------------------
def _speeds_file() -> Path:
    return data_dir() / "speeds.json"


def measured_speeds() -> dict[str, dict[str, float]]:
    """Return how many times faster than speech each model runs here, for each device."""
    try:
        return dict(json.loads(_speeds_file().read_text(encoding="utf-8")))
    except (FileNotFoundError, ValueError):
        return {}


def _remember_speed(model_id: str, device: str, speed: float) -> None:
    with locked(_speeds_file()):
        speeds = measured_speeds()
        speeds.setdefault(model_id, {})[device] = round(speed, 1)
        write_private(_speeds_file(), json.dumps(speeds, indent=2) + "\n")

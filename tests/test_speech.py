"""The speech service, with a real worker, a real lock and the real ONNX Runtime."""

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from superflow.audio import RATE, read_audio
from superflow.speech import service, store
from superflow.speech.lock import file_lock_version
from superflow.speech.service import SAMPLE, SAMPLE_TEXT, Speech, SpeechError, Stopped

pytest.importorskip("onnxruntime")


@pytest.fixture
def make(stand_in_model):
    """Return a function that starts the speech service with a stand-in model."""
    started = []

    def create(act: str, device: str = "auto", languages=("en", "de")) -> Speech:
        started.append(Speech(stand_in_model(act, languages), device))
        return started[-1]

    yield create
    for speech in started:
        speech.stop()


def tone(seconds: float) -> np.ndarray:
    return (np.sin(np.arange(int(seconds * RATE)) / 5) * 8000).astype(np.int16)


def test_turns_sound_into_text(make):
    speech = make("measure")
    assert not speech.running
    heard = speech.hear(read_audio(SAMPLE), "de")
    assert (heard.text, heard.language) == ("9.8 s in de", "de")
    assert heard.seconds == pytest.approx(9.77, abs=0.01)
    assert speech.running
    assert speech.runs_on == "Processor"
    assert service.measured_speeds()["stand-in"]["Processor"] > 1


def test_unknown_language_is_left_to_the_model(make):
    heard = make("measure").hear(tone(1), "hi")
    assert (heard.text, heard.language) == ("1.0 s in None", "")


def test_long_recordings_are_cut_into_pieces(make):
    heard = make("measure").hear(tone(70), "en")
    lengths = [float(part) for part in heard.text.replace("s in en", "").split()]
    assert sum(lengths) == pytest.approx(70, abs=0.2)
    assert len(lengths) >= 3
    assert max(lengths) <= service.PIECE_SECONDS
    starts = [start for start, _ in heard.pieces]
    assert starts == pytest.approx([sum(lengths[:number]) for number in range(len(lengths))], abs=0.2)


@pytest.mark.parametrize("sound", [np.zeros(RATE * 40, np.int16), tone(0.05), np.zeros(0, np.int16)])
def test_silence_and_clicks_give_no_text(make, sound):
    assert make("measure").hear(sound, "en").text == ""


@pytest.mark.skipif(not file_lock_version(), reason="This kernel has no Landlock")
def test_a_hostile_model_can_do_nothing(make, home, monkeypatch):
    (home / "secret.txt").write_text("password")
    monkeypatch.setenv("MY_PASSWORD", "1234")
    speech = make("look_around")
    speech.start()
    assert speech.locked
    report = json.loads(speech.hear(tone(1), "en").text)
    allowed = {"signal the app"} if file_lock_version() < 6 else set()
    assert set(report["worked"]) <= allowed
    assert "MY_PASSWORD" not in report["settings"]
    assert "XDG_RUNTIME_DIR" not in report["settings"]


@pytest.mark.skipif(not file_lock_version(), reason="This kernel has no Landlock")
def test_the_lock_for_graphics_cards_is_almost_as_tight(home):
    (home / "secret.txt").write_text("password")
    start = {name: str(home / name) for name in ("folder", "detector", "cache")} | {"device": "graphics"}
    (home / "cache").mkdir()
    code = f"""
import os, subprocess
from superflow.speech import lock, worker
start = {start!r}
lock.lock_down(*worker._places(start))
open(start["cache"] + "/prepared", "w").close()
attempts = {{
    "read a private file": lambda: open({str(home / "secret.txt")!r}),
    "write to a device like the virtual keyboard": lambda: open("/dev/full", "w"),
    "list the devices": lambda: os.listdir("/dev"),
    "see other programs": lambda: open("/proc/1/cmdline"),
    "read sockets and keys of other programs": lambda: os.listdir("/run"),
    "start a program": lambda: subprocess.run(["/usr/bin/true"]),
}}
for name, attempt in attempts.items():
    try:
        attempt()
    except PermissionError:
        continue
    raise SystemExit("It can " + name)
"""
    subprocess.run([sys.executable, "-c", code], check=True, cwd=Path(__file__).parents[1])


def test_the_network_is_refused_even_without_landlock():
    code = """
import socket
from superflow.speech import lock
lock.file_lock_version = lambda: 0
assert lock.lock_down([]) is False
for kind in (socket.AF_INET, socket.AF_INET6, socket.AF_UNIX, socket.AF_NETLINK):
    try:
        socket.socket(kind)
    except PermissionError:
        continue
    raise SystemExit(f"{kind} is open")
"""
    subprocess.run([sys.executable, "-c", code], check=True, cwd=Path(__file__).parents[1])


def test_a_crash_does_not_take_the_app_along(make):
    speech = make("crash", languages=("de",))
    with pytest.raises(SpeechError, match="stopped twice"):
        speech.hear(tone(1), "de")
    (store.folder(speech.model) / "act.txt").write_text("measure".ljust(20))
    assert speech.hear(tone(1), "de").text == "1.0 s in de"


def test_a_worker_that_dies_once_is_replaced(make):
    speech = make("be_slow", languages=("de",))
    speech.start()
    first = speech._worker
    threading.Timer(0.2, first.kill).start()
    assert speech.hear(tone(1), "de").text == "Done."
    assert speech._worker is not first


def test_an_error_is_told_and_the_worker_stays(make):
    speech = make("fail", languages=("de",))
    with pytest.raises(SpeechError, match="This sound is strange"):
        speech.hear(tone(1), "de")
    assert speech.running


def test_missing_model_says_what_to_do(make):
    speech = make("measure")
    (store.folder(speech.model) / "encoder-model.int8.onnx").unlink()
    with pytest.raises(SpeechError, match="not downloaded"):
        speech.start()


def test_processor_takes_over_when_the_graphics_card_fails(make, monkeypatch):
    # The search says there is a card, but in the worker ONNX Runtime does not find it.
    monkeypatch.setattr(service, "graphics_cards", lambda: {"onnx": True})
    speech = make("measure")
    assert speech.hear(tone(1), "en").text == "1.0 s in en"
    assert speech.runs_on == "Processor"
    assert speech._devices() == ["processor"]


@pytest.mark.parametrize("nonsense", ["", "!!!!!", "the the the the the the the"])
def test_a_graphics_card_that_writes_nonsense_is_not_used(make, monkeypatch, nonsense):
    monkeypatch.setattr(service, "graphics_cards", lambda: {"onnx": True})
    speech = make("measure")
    monkeypatch.setattr(speech, "_launch", lambda device: setattr(speech, "runs_on", device))
    monkeypatch.setattr(speech, "_ask", lambda *_: (nonsense if speech.runs_on == "graphics" else SAMPLE_TEXT, "en", 1))
    launched = []
    monkeypatch.setattr(speech, "_launch", lambda device: (launched.append(device), setattr(speech, "runs_on", device)))
    speech.start()
    assert launched == ["graphics", "processor"]
    assert "graphics" not in service.measured_speeds()["stand-in"]


def test_every_model_is_tried_on_the_graphics_card_first(make, monkeypatch):
    """Missing NVIDIA libraries only show up when a model really runs (finding H4)."""
    monkeypatch.setattr(service, "graphics_cards", lambda: {"onnx": True})
    speech = make("measure", languages=())
    monkeypatch.setattr(speech, "_launch", lambda device: setattr(speech, "runs_on", device))

    def ask(*_):
        if speech.runs_on == "graphics":
            raise SpeechError("Library libcublas.so.12 is not found")
        return "text", "", 1

    monkeypatch.setattr(speech, "_ask", ask)
    speech.start()
    assert speech.runs_on == "processor"


def test_the_quicker_device_is_used(make, monkeypatch):
    """The graphics part of a small computer can be slower than its processor."""
    monkeypatch.setattr(service, "graphics_cards", lambda: {"onnx": True})
    speech = make("measure")
    service._remember_speed("stand-in", "Processor", 12)
    assert speech._devices() == ["graphics", "processor"]  # The card was not tried yet.
    service._remember_speed("stand-in", "Some card", 9)
    assert speech._devices() == ["processor"]
    service._remember_speed("stand-in", "Some card", 30)
    assert speech._devices() == ["graphics", "processor"]


def test_nvidia_libraries_reach_the_worker(monkeypatch, tmp_path):
    """They used to come from Ollama only, if the user happened to have it (finding H4)."""
    ollama = tmp_path / "ollama"
    monkeypatch.setattr(service.sysconfig, "get_path", lambda name: str(tmp_path))
    monkeypatch.setattr(service, "_OLLAMA", ollama)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/theirs")
    assert service._environment()["LD_LIBRARY_PATH"] == "/theirs"
    ollama.mkdir()
    assert service._environment()["LD_LIBRARY_PATH"] == f"{ollama}:/theirs"
    for name in ("cudnn", "cublas"):
        (tmp_path / "nvidia" / name / "lib").mkdir(parents=True)
    own = [f"{tmp_path}/nvidia/{name}/lib" for name in ("cublas", "cudnn")]
    assert service._environment()["LD_LIBRARY_PATH"] == ":".join([*own, "/theirs"])


def test_processor_only_is_respected(make, monkeypatch):
    monkeypatch.setattr(service, "graphics_cards", lambda: {"onnx": True})
    assert make("measure", device="cpu")._devices() == ["processor"]


def test_stop_ends_the_worker_and_the_next_call_starts_it_again(make):
    speech = make("measure")
    speech.start()
    worker = speech._worker
    speech.stop()
    assert worker.returncode is not None
    assert not speech.running
    assert speech.hear(tone(1), "en").text == "1.0 s in en"


def test_memory_is_freed_when_nobody_speaks(make):
    speech = make("measure")
    speech.start()
    speech.rest_if_unused()
    assert speech.running
    speech.last_used -= service.REST_AFTER + 1
    with speech._guard:  # Somebody is using it right now.
        other = threading.Thread(target=speech.rest_if_unused)
        other.start()
        other.join(5)
    assert speech.running
    speech.rest_if_unused()
    assert not speech.running


def test_long_work_can_be_stopped_between_pieces(make):
    answers = iter([True, True, False])
    done = []
    with pytest.raises(Stopped):
        make("measure").hear(tone(100), "en", keep_going=lambda part: (done.append(part), next(answers))[1])
    assert done[0] == 0
    assert 0.2 < done[1] < done[2] < 1


def test_the_worker_ends_when_the_app_crashes(make):
    speech = make("measure")
    code = f"""
import os, sys
from superflow.speech import service, store
from superflow.speech.catalogue import File, Model
service.graphics_cards = lambda: {{"onnx": False}}
speech = service.Speech(eval({repr(speech.model)!r}))
speech.start()
print(speech._worker.pid, flush=True)
os.abort()
"""
    app = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=Path(__file__).parents[1])
    worker = int(app.stdout)
    for _ in range(50):
        state = Path(f"/proc/{worker}/stat")
        if not state.exists() or state.read_text().rsplit(")", 1)[1].split()[0] == "Z":
            return
        time.sleep(0.1)
    os.kill(worker, 9)
    pytest.fail("The worker is still running")


def test_looking_for_graphics_cards_never_fails(monkeypatch):
    service.graphics_cards.cache_clear()
    monkeypatch.setattr(service, "_command", lambda *_: ["/usr/bin/false"])
    assert not any(service.graphics_cards().values())
    service.graphics_cards.cache_clear()

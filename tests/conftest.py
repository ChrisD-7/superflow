"""Shared test set-up.

Every test gets its own empty home, no screen and no virtual keyboard. So the tests
can never touch the real files, clipboard or windows of the person who runs them.
"""

import os
import sys
import time
from pathlib import Path

import pytest

from superflow.speech import service, store
from superflow.speech.catalogue import SPEECH_DETECTOR, File, Model

STAND_INS = Path(__file__).with_name("stand_ins")
SAMPLE = Path(__file__).parents[1] / "superflow" / "speech" / "sample.wav"

# Behaves like the recorder in Ubuntu 24.04: it knows these options and no others.
RECORDER = """
import getopt, struct, sys, time
try:
    options, files = getopt.getopt(sys.argv[1:], "hP:", ["format=", "rate=", "channels=", "target=", "properties="])
except getopt.GetoptError as error:
    sys.exit(f"pw-record: {error}")
with open(files[0], "wb", buffering=0) as file:
    file.write(b"RIFF" + struct.pack("<I", 0) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 16000, 32000, 2, 16))
    file.write(b"data" + struct.pack("<I", 0))
    try:
        while True:
            file.write(struct.pack("<h", 8000) * 320)
            time.sleep(0.02)
    except KeyboardInterrupt:
        pass
"""


def until(true, timeout: float = 10) -> None:
    """Wait until something becomes true."""
    end = time.monotonic() + timeout
    while not true():
        assert time.monotonic() < end, "This took too long."
        time.sleep(0.01)


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """Point every folder that SuperFlow uses into a temporary one."""
    for name in [name for name in os.environ if name.startswith(("XDG_", "SUPERFLOW_", "HF_"))]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "disabled:")  # Nobody reaches the real desktop settings.
    monkeypatch.setattr("superflow.insert.KEYBOARD_DEVICE", str(tmp_path / "no-keyboard"))
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    return tmp_path


@pytest.fixture
def fake_program(tmp_path, monkeypatch):
    """Return a function that puts a small stand-in program first on the PATH."""
    folder = tmp_path / "programs"
    folder.mkdir()
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")

    def create(name: str, python: str) -> Path:
        path = folder / name
        path.write_text(f"#!{sys.executable}\n{python}\n")
        path.chmod(0o755)
        return path

    return create


def field(number: int, content: bytes | int) -> bytes:
    """Write one field in the format that ONNX files use (protobuf)."""
    if isinstance(content, int):
        return bytes([number << 3, content])
    assert len(content) < 128
    return bytes([number << 3 | 2, len(content)]) + content


def tiny_model() -> bytes:
    """Return the smallest useful ONNX file: its output is its input."""
    shape = field(1, field(1, 1) + field(2, field(1, field(2, b"n"))))
    node = field(1, b"x") + field(2, b"y") + field(4, b"Identity")
    graph = field(1, node) + field(2, b"g") + field(11, field(1, b"x") + field(2, shape))
    graph += field(12, field(1, b"y") + field(2, shape))
    return field(1, 8) + field(7, graph) + field(8, field(2, 13))


@pytest.fixture
def stand_in_model(home, monkeypatch):
    """Return a function that installs a tiny model. Its text says what it should do, see stand_ins."""
    monkeypatch.setenv("PYTHONPATH", str(STAND_INS))
    monkeypatch.setattr(service, "graphics_cards", lambda: {"onnx": False, "whisper": False, "transformers": False})

    def create(act: str, languages=("en", "de")) -> Model:
        files = [File("act.txt", 20, "")]
        contents = {"act.txt": act.ljust(20).encode()}
        for kind, device in (("int8", "processor"), ("fp16", "graphics")):
            for part in ("encoder", "decoder"):
                name = f"{part}-model.{kind}.onnx"
                contents[name] = tiny_model()
                files.append(File(name, len(contents[name]), "", device))
        model = Model("stand-in", "Stand-in", "onnx", "a/b", "1", tuple(files), languages=languages)
        store.folder(model).mkdir(parents=True, exist_ok=True)
        for name, content in contents.items():
            (store.folder(model) / name).write_bytes(content)
        store.folder(SPEECH_DETECTOR).mkdir(parents=True, exist_ok=True)
        with (store.folder(SPEECH_DETECTOR) / "silero_vad.onnx").open("wb") as detector:
            detector.truncate(SPEECH_DETECTOR.files[0].size)
        return model

    return create

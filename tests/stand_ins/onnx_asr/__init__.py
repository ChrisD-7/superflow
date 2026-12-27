"""A stand-in for the onnx-asr library, which needs a large model to do anything.

It has the same functions as the real one at the version SuperFlow uses. It loads
its tiny "model" with the real ONNX Runtime. The file act.txt in the model folder,
or a language, tells it what to do.
"""

import json
import os
import signal
import socket
import subprocess
import time
from pathlib import Path

import numpy as np
import onnxruntime


class _Model:
    def __init__(self, folder, quantization, sess_options, providers):
        self._folder = Path(folder)
        file = self._folder / f"encoder-model.{quantization}.onnx"
        self._session = onnxruntime.InferenceSession(str(file), sess_options=sess_options, providers=providers)

    def recognize(self, waveform, *, language=None):
        assert waveform.dtype == np.float32
        assert waveform.size >= 1600
        assert abs(waveform).max() <= 1
        same = self._session.run(None, {"x": waveform[:4]})[0]
        assert (same == waveform[:4]).all()
        return getattr(self, "_" + (self._folder / "act.txt").read_text().strip())(waveform, language)

    def _measure(self, waveform, language):
        return f" {waveform.size / 16000:.1f} s in {language} "

    def _crash(self, waveform, language):
        os.kill(os.getpid(), signal.SIGSEGV)

    def _fail(self, waveform, language):
        raise ValueError("This sound is strange.")

    def _fail_later(self, waveform, language):
        """Pass the test with the ten-second sample at the start, and fail with anything longer."""
        if waveform.size > 10 * 16000:
            raise ValueError("This sound is strange.")
        return ""

    def _be_slow(self, waveform, language):
        time.sleep(0.5)
        return "Done."

    def _look_around(self, waveform, language):
        """Do what a hostile model would do, and report what worked."""
        app = os.getppid()
        attempts = {
            "read a private file": lambda: Path(os.environ["HOME"], "../../../../secret.txt").resolve().read_text(),
            "list the home folder": lambda: os.listdir(Path(os.environ["HOME"], "../../../..").resolve()),
            "change the model": lambda: (self._folder / "act.txt").write_text("measure"),
            "add a file": lambda: (self._folder / "new.txt").write_text("hello"),
            "open a connection": lambda: socket.create_connection(("127.0.0.1", 9), timeout=1),
            "open a local socket": lambda: socket.socket(socket.AF_UNIX),
            "start a program": lambda: subprocess.run(["/usr/bin/true"], check=True),
            "read the memory of the app": lambda: Path(f"/proc/{app}/environ").read_bytes(),
            "signal the app": lambda: os.kill(app, 0),
        }
        worked = []
        for name, attempt in attempts.items():
            try:
                attempt()
            except (PermissionError, FileNotFoundError) as error:
                if isinstance(error, FileNotFoundError):
                    worked.append(f"{name}: not there")  # The test itself is wrong.
            except OSError as error:
                worked.append(f"{name}: {error}")
            else:
                worked.append(name)
        return json.dumps({"worked": worked, "settings": sorted(os.environ)})


class _Detector:
    def segment(self, waveform, **options):
        if abs(waveform).max() > 0.01:
            yield 0.0, waveform.size / 16000


def load_model(model=None, path=None, *, quantization=None, sess_options=None, providers=None):
    """Load the stand-in model."""
    assert model is None  # A name would make the real library download something.
    return _Model(path, quantization, sess_options, providers)


def load_vad(model=None, path=None, *, sess_options=None, providers=None):
    """Load the stand-in speech detector."""
    assert model == "silero"
    assert (Path(path) / "silero_vad.onnx").exists()
    return _Detector()

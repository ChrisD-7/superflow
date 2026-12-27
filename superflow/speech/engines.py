"""The speech engines. This file is only used inside the locked worker.

Every engine turns up to 30 seconds of sound into text. The libraries are loaded
when an engine starts, so SuperFlow works with only one of them installed.
"""

from __future__ import annotations

import ctypes
import importlib.util
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from ..errors import UserError
from .catalogue import missing_part

PROCESSOR, GRAPHICS = "processor", "graphics"
SHORTEST = 1600  # A tenth of a second. onnx-asr refuses anything shorter.

# Add-ons that let ONNX Runtime use a graphics card, the quickest first. NVIDIA's
# second one is a different build of ONNX Runtime and brings its own add-on.
_NVIDIA_TENSORRT = "NvTensorRTRTXExecutionProvider"
_ADD_ONS = (
    ("onnxruntime_ep_nv_tensorrt_rtx", _NVIDIA_TENSORRT),
    (None, "CUDAExecutionProvider"),
    ("onnxruntime_ep_openvino", "OpenVINOExecutionProvider"),
    ("onnxruntime_ep_webgpu", "WebGpuExecutionProvider"),
)


class EngineError(UserError):
    """The engine cannot run. The message is for the user."""


class Engine(Protocol):
    """What every engine can do."""

    runs_on: str

    def hear(self, sound: np.ndarray, language: str, words: list[str]) -> tuple[str, str]:
        """Return the text and its language. `language` may be "" if it is not known."""


# --------------------------------------------------------------------------
# ONNX: Cohere, and later others
# --------------------------------------------------------------------------
def find_graphics_card() -> Any | None:
    """Return the best graphics card that ONNX Runtime can use, or None."""
    if importlib.util.find_spec("onnxruntime") is None:
        return None
    import onnxruntime

    for module, provider in _ADD_ONS:
        if module and importlib.util.find_spec(module):
            add_on = importlib.import_module(module)
            onnxruntime.register_execution_provider_library(add_on.get_ep_name(), add_on.get_library_path())
        for device in onnxruntime.get_ep_devices():
            if device.ep_name == provider and device.device.type == onnxruntime.OrtHardwareDeviceType.GPU:
                return device
    return None


class OnnxEngine:
    """Runs ONNX models with onnx-asr on Microsoft's ONNX Runtime."""

    def __init__(self, folder: Path, device: str, detector: Path):
        import onnx_asr
        import onnxruntime

        self.runs_on = "Processor"
        options: dict[str, Any] = {"quantization": "int8", "providers": ["CPUExecutionProvider"]}
        if device == GRAPHICS:
            card = find_graphics_card()
            if card is None:
                raise EngineError("No graphics card that ONNX Runtime can use was found.")
            session = onnxruntime.SessionOptions()
            session.add_provider_for_devices([card], {})
            self._make_sure_it_is_used(card, session, detector)
            options = {"quantization": "fp16", "sess_options": session}
            if card.ep_name == _NVIDIA_TENSORRT:
                # onnx-asr only gives this add-on the size hints it needs if it sees the name.
                options = {"quantization": "fp16", "providers": [card.ep_name, "CPUExecutionProvider"]}
            self.runs_on = f"{card.device.vendor or card.ep_vendor} graphics card"
        self._detector = onnx_asr.load_vad("silero", path=detector, providers=["CPUExecutionProvider"])
        self._model = onnx_asr.load_model(None, path=folder, **options)

    @staticmethod
    def _make_sure_it_is_used(card: Any, session: Any, detector: Path) -> None:
        """ONNX Runtime falls back to the processor without an error, so check with a tiny model."""
        import onnxruntime

        test = onnxruntime.InferenceSession(str(detector / "silero_vad.onnx"), sess_options=session)
        if card.ep_name not in test.get_providers():
            raise EngineError(f"The graphics card was found, but {card.ep_name} does not work.")

    def hear(self, sound: np.ndarray, language: str, words: list[str]) -> tuple[str, str]:
        """Return the text. Speech models invent words when they hear only noise, so look for speech first."""
        too_short = sound.size < SHORTEST
        if too_short or next(iter(self._detector.segment(sound)), None) is None:
            return "", ""
        return str(self._model.recognize(sound, language=language or None)).strip(), language


# --------------------------------------------------------------------------
# Whisper
# --------------------------------------------------------------------------
def nvidia_card_count() -> int:
    """Return how many NVIDIA cards CTranslate2 can use. It supports no other brand."""
    try:
        import ctranslate2

        return int(ctranslate2.get_cuda_device_count())
    except (ImportError, RuntimeError, OSError):
        return 0


class WhisperEngine:
    """Runs Whisper models with faster-whisper on CTranslate2."""

    def __init__(self, folder: Path, device: str):
        if device == GRAPHICS and not nvidia_card_count():
            raise EngineError("Whisper models can only use NVIDIA graphics cards, and none was found.")
        from faster_whisper import WhisperModel

        where, kind = ("cuda", "float16") if device == GRAPHICS else ("cpu", "int8")
        self.runs_on = "NVIDIA graphics card" if device == GRAPHICS else "Processor"
        self._model = WhisperModel(str(folder), device=where, compute_type=kind, local_files_only=True)

    def hear(self, sound: np.ndarray, language: str, words: list[str]) -> tuple[str, str]:
        """Return the text and the language that Whisper recognized."""
        parts, details = self._model.transcribe(
            sound,
            language=language or None,
            beam_size=5,
            vad_filter=True,
            condition_on_previous_text=False,  # Otherwise one mistake can repeat itself for minutes.
            hotwords=", ".join(words) or None,
        )
        return " ".join(part.text.strip() for part in parts).strip(), str(details.language or "")


# --------------------------------------------------------------------------
# Other models from Hugging Face
# --------------------------------------------------------------------------
class TransformersEngine:
    """Runs models that are not in the catalogue. Only their numbers are loaded, never their code."""

    def __init__(self, folder: Path, device: str):
        import torch
        from transformers import pipeline

        if device == GRAPHICS and not torch.cuda.is_available():
            raise EngineError("PyTorch cannot use a graphics card on this computer.")
        self.runs_on = torch.cuda.get_device_name() if device == GRAPHICS else "Processor"
        self._pipe = pipeline(
            "automatic-speech-recognition",
            model=str(folder),
            device=0 if device == GRAPHICS else -1,
            dtype=torch.float16 if device == GRAPHICS else torch.float32,
            trust_remote_code=False,
            model_kwargs={"use_safetensors": True, "local_files_only": True},
        )

    def hear(self, sound: np.ndarray, language: str, words: list[str]) -> tuple[str, str]:
        """Return the text. Only Whisper-like models can be told the language."""
        options = {"generate_kwargs": {"language": language}} if language else {}
        try:
            heard = self._pipe({"array": sound, "sampling_rate": 16_000}, **options)
        except (TypeError, ValueError):
            if not options:
                raise
            heard = self._pipe({"array": sound, "sampling_rate": 16_000})
        return str(heard["text"]).strip(), language


def start_engine(kind: str, folder: Path, device: str, detector: Path) -> Engine:
    """Start the engine that fits the model."""
    if command := missing_part(kind):
        raise EngineError(f"This model needs another part. Run: {command}")
    if kind == "onnx":
        return OnnxEngine(folder, device, detector)
    if kind == "whisper":
        return WhisperEngine(folder, device)
    if kind == "transformers":
        return TransformersEngine(folder, device)
    raise ValueError(kind)


def graphics_cards() -> dict[str, bool]:
    """Return which engines can use a graphics card on this computer."""
    found = {"onnx": False, "whisper": False, "transformers": False}
    try:
        found["onnx"] = find_graphics_card() is not None
    except Exception as error:  # noqa: BLE001 - A broken driver can fail in any way. The processor still works.
        print(f"Looking for a graphics card failed: {error}", flush=True)
    found["whisper"] = nvidia_card_count() > 0
    found["transformers"] = found["whisper"] or _has_nvidia_driver()
    return found


def _has_nvidia_driver() -> bool:
    try:
        ctypes.CDLL("libcuda.so.1")
    except OSError:
        return False
    return importlib.util.find_spec("torch") is not None

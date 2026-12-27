"""The models that SuperFlow offers.

Each one names an exact version, and the size and fingerprint of every file. So
nobody can swap a model later, and a broken download is always noticed. To change
the list, see tools/refresh_catalogue.py.
"""

from __future__ import annotations

import importlib.util
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_MODEL = "cohere-transcribe-2-nano"

LANGUAGES = {
    "ar": "Arabic",
    "zh": "Chinese",
    "cs": "Czech",
    "da": "Danish",
    "nl": "Dutch",
    "en": "English",
    "fi": "Finnish",
    "fr": "French",
    "de": "German",
    "el": "Greek",
    "hu": "Hungarian",
    "it": "Italian",
    "ja": "Japanese",
    "ko": "Korean",
    "no": "Norwegian",
    "pl": "Polish",
    "pt": "Portuguese",
    "ro": "Romanian",
    "ru": "Russian",
    "es": "Spanish",
    "sv": "Swedish",
    "tr": "Turkish",
    "uk": "Ukrainian",
    "vi": "Vietnamese",
}


# For each engine: the Python library it needs, and what installs it.
_LIBRARIES = {
    "onnx": ("onnx_asr", "superflow add onnx"),
    "whisper": ("faster_whisper", "superflow add whisper"),
    "transformers": ("transformers", "superflow add transformers"),
}


def has_library(name: str) -> bool:
    """Return whether a Python library is installed, without loading it."""
    return importlib.util.find_spec(name) is not None


def missing_part(engine: str) -> str:
    """Return the command that installs what an engine needs, or "" if everything is there."""
    library, command = _LIBRARIES[engine]
    return "" if has_library(library) else command


@dataclass(frozen=True)
class File:
    """One file of a model."""

    name: str
    size: int
    fingerprint: str  # "sha256:..." or "git:...", as Hugging Face publishes them.
    device: str = ""  # "processor" or "graphics" if only one of them needs this file.


@dataclass(frozen=True)
class Model:
    """One speech model."""

    id: str
    name: str
    engine: str  # "onnx", "whisper" or "transformers".
    repo: str
    revision: str
    files: tuple[File, ...]
    about: str = ""
    license: str = ""
    credit: str = ""
    languages: tuple[str, ...] = ()  # Empty if nobody has checked.
    word_errors: float | None = None  # Percent, from the Open ASR Leaderboard. Lower is better.
    speed: float | None = None  # Times faster than speech, on a 2020 laptop without its graphics card.
    listed: bool = field(default=True, compare=False)

    def files_for(self, graphics: bool) -> list[File]:
        """Return the files that this computer needs.

        A computer with a graphics card also gets the files for the processor.
        They are the safety net for the day when a driver update breaks the card.
        """
        return [file for file in self.files if graphics or file.device != "graphics"]


def make_model(entry: dict[str, Any], listed: bool = True) -> Model:
    """Turn an entry of the catalogue file into a model."""
    details = {name: value for name, value in entry.items() if name not in ("files", "languages")}
    languages = tuple(LANGUAGES) if entry["languages"] == "whisper" else tuple(entry["languages"])
    files = tuple(File(file["name"], file["size"], file["fingerprint"], file.get("for", "")) for file in entry["files"])
    return Model(**details, languages=languages, files=files, listed=listed)


_CONTENT = json.loads(Path(__file__).with_name("catalogue.json").read_text(encoding="utf-8"))
MODELS = {entry["id"]: make_model(entry) for entry in _CONTENT["models"]}
SPEECH_DETECTOR = make_model(_CONTENT["speech_detector"])

"""Downloading, checking and deleting speech models.

A file only gets its real name after its size and fingerprint are right. So if a
file is there, it is complete, and it is the one that SuperFlow asked for.
"""

from __future__ import annotations

import errno
import hashlib
import http.client
import json
import logging
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ..errors import UserError
from ..paths import data_dir, locked, private_folder, write_private
from .catalogue import MODELS, SPEECH_DETECTOR, File, Model, make_model

log = logging.getLogger(__name__)

HOST = "https://huggingface.co"
TRIES = 5
SPARE_DISK = 500_000_000  # Bytes that must stay free, because a full disk breaks other programs.
_REPO = re.compile(r"[A-Za-z0-9][\w.-]*/[A-Za-z0-9][\w.-]*", re.ASCII)

# The only kinds of files that are taken from repositories nobody has checked. They hold
# numbers and text. Formats that can carry a program, such as pickle, are never used.
_WHISPER_FILES = (
    "config.json",
    "model.bin",
    "preprocessor_config.json",
    "tokenizer.json",
    "vocabulary.json",
    "vocabulary.txt",
)
_SAFE_ENDINGS = (".safetensors", ".json", ".txt", ".model")


class StoreError(UserError):
    """A model could not be downloaded or found. The message is for the user."""


class Cancelled(Exception):
    """The user stopped a download."""


# --------------------------------------------------------------------------
# What is on this computer
# --------------------------------------------------------------------------
def folder(model: Model) -> Path:
    """Return where the files of a model are kept."""
    return data_dir() / "models" / model.id.replace("/", "--")


def is_installed(model: Model, graphics: bool = False) -> bool:
    """Return whether all files that this computer needs are here."""
    parts = _parts(model, graphics)
    return all(_has(folder(part) / file.name, file) for part, file in parts)


def _parts(model: Model, graphics: bool) -> list[tuple[Model, File]]:
    needed = [SPEECH_DETECTOR, model] if model.engine == "onnx" else [model]
    return [(part, file) for part in needed for file in part.files_for(graphics)]


def _has(path: Path, file: File) -> bool:
    try:
        return path.stat().st_size == file.size
    except FileNotFoundError:
        return False


def find(model_id: str) -> Model:
    """Return a model from the catalogue, or one the user has added."""
    if model_id in MODELS:
        return MODELS[model_id]
    if _REPO.fullmatch(model_id):
        note = data_dir() / "models" / model_id.replace("/", "--") / "model.json"
        if note.exists():
            return make_model(json.loads(note.read_text(encoding="utf-8")), listed=False)
    raise StoreError(f"There is no model called {model_id} on this computer.")


def all_models() -> list[Model]:
    """Return the catalogue, followed by the models the user has added."""
    found = list(MODELS.values())
    for note in sorted((data_dir() / "models").glob("*--*/model.json")):
        try:
            found.append(make_model(json.loads(note.read_text(encoding="utf-8")), listed=False))
        except (ValueError, KeyError, TypeError):
            log.warning("Cannot read %s", note)
    return found


def used_space(model: Model) -> int:
    """Return how many bytes a model takes on the disk, unfinished downloads included."""
    return sum(path.stat().st_size for path in folder(model).glob("*") if path.is_file())


def delete(model: Model) -> None:
    """Remove a model from this computer."""
    if folder(model).exists():
        shutil.rmtree(folder(model))


# --------------------------------------------------------------------------
# Downloading
# --------------------------------------------------------------------------
def fetch(
    model: Model,
    graphics: bool = False,
    progress: Callable[[int, int], None] = lambda done, total: None,
    cancelled: Callable[[], bool] = lambda: False,
) -> None:
    """Download what is missing. An interrupted download continues where it stopped."""
    parts = _parts(model, graphics)
    total = sum(file.size for _, file in parts)
    missing = [(part, file) for part, file in parts if not _has(folder(part) / file.name, file)]
    finished = total - sum(file.size for _, file in missing)
    private_folder(data_dir() / "models")

    still_to_come = sum(file.size - _size(_unfinished(part, file)) for part, file in missing)
    if shutil.disk_usage(data_dir()).free < still_to_come + SPARE_DISK:
        raise StoreError(f"The disk is too full. {model.name} needs {still_to_come / 1e9:.1f} GB more.")

    if not model.listed:
        note = asdict(model) | {"files": [_note(file) for file in model.files]}
        note.pop("listed")
        private_folder(folder(model))
        write_private(folder(model) / "model.json", json.dumps(note, indent=2) + "\n")

    for part, file in missing:
        target = folder(part) / file.name
        with locked(target):
            if not _has(target, file) and not _take_from_hugging_face_cache(part, file, target):

                def report(size: int, before: int = finished) -> None:
                    progress(before + size, total)

                _download(part, file, _unfinished(part, file), report, cancelled)
                _accept(_unfinished(part, file), file, target)
        finished += file.size
        progress(finished, total)


def adopt(model: Model, graphics: bool = False) -> bool:
    """Take over a model that an older version of SuperFlow has downloaded. Uses no internet."""
    missing = [(part, file) for part, file in _parts(model, graphics) if not _has(folder(part) / file.name, file)]
    for part, file in missing:
        target = folder(part) / file.name
        with locked(target):
            if not _has(target, file) and not _take_from_hugging_face_cache(part, file, target):
                return False
    return True


def _note(file: File) -> dict[str, Any]:
    return {"name": file.name, "size": file.size, "fingerprint": file.fingerprint, "for": file.device}


def _unfinished(model: Model, file: File) -> Path:
    # The fingerprint is in the name, so parts of two versions can never be mixed.
    return folder(model) / f"{file.name}.{file.fingerprint[-12:]}.part"


def _size(path: Path) -> int:
    return path.stat().st_size if path.exists() else 0


def _download(
    model: Model, file: File, part: Path, progress: Callable[[int], None], cancelled: Callable[[], bool]
) -> None:
    address = f"{HOST}/{model.repo}/resolve/{model.revision}/{urllib.parse.quote(file.name)}"
    problem: Exception | None = None
    for attempt in range(TRIES):
        if attempt:
            time.sleep(2 ** (attempt - 1))
        have = _size(part)
        if have >= file.size:
            return
        request = urllib.request.Request(address, headers={"User-Agent": "SuperFlow"})
        if have:
            request.add_header("Range", f"bytes={have}-")
        try:
            with urllib.request.urlopen(request, timeout=30) as answer:
                if urllib.parse.urlsplit(answer.url).scheme != urllib.parse.urlsplit(HOST).scheme:
                    raise StoreError("The download was sent to an address without encryption, so it was stopped.")
                if answer.status != http.HTTPStatus.PARTIAL_CONTENT:
                    have = 0  # The server starts from the beginning.
                with part.open("r+b" if have else "wb") as output:
                    output.seek(have)
                    while have < file.size and (block := answer.read(1 << 20)):
                        if cancelled():
                            raise Cancelled
                        output.write(block[: file.size - have])
                        have = output.tell()
                        progress(have)
            if have >= file.size:
                return
            problem = ConnectionError("the connection ended early")
        except urllib.error.HTTPError as error:
            if error.code < 500 and error.code != http.HTTPStatus.TOO_MANY_REQUESTS:
                raise StoreError(f"Hugging Face does not offer this file any more ({error.code}).") from None
            problem = error
        except (OSError, http.client.HTTPException) as error:
            if getattr(error, "errno", None) in (errno.ENOSPC, errno.EDQUOT):
                raise StoreError("The disk is full.") from None
            problem = error
        log.warning("Download of %s stopped: %s", file.name, problem)
    raise StoreError("The internet connection does not work. Try again later, and the download will continue.")


def _accept(part: Path, file: File, target: Path) -> None:
    """Give a finished download its real name, but only if it is the right file."""
    if _fingerprint(part, file) != file.fingerprint:
        part.unlink()
        raise StoreError(f"{file.name} is not the file that SuperFlow expected, so it was deleted. Please try again.")
    part.replace(target)


def _fingerprint(path: Path, file: File) -> str:
    kind = file.fingerprint.partition(":")[0]
    with path.open("rb") as content:
        if kind == "sha256":
            return f"sha256:{hashlib.file_digest(content, 'sha256').hexdigest()}"
        # Git adds the size in front. SHA-1 is only used for small text files, for which nothing better is published.
        digest = hashlib.sha1(f"blob {path.stat().st_size}\0".encode(), usedforsecurity=False)
        digest.update(content.read())
        return f"git:{digest.hexdigest()}"


def _take_from_hugging_face_cache(model: Model, file: File, target: Path) -> bool:
    """Use a file that an older version of SuperFlow, or another program, has already downloaded.

    The file is shared and not copied, so it takes no extra space, and each side
    can delete its own without harming the other.
    """
    home = os.environ.get("HF_HOME") or os.environ.get("XDG_CACHE_HOME", "~/.cache") + "/huggingface"
    cache = Path(os.environ.get("HF_HUB_CACHE") or f"{home}/hub").expanduser()
    source = cache / f"models--{model.repo.replace('/', '--')}" / "blobs" / file.fingerprint.partition(":")[2]
    if not _has(source, file) or _fingerprint(source, file) != file.fingerprint:
        return False
    target.unlink(missing_ok=True)
    try:
        os.link(source, target)
    except OSError:  # The cache is on another disk.
        part = _unfinished(model, file)
        shutil.copyfile(source, part)
        part.replace(target)
    log.info("Reused %s from the Hugging Face cache", file.name)
    return True


@dataclass
class Download:
    """How far a download is."""

    state: str = "downloading"  # Then "done", "failed" or "cancelled".
    done: int = 0
    total: int = 0
    error: str = ""
    stop: bool = False


class Downloads:
    """Downloads that run in the background."""

    def __init__(self, changed: Callable[[str], None] = lambda state: None):
        self._changed = changed  # Called with the state, after every half percent and at the end.
        self._running: dict[str, Download] = {}
        self._guard = threading.Lock()

    def start(self, model: Model, graphics: bool) -> None:
        """Download a model, unless that is already happening."""
        with self._guard:
            current = self._running.get(model.id)
            if current and current.state == "downloading":
                return
            download = self._running[model.id] = Download()
        threading.Thread(target=self._run, args=(model, graphics, download), daemon=True, name="download").start()

    def cancel(self, model_id: str) -> None:
        """Stop a download. What is already here is kept, so it can continue later."""
        if download := self._running.get(model_id):
            download.stop = True

    def status(self, model_id: str) -> dict[str, Any] | None:
        """Return how far a download is, or None if there was none."""
        download = self._running.get(model_id)
        return asdict(download) if download else None

    def forget(self, model_id: str) -> None:
        """Forget a finished download, because its model was deleted."""
        with self._guard:
            self._running.pop(model_id, None)

    def _run(self, model: Model, graphics: bool, download: Download) -> None:
        def progress(done: int, total: int) -> None:
            before = download.done
            download.done, download.total = done, total
            if done * 200 // max(total, 1) != before * 200 // max(total, 1):  # Half percent steps are enough.
                self._changed(download.state)

        try:
            fetch(model, graphics, progress, lambda: download.stop)
            download.state = "done"
        except Cancelled:
            download.state = "cancelled"
        except StoreError as error:
            download.state, download.error = "failed", str(error)
        except Exception as error:
            log.exception("Download of %s failed", model.id)
            download.state, download.error = "failed", f"The download failed: {error}"
        self._changed(download.state)


# --------------------------------------------------------------------------
# Models that are not in the catalogue
# --------------------------------------------------------------------------
def _ask_hugging_face(path: str) -> Any:
    request = urllib.request.Request(f"{HOST}/api/{path}", headers={"User-Agent": "SuperFlow"})
    try:
        with urllib.request.urlopen(request, timeout=15) as answer:
            return json.load(answer)
    except urllib.error.HTTPError as error:
        if error.code in (401, 403, 404):
            raise StoreError("Hugging Face has no public model with this name.") from None
        raise StoreError(f"Hugging Face does not answer ({error.code}).") from None
    except (OSError, ValueError):
        raise StoreError("Hugging Face does not answer. Check the internet connection.") from None


def search(words: str) -> list[dict[str, Any]]:
    """Search Hugging Face for speech models, the most used first."""
    query = {"pipeline_tag": "automatic-speech-recognition", "sort": "downloads", "limit": 12, "search": words.strip()}
    found = _ask_hugging_face("models?" + urllib.parse.urlencode(query))
    return [
        {"id": item["id"], "downloads": int(item.get("downloads") or 0), "likes": int(item.get("likes") or 0)}
        for item in found
        if _REPO.fullmatch(str(item.get("id")))
    ]


def look_up(repo: str) -> Model:
    """Describe a model that nobody has checked, and refuse it if it needs unsafe files."""
    if not _REPO.fullmatch(repo):
        raise StoreError("Write the name as on Hugging Face, for example openai/whisper-small.")
    found = _ask_hugging_face(f"models/{repo}?blobs=true")
    # Files in folders are left out. Neither engine needs them.
    names = {item["rfilename"] for item in found["siblings"] if "/" not in item["rfilename"]}
    if "model.bin" in names and names & {"vocabulary.json", "vocabulary.txt"}:
        engine, wanted = "whisper", {name for name in names if name in _WHISPER_FILES}
    elif any(name.endswith(".safetensors") for name in names):
        engine, wanted = "transformers", {name for name in names if name.endswith(_SAFE_ENDINGS)}
    else:
        raise StoreError("This model has no files in a safe format, so SuperFlow does not use it.")

    files = []
    for item in found["siblings"]:
        if item["rfilename"] in wanted:
            large = item.get("lfs")
            fingerprint = f"sha256:{large['sha256']}" if large else f"git:{item['blobId']}"
            files.append({"name": item["rfilename"], "size": item["size"], "fingerprint": fingerprint})
    details = found.get("cardData") or {}
    entry = {
        "id": repo,
        "name": repo.partition("/")[2],
        "engine": engine,
        "repo": repo,
        "revision": found["sha"],
        "files": files,
        "about": "Added by you. SuperFlow has not checked it.",
        "license": str(details.get("license") or "unknown"),
        "credit": f"Published by {repo.partition('/')[0]}.",
        "languages": [],
    }
    return make_model(entry, listed=False)

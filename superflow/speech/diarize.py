"""Local multi-speaker diarization using sherpa-onnx on CPU (no PyTorch required).

Uses pyannote-segmentation-3.0 (INT8) plus 3D-Speaker ERes2Net embeddings (~46 MB total),
downloaded on demand into SuperFlow's private data directory.
"""

from __future__ import annotations

import logging
import os
import tarfile
import tempfile
import urllib.request
from pathlib import Path

import numpy as np

from ..audio import RATE
from ..paths import data_dir, private_folder

log = logging.getLogger(__name__)

SEGMENTATION_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    "speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2"
)
EMBEDDING_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    "speaker-recongition-models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
)
SEGMENTATION_FILE = "segmentation.int8.onnx"
EMBEDDING_FILE = "embedding.onnx"


def diarizer_dir() -> Path:
    """Return the private folder holding the ONNX diarization models."""
    return private_folder(data_dir() / "diarizer")


def is_available() -> bool:
    """Return True when sherpa-onnx is installed in this environment."""
    try:
        import sherpa_onnx  # noqa: F401
    except ImportError:
        return False
    return True


def _download_atomic(url: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".dl-")
    tmp = Path(tmp_name)
    try:
        os.chmod(tmp, 0o600)
        with urllib.request.urlopen(url, timeout=120) as response, os.fdopen(fd, "wb") as out:
            while chunk := response.read(1024 * 256):
                out.write(chunk)
        os.replace(tmp, target)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _extract_segmentation(archive: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:bz2") as tar:
        member = next(
            (m for m in tar.getmembers() if m.isfile() and Path(m.name).name == "model.int8.onnx"),
            None,
        )
        if member is None:
            raise RuntimeError("model.int8.onnx not found in segmentation archive")
        source = tar.extractfile(member)
        if source is None:
            raise RuntimeError("Could not read model.int8.onnx from archive")
        fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".seg-")
        tmp = Path(tmp_name)
        try:
            os.chmod(tmp, 0o600)
            with source, os.fdopen(fd, "wb") as out:
                while chunk := source.read(1024 * 256):
                    out.write(chunk)
            os.replace(tmp, target)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise


def ensure_models() -> tuple[Path, Path]:
    """Ensure both ONNX diarization model files are present locally."""
    folder = diarizer_dir()
    seg_path = folder / SEGMENTATION_FILE
    emb_path = folder / EMBEDDING_FILE
    if not seg_path.is_file():
        log.info("Downloading speaker segmentation model...")
        archive = folder / ".segmentation.tar.bz2"
        try:
            _download_atomic(SEGMENTATION_URL, archive)
            _extract_segmentation(archive, seg_path)
        finally:
            archive.unlink(missing_ok=True)
    if not emb_path.is_file():
        log.info("Downloading speaker embedding model...")
        _download_atomic(EMBEDDING_URL, emb_path)
    return seg_path, emb_path


def merge_turns(
    segments: list[tuple[float, float, int]], max_gap: float = 0.6
) -> list[tuple[float, float, str]]:
    """Merge adjacent same-speaker turns and map IDs to 'Speaker 1', 'Speaker 2', ..."""
    ordered = sorted(
        ((float(s), float(e), int(spk)) for s, e, spk in segments if e > s),
        key=lambda item: (item[0], item[1]),
    )
    if not ordered:
        return []
    merged: list[list[float | int]] = [[ordered[0][0], ordered[0][1], ordered[0][2]]]
    for start, end, speaker in ordered[1:]:
        prev = merged[-1]
        if speaker == prev[2] and start - float(prev[1]) <= max_gap:
            prev[1] = max(float(prev[1]), end)
        else:
            merged.append([start, end, speaker])
    labels: dict[int, str] = {}
    turns: list[tuple[float, float, str]] = []
    for start, end, speaker in merged:
        spk_id = int(speaker)
        if spk_id not in labels:
            labels[spk_id] = f"Speaker {len(labels) + 1}"
        turns.append((float(start), float(end), labels[spk_id]))
    return turns


def diarize(
    samples: np.ndarray, sample_rate: int = RATE, threshold: float = 0.5
) -> list[tuple[float, float, str]]:
    """Split 16-bit mono audio into chronological (start_s, end_s, speaker_label) turns."""
    import sherpa_onnx

    seg_path, emb_path = ensure_models()
    config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(seg_path)),
            num_threads=max(1, min(4, os.cpu_count() or 1)),
        ),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(emb_path),
            num_threads=max(1, min(4, os.cpu_count() or 1)),
        ),
        clustering=sherpa_onnx.FastClusteringConfig(num_clusters=-1, threshold=threshold),
        min_duration_on=0.3,
        min_duration_off=0.5,
    )
    if not config.validate():
        raise RuntimeError("Invalid speaker diarization configuration.")
    diarizer = sherpa_onnx.OfflineSpeakerDiarization(config)
    audio = np.asarray(samples, dtype=np.float32) / 32768.0
    if sample_rate != diarizer.sample_rate:
        raise RuntimeError(f"Expected {diarizer.sample_rate} Hz audio, got {sample_rate} Hz.")
    raw = [(seg.start, seg.end, seg.speaker) for seg in diarizer.process(audio).sort_by_start_time()]
    return merge_turns(raw)

"""Tests for mic unplug/replug recovery helpers in audio.py."""

from __future__ import annotations

import struct
import wave
from pathlib import Path

from superflow.audio import RATE, append_wav, choose_mic_return


def _write_wav(path: Path, pcm: bytes) -> None:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(RATE)
        wf.writeframes(pcm)


def _write_wav_with_junk_chunk(path: Path, pcm: bytes) -> None:
    fmt = struct.pack("<HHIIHH", 1, 1, RATE, RATE * 2, 2, 16)
    junk = b"JUNK" + struct.pack("<I", 8) + b"\x00" * 8
    body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt + junk + b"data" + struct.pack("<I", len(pcm)) + pcm
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)


def test_choose_mic_return() -> None:
    assert choose_mic_return("", "usb-mic", {"built-in", "usb-mic"}) == "usb-mic"
    assert choose_mic_return("", "usb-mic", {"built-in"}) is None
    assert choose_mic_return("headset", "usb-mic", {"headset", "usb-mic"}) is None
    assert choose_mic_return("", "", {"built-in"}) is None


def test_append_wav_merges_pcm_and_updates_header(tmp_path: Path) -> None:
    dest = tmp_path / "meeting.wav"
    part = tmp_path / "part1.wav"
    _write_wav(dest, b"\x01\x00" * 100)
    _write_wav(part, b"\x02\x00" * 50)

    append_wav(dest, part)
    assert not part.exists()
    with wave.open(str(dest), "rb") as wf:
        assert wf.getnframes() == 150
        data = wf.readframes(150)
        assert data[:200] == b"\x01\x00" * 100
        assert data[200:] == b"\x02\x00" * 50


def test_append_wav_supports_non_canonical_headers_and_gap_silence(tmp_path: Path) -> None:
    dest = tmp_path / "meeting.wav"
    part = tmp_path / "part1.wav"
    _write_wav_with_junk_chunk(dest, b"\x01\x00" * 100)
    _write_wav_with_junk_chunk(part, b"\x02\x00" * 50)

    append_wav(dest, part, gap_seconds=0.01)  # 160 silence frames at 16 kHz
    assert not part.exists()
    with wave.open(str(dest), "rb") as wf:
        assert wf.getnframes() == 100 + 160 + 50
        data = wf.readframes(310)
        assert data[:200] == b"\x01\x00" * 100
        assert data[200:520] == b"\x00\x00" * 160
        assert data[520:] == b"\x02\x00" * 50

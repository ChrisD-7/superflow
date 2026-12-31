"""Tests for acoustic echo-leak detection and transcript deduplication."""

from __future__ import annotations

import numpy as np

from superflow import echo

RATE = 16_000


def _speech_like(seconds: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    out = np.zeros(n, dtype=np.float32)
    pos = int(rng.uniform(0.05, 0.25) * RATE)
    # Random aperiodic word-length bursts separated by uneven pauses.
    while pos < n:
        burst = int(rng.uniform(0.18, 0.65) * RATE)
        amp = float(rng.uniform(0.15, 0.45))
        end = min(n, pos + burst)
        out[pos:end] = rng.normal(0.0, amp, end - pos).astype(np.float32)
        pos = end + int(rng.uniform(0.08, 0.55) * RATE)
    return np.clip(out, -1.0, 1.0)


def test_headphones_no_echo_keeps_all_lines() -> None:
    them = _speech_like(12.0, seed=1)
    me = _speech_like(12.0, seed=99)
    report = echo.detect_echo(me, them, rate=RATE)
    assert report.has_echo is False

    pieces = [
        (1.0, "Other", "We should ship the new build on Friday morning."),
        (1.2, "You", "We should ship the new build on Friday morning."),
    ]
    assert echo.drop_echo_pieces(pieces, report) == pieces


def test_speaker_bleed_short_lag_drops_duplicates_and_keeps_acks() -> None:
    them = _speech_like(12.0, seed=2)
    lag = int(0.12 * RATE)  # 120 ms room speaker-to-mic delay
    me = np.zeros_like(them)
    me[lag:] = them[:-lag] * 0.35

    report = echo.detect_echo(me, them, rate=RATE)
    assert report.has_echo is True
    assert 90 <= report.offset_ms <= 150

    pieces = [
        (2.0, "Other", "Let's finalize the release checklist before Friday afternoon."),
        (2.1, "You", "Let's finalize the release checklist before Friday afternoon."),
        (3.0, "You", "Yeah, okay."),
        (5.0, "You", "I will also update the Linux install script tonight."),
    ]
    kept = echo.drop_echo_pieces(pieces, report)
    texts = [(spk, txt) for _, spk, txt in kept]
    assert ("Other", "Let's finalize the release checklist before Friday afternoon.") in texts
    assert ("You", "Let's finalize the release checklist before Friday afternoon.") not in texts
    assert ("You", "Yeah, okay.") in texts
    assert ("You", "I will also update the Linux install script tonight.") in texts


def test_bluetooth_far_lag_detected() -> None:
    them = _speech_like(24.0, seed=7)
    lag = int(0.8 * RATE)  # 800 ms Bluetooth / pipeline offset
    me = np.zeros_like(them)
    me[lag:] = them[:-lag] * 0.3

    report = echo.detect_echo(me, them, rate=RATE)
    assert report.has_echo is True
    assert 750 <= report.offset_ms <= 850


def test_long_headphone_call_does_not_false_positive() -> None:
    them = _speech_like(60.0, seed=11)
    me = _speech_like(60.0, seed=29)
    report = echo.detect_echo(me, them, rate=RATE)
    assert report.has_echo is False


def test_drop_echo_respects_correlated_windows_end_times_and_cjk() -> None:
    # Windows 1 (2..4 s) and 3 (6..8 s) are correlated; window 5 (10..12 s) is not.
    report = echo.EchoReport(has_echo=True, offset_ms=100.0, correlated_windows=frozenset({1, 3}))
    pieces = [
        # Long multi-second utterance starting at 2.0 s, echo lands at 3.8 s (within estimated end_ts).
        (
            2.0,
            "Other",
            "We need to finalize the entire deployment checklist before Friday afternoon release.",
        ),
        (
            3.8,
            "You",
            "We need to finalize the entire deployment checklist before Friday afternoon release.",
        ),
        # CJK echo inside correlated window 3 (split into character tokens).
        (6.5, "Other", "明日のリリース準備を確認しましょう"),
        (6.6, "You", "明日のリリース準備を確認しましょう"),
        # Same text repeated in an uncorrelated window (10.0 s) must be kept.
        (
            10.0,
            "Other",
            "Please confirm the release checklist is ready for Friday.",
        ),
        (
            10.2,
            "You",
            "Please confirm the release checklist is ready for Friday.",
        ),
    ]
    kept = echo.drop_echo_pieces(pieces, report)
    texts = [(spk, txt) for _, spk, txt in kept]
    assert ("You", "We need to finalize the entire deployment checklist before Friday afternoon release.") not in texts
    assert ("You", "Please confirm the release checklist is ready for Friday.") in texts
    assert ("You", "明日のリリース準備を確認しましょう") not in texts
    assert ("Other", "明日のリリース準備を確認しましょう") in texts

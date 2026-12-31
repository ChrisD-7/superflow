"""Tests for AT-SPI active-speaker extraction and SpeakerTimeline."""

from __future__ import annotations

from superflow.call_speakers import SpeakerTimeline, extract_active_speaker


def test_extract_active_speaker_patterns_and_ignores_chrome() -> None:
    zoom_nodes = [{"name": "Mute", "role": "button"}, {"name": "Speaking: Alice", "role": "label"}]
    assert extract_active_speaker(zoom_nodes) == "Alice"
    assert extract_active_speaker([{"name": "video item Alice Active Speaker", "role": "push button"}]) == "Alice"
    assert extract_active_speaker([{"name": "Talking: Dana", "role": "label"}]) == "Dana"
    assert extract_active_speaker([{"name": "Bob Carter is speaking", "role": "text"}]) == "Bob Carter"
    assert extract_active_speaker([{"name": "Elena, speaking", "role": "label"}]) == "Elena"
    assert extract_active_speaker([{"name": "Active speaker: Priya", "role": "label"}]) == "Priya"
    # Unmuted alone is NOT an active-speaker indicator.
    assert extract_active_speaker([{"name": "Priya (Unmuted)", "role": "label"}]) is None
    chrome_nodes = [{"name": "Chat", "role": "button"}, {"name": "Participants", "role": "button"}]
    assert extract_active_speaker(chrome_nodes) is None


def test_speaker_timeline_labels_other_only() -> None:
    tl = SpeakerTimeline()
    tl.record(4.0, "Alice")
    tl.record(20.0, "Bob")

    pieces = [
        (0.0, "You", "Morning everyone."),
        (5.0, "Other", "Good morning!"),
        (21.0, "Other", "Let's review the roadmap."),
        (27.0, "Other", "Outside default 5s max_gap."),
    ]
    labeled = tl.label_pieces(pieces)
    assert labeled == [
        (0.0, "You", "Morning everyone."),
        (5.0, "Alice", "Good morning!"),
        (21.0, "Bob", "Let's review the roadmap."),
        (27.0, "Other", "Outside default 5s max_gap."),
    ]

"""Tests for PipeWire/PulseAudio call detection and smart auto-stop."""

from __future__ import annotations

from superflow.call_detect import CallApp, CallMonitor, monitor_source_indices, parse_pactl_source_outputs

SAMPLE_PACTL = """\
Source Output #10
\tSource: alsa_output.pci.analog-stereo.monitor
\tCorked: no
\tProperties:
\t\tapplication.process.id = "100"
\t\tapplication.process.binary = "zoom"

Source Output #11
\tSource: alsa_input.usb-mic
\tCorked: yes
\tProperties:
\t\tapplication.process.id = "101"
\t\tapplication.process.binary = "slack"

Source Output #12
\tSource: alsa_input.usb-mic
\tCorked: no
\tProperties:
\t\tapplication.process.id = "102"
\t\tapplication.process.binary = "pw-record"

Source Output #13
\tSource: alsa_input.usb-mic
\tCorked: no
\tProperties:
\t\tapplication.process.id = "200"
\t\tapplication.process.binary = "zoom"

Source Output #14
\tSource: alsa_input.usb-mic
\tCorked: no
\tProperties:
\t\tapplication.process.id = "201"
\t\tapplication.process.binary = "chrome"

Source Output #15
\tSource: alsa_input.usb-mic
\tCorked: no
\tProperties:
\t\tapplication.process.id = "202"
\t\tapplication.process.binary = "bwrap"
"""


def test_parse_filters_monitor_corked_own_and_resolves_flatpak() -> None:
    def fake_flatpak(pid: int | None) -> str | None:
        return "com.slack.Slack" if pid == 202 else None

    apps = parse_pactl_source_outputs(
        SAMPLE_PACTL,
        ignore_pids={999},
        window_titles=["GitHub - SuperFlow"],
        flatpak_lookup=fake_flatpak,
    )
    names = [a.name for a in apps]
    assert names == ["Zoom", "Slack"]

    # Browser matches only when window title indicates a call.
    apps_with_meet = parse_pactl_source_outputs(
        SAMPLE_PACTL,
        window_titles=["Meet - abc-defg-hij"],
        flatpak_lookup=fake_flatpak,
    )
    assert [a.name for a in apps_with_meet] == ["Zoom", "Chrome", "Slack"]


def test_call_monitor_offer_once_and_smart_auto_stop() -> None:
    mon = CallMonitor()
    zoom = [CallApp(app_id="zoom", name="Zoom", pid=200)]

    assert mon.offer_for(zoom, recording=False) == "Zoom"
    assert mon.offer_for(zoom, recording=False) is None  # Deduplicated while active.
    assert mon.offer_for([], recording=False) is None
    assert mon.offer_for(zoom, recording=False) == "Zoom"  # Offers again on a new call.

    mon.reset_meeting()
    # Active call never auto-stops.
    assert mon.update_recording(zoom, dt=10.0, is_silent=True) is False
    # Brief mute/drop (< 4 s off mic) never auto-stops even after long silence.
    assert mon.update_recording([], dt=3.0, is_silent=True) is False
    # Off mic >= 4 s but < 60 s total silence does not stop.
    assert mon.update_recording([], dt=10.0, is_silent=True) is False
    # Once off mic >= 4 s AND both tracks silent >= 60 s -> auto-stop.
    assert mon.update_recording([], dt=40.0, is_silent=True) is True


def test_numeric_monitor_sources_portal_app_id_and_pid_matched_browser() -> None:
    short_sources = (
        "61\talsa_output.pci.analog-stereo.monitor\tPipeWire\ts32le 2ch 48000Hz\tRUNNING\n"
        "62\talsa_input.usb-mic\tPipeWire\ts16le 1ch 16000Hz\tRUNNING\n"
    )
    monitors = monitor_source_indices(short_sources)
    assert monitors == {61}

    pactl_out = """\
Source Output #30
\tSource: 61
\tCorked: no
\tProperties:
\t\tapplication.process.id = "300"
\t\tapplication.process.binary = "zoom"

Source Output #31
\tSource: 62
\tCorked: no
\tProperties:
\t\tapplication.process.id = "2"
\t\tpipewire.sec.pid = "4100"
\t\tpipewire.access.portal.app_id = "us.zoom.Zoom"
\t\tapplication.process.binary = "bwrap"

Source Output #32
\tSource: 62
\tCorked: no
\tProperties:
\t\tapplication.process.id = "5001"
\t\tapplication.process.binary = "chrome"
"""
    # An unrelated editor window with "Meet" in its title must NOT match Chrome when using PID matching.
    apps_no_match = parse_pactl_source_outputs(
        pactl_out,
        monitor_sources=monitors,
        window_titles_with_pids=[(9999, "Meet notes - VSCode")],
        pid_names_lookup=lambda pid: {"code"} if pid == 9999 else set(),
    )
    assert [(a.name, a.pid) for a in apps_no_match] == [("Zoom", 4100)]

    # Chrome's own browser window (even under a different Chrome PID) DOES match.
    apps_match = parse_pactl_source_outputs(
        pactl_out,
        monitor_sources=monitors,
        window_titles_with_pids=[(5000, "Meet - abc-defg-hij - Google Chrome")],
        pid_names_lookup=lambda pid: {"chrome"} if pid == 5000 else set(),
    )
    assert [a.name for a in apps_match] == ["Zoom", "Chrome"]


def test_call_monitor_tracks_bound_app_specifically() -> None:
    mon = CallMonitor()
    zoom = [CallApp(app_id="zoom", name="Zoom", pid=200)]
    discord = [CallApp(app_id="discord", name="Discord", pid=300)]

    mon.reset_meeting()
    assert mon.update_recording(zoom, dt=1.0, is_silent=True) is False
    # Zoom leaves, Discord stays on mic: Zoom's mic_idle_seconds must still advance!
    assert mon.update_recording(discord, dt=5.0, is_silent=True) is False
    assert mon.mic_idle_seconds == 5.0
    assert mon.update_recording(discord, dt=55.0, is_silent=True) is True

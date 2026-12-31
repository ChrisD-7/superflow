"""PipeWire / PulseAudio call detection and smart auto-stop state machine.

Detects active desktop calls (Zoom, Teams, Slack, Discord, Webex) and browser calls
(Google Meet, Teams, Zoom in X11/XWayland window titles) by inspecting recording
source-outputs. Offers recording via a pill notice instead of silently starting, and
auto-stops only after the bound call app leaves the mic for >= 4 s AND both audio
tracks have stayed silent for >= 60 s.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

CALL_GONE_SECONDS = 4.0
CALL_SILENCE_SECONDS = 60.0

_WEB_CALL = re.compile(r"\b(meet|teams|zoom)\b", re.IGNORECASE)
_FLATPAK_ID = re.compile(r"app-flatpak-([A-Za-z0-9_.-]+)-\d+")
_PROP_LINE = re.compile(r'^\s*([A-Za-z0-9_.-]+)\s*=\s*"(.*)"\s*$')

_CALL_APPS: dict[str, str] = {
    "zoom": "Zoom",
    "us.zoom.zoom": "Zoom",
    "teams-for-linux": "Teams",
    "com.github.ismaelmartinez.teams_for_linux": "Teams",
    "slack": "Slack",
    "com.slack.slack": "Slack",
    "discord": "Discord",
    "com.discordapp.discord": "Discord",
    "ciscocollabhost": "Webex",
    "webex": "Webex",
}

_BROWSERS: dict[str, str] = {
    "chrome": "Chrome",
    "google-chrome": "Chrome",
    "com.google.chrome": "Chrome",
    "chromium": "Chromium",
    "chromium-browser": "Chromium",
    "org.chromium.chromium": "Chromium",
    "firefox": "Firefox",
    "firefox-bin": "Firefox",
    "org.mozilla.firefox": "Firefox",
    "brave": "Brave",
    "com.brave.browser": "Brave",
    "msedge": "Edge",
    "com.microsoft.edge": "Edge",
    "vivaldi-bin": "Vivaldi",
    "opera": "Opera",
}

_OWN_APPS = frozenset({"pw-record", "superflow"})


@dataclass(frozen=True)
class CallApp:
    """One active application holding a microphone recording stream."""

    app_id: str
    name: str
    pid: int | None = None
    browser: bool = False
    window_title: str = ""


def _flatpak_from_cgroup(text: str) -> str | None:
    match = _FLATPAK_ID.search(text)
    return match.group(1) if match else None


def flatpak_of(pid: int | None) -> str | None:
    """Return the Flatpak app ID for a process, if any."""
    if not pid:
        return None
    try:
        return _flatpak_from_cgroup(Path(f"/proc/{pid}/cgroup").read_text(encoding="utf-8", errors="ignore"))
    except OSError:
        return None


def _run_cmd(cmd: list[str], timeout: float = 1.5) -> str:
    if not shutil.which(cmd[0]):
        return ""
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        return out.stdout if out.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def x11_window_titles() -> list[str]:
    """Read X11/XWayland window titles when `wmctrl` is available. Native Wayland returns []."""
    return [title for _, title in x11_window_titles_with_pids()]


def x11_window_titles_with_pids() -> list[tuple[int, str]]:
    """Read (pid, title) pairs for X11/XWayland windows via `wmctrl -lp`."""
    raw = _run_cmd(["wmctrl", "-lp"])
    rows: list[tuple[int, str]] = []
    for line in raw.splitlines():
        parts = line.split(None, 4)
        if len(parts) == 5 and parts[2].isdigit() and parts[4].strip():
            rows.append((int(parts[2]), parts[4].strip()))
    return rows


def _pid_names(pid: int) -> set[str]:
    names: set[str] = set()
    if pid <= 0:
        return names
    if fp := flatpak_of(pid):
        names.add(fp.lower())
    try:
        comm = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="ignore").strip()
        if comm:
            names.add(comm.lower())
    except OSError:
        pass
    try:
        exe = os.readlink(f"/proc/{pid}/exe")
        base = os.path.basename(exe.removesuffix(" (deleted)")).strip()
        if base:
            names.add(base.lower())
    except OSError:
        pass
    return names


def monitor_source_indices(sources_short: str) -> set[int]:
    """Return numeric source indices for `.monitor` sources from `pactl list short sources`."""
    monitors: set[int] = set()
    for line in sources_short.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0].strip().isdigit() and parts[1].strip().endswith(".monitor"):
            monitors.add(int(parts[0].strip()))
    return monitors


def match_call_app(
    app_id: str,
    window_titles: list[str] | None = None,
) -> tuple[str, bool] | None:
    """Return (display_name, is_browser) if `app_id` is an active call app, else None."""
    low = app_id.strip().lower()
    if not low or low in _OWN_APPS:
        return None
    if low in _CALL_APPS:
        return _CALL_APPS[low], False
    if low in _BROWSERS:
        titles = window_titles if window_titles is not None else []
        if any(_WEB_CALL.search(title) for title in titles):
            return _BROWSERS[low], True
    return None


def parse_pactl_source_outputs(
    text: str,
    *,
    ignore_pids: set[int] | None = None,
    window_titles: list[str] | None = None,
    window_titles_with_pids: list[tuple[int, str]] | None = None,
    monitor_sources: set[int] | None = None,
    flatpak_lookup=flatpak_of,
    pid_names_lookup=_pid_names,
) -> list[CallApp]:
    """Parse `pactl list source-outputs` into active call applications using a real mic."""
    ignored = ignore_pids or set()
    monitors = monitor_sources or set()
    blocks = re.split(r"(?m)^Source Output #", text)
    found: list[CallApp] = []
    seen_ids: set[str] = set()

    for block in blocks[1:]:
        if re.search(r"(?m)^\s*Corked:\s*yes\b", block, re.IGNORECASE):
            continue
        source_match = re.search(r"(?m)^\s*Source:\s*(\S+)", block, re.IGNORECASE)
        if source_match:
            src_val = source_match.group(1)
            if src_val.lower().endswith(".monitor"):
                continue
            if src_val.isdigit() and int(src_val) in monitors:
                continue
        props: dict[str, str] = {}
        for line in block.splitlines():
            match = _PROP_LINE.match(line)
            if match:
                props[match.group(1)] = match.group(2)

        sec_pid_raw = props.get("pipewire.sec.pid", "")
        proc_pid_raw = props.get("application.process.id", "")
        pid = int(sec_pid_raw) if sec_pid_raw.isdigit() else (int(proc_pid_raw) if proc_pid_raw.isdigit() else None)
        if pid is not None and (pid in ignored or pid == os.getpid()):
            continue

        portal_id = props.get("pipewire.access.portal.app_id", "").strip()
        binary = props.get("application.process.binary", "").strip()
        app_id_prop = props.get("application.id", "").strip()
        name = props.get("application.name", "").strip()
        candidates = [
            portal_id,
            "" if portal_id else (flatpak_lookup(pid) or ""),
            binary,
            app_id_prop,
            name,
        ]
        # Skip SuperFlow's own capture streams even if PID wasn't passed in ignore_pids.
        if any(c.lower() in _OWN_APPS for c in candidates if c):
            continue

        for cand in candidates:
            if not cand:
                continue
            cand_titles = window_titles
            if window_titles_with_pids is not None and cand.lower() in _BROWSERS:
                browser_name = _BROWSERS[cand.lower()]
                browser_keys = {k for k, v in _BROWSERS.items() if v == browser_name}
                cand_titles = [
                    title
                    for wpid, title in window_titles_with_pids
                    if (pid is not None and wpid == pid) or bool(pid_names_lookup(wpid) & browser_keys)
                ]
            matched = match_call_app(cand, window_titles=cand_titles)
            if matched:
                display, is_browser = matched
                key = cand.lower()
                if key not in seen_ids:
                    seen_ids.add(key)
                    found.append(CallApp(app_id=cand, name=display, pid=pid, browser=is_browser))
                break
    return found


def active_mic_apps(ignore_pids: set[int] | None = None) -> list[CallApp]:
    """Query PipeWire/PulseAudio for known call apps actively recording from a microphone."""
    raw = _run_cmd(["pactl", "list", "source-outputs"])
    if not raw:
        return []
    monitors = monitor_source_indices(_run_cmd(["pactl", "list", "short", "sources"]))
    low = raw.lower()
    has_browser = any(b in low for b in ("chrome", "chromium", "firefox", "brave", "edge", "vivaldi", "opera"))
    titles_by_pid = x11_window_titles_with_pids() if has_browser else []
    return parse_pactl_source_outputs(
        raw,
        ignore_pids=ignore_pids,
        window_titles_with_pids=titles_by_pid,
        monitor_sources=monitors,
    )


class CallMonitor:
    """Tracks call-offer deduplication and smart auto-stop timing."""

    def __init__(self) -> None:
        self._offered: set[str] = set()
        self.bound_app: str | None = None
        self.seen_on_mic: bool = False
        self.mic_idle_seconds: float = 0.0
        self.silent_seconds: float = 0.0

    def offer_for(self, apps: list[CallApp], recording: bool) -> str | None:
        """Return a call app display name to offer recording for, once per call session."""
        active_names = {app.name for app in apps}
        # Clear offers for apps that have left the mic so a later call offers again.
        self._offered &= active_names
        if recording:
            return None
        for app in apps:
            if app.name not in self._offered:
                self._offered.add(app.name)
                return app.name
        return None

    def reset_meeting(self) -> None:
        """Reset per-meeting call binding when a new meeting starts or stops."""
        self.bound_app = None
        self.seen_on_mic = False
        self.mic_idle_seconds = 0.0
        self.silent_seconds = 0.0

    def update_recording(self, apps: list[CallApp], dt: float, is_silent: bool) -> bool:
        """Advance timers while a meeting is recording. Return True if safe to auto-stop."""
        dt = max(0.0, dt)
        if self.bound_app is None:
            if apps:
                self.bound_app = apps[0].name
                self.seen_on_mic = True
                self.mic_idle_seconds = 0.0
        elif any(app.name == self.bound_app for app in apps):
            self.seen_on_mic = True
            self.mic_idle_seconds = 0.0
        elif self.seen_on_mic:
            self.mic_idle_seconds += dt

        if is_silent:
            self.silent_seconds += dt
        else:
            self.silent_seconds = 0.0

        return self.should_auto_stop(self.bound_app, self.seen_on_mic, self.mic_idle_seconds, self.silent_seconds)

    @staticmethod
    def should_auto_stop(
        bound_app: str | None,
        seen_on_mic: bool,
        mic_idle_seconds: float,
        silent_seconds: float,
    ) -> bool:
        """Stop only when the bound call app left the mic >= 4 s AND both tracks were silent >= 60 s."""
        return (
            bool(bound_app)
            and seen_on_mic
            and mic_idle_seconds >= CALL_GONE_SECONDS
            and silent_seconds >= CALL_SILENCE_SECONDS
        )

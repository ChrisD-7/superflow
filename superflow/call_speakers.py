"""Optional AT-SPI live speaker naming for desktop calls (Zoom, Teams, Google Meet).

When Linux accessibility (AT-SPI) exposes the active call window, reads who is
actively speaking and records a timestamped timeline so generic "Other" segments
can be labeled with real participant names. Fails silently when AT-SPI is absent
or disabled — never blocks or breaks a meeting.
"""

from __future__ import annotations

import logging
import re
import threading
import time

log = logging.getLogger(__name__)

READ_DEADLINE = 1.5

_SPEAKING_PATTERNS = (
    re.compile(r"^video item\s+(.+?)\s+active speaker\s*$", re.IGNORECASE),
    re.compile(r"^(?:speaking|talking|active speaker|now speaking|speaking now)\s*:\s*(.+?)\s*$", re.IGNORECASE),
    re.compile(r"^(.+?)(?:,\s*|\s+is\s+)(?:speaking|talking)\.?$", re.IGNORECASE),
    re.compile(r"^(.+?)\s+speaking now\.?$", re.IGNORECASE),
)

_IGNORED_NAMES = frozenset(
    {
        "mute",
        "unmute",
        "leave",
        "end",
        "chat",
        "participants",
        "share screen",
        "reactions",
        "record",
        "more",
        "settings",
        "you",
    }
)


def _clean_name(raw: str) -> str | None:
    name = " ".join(raw.replace("*", "").replace(":", "").split()).strip()
    if not name or len(name) > 64 or name.lower() in _IGNORED_NAMES:
        return None
    return name


def extract_active_speaker(nodes: list[dict[str, str]], app: str = "") -> str | None:
    """Extract the active speaker name from accessibility node dicts (`{name, role}`)."""
    for node in nodes:
        text = str(node.get("name") or "").strip()
        if not text:
            continue
        for pat in _SPEAKING_PATTERNS:
            match = pat.match(text)
            if match:
                cleaned = _clean_name(match.group(1))
                if cleaned:
                    return cleaned
    return None


class SpeakerTimeline:
    """Timestamped log of active speakers observed during a meeting."""

    def __init__(self) -> None:
        self._samples: list[tuple[float, str]] = []
        self._lock = threading.Lock()

    def record(self, at_seconds: float, speaker: str) -> None:
        """Record an observed active speaker at the given meeting timestamp."""
        name = _clean_name(speaker)
        if not name:
            return
        with self._lock:
            self._samples.append((float(at_seconds), name))

    def nearest(self, at_seconds: float, max_gap: float = 5.0) -> str | None:
        """Return the closest observed speaker name within `max_gap` seconds."""
        with self._lock:
            if not self._samples:
                return None
            best_t, best_name = min(self._samples, key=lambda item: abs(item[0] - at_seconds))
            return best_name if abs(best_t - at_seconds) <= max_gap else None

    def label_pieces(
        self,
        pieces: list[tuple[float, str, str]],
        *,
        max_gap: float = 5.0,
    ) -> list[tuple[float, str, str]]:
        """Replace generic 'Other' labels with the active speaker name observed near each timestamp."""
        with self._lock:
            if not self._samples:
                return pieces
        labeled: list[tuple[float, str, str]] = []
        for ts, speaker, text in pieces:
            if speaker == "Other":
                real_name = self.nearest(ts, max_gap=max_gap)
                labeled.append((ts, real_name or speaker, text))
            else:
                labeled.append((ts, speaker, text))
        return labeled


def _read_atspi_nodes() -> list[dict[str, str]]:
    """Best-effort AT-SPI read via PyGObject. Returns [] if unavailable."""
    try:
        import gi

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi
    except (ImportError, ValueError):
        return []

    nodes: list[dict[str, str]] = []
    deadline = time.monotonic() + READ_DEADLINE
    try:
        desktop = Atspi.get_desktop(0)
        count = min(desktop.get_child_count(), 60)
        for i in range(count):
            if time.monotonic() >= deadline:
                break
            app = desktop.get_child_at_index(i)
            if app is None:
                continue
            app_name = (app.get_name() or "").lower()
            if not any(
                k in app_name
                for k in (
                    "zoom",
                    "teams",
                    "slack",
                    "discord",
                    "chrome",
                    "chromium",
                    "firefox",
                    "brave",
                    "edge",
                    "webex",
                )
            ):
                continue
            max_depth = 14 if "zoom" in app_name else 24
            _collect_nodes(app, nodes, depth=0, max_depth=max_depth, limit=1500, deadline=deadline)
    except (OSError, RuntimeError, TypeError, ValueError):
        return []
    return nodes


def _collect_nodes(
    node,
    out: list[dict[str, str]],
    depth: int,
    max_depth: int,
    limit: int,
    deadline: float,
) -> None:
    if depth > max_depth or len(out) >= limit or time.monotonic() >= deadline:
        return
    try:
        name = node.get_name() or ""
        role = node.get_role_name() or ""
        if name:
            out.append({"name": name, "role": role})
        children = min(node.get_child_count(), 60)
        for idx in range(children):
            if len(out) >= limit or time.monotonic() >= deadline:
                return
            child = node.get_child_at_index(idx)
            if child is not None:
                _collect_nodes(child, out, depth + 1, max_depth, limit, deadline)
    except (OSError, RuntimeError, TypeError, ValueError):
        return


class CallSpeakerWatcher:
    """Optional background daemon that polls AT-SPI for active speaker names."""

    def __init__(self, timeline: SpeakerTimeline, start_monotonic: float, interval: float = 1.5) -> None:
        self.timeline = timeline
        self._start = start_monotonic
        self._interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Start polling AT-SPI in a background daemon thread."""
        import time

        def loop() -> None:
            while not self._stop.wait(self._interval):
                nodes = _read_atspi_nodes()
                if not nodes:
                    continue
                speaker = extract_active_speaker(nodes)
                if speaker:
                    self.timeline.record(time.monotonic() - self._start, speaker)

        self._thread = threading.Thread(target=loop, daemon=True, name="call-speakers")
        self._thread.start()

    def stop(self) -> None:
        """Signal the background polling thread to exit."""
        self._stop.set()

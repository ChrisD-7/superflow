"""What the pill shows, and what can be clicked. No drawing and no windows here.

All places are in the pill's own coordinates. The window is larger than what is
visible, so that messages and tooltips have room. The rest lets clicks through.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any

WIDTH, HEIGHT = 340, 160
MIDDLE = HEIGHT / 2
HANDLE_X, HANDLE_WIDTH, HANDLE_HEIGHT = WIDTH - 14, 10, 58
BUTTON_X, MIC_Y, MEETING_Y = WIDTH - 24, 52, 104  # The middle of each button.
CHEVRON_X = WIDTH - 62
CAPSULE_HEIGHT = 46
STOP_X = WIDTH - 29
CANCEL_X = STOP_X - 36

Status = dict[str, Any]

# What the pill can look like.
HANDLE, BUTTONS, DICTATION = "handle", "buttons", "dictation"


@dataclass(frozen=True)
class Area:
    """A rectangle with a name."""

    name: str
    x: int
    y: int
    width: int
    height: int

    def holds(self, x: float, y: float) -> bool:
        """Return whether a point is inside."""
        return self.x <= x <= self.x + self.width and self.y <= y <= self.y + self.height


def scene(status: Status, hovered: bool) -> str:
    """Return which of the three looks fits."""
    if status["state"] != "idle":
        return DICTATION
    return BUTTONS if hovered or status["meeting"] == "recording" else HANDLE


def capsule_width(status: Status) -> int:
    """Return how wide the capsule is while dictating. The warning needs more room than the clock."""
    return 264 if status["silent"] else 196


def reach(status: Status, hovered: bool) -> Area:
    """Return the part of the window that reacts to the mouse."""
    look = scene(status, hovered)
    if look == DICTATION:
        width = capsule_width(status) + 6
        return Area(look, WIDTH - width, 57, width, CAPSULE_HEIGHT)
    if look == BUTTONS:
        return Area(look, WIDTH - 92, 20, 92, 116)
    return Area(look, WIDTH - 22, 42, 22, 76)


def _clickable(status: Status, hovered: bool) -> list[Area]:
    look = scene(status, hovered)
    if look == HANDLE:
        return []
    if look == BUTTONS:
        return [
            Area("mic", BUTTON_X - 22, MIC_Y - 26, 46, 50),
            Area("meeting", BUTTON_X - 22, MEETING_Y - 22, 46, 44),
            Area("hub", CHEVRON_X - 16, MEETING_Y - 16, 32, 32),
        ]
    whole = reach(status, hovered)
    if status["state"] == "recording":
        cancel = Area("cancel", CANCEL_X - 15, whole.y, 30, whole.height)
        return [cancel, Area("stop", whole.x, whole.y, whole.width, whole.height)]
    if status["state"] == "transcribing":
        return [Area("cancel", STOP_X - 18, whole.y, 47, whole.height)]
    return []


def zone(x: float, y: float, status: Status, hovered: bool) -> str:
    """Return the name of what is under the mouse, or ""."""
    return next((area.name for area in _clickable(status, hovered) if area.holds(x, y)), "")


def clock(seconds: float) -> str:
    """Return a time like 1:05."""
    minutes, rest = divmod(int(max(0, seconds)), 60)
    return f"{minutes}:{rest:02d}"


def label(status: Status) -> str:
    """Return the words in the capsule."""
    if status["state"] == "recording":
        return "I cannot hear you" if status["silent"] else clock(status["seconds"])
    if status["state"] == "transcribing":
        return "Loading model" if status["model_state"] == "loading" else "Transcribing"
    return "Writing"


def tooltip(status: Status, under_mouse: str) -> tuple[str, str]:
    """Return the words next to the buttons: a normal part and a bold part."""
    recording = status["meeting"] == "recording"
    if under_mouse == "mic":
        if status["model_state"] == "missing":
            return "Choose a speech model first", ""
        return "Dictate", status["hotkey"]
    if under_mouse == "hub":
        return "Open the Hub", ""
    if recording:
        return f"Meeting {clock(status['meeting_seconds'])}", "Stop"
    if under_mouse == "meeting":
        if status["meeting"] == "transcribing":
            return f"Writing the last notes, {round(100 * (status['meeting_progress'] or 0))}%", ""
        return "Start a meeting", ""
    return "", ""


def screen_under(x: int, y: int, screens: list[tuple[int, int, int, int]]) -> int:
    """Return the number, counted from 1, of the screen (x, y, width, height) that holds a point, or 0."""
    for number, (left, top, width, height) in enumerate(screens, start=1):
        if left <= x < left + width and top <= y < top + height:
            return number
    return 0


def is_called(before: Status, now: Status) -> bool:
    """Return whether the pill must open by itself, for example because the Hub was minimized."""
    return now.get("pill_calls", 0) != before.get("pill_calls", 0)


def needs_attention(status: Status) -> bool:
    """Return whether the user should open the Hub."""
    return status["model_state"] in ("missing", "failed") or status["unfinished"] > 0


def menu(status: Status, screens: list[str]) -> list[tuple[str, str, dict[str, Any]]]:
    """Return the entries of the menu: words, command, and details of the command."""
    entries: list[tuple[str, str, dict[str, Any]]] = [("Open the Hub", "hub", {})]
    if status["state"] == "recording":
        entries.append(("Finish Dictation", "stop", {}))
    if status["state"] in ("recording", "transcribing"):
        entries.append(("Throw Dictation Away", "cancel", {}))
    if status["state"] == "idle":
        entries += [("Dictate", "toggle", {}), ("Write Last Dictation Again", "paste", {})]
        if status["unfinished"]:
            entries.append(("Try Failed Dictation Again", "retry", {}))
    entries.append(("Finish Meeting" if status["meeting"] == "recording" else "Start a Meeting", "meeting", {}))
    entries.append(("Unpin" if status["pinned"] else "Pin Here", "pin", {}))
    if len(screens) > 1:
        entries += [(f"Move to {name}", "move", {"screen": number}) for number, name in enumerate(screens, start=1)]
    entries.append(("Quit SuperFlow", "quit", {}))
    return entries


class Notices:
    """The short messages next to the pill, shown one after another."""

    SECONDS = 2.5  # How long every message stays.
    PROBLEM_SECONDS = 8.0  # How long a problem stays if nothing newer has to be said.
    TOO_OLD = 5.0  # Seconds. Old news is not repeated.

    def __init__(self) -> None:
        self.current: dict[str, Any] | None = None
        self._waiting: deque[dict[str, Any]] = deque()
        self._seen = 0
        self._since = 0.0

    def add(self, notices: list[dict[str, Any]]) -> None:
        """Take the messages that are new."""
        self._waiting.extend(notice for notice in notices if notice["number"] > self._seen)
        self._seen = max([self._seen, *(notice["number"] for notice in notices)])

    def turn(self, now: float) -> float:
        """Show the next message if it is time. Return the seconds until the next turn, or 0 if there is none."""
        while self._waiting and now - self._waiting[0]["time"] > self._patience(self._waiting[0]):
            self._waiting.popleft()
        shown = now - self._since
        if self.current and shown >= (self.SECONDS if self._waiting else self._seconds(self.current)):
            self.current = None
        if self.current is None:
            if not self._waiting:
                return 0
            self.current, self._since, shown = self._waiting.popleft(), now, 0.0
        return max(0.05, (self.SECONDS if self._waiting else self._seconds(self.current)) - shown)

    def _seconds(self, notice: dict[str, Any]) -> float:
        return self.PROBLEM_SECONDS if notice["problem"] else self.SECONDS

    def _patience(self, notice: dict[str, Any]) -> float:
        return 60 if notice["problem"] else self.TOO_OLD

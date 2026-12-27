"""How the pill looks.

It draws with GTK's own tools and not with Cairo, although Cairo is more common.
Python needs one more system package to use Cairo inside GTK, and Ubuntu does not
always have it. GTK also draws sharply on high-resolution screens by itself.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, Graphene, Gsk, Gtk, Pango

from . import pill_view as view
from .pill_view import BUTTON_X, CANCEL_X, CHEVRON_X, HEIGHT, MEETING_Y, MIC_Y, MIDDLE, STOP_X, WIDTH

BARS = 5
_LONGEST_LINE = 242  # Before a message goes on in the next line.

# Red, green, blue, and how solid.
_Colour = tuple[float, float, float, float]
_RED: _Colour = (0.97, 0.44, 0.44, 1)
_AMBER: _Colour = (0.98, 0.75, 0.14, 1)
_BLUE: _Colour = (0.38, 0.65, 0.98, 1)
_TEAL: _Colour = (0.18, 0.83, 0.75, 1)
_WHITE: _Colour = (0.96, 0.97, 0.99, 1)
_INK: _Colour = (0.06, 0.07, 0.09, 1)
_CAPSULE: _Colour = (0.08, 0.10, 0.13, 0.96)
_BUTTON: _Colour = (0.14, 0.16, 0.20, 0.94)
_CHOSEN: _Colour = (0.04, 0.05, 0.06, 0.96)
_BUBBLE: _Colour = (0.03, 0.04, 0.05, 0.94)
_GREY: _Colour = (0.54, 0.59, 0.66, 1)


@dataclass
class Picture:
    """Everything that decides how the pill looks at one moment."""

    status: view.Status
    hovered: bool = False
    zone: str = ""
    notice: dict | None = None
    levels: list[float] = field(default_factory=lambda: [0.0] * BARS)  # The newest is last.
    time: float = 0.0  # Moves the bars while the model is working.


def draw(canvas: Gtk.Snapshot, fonts: Pango.Context, picture: Picture) -> None:
    """Draw the whole window."""
    pen = _Pen(canvas, fonts)
    look = view.scene(picture.status, picture.hovered)
    if look == view.DICTATION:
        _capsule(pen, picture)
        return
    if look == view.BUTTONS:
        _buttons(pen, picture)
        edge = WIDTH - 84
    else:
        _handle(pen, picture.status)
        edge = view.HANDLE_X - 8
    if picture.notice:
        _bubble(pen, edge, MIDDLE, picture.notice["text"], mark=_AMBER if picture.notice["problem"] else None)
    elif look == view.BUTTONS:
        words, bold = view.tooltip(picture.status, picture.zone)
        if words and picture.zone == "mic":
            _bubble(pen, BUTTON_X - 26, MIC_Y, words, bold)
        elif words:
            _bubble(pen, CHEVRON_X - 20, MEETING_Y, words, bold)


# ---- the three looks ----
def _handle(pen: _Pen, status: view.Status) -> None:
    x, y, width, height = view.HANDLE_X, MIDDLE - view.HANDLE_HEIGHT / 2, view.HANDLE_WIDTH, view.HANDLE_HEIGHT
    border = _TEAL if status["pinned"] else (1, 1, 1, 0.45) if status["model_state"] == "ready" else (*_GREY[:3], 0.45)
    pen.box(x, y, width, height, 5, (*_INK[:3], 0.92), border)
    if status["meeting_progress"] is not None:
        done = (height - 4) * max(0.06, status["meeting_progress"])
        pen.box(x + 2, y + height - 2 - done, width - 4, done, 3, _TEAL)
    if view.needs_attention(status):
        pen.dot(x + width / 2, y + 8, 3, _AMBER)
    elif status["pinned"]:
        pen.dot(x + width / 2, MIDDLE, 2.2, _TEAL)


def _buttons(pen: _Pen, picture: Picture) -> None:
    status, zone = picture.status, picture.zone
    pen.box(BUTTON_X - 18, MIC_Y - 24, 36, 48, 18, _CHOSEN if zone == "mic" else _BUTTON, _border(zone == "mic"))
    _microphone(pen, BUTTON_X, MIC_Y)
    if view.needs_attention(status):
        pen.dot(BUTTON_X + 13, MIC_Y - 16, 4.5, _AMBER)

    recording = status["meeting"] == "recording"
    near = zone in ("meeting", "hub")
    colour = (0.94, 0.32, 0.32, 0.95) if recording else _CHOSEN if near else _BUTTON
    pen.dot(BUTTON_X, MEETING_Y, 18, colour, _border(zone == "meeting"))
    if recording:
        pen.box(BUTTON_X - 5.5, MEETING_Y - 5.5, 11, 11, 2.2, _INK)
    else:
        pen.ring(BUTTON_X, MEETING_Y, 9, 1.8)
        pen.dot(BUTTON_X, MEETING_Y, 3.6, _WHITE)

    if near or recording:
        pen.dot(CHEVRON_X, MEETING_Y, 13, _CHOSEN if zone == "hub" else _BUTTON, _border(zone == "hub"))
        pen.line(CHEVRON_X + 2.5, MEETING_Y - 4.5, CHEVRON_X - 2.5, MEETING_Y, 1.7)
        pen.line(CHEVRON_X - 2.5, MEETING_Y, CHEVRON_X + 2.5, MEETING_Y + 4.5, 1.7)


def _capsule(pen: _Pen, picture: Picture) -> None:
    status = picture.status
    recording = status["state"] == "recording"
    colour = _RED if recording else _AMBER if status["state"] == "transcribing" else _BLUE
    if status["silent"]:
        colour = _AMBER
    width = view.capsule_width(status)
    left = WIDTH - 6 - width
    pen.box(left, MIDDLE - 23, width, view.CAPSULE_HEIGHT, 23, _CAPSULE, (*colour[:3], 0.9), 1.6)

    # While recording, the bars are the real sound. While the model works, they only move.
    working = [abs(math.sin(picture.time * 5 - number * 0.6)) * 0.7 for number in range(BARS)]
    for number, level in enumerate(picture.levels[-BARS:] if recording else working):
        x, size = left + 22 + number * 6, 1.5 + 11 * level
        pen.line(x, MIDDLE - size, x, MIDDLE + size, 2.4, colour)

    layout = pen.words("", view.label(status))
    pen.write(layout, left + 60, MIDDLE - layout.get_pixel_size().height / 2)
    if recording:
        pen.dot(STOP_X, MIDDLE, 15, _RED)
        pen.box(STOP_X - 5, MIDDLE - 5, 10, 10, 2, _INK)
        _cross(pen, CANCEL_X, picture.zone == "cancel")
    elif status["state"] == "transcribing":
        _cross(pen, STOP_X, picture.zone == "cancel")


def _bubble(pen: _Pen, right: float, middle: float, words: str, bold: str = "", mark: _Colour | None = None) -> None:
    """Draw words in a box whose right side is at `right`."""
    before = 28 if mark else 14
    layout = pen.words(words, bold, room=min(_LONGEST_LINE, right - before - 16))
    size = layout.get_pixel_size()
    width, height = before + size.width + 14, max(34, size.height + 16)
    left, top = right - width, min(max(2, middle - height / 2), HEIGHT - height - 2)
    pen.box(left, top, width, height, 17, _BUBBLE, (*mark[:3], 0.7) if mark else (1, 1, 1, 0.14))
    if mark:
        pen.dot(left + 15, top + height / 2, 4, mark)
    pen.write(layout, left + before, top + (height - size.height) / 2)


def _cross(pen: _Pen, x: float, strong: bool) -> None:
    pen.dot(x, MIDDLE, 12, (1, 1, 1, 0.26 if strong else 0.12))
    pen.line(x - 4, MIDDLE - 4, x + 4, MIDDLE + 4, 1.8)
    pen.line(x + 4, MIDDLE - 4, x - 4, MIDDLE + 4, 1.8)


def _microphone(pen: _Pen, x: float, y: float) -> None:
    pen.box(x - 3.2, y - 9, 6.4, 11, 3.2, _WHITE)
    pen.ring(x, y - 1, 7.4, 1.8, lower_half=True)
    pen.line(x, y + 6.5, x, y + 9.5, 1.8)
    pen.line(x - 4, y + 9.5, x + 4, y + 9.5, 1.8)


def _border(strong: bool) -> _Colour:
    return (1, 1, 1, 0.22 if strong else 0.12)


# ---- small parts ----
def _rgba(colour: _Colour) -> Gdk.RGBA:
    result = Gdk.RGBA()
    result.red, result.green, result.blue, result.alpha = colour
    return result


def _rectangle(x: float, y: float, width: float, height: float) -> Graphene.Rect:
    return Graphene.Rect().init(x, y, width, height)


class _Pen:
    """Draws simple shapes. Even a circle and a line are boxes with round corners."""

    def __init__(self, canvas: Gtk.Snapshot, fonts: Pango.Context) -> None:
        self._canvas = canvas
        self._fonts = fonts

    def box(
        self,
        x: float,
        y: float,
        width: float,
        height: float,
        corner: float,
        colour: _Colour | None,
        border: _Colour | None = None,
        thickness: float = 1,
    ) -> None:
        """Draw a box, filled or with a border or both."""
        inside = _rectangle(x, y, width, height)
        outline = Gsk.RoundedRect()
        outline.init_from_rect(inside, min(corner, width / 2, height / 2))
        if colour:
            self._canvas.push_rounded_clip(outline)
            self._canvas.append_color(_rgba(colour), inside)
            self._canvas.pop()
        if border:
            self._canvas.append_border(outline, [thickness] * 4, [_rgba(border)] * 4)

    def dot(self, x: float, y: float, radius: float, colour: _Colour, border: _Colour | None = None) -> None:
        """Draw a filled circle."""
        self.box(x - radius, y - radius, 2 * radius, 2 * radius, radius, colour, border)

    def ring(self, x: float, y: float, radius: float, thickness: float, lower_half: bool = False) -> None:
        """Draw a circle that is empty inside."""
        self._canvas.push_clip(_rectangle(x - radius, y if lower_half else y - radius, 2 * radius, 2 * radius))
        self.box(x - radius, y - radius, 2 * radius, 2 * radius, radius, None, _WHITE, thickness)
        self._canvas.pop()

    def line(self, x: float, y: float, to_x: float, to_y: float, thickness: float, colour: _Colour = _WHITE) -> None:
        """Draw a line with round ends."""
        self._canvas.save()
        self._canvas.translate(Graphene.Point().init(x, y))
        self._canvas.rotate(math.degrees(math.atan2(to_y - y, to_x - x)))
        half = thickness / 2
        self.box(-half, -half, math.hypot(to_x - x, to_y - y) + thickness, thickness, half, colour)
        self._canvas.restore()

    def words(self, words: str, bold: str = "", room: float = _LONGEST_LINE) -> Pango.Layout:
        """Prepare a normal and a bold piece of text, in as many lines as necessary."""
        layout = Pango.Layout.new(self._fonts)
        layout.set_font_description(Pango.FontDescription.from_string("Sans 9.5"))
        layout.set_wrap(Pango.WrapMode.WORD_CHAR)
        layout.set_width(int(room * Pango.SCALE))
        layout.set_height(-6)  # Longer messages end with "...".
        layout.set_ellipsize(Pango.EllipsizeMode.END)
        layout.set_text("  ".join(filter(None, (words, bold))), -1)
        if bold:
            weight = Pango.attr_weight_new(Pango.Weight.BOLD)
            weight.start_index = len(words.encode())
            attributes = Pango.AttrList()
            attributes.insert(weight)
            layout.set_attributes(attributes)
        return layout

    def write(self, layout: Pango.Layout, x: float, y: float) -> None:
        """Put prepared text on the picture."""
        self._canvas.save()
        self._canvas.translate(Graphene.Point().init(x, y))
        self._canvas.append_layout(layout, _rgba(_WHITE))
        self._canvas.restore()

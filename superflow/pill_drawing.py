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

# Palette matched to Android DarkPalette (`Color.kt`).
_Colour = tuple[float, float, float, float]
_INK: _Colour = (0.067, 0.071, 0.082, 1)  # #111215
_CAPSULE: _Colour = (0.090, 0.098, 0.114, 0.96)  # #17191D (sheet)
_BUTTON: _Colour = (0.122, 0.133, 0.157, 0.96)  # #1F2228 (soft)
_CHOSEN: _Colour = (0.153, 0.169, 0.200, 0.98)  # #272B33 (active)
_BUBBLE: _Colour = (0.067, 0.071, 0.082, 0.96)  # #111215 (frame)
_BORDER_SUBTLE: _Colour = (0.169, 0.184, 0.220, 1)  # #2B2F38
_WHITE: _Colour = (0.957, 0.957, 0.961, 1)  # #F4F4F5
_WHITE_HOVER: _Colour = (0.87, 0.88, 0.90, 1)
_GREY: _Colour = (0.631, 0.631, 0.667, 1)  # #A1A1AA
_TEAL: _Colour = (0.078, 0.722, 0.651, 1)  # #14B8A6 (accent)
_SKY: _Colour = (0.220, 0.741, 0.973, 1)  # #38BDF8 (secondary glow lobe)
_RED: _Colour = (0.973, 0.443, 0.443, 1)  # #F87171 (danger)
_AMBER: _Colour = (0.984, 0.749, 0.141, 1)  # #FBBF24 (warning)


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
    corner = width / 2
    border = (
        _TEAL
        if status["pinned"]
        else (*_BORDER_SUBTLE[:3], 0.95)
        if status["model_state"] == "ready"
        else (*_GREY[:3], 0.45)
    )
    pen.box(x, y, width, height, corner, _CAPSULE, border)
    pen.voice_glow(x, y, width, height, corner, False, False, False, 0.1, 0.0)
    if status["meeting_progress"] is not None:
        done = (height - 4) * max(0.06, status["meeting_progress"])
        pen.box(x + 2, y + height - 2 - done, width - 4, done, (width - 4) / 2, _TEAL)
    if view.needs_attention(status):
        pen.dot(x + width / 2, y + 8, 3, _AMBER)
    elif status["pinned"]:
        pen.dot(x + width / 2, MIDDLE, 2.2, _TEAL)


def _buttons(pen: _Pen, picture: Picture) -> None:
    status, zone = picture.status, picture.zone
    # Primary Dictate button: circular white pebble with dark mic, matching Android.
    mic_bg = _WHITE_HOVER if zone == "mic" else _WHITE
    mic_border = (*_TEAL[:3], 0.75) if zone == "mic" else _BORDER_SUBTLE
    pen.box(BUTTON_X - 18, MIC_Y - 24, 36, 48, 18, mic_bg, mic_border, 1.3 if zone == "mic" else 1.0)
    _microphone(pen, BUTTON_X, MIC_Y, _INK)
    if view.needs_attention(status):
        pen.dot(BUTTON_X + 13, MIC_Y - 16, 4.5, _AMBER)

    recording = status["meeting"] == "recording"
    near = zone in ("meeting", "hub")
    colour = _RED if recording else _CHOSEN if near else _CAPSULE
    pen.dot(BUTTON_X, MEETING_Y, 18, colour, _border(zone == "meeting"))
    if recording:
        pen.box(BUTTON_X - 5.5, MEETING_Y - 5.5, 11, 11, 3, _INK)
    else:
        pen.ring(BUTTON_X, MEETING_Y, 9, 1.8)
        pen.dot(BUTTON_X, MEETING_Y, 3.6, _WHITE)

    if near or recording:
        pen.dot(CHEVRON_X, MEETING_Y, 13, _CHOSEN if zone == "hub" else _CAPSULE, _border(zone == "hub"))
        pen.line(CHEVRON_X + 2.5, MEETING_Y - 4.5, CHEVRON_X - 2.5, MEETING_Y, 1.7)
        pen.line(CHEVRON_X - 2.5, MEETING_Y, CHEVRON_X + 2.5, MEETING_Y + 4.5, 1.7)


def _capsule(pen: _Pen, picture: Picture) -> None:
    status = picture.status
    recording = status["state"] == "recording"
    transcribing = status["state"] == "transcribing"
    silent = bool(status["silent"])

    colour = _AMBER if silent else _RED if recording else _TEAL if transcribing else _SKY
    border_alpha = 0.65 if (recording or silent) else 0.55 if transcribing else 0.45
    border = (*colour[:3], border_alpha)

    width = view.capsule_width(status)
    left = WIDTH - 6 - width
    top = MIDDLE - view.CAPSULE_HEIGHT / 2
    corner = view.CAPSULE_HEIGHT / 2

    pen.box(left, top, width, view.CAPSULE_HEIGHT, corner, _CAPSULE, border, 1.2)
    latest_level = max(picture.levels[-BARS:]) if picture.levels else 0.15
    pen.voice_glow(
        left,
        top,
        width,
        view.CAPSULE_HEIGHT,
        corner,
        recording,
        transcribing,
        silent,
        latest_level,
        picture.time * 2.8,
    )

    # While recording, the bars are the real sound. While the model works, they sweep smoothly.
    working = [abs(math.sin(picture.time * 5 - number * 0.6)) * 0.72 for number in range(BARS)]
    for number, level in enumerate(picture.levels[-BARS:] if recording else working):
        x, size = left + 22 + number * 6, 1.8 + 10.5 * level
        pen.line(x, MIDDLE - size, x, MIDDLE + size, 2.8, colour)

    layout = pen.words("", view.label(status))
    pen.write(layout, left + 60, MIDDLE - layout.get_pixel_size().height / 2)
    if recording:
        pen.dot(STOP_X, MIDDLE, 15, _RED)
        pen.box(STOP_X - 5, MIDDLE - 5, 10, 10, 2.5, _INK)
        _cross(pen, CANCEL_X, picture.zone == "cancel")
    elif transcribing:
        _cross(pen, STOP_X, picture.zone == "cancel")


def _bubble(pen: _Pen, right: float, middle: float, words: str, bold: str = "", mark: _Colour | None = None) -> None:
    """Draw words in a pill-curved box whose right side is at `right`."""
    before = 28 if mark else 14
    layout = pen.words(words, bold, room=min(_LONGEST_LINE, right - before - 16))
    size = layout.get_pixel_size()
    width, height = before + size.width + 14, max(34, size.height + 16)
    left, top = right - width, min(max(2, middle - height / 2), HEIGHT - height - 2)
    pen.box(left, top, width, height, height / 2, _BUBBLE, (*mark[:3], 0.7) if mark else _BORDER_SUBTLE)
    if mark:
        pen.dot(left + 15, top + height / 2, 4, mark)
    pen.write(layout, left + before, top + (height - size.height) / 2)


def _cross(pen: _Pen, x: float, strong: bool) -> None:
    pen.dot(x, MIDDLE, 12, _CHOSEN if strong else _BUTTON, _BORDER_SUBTLE if not strong else (*_WHITE[:3], 0.25))
    pen.line(x - 3.8, MIDDLE - 3.8, x + 3.8, MIDDLE + 3.8, 1.8, _GREY if not strong else _WHITE)
    pen.line(x + 3.8, MIDDLE - 3.8, x - 3.8, MIDDLE + 3.8, 1.8, _GREY if not strong else _WHITE)


def _microphone(pen: _Pen, x: float, y: float, colour: _Colour = _WHITE) -> None:
    pen.box(x - 3.2, y - 9, 6.4, 11, 3.2, colour)
    pen.ring(x, y - 1, 7.4, 1.8, lower_half=True, colour=colour)
    pen.line(x, y + 6.5, x, y + 9.5, 1.8, colour)
    pen.line(x - 4, y + 9.5, x + 4, y + 9.5, 1.8, colour)


def _border(strong: bool) -> _Colour:
    return (*_WHITE[:3], 0.28) if strong else _BORDER_SUBTLE


# ---- small parts ----
def _rgba(colour: _Colour) -> Gdk.RGBA:
    result = Gdk.RGBA()
    result.red, result.green, result.blue, result.alpha = colour
    return result


def _stop(offset: float, colour: _Colour) -> Gsk.ColorStop:
    stop = Gsk.ColorStop()
    stop.offset = offset
    stop.color = _rgba(colour)
    return stop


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

    def voice_glow(
        self,
        x: float,
        y: float,
        width: float,
        height: float,
        corner: float,
        recording: bool,
        transcribing: bool,
        silent: bool,
        level: float,
        phase: float,
    ) -> None:
        """Draw Android-style bottom-edge sound-reactive bloom or transcribing beam."""
        if width <= 0 or height <= 0:
            return
        inside = _rectangle(x, y, width, height)
        outline = Gsk.RoundedRect()
        outline.init_from_rect(inside, min(corner, width / 2, height / 2))
        self._canvas.push_rounded_clip(outline)
        try:
            primary = _AMBER if (recording and silent) else _TEAL
            secondary = (0.96, 0.62, 0.04, 1) if (recording and silent) else _SKY
            transparent = (0.0, 0.0, 0.0, 0.0)
            edge_rect = _rectangle(x, y + height - 2.5, width, 2.5)

            if transcribing:
                sweep_x = x + width * (0.5 + 0.34 * math.sin(phase))
                beam_r = max(24.0, width * 0.28)
                self._canvas.append_radial_gradient(
                    inside,
                    Graphene.Point().init(sweep_x, y + height * 1.02),
                    beam_r,
                    beam_r * 0.85,
                    0.0,
                    1.0,
                    [
                        _stop(0.0, (*_WHITE[:3], 0.22)),
                        _stop(0.35, (*primary[:3], 0.34)),
                        _stop(0.7, (*secondary[:3], 0.14)),
                        _stop(1.0, transparent),
                    ],
                )
                self._canvas.append_linear_gradient(
                    edge_rect,
                    Graphene.Point().init(sweep_x - beam_r * 0.65, y + height),
                    Graphene.Point().init(sweep_x + beam_r * 0.65, y + height),
                    [
                        _stop(0.0, transparent),
                        _stop(0.28, (*primary[:3], 0.38)),
                        _stop(0.5, (*_WHITE[:3], 0.55)),
                        _stop(0.72, (*primary[:3], 0.38)),
                        _stop(1.0, transparent),
                    ],
                )
                return

            clamped = max(0.12, min(1.0, level)) if recording else 0.08
            strength = (0.35 + 0.65 * clamped) if recording else 0.18
            base_y = y + height * 1.05
            center_x = x + width * 0.5
            side_r = max(18.0, width * (0.28 + 0.10 * clamped))
            center_r = max(20.0, width * (0.34 + 0.16 * clamped))
            left_x = center_x - width * (0.14 + 0.04 * math.sin(phase))
            right_x = center_x + width * (0.14 + 0.04 * math.cos(phase * 1.1))

            self._canvas.append_radial_gradient(
                inside,
                Graphene.Point().init(left_x, base_y),
                side_r,
                side_r * 0.85,
                0.0,
                1.0,
                [_stop(0.0, (*secondary[:3], 0.26 * strength)), _stop(1.0, transparent)],
            )
            self._canvas.append_radial_gradient(
                inside,
                Graphene.Point().init(right_x, base_y),
                side_r,
                side_r * 0.85,
                0.0,
                1.0,
                [_stop(0.0, (*secondary[:3], 0.24 * strength)), _stop(1.0, transparent)],
            )
            self._canvas.append_radial_gradient(
                inside,
                Graphene.Point().init(center_x, base_y),
                center_r,
                center_r * 0.85,
                0.0,
                1.0,
                [
                    _stop(0.0, (*_WHITE[:3], 0.24 * strength)),
                    _stop(0.45, (*primary[:3], 0.36 * strength)),
                    _stop(1.0, transparent),
                ],
            )
            self._canvas.append_linear_gradient(
                edge_rect,
                Graphene.Point().init(x, y + height),
                Graphene.Point().init(x + width, y + height),
                [
                    _stop(0.0, transparent),
                    _stop(0.3, (*primary[:3], 0.42 * strength)),
                    _stop(0.5, (*_WHITE[:3], 0.52 * strength)),
                    _stop(0.7, (*primary[:3], 0.42 * strength)),
                    _stop(1.0, transparent),
                ],
            )
        finally:
            self._canvas.pop()

    def dot(self, x: float, y: float, radius: float, colour: _Colour, border: _Colour | None = None) -> None:
        """Draw a filled circle."""
        self.box(x - radius, y - radius, 2 * radius, 2 * radius, radius, colour, border)

    def ring(
        self,
        x: float,
        y: float,
        radius: float,
        thickness: float,
        lower_half: bool = False,
        colour: _Colour = _WHITE,
    ) -> None:
        """Draw a circle that is empty inside."""
        self._canvas.push_clip(_rectangle(x - radius, y if lower_half else y - radius, 2 * radius, 2 * radius))
        self.box(x - radius, y - radius, 2 * radius, 2 * radius, radius, None, colour, thickness)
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

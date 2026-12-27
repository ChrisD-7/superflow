"""The pill: a small window at the right edge of the screen.

It runs as a program of its own, on the system's Python, because that is where
GTK is installed. It decides nothing. It shows what the engine reports, and sends
the user's clicks back.

The window goes through X11 on every desktop, also on Wayland, where the X11 part
is called XWayland. GNOME gives Wayland windows no way to choose their own place
or to stay in front.
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from collections import deque

os.environ["GDK_BACKEND"] = "x11"

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkX11", "4.0")
from gi.repository import Gdk, GdkX11, GLib, Gtk

from . import pill_view as view
from .control import ask, watch
from .pill_drawing import BARS, Picture, draw
from .pill_view import HEIGHT, WIDTH, Notices, Status

COLLAPSE_AFTER = 450  # Milliseconds after the mouse has left.
OPEN_FOR = 4000  # Milliseconds that the pill stays open after it opened by itself, if the mouse does not come.
CLOSE_MENU_AFTER = 1200  # The same for the menu. The desktop does not tell the pill about clicks elsewhere.
FRAME = 50  # Milliseconds between two pictures while the bars move by themselves.
DRAG_FROM = 6  # Pixels. A shorter move is a click with a shaky hand.
MARGIN = 16  # Pixels that stay free at the top and the bottom of the screen.

STYLE = b"""
window, window.background { background: none; box-shadow: none; }
popover.pill-menu contents {
    background-color: #171a21; color: #e8eef5; border: 1px solid #2b3340; border-radius: 10px; padding: 6px;
}
popover.pill-menu button {
    background: transparent; color: #e8eef5; border: none; border-radius: 6px; padding: 6px 12px; font-size: 13px;
}
popover.pill-menu button:hover { background-color: #252b36; }
"""


class _WindowAttributes(ctypes.Structure):
    """XSetWindowAttributes from Xlib.h."""

    _fields_ = [
        ("background_pixmap", ctypes.c_ulong),
        ("background_pixel", ctypes.c_ulong),
        ("border_pixmap", ctypes.c_ulong),
        ("border_pixel", ctypes.c_ulong),
        ("bit_gravity", ctypes.c_int),
        ("win_gravity", ctypes.c_int),
        ("backing_store", ctypes.c_int),
        ("backing_planes", ctypes.c_ulong),
        ("backing_pixel", ctypes.c_ulong),
        ("save_under", ctypes.c_int),
        ("event_mask", ctypes.c_long),
        ("do_not_propagate_mask", ctypes.c_long),
        ("override_redirect", ctypes.c_int),
        ("colormap", ctypes.c_ulong),
        ("cursor", ctypes.c_ulong),
    ]


class _Rectangle(ctypes.Structure):
    """XRectangle from Xlib.h."""

    _fields_ = [("x", ctypes.c_short), ("y", ctypes.c_short), ("width", ctypes.c_ushort), ("height", ctypes.c_ushort)]


class _FreeWindow:
    """Takes a window out of the desktop's hands, so it can stay at the edge and in front.

    GTK 4 no longer offers this ("override redirect"), so it is done with X11 itself.
    It must happen before the window is shown for the first time. Otherwise the
    desktop chooses a place for it. All numbers are real pixels of the screen.
    """

    _OVERRIDE_REDIRECT = 1 << 9  # CWOverrideRedirect in X.h.

    def __init__(self, window_id: int):
        self._window = ctypes.c_ulong(window_id)
        self._x11 = ctypes.CDLL("libX11.so.6")
        self._extensions = ctypes.CDLL("libXext.so.6")
        self._x11.XOpenDisplay.restype = ctypes.c_void_p  # Otherwise the address is cut in half.
        self._display = ctypes.c_void_p(self._x11.XOpenDisplay(None))
        if not self._display:
            raise RuntimeError("There is no X11 display.")
        attributes = _WindowAttributes(override_redirect=1)
        self._x11.XChangeWindowAttributes(
            self._display, self._window, ctypes.c_ulong(self._OVERRIDE_REDIRECT), ctypes.byref(attributes)
        )
        self._x11.XSync(self._display, 0)

    def move(self, x: int, y: int) -> None:
        """Move the window."""
        self._x11.XMoveWindow(self._display, self._window, x, y)
        self._x11.XRaiseWindow(self._display, self._window)
        self._x11.XFlush(self._display)

    def remap(self, x: int, y: int) -> None:
        """Unmap, re-apply override-redirect, move, and map raised so XWayland honours overlay placement."""
        attributes = _WindowAttributes(override_redirect=1)
        self._x11.XUnmapWindow(self._display, self._window)
        self._x11.XChangeWindowAttributes(
            self._display, self._window, ctypes.c_ulong(self._OVERRIDE_REDIRECT), ctypes.byref(attributes)
        )
        self._x11.XMoveWindow(self._display, self._window, x, y)
        self._x11.XMapRaised(self._display, self._window)
        self._x11.XFlush(self._display)

    def pointer(self) -> tuple[int, int] | None:
        """Return where the mouse is, in real pixels of the whole desktop, or None."""
        x, y, other = ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
        root, child, mask = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_uint()
        self._x11.XDefaultRootWindow.restype = ctypes.c_ulong
        found = self._x11.XQueryPointer(
            self._display,
            ctypes.c_ulong(self._x11.XDefaultRootWindow(self._display)),
            ctypes.byref(root),
            ctypes.byref(child),
            ctypes.byref(x),
            ctypes.byref(y),
            ctypes.byref(other),
            ctypes.byref(other),
            ctypes.byref(mask),
        )
        return (x.value, y.value) if found else None

    def raise_window(self) -> None:
        """Bring the pill to the front."""
        self._x11.XRaiseWindow(self._display, self._window)
        self._x11.XFlush(self._display)

    def react_only_in(self, x: int, y: int, width: int, height: int) -> None:
        """Let clicks through everywhere else."""
        area = _Rectangle(x, y, width, height)
        for_the_mouse, replace, unsorted = 2, 0, 0  # ShapeInput, ShapeSet and Unsorted in shape.h and X.h.
        self._extensions.XShapeCombineRectangles(
            self._display, self._window, for_the_mouse, 0, 0, ctypes.byref(area), 1, replace, unsorted
        )
        self._x11.XFlush(self._display)


class _Canvas(Gtk.Widget):
    """The part of the window that is drawn by us."""

    def __init__(self, picture: Picture) -> None:
        super().__init__(width_request=WIDTH, height_request=HEIGHT)
        self._picture = picture

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        """Draw the pill. GTK calls this."""
        draw(snapshot, self.get_pango_context(), self._picture)


class PillApp(Gtk.Application):
    """The window, the mouse and the menu."""

    def __init__(self, status: Status) -> None:
        super().__init__(application_id="ai.superflow.EdgePill")
        self._picture = Picture(status)
        self._levels: deque[float] = deque([0.0] * BARS, maxlen=BARS)
        self._notices = Notices()
        self._window: Gtk.Window | None = None
        self._area: _Canvas | None = None
        self._free: _FreeWindow | None = None
        self._y = 0  # Real pixels.
        self._mapped = False
        self._dragging = False
        self._menu: Gtk.Popover | None = None
        self._timers: dict[str, int] = {}

    # ---- the window ----
    def do_activate(self) -> None:
        """Build the window."""
        style = Gtk.CssProvider()
        style.load_from_data(STYLE)
        display = Gdk.Display.get_default()
        Gtk.StyleContext.add_provider_for_display(display, style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        display.get_monitors().connect("items-changed", lambda *_: self._place())

        area = self._area = _Canvas(self._picture)
        self._listen_to_mouse(area)

        window = self._window = Gtk.Window(application=self, title="SuperFlow", decorated=False, resizable=False)
        window.set_default_size(WIDTH, HEIGHT)
        window.set_child(area)
        window.realize()  # The window now exists, but nobody has seen it yet.
        display.sync()
        self._free = _FreeWindow(GdkX11.X11Surface.get_xid(window.get_surface()))
        self._place()
        self._limit_mouse()
        window.connect("map", self._on_map)
        window.present()
        threading.Thread(target=self._follow_engine, daemon=True).start()

    def _on_map(self, _window) -> None:
        if self._mapped or self._free is None:
            return
        self._mapped = True
        x, y = self._target_xy()
        self._y = y
        self._free.remap(x, y)
        self._limit_mouse()
        GLib.timeout_add(150, self._raise_after_map)

    def _raise_after_map(self) -> bool:
        self._place()
        self._limit_mouse()
        return False

    def _target_xy(self) -> tuple[int, int]:
        height = self._picture.status["edge_y"]
        x, top, bottom = self._limits()
        return x, max(top, min(bottom, (top + bottom) // 2 if height is None else height))

    def _place(self) -> None:
        """Put the pill at the right edge of its screen."""
        if self._free is None or self._dragging:
            return
        x, self._y = self._target_xy()
        self._free.move(x, self._y)

    def _limits(self) -> tuple[int, int, int]:
        """Return the pill's x, its lowest y and its highest y, in real pixels."""
        screens = self._screens()
        screen = screens[max(1, min(len(screens), self._picture.status["edge_monitor"])) - 1]
        # GTK counts in larger units on a high-resolution screen, but X11 counts in real pixels.
        place, scale = screen.get_geometry(), self._window.get_scale_factor()
        top = (place.y + MARGIN) * scale
        bottom = (place.y + place.height - HEIGHT - MARGIN) * scale
        return (place.x + place.width - WIDTH) * scale, top, max(top, bottom)

    @staticmethod
    def _screens() -> list[Gdk.Monitor]:
        return list(Gdk.Display.get_default().get_monitors())

    def _limit_mouse(self) -> None:
        """Let clicks through wherever nothing is drawn."""
        if self._free:
            area, scale = view.reach(self._picture.status, self._picture.hovered), self._window.get_scale_factor()
            self._free.react_only_in(*(scale * number for number in (area.x, area.y, area.width, area.height)))

    # ---- what the engine reports ----
    def _follow_engine(self) -> None:
        for status in watch():
            GLib.idle_add(self._show, status)
        GLib.idle_add(self.quit)  # The app has ended.

    def _show(self, status: Status) -> bool:
        before, self._picture.status = self._picture.status, status
        if status["state"] == "recording":
            self._levels.append(status["level"])
        else:
            self._levels.extend([0.0] * BARS)
        self._picture.levels = list(self._levels)
        self._notices.add(status["notices"])
        self._turn_notices()
        if status["state"] in ("transcribing", "writing"):
            self._every("move", FRAME, self._move_bars)
        if any(status[name] != before[name] for name in ("edge_y", "edge_monitor")):
            self._place()
        if status["state"] != "idle" and self._free:
            self._free.raise_window()
        if view.is_called(before, status):
            self._open_by_itself()
        self._redraw()
        return GLib.SOURCE_REMOVE

    def _open_by_itself(self) -> None:
        """Come to the screen with the mouse, open, and stay open for a moment."""
        if self._free is None or self._dragging:
            return
        if not self._picture.status["pinned"] and (mouse := self._free.pointer()):
            scale = self._window.get_scale_factor()
            places = [screen.get_geometry() for screen in self._screens()]
            sizes = [(p.x * scale, p.y * scale, p.width * scale, p.height * scale) for p in places]
            screen = view.screen_under(*mouse, sizes)
            if screen and screen != self._picture.status["edge_monitor"]:
                self._picture.status |= {"edge_monitor": screen, "edge_y": None}  # So it does not jump back meanwhile.
                self._place()
                self._send("move", screen=screen, height=None)
        self._picture.hovered, self._picture.zone = True, ""
        self._free.raise_window()
        self._forget_timer("collapse")
        self._every("collapse", OPEN_FOR, self._collapse)

    def _move_bars(self) -> bool:
        if self._picture.status["state"] not in ("transcribing", "writing"):
            return False
        if Gtk.Settings.get_default().get_property("gtk-enable-animations"):
            self._picture.time = time.monotonic()
            self._area.queue_draw()
        return True

    def _turn_notices(self) -> bool:
        if self._picture.status["state"] == "idle":  # Otherwise the capsule is in the way.
            wait = self._notices.turn(time.time())
            self._picture.notice = self._notices.current
            self._forget_timer("notice")
            if wait:
                self._every("notice", int(wait * 1000), self._turn_notices)
            self._redraw()
        return False

    def _redraw(self) -> None:
        self._limit_mouse()
        if self._area:
            self._area.queue_draw()

    # ---- timers, one of each kind ----
    def _every(self, name: str, milliseconds: int, action) -> None:
        """Run an action again and again, until it returns False."""
        if name in self._timers:
            return

        def run() -> bool:
            timer = self._timers.get(name)
            again = action()
            if not again and self._timers.get(name) == timer:
                del self._timers[name]
            return again

        self._timers[name] = GLib.timeout_add(milliseconds, run)

    def _forget_timer(self, name: str) -> None:
        if name in self._timers:
            GLib.source_remove(self._timers.pop(name))

    # ---- the mouse ----
    def _listen_to_mouse(self, area: _Canvas) -> None:
        motion = Gtk.EventControllerMotion()
        motion.connect("enter", self._on_motion)
        motion.connect("motion", self._on_motion)
        motion.connect("leave", self._on_leave)
        click = Gtk.GestureClick(button=Gdk.BUTTON_PRIMARY)
        click.connect("released", self._on_click)
        right_click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        right_click.connect("pressed", self._on_right_click)
        drag = Gtk.GestureDrag(button=Gdk.BUTTON_PRIMARY)
        drag.connect("drag-update", self._on_drag)
        drag.connect("drag-end", self._on_drag_end)
        for controller in (motion, drag, click, right_click):
            area.add_controller(controller)

    def _on_motion(self, _controller, x: float, y: float) -> None:
        self._forget_timer("collapse")
        zone = view.zone(x, y, self._picture.status, True)
        if not self._picture.hovered or zone != self._picture.zone:
            self._picture.hovered, self._picture.zone = True, zone
            self._redraw()

    def _on_leave(self, _controller) -> None:
        self._every("collapse", COLLAPSE_AFTER, self._collapse)
        if self._menu:
            self._close_menu_soon()

    def _collapse(self) -> bool:
        if self._menu is None and not self._dragging:
            self._picture.hovered, self._picture.zone = False, ""
            self._redraw()
        return False

    def _on_click(self, _gesture, _count: int, x: float, y: float) -> None:
        if self._dragging:
            return
        zone = view.zone(x, y, self._picture.status, self._picture.hovered)
        if zone == "mic" and self._picture.status["model_state"] == "missing":
            self._send("hub", page="models")
        elif zone:
            self._send({"mic": "toggle"}.get(zone, zone))

    @staticmethod
    def _send(command: str, **details) -> None:
        """Send a command without making the pill wait for the answer."""
        threading.Thread(target=ask, args=(command,), kwargs=details, daemon=True).start()

    # ---- moving the pill ----
    def _on_drag(self, _gesture, across: float, down: float) -> None:
        if self._picture.status["pinned"]:
            return
        if not self._dragging and (abs(down) < DRAG_FROM or abs(down) < abs(across)):
            return
        self._dragging = True
        x, top, bottom = self._limits()
        # The window follows the mouse, so `down` is what is still missing, and not the whole way.
        self._y = max(top, min(bottom, self._y + round(down * self._window.get_scale_factor())))
        self._free.move(x, self._y)

    def _on_drag_end(self, _gesture, _across: float, _down: float) -> None:
        if self._dragging:
            screen = max(1, min(len(self._screens()), self._picture.status["edge_monitor"]))
            self._picture.status |= {"edge_y": self._y, "edge_monitor": screen}  # So it does not jump back meanwhile.
            self._send("move", screen=screen, height=self._y)
            # The click arrives after this, and must still know that it was a drag.
            GLib.idle_add(self._end_drag)

    def _end_drag(self) -> bool:
        self._dragging = False
        return GLib.SOURCE_REMOVE

    # ---- the menu ----
    def _on_right_click(self, _gesture, _count: int, x: float, y: float) -> None:
        if self._menu:
            self._menu.popdown()
            return
        names = [f"Screen {number} ({screen.get_connector()})" for number, screen in enumerate(self._screens(), 1)]
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        menu = self._menu = Gtk.Popover(child=box, has_arrow=False)
        menu.add_css_class("pill-menu")
        menu.set_parent(self._area)
        mouse = Gdk.Rectangle()
        mouse.x, mouse.y, mouse.width, mouse.height = int(x), int(y), 1, 1
        menu.set_pointing_to(mouse)
        for words, command, details in view.menu(self._picture.status, names):
            button = Gtk.Button(label=words)
            button.get_child().set_xalign(0)
            button.connect("clicked", self._on_menu_click, command, details)
            box.append(button)
        motion = Gtk.EventControllerMotion()
        motion.connect("enter", lambda *_: self._forget_timer("menu"))
        motion.connect("leave", lambda *_: self._close_menu_soon())
        menu.add_controller(motion)
        menu.connect("closed", self._on_menu_closed)
        menu.popup()

    def _close_menu_soon(self) -> None:
        def close() -> bool:
            if self._menu:
                self._menu.popdown()
            return False

        self._every("menu", CLOSE_MENU_AFTER, close)

    def _on_menu_click(self, _button, command: str, details: dict) -> None:
        self._menu.popdown()
        self._send(command, **details)

    def _on_menu_closed(self, menu: Gtk.Popover) -> None:
        self._menu = None
        self._forget_timer("menu")
        GLib.idle_add(menu.unparent)
        self._on_leave(None)


def main() -> int:
    """Show the pill until the app ends."""
    status = ask("status")
    if status is None:
        print("SuperFlow is not running.", file=sys.stderr)
        return 1
    return PillApp(status).run(None)


if __name__ == "__main__":
    sys.exit(main())

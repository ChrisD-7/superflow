"""What the pill shows and what a click does (findings M13, M17, M22, H15)."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from superflow import pill_view as view
from superflow.pill_view import HEIGHT, WIDTH, Notices

IDLE = {
    "state": "idle",
    "hotkey": "Super+Alt+F",
    "seconds": 0,
    "level": 0,
    "silent": False,
    "notices": [],
    "unfinished": 0,
    "meeting": "idle",
    "meeting_seconds": 0,
    "meeting_progress": None,
    "model_state": "ready",
    "pinned": False,
    "edge_monitor": 1,
    "edge_y": None,
}
STATES = {
    "idle": {},
    "no model": {"model_state": "missing"},
    "recording": {"state": "recording", "seconds": 65, "level": 0.5},
    "silent": {"state": "recording", "silent": True},
    "transcribing": {"state": "transcribing"},
    "writing": {"state": "writing"},
    "meeting": {"meeting": "recording", "meeting_seconds": 754},
    "notes": {"meeting": "transcribing", "meeting_progress": 0.4},
}


def zone(x, y, hovered=True, **changes):
    return view.zone(x, y, IDLE | changes, hovered)


def test_each_button_is_where_it_is_drawn():
    assert zone(view.BUTTON_X, view.MIC_Y) == "mic"
    assert zone(view.BUTTON_X, view.MEETING_Y) == "meeting"
    assert zone(view.CHEVRON_X, view.MEETING_Y) == "hub"
    assert zone(view.BUTTON_X, view.MIC_Y, hovered=False) == ""  # The first touch only opens the pill.
    assert zone(view.STOP_X, view.MIDDLE, state="recording") == "stop"
    assert zone(view.CANCEL_X, view.MIDDLE, state="recording") == "cancel"
    assert zone(WIDTH - 150, view.MIDDLE, state="recording") == "stop"  # The whole capsule is a button.
    assert zone(view.STOP_X, view.MIDDLE, state="transcribing") == "cancel"
    assert zone(view.STOP_X, view.MIDDLE, state="writing") == ""


@pytest.mark.parametrize("hovered", [True, False])
@pytest.mark.parametrize("changes", STATES.values(), ids=STATES)
def test_nothing_can_be_clicked_outside_the_part_that_reacts(changes, hovered):
    status = IDLE | changes
    reach = view.reach(status, hovered)
    assert reach.x >= 0 and reach.y >= 0 and reach.x + reach.width <= WIDTH and reach.y + reach.height <= HEIGHT
    for x in range(0, WIDTH, 3):
        for y in range(0, HEIGHT, 3):
            assert reach.holds(x, y) or not view.zone(x, y, status, hovered) or x > WIDTH - 3


def test_the_words():
    assert view.label(IDLE | STATES["recording"]) == "1:05"
    assert view.label(IDLE | STATES["silent"]) == "I cannot hear you"
    assert view.label(IDLE | {"state": "transcribing", "model_state": "loading"}) == "Loading model"
    assert view.tooltip(IDLE | STATES["meeting"], "") == ("Meeting 12:34", "Stop")
    assert view.tooltip(IDLE | STATES["notes"], "meeting") == ("Writing the last notes, 40%", "")
    assert view.tooltip(IDLE | STATES["no model"], "mic") == ("Choose a speech model first", "")
    assert view.needs_attention(IDLE | {"unfinished": 1})
    assert not view.needs_attention(IDLE)


def test_the_menu_offers_only_what_is_possible():
    def commands(screens=("A",), **changes):
        return [command for _, command, _ in view.menu(IDLE | changes, list(screens))]

    assert commands() == ["hub", "toggle", "paste", "meeting", "pin", "quit"]
    assert commands(unfinished=2) == ["hub", "toggle", "paste", "retry", "meeting", "pin", "quit"]
    assert commands(state="recording") == ["hub", "stop", "cancel", "meeting", "pin", "quit"]
    assert commands(state="writing") == ["hub", "meeting", "pin", "quit"]
    moves = [details for _, command, details in view.menu(IDLE, ["A", "B"]) if command == "move"]
    assert moves == [{"screen": 1}, {"screen": 2}]


def notice(number, time, problem=False):
    return {"number": number, "text": f"n{number}", "problem": problem, "time": time}


def test_messages_take_turns():
    notices = Notices()
    notices.add([notice(1, 95), notice(2, 100)])
    assert notices.turn(100.5) == 2.5  # The first one is too old.
    assert notices.current["text"] == "n2"
    notices.add([notice(2, 100), notice(3, 101, problem=True)])
    notices.turn(102)
    assert notices.current["text"] == "n2"
    assert notices.turn(103) == 8
    assert notices.current["text"] == "n3"
    notices.add([notice(4, 104)])
    assert notices.turn(104) == pytest.approx(1.5)  # A problem stays long, but does not hold up the next message.
    notices.turn(105.5)
    assert notices.current["text"] == "n4"
    assert notices.turn(108) == 0
    assert notices.current is None


def test_a_problem_waits_for_the_end_of_a_long_dictation():
    notices = Notices()
    notices.add([notice(1, 100), notice(2, 100, problem=True)])
    notices.turn(130)
    assert notices.current["text"] == "n2"


DRAW = """
import json, sys
sys.path.append(sys.argv[1])
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Graphene, Gsk, Gtk, PangoCairo
from superflow.pill_drawing import Picture, draw
from superflow.pill_view import HEIGHT, WIDTH
renderer = Gsk.CairoRenderer()
renderer.realize(None)
fonts = PangoCairo.FontMap.get_default().create_context()
for status, hovered, zone, notice in json.load(sys.stdin):
    canvas = Gtk.Snapshot()
    draw(canvas, fonts, Picture(status, hovered, zone, notice, [0, 0.2, 0.5, 0.9, 1]))
    picture = canvas.to_node()
    drawn = picture.get_bounds()
    print(json.dumps([drawn.get_x(), drawn.get_y(), drawn.get_width(), drawn.get_height()]))
    renderer.render_texture(picture, Graphene.Rect().init(0, 0, WIDTH, HEIGHT))
renderer.unrealize()
"""


def test_every_state_can_be_drawn_and_fits_into_the_window():
    """This runs on the system's Python, like the pill itself, but without a screen."""
    look = "import gi; gi.require_version('Gtk', '4.0'); from gi.repository import Gtk"
    if subprocess.run(["/usr/bin/python3", "-c", look], capture_output=True).returncode:
        pytest.skip("GTK 4 for Python is not installed")
    long = {"text": "The speech model could not be started, and this goes on and on. " * 9, "problem": True}
    pictures = [
        (IDLE | changes, hovered, zone, message)
        for changes in STATES.values()
        for hovered, zone in [(False, ""), (True, "mic"), (True, "meeting"), (True, "hub"), (True, "cancel")]
        for message in (None, {"text": "4 words", "problem": False}, long)
    ]
    done = subprocess.run(
        ["/usr/bin/python3", "-c", DRAW, str(Path(view.__file__).parents[1])],
        input=json.dumps(pictures),
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    boxes = [json.loads(line) for line in done.stdout.splitlines()]
    assert len(boxes) == len(pictures)
    for (status, *_), (x, y, width, height) in zip(pictures, boxes, strict=True):
        assert x >= 0 and y >= 0 and x + width <= WIDTH + 1 and y + height <= HEIGHT, status


def test_the_pill_needs_nothing_from_our_own_environment():
    """The system's Python may be older, and has none of our packages."""
    if not Path("/usr/bin/python3").exists() or sys.executable == "/usr/bin/python3":
        pytest.skip("There is no separate system Python")
    code = "import sys; sys.path.append(sys.argv[1]); import superflow.control, superflow.pill_view"
    done = subprocess.run(
        ["/usr/bin/python3", "-I", "-c", code, str(Path(view.__file__).parents[1])], capture_output=True
    )
    assert done.returncode == 0, done.stderr


def test_the_screen_under_the_mouse():
    screens = [(0, 0, 1920, 1080), (1920, 0, 2560, 1440)]
    assert view.screen_under(100, 100, screens) == 1
    assert view.screen_under(1920, 10, screens) == 2
    assert view.screen_under(4479, 1439, screens) == 2
    assert view.screen_under(5000, 10, screens) == 0


def test_the_pill_opens_only_when_it_is_called_again():
    assert view.is_called({"pill_calls": 0}, {"pill_calls": 1})
    assert not view.is_called({"pill_calls": 2}, {"pill_calls": 2})
    assert not view.is_called({}, {})  # An older app that does not know about it.

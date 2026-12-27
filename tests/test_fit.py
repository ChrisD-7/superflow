"""The estimates of how well each model suits a computer."""

import pytest

from superflow.speech import fit
from superflow.speech.catalogue import DEFAULT_MODEL, MODELS
from superflow.speech.fit import GB, Computer, rate

LAPTOP = Computer(threads=16, free_memory=8 * GB, free_disk=100 * GB)
NANO, TURBO = MODELS[DEFAULT_MODEL], MODELS["large-v3-turbo"]


def test_without_any_test_the_published_speed_is_used():
    assert rate(NANO, LAPTOP, {}, graphics=False).rating == "Instant"
    assert rate(TURBO, LAPTOP, {}, graphics=False).rating == "Too slow"


def test_fewer_processor_threads_are_slower():
    small = Computer(threads=2, free_memory=8 * GB, free_disk=100 * GB)
    assert rate(NANO, small, {}, False).wait == pytest.approx(rate(NANO, LAPTOP, {}, False).wait * 8)


def test_one_test_improves_all_estimates():
    speeds = {NANO.id: {"Processor": NANO.speed * 5}}
    assert rate(TURBO, LAPTOP, speeds, False).wait == pytest.approx(10 / (TURBO.speed * 5))
    assert rate(TURBO, LAPTOP, speeds, False).rating == "Good"


def test_a_real_measurement_wins():
    fitness = rate(TURBO, LAPTOP, {TURBO.id: {"Processor": 1.0, "NVIDIA graphics card": 50.0}}, True)
    assert (fitness.rating, fitness.wait) == ("Instant", 0.2)
    assert "NVIDIA graphics card" in fitness.why


def test_graphics_speeds_say_nothing_about_the_processor():
    speeds = {NANO.id: {"NVIDIA graphics card": 500.0}}
    assert rate(TURBO, LAPTOP, speeds, False) == rate(TURBO, LAPTOP, {}, False)


def test_too_little_memory_or_disk():
    assert rate(TURBO, Computer(16, 2 * GB, 100 * GB), {}, False).rating == "Too big"
    assert rate(TURBO, Computer(16, 2 * GB, 100 * GB), {}, True).rating == "Not tested"
    assert rate(NANO, Computer(16, 8 * GB, 0.1 * GB), {}, False).rating == "No space"


def test_unknown_speed_is_not_guessed():
    assert rate(MODELS["tiny"], LAPTOP, {}, False).rating == "Not tested"


def test_this_computer_is_readable():
    computer = fit.this_computer()
    assert computer.threads >= 1
    assert computer.free_memory > 0
    assert computer.free_disk > 0

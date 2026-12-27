"""How well each model suits this computer.

Computers differ, but a computer that is twice as fast with one model is about
twice as fast with the others. So one real measurement is enough to estimate all
models. SuperFlow measures the first model right after its download.

In tests with 30 published results, 29 estimates were within 1.5 times the real speed.
"""

from __future__ import annotations

import os
import shutil
import statistics
from dataclasses import dataclass
from pathlib import Path

from ..paths import data_dir
from . import store
from .catalogue import MODELS, Model

GB = 1e9
WORKING_MEMORY = 1.0 * GB  # On top of the file size, measured with Cohere Nano and five minutes of speech.
USABLE_MEMORY = 0.7  # Leave room for the browser and everything else.
PUBLISHED_THREADS = 16  # The laptop on which the published speeds were measured.
SPEECH_SECONDS = 10  # Ratings describe the wait after ten seconds of speech.
RATINGS = ((1.0, "Instant"), (3.0, "Good"), (10.0, "Slow"))


@dataclass(frozen=True)
class Computer:
    """The parts of a computer that matter for speech models."""

    threads: int
    free_memory: float
    free_disk: float


@dataclass(frozen=True)
class Fit:
    """How well one model suits one computer."""

    rating: str
    why: str
    wait: float | None = None  # Seconds after ten seconds of speech.


def this_computer() -> Computer:
    """Look at this computer."""
    memory = 0.0
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable"):
            memory = int(line.split()[1]) * 1024.0
    return Computer(len(os.sched_getaffinity(0)), memory, shutil.disk_usage(data_dir()).free)


def rate(model: Model, computer: Computer, speeds: dict[str, dict[str, float]], graphics: bool) -> Fit:
    """Say how well a model will run. `speeds` are the measurements made on this computer."""
    size = sum(file.size for file in model.files if file.device != "graphics")
    if not store.is_installed(model) and size > computer.free_disk:
        return Fit("No space", f"Needs {size / GB:.1f} GB on the disk.")
    if tested := speeds.get(model.id):
        device, speed = max(tested.items(), key=lambda item: item[1])
        wait = SPEECH_SECONDS / speed
        return Fit(_rating(wait), f"Tested on this computer: {device}.", wait)
    if graphics:
        return Fit("Not tested", "Your graphics card can run it. The speed is measured after the download.")
    if (needed := size + WORKING_MEMORY) > computer.free_memory * USABLE_MEMORY:
        return Fit("Too big", f"Needs about {needed / GB:.1f} GB of free memory.")
    if model.speed is None:
        return Fit("Not tested", "Nobody has published its speed. It is measured after the download.")

    compared = [
        tested["Processor"] / other.speed
        for other in MODELS.values()
        if other.speed and "Processor" in (tested := speeds.get(other.id, {}))
    ]
    if compared:
        wait = SPEECH_SECONDS / (model.speed * statistics.geometric_mean(compared))
        # Rate the slow end, so the app never promises too much.
        return Fit(_rating(wait * 1.5), "Estimated from a test with another model on this computer.", wait)
    wait = SPEECH_SECONDS / (model.speed * min(1, computer.threads / PUBLISHED_THREADS))
    return Fit(_rating(wait * 2), "A rough guess. It is measured after the download.", wait)


def _rating(wait: float) -> str:
    return next((name for limit, name in RATINGS if wait <= limit), "Too slow")

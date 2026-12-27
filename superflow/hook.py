"""The user's own program that can change a dictation right before it is written.

Put an executable file at ~/.local/share/superflow/hooks/transcription. SuperFlow
gives it the text on its standard input and writes what it prints instead. One
newline at the end is removed, and nothing printed means nothing is written. If
the program fails, or takes longer than 30 seconds, the text stays as it was.
"""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path

from .paths import data_dir

log = logging.getLogger(__name__)

LONGEST = 30  # Seconds.


def hook_file() -> Path:
    """Return where the user's program must be."""
    return data_dir() / "hooks" / "transcription"


def apply_hook(text: str) -> str:
    """Return the text as the user's program changed it, or unchanged if there is no program or it failed."""
    program = hook_file()
    if not text or not program.is_file() or not os.access(program, os.X_OK):
        return text
    try:
        done = subprocess.run(
            [str(program)], input=text.encode(), capture_output=True, timeout=LONGEST, cwd=program.parent, check=True
        )
    except subprocess.TimeoutExpired:
        log.warning("The transcription hook took longer than %s seconds, so the text stays as it was", LONGEST)
        return text
    except (OSError, subprocess.CalledProcessError) as error:
        # Only the reason goes to the log, never the text: the log must not contain the user's words.
        log.warning("The transcription hook failed (%s), so the text stays as it was", type(error).__name__)
        return text
    changed = done.stdout.decode(errors="replace")
    return changed.removesuffix("\n")

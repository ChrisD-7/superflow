# Contributing to SuperFlow

Thanks for helping build SuperFlow! To keep `master` working cleanly for everyone:

## Branch & PR Workflow
1. Always branch off `master`:
   ```bash
   git checkout master && git pull origin master
   git checkout -b feat/your-change-name
   ```
2. Keep commits focused and clear.
3. Run the tests and the style check before pushing. GitHub runs them too:
   ```bash
   source .venv/bin/activate && pip install -e ".[dev]"
   pytest
   ruff check && ruff format
   ```
4. Open a Pull Request targeting `master` and request review from your collaborator (`@ChrisD-7` / `@techjoyc`).

## Adding a speech model
If `onnx-asr` or faster-whisper can already run it, no code is needed:
1. Add an entry to [`superflow/speech/catalogue.json`](superflow/speech/catalogue.json), with the exact revision on Hugging Face. Check that the license allows commercial use.
2. Run `python tools/refresh_catalogue.py --write`. It fills in the sizes and fingerprints of the files.

A new engine is a class in [`superflow/speech/engines.py`](superflow/speech/engines.py) with `runs_on` and `hear()`. It only ever runs inside the locked worker.

## Before a release
The tests use stand-ins for everything that belongs to a real computer. So please try these by hand, on GNOME and on COSMIC:
1. `./install.sh` on a computer, or in a virtual machine, that never had SuperFlow.
2. Press the hotkey, speak a sentence, and press it again. Do this in a text editor, a browser and a terminal.
3. Copy something first, and check that it is still in the clipboard afterwards.
4. Record a meeting of a few minutes, and listen to it in the Hub.
5. Unplug the microphone while you dictate.
6. Log out and in again.
7. If you have a graphics card, look at `superflow doctor` and at the measured speed on the Models page.

The version number is only in `superflow/__init__.py`.

## Adding a desktop
A desktop that can set the hotkey is a class in [`superflow/desktop.py`](superflow/desktop.py) with `keys()`, `install()` and `remove()`. Refuse keys that already do something else if the desktop can tell you.

## Guidelines
- Never commit personal paths, API keys, tokens, transcripts, or third-party app screenshots.
- Every address of the Hub needs the secret cookie. Only change that with a test in `tests/test_hub.py`.
- Keep UI zero-CDN (works 100% offline).

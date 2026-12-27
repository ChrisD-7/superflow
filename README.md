# SuperFlow

SuperFlow turns speech into text in any Linux app, and records and transcribes meetings. Everything runs on your
own computer: no account, no cloud, no subscription.

A small **pill** at the edge of the screen starts and stops everything. The **Hub** is a window with your dictations,
meetings, notes, models and settings, in light or dark colors.

![SuperFlow Hub Home](docs/hub-home.png)

![The pill while it waits, when the mouse is near, during a dictation and during a meeting](docs/pill.png)

![SuperFlow Insights](docs/hub-insights.png)

---

## Features

- **Accurate and quick on ordinary computers:**
  - The recommended model, Cohere Transcribe 2 Nano, knows 14 languages and is a 490 MB download.
  - SuperFlow uses your graphics card if it can, and the processor if not. You do not have to choose.
  - The **Models** page says how well each model suits your computer.
  - Whisper models are there too, with `superflow add whisper`.
- **Safe by design:** Every model file is checked against its published fingerprint. The speech engine runs in a
  locked process that cannot see your files or use the internet.
- **A pill that stays out of the way:**
  - It is a thin handle until the mouse comes near. Then it shows a button for dictation and one for meetings.
  - While you speak, its bars follow your real voice, and it tells you if it cannot hear you.
  - Drag it to any height, or right-click it for the menu. Clicks next to it reach the app behind it.
- **The Hub**, with pages for Home, Meetings, Models, Insights, Dictionary, Snippets, Scratchpad and Settings.
- **Nothing gets lost:** If something goes wrong, your recording is kept and can be tried again.
- **You decide what is kept:** The sound of a dictation is deleted as soon as its text is ready. The text stays for as
  long as you want, or not at all.

---

## Quick Start

SuperFlow runs on 64-bit Linux with PipeWire. It is tested on Ubuntu 24.04, Debian 13, Fedora 43 and Pop!_OS 24.04 (COSMIC).
Download it from the [Releases page](https://github.com/ChrisD-7/superflow/releases). It brings its own Python and
speech engine.

| Your Linux | Download | Install |
|---|---|---|
| Ubuntu, Debian, Pop!_OS, Mint | `superflow_VERSION_amd64.deb` | Double-click it, or run `sudo apt install ./superflow_VERSION_amd64.deb` |
| Fedora, openSUSE | `superflow-VERSION-1.x86_64.rpm` | Run `sudo dnf install ./superflow-VERSION-1.x86_64.rpm` |
| Any other | `superflow-VERSION-linux-x86_64.tar.gz` | Unpack it, then run `./install.sh` in its folder |

Then start SuperFlow from your app menu, or run `superflow run`. At the first start, a welcome page opens. It guides you
through four steps: download the recommended speech model (490 MB), allow SuperFlow to write for you, set a hotkey, and
start at login. If something else is missing, the page says what to install.

To check a download, compare it with the `SHA256SUMS` file of the release: `sha256sum -c SHA256SUMS-VERSION`.

### From the source code

For development, or on a computer that the downloads do not suit, you need Python 3.11 or newer and git:

```bash
git clone https://github.com/ChrisD-7/superflow.git
cd superflow
./install.sh
superflow run
```

`install.sh` puts SuperFlow's Python parts into the folder `.venv`, and nothing anywhere else. Then it looks at your
computer and gets what is missing. It shows every command that needs administrator rights and asks first. At the end it
offers to set the hotkey and to start SuperFlow when you log in.

To build the downloads yourself, run `packaging/build.sh`. It needs uv, git and dpkg-deb, and writes them to `dist/`.

| If you want to | Run |
|---|---|
| See what works and what is missing | `superflow doctor` |
| Repeat the set-up | `superflow setup`, or Settings > Setup guide in the Hub |
| Use another hotkey | `superflow shortcut install Ctrl+Alt+Space` |
| Use Whisper models | `superflow add whisper`, and `superflow add nvidia` for an NVIDIA graphics card |
| Use a graphics card with the normal speech engine | `superflow add graphics` |
| Remove SuperFlow from your desktop | `superflow uninstall`. It tells you where your words are, and keeps them |

SuperFlow can set the hotkey on GNOME and COSMIC. On other desktops, `superflow doctor` tells you which command to
enter in the system settings.

**If you used an older version:** its guide let every program on your computer read all that you type, including
passwords. `./install.sh` notices this and offers to end it.

---

## CLI Reference

| Command | Description |
|---|---|
| `superflow run` | Start SuperFlow and show the pill |
| `superflow app` / `hub` | Open the Hub |
| `superflow settings` | Open the Hub's settings |
| `superflow toggle` / `stop` | Start or finish a dictation |
| `superflow cancel` | Throw the current dictation away |
| `superflow retry` | Try dictations again that have no text yet |
| `superflow paste` | Write the last dictation again |
| `superflow meeting` | Start or stop the local meeting recorder |
| `superflow models list` | Show all models, and how well they suit this computer |
| `superflow models pull <id>` | Download a model |
| `superflow models use <id>` | Choose a model |
| `superflow models rm <id>` | Delete a model |
| `superflow models search <words>` | Search Hugging Face for other models |
| `superflow screen <n>` / `pin` | Move the pill to another screen, or keep it where it is |
| `superflow status` / `doctor` | Show what SuperFlow is doing, or check what it needs |
| `superflow setup` | Get what is missing, step by step |
| `superflow add <part>` | Install an optional part. Without a name, it lists them |
| `superflow shortcut install [keys]` | Set the hotkey. Without keys, it is `Super+Alt+F` |
| `superflow shortcut remove\|status` | Remove the hotkey, or show it |
| `superflow uninstall` | Remove the hotkey, the menu entry and the start at login |
| `superflow transcribe <file> [--model ID]` | Turn a sound file into text |
| `superflow file <file>` | Turn a sound file into text and write it into the current app |
| `superflow meeting-file <file>` | Turn a sound file into a meeting with text |
| `superflow quit` | Stop the running SuperFlow instance |

---

## Change the text with your own program

SuperFlow can give each dictation to a program of yours right before it writes the text, for example to translate it,
to fix names, or to add a prefix. Put an executable file at `~/.local/share/superflow/hooks/transcription`. It gets the
text on its standard input, and SuperFlow writes what it prints. One newline at the end is removed. If it prints
nothing, nothing is written. If it fails or takes longer than 30 seconds, SuperFlow writes the original text.

```bash
mkdir -p ~/.local/share/superflow/hooks
printf '#!/bin/sh\nsed "s/super flow/SuperFlow/gI"\n' > ~/.local/share/superflow/hooks/transcription
chmod +x ~/.local/share/superflow/hooks/transcription
```

The history keeps the changed text. Meeting notes do not go through the program.

## Repository Map

| Path | Purpose |
|---|---|
| `install.sh`, `bin/superflow` | Installs SuperFlow, and starts it with the right Python |
| `pyproject.toml` | The package, its optional parts, and the settings for the tests and for ruff |
| `superflow/speech/` | Everything about models: the list, downloads, the locked worker and the computer check |
| `superflow/audio.py`, `text.py`, `hook.py`, `insert.py` | Recording, cleaning up text, the user's own hook, and writing it into other apps |
| `superflow/settings.py`, `history.py`, `notes.py`, `meetings.py` | One module for each kind of saved data |
| `tools/refresh_catalogue.py` | Checks the model list against Hugging Face |
| `superflow/engine.py` | Everything between the hotkey and the text. It has no window |
| `superflow/app.py`, `control.py` | Starting and ending the app, and the private socket for commands |
| `superflow/pill_view.py`, `pill_drawing.py`, `edge_pill.py` | The pill: what it shows, how it looks, and its window |
| `superflow/hub_api.py`, `web/` | The Hub: a private local web server and its pages |
| `superflow/cli.py` | The `superflow` command |
| `superflow/checks.py`, `installer.py` | What `superflow doctor` and `superflow setup` do |
| `superflow/desktop.py` | The hotkey, the app menu and starting at login |
| `tests/` | The tests. They need no microphone, no model and no internet |
| `CONTRIBUTING.md` | Branch/PR workflow and guide to adding new model backends |
| `packaging/` | Builds the downloads: `.tar.gz`, `.deb` and `.rpm`, each with its own Python |

## Running Tests

```bash
source .venv/bin/activate
pip install -e ".[dev]"
pytest
ruff check
```

GitHub runs the same checks for every pull request.

## License

MIT + NO CLAUDE License (MITNC-1.0) (`LicenseRef-MITNC-1.0`). See [LICENSE](LICENSE).

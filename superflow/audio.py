"""Recording the microphone, and reading sound files.

Inside SuperFlow, sound is always the same thing: a numpy array of 16-bit
numbers, one channel, 16,000 per second. Our own recordings are already in that
form, so they are opened straight from the disk without filling the memory. An
hour-long meeting is 115 MB on disk and close to nothing in memory.
"""

from __future__ import annotations

import json
import logging
import shutil
import signal
import struct
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np

from .errors import UserError

log = logging.getLogger(__name__)

RATE = 16_000
START_CHECK = 0.12  # Seconds to wait for a recorder that fails at once.
STALE = 0.5  # Seconds. Older sound says nothing about how loud it is right now.
TAIL = 0.15  # Seconds to keep listening after Stop, so the last word is not cut.
SHORTEST = 0.1  # Seconds. Anything shorter cannot contain a word.


class AudioError(UserError):
    """Sound could not be recorded or read. The message is for the user."""


class NoSound(AudioError):
    """A recording is empty, so there is nothing worth keeping."""


# --------------------------------------------------------------------------
# Recording
# --------------------------------------------------------------------------
class Recorder:
    """Records the microphone into a WAV file with PipeWire's own recorder.

    The file grows while the user talks, so nothing is lost if the app stops.
    """

    def __init__(self, path: Path, source: str = "", capture_sink: bool = False):
        self.path = Path(path)
        self.source = source.strip()
        self.capture_sink = capture_sink
        self._process: subprocess.Popen[bytes] | None = None
        self._errors = tempfile.TemporaryFile()
        self._started = 0.0
        self._size, self._grew = 0, 0.0

    def command(self) -> list[str]:
        """Return the recorder command.

        There is no "-a" (raw sound) here on purpose. The recorder in Ubuntu
        24.04 does not know that option, and stops without recording anything.
        """
        command = ["pw-record", "--format", "s16", "--rate", str(RATE), "--channels", "1"]
        if self.capture_sink:
            command += ["-P", "stream.capture.sink=true"]
        if self.source:
            command += ["--target", self.source]
        return [*command, str(self.path)]

    def start(self) -> None:
        """Start recording, and make sure the recorder really runs."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.unlink(missing_ok=True)
        self.path.touch(mode=0o600)  # Private from the first moment.
        try:
            self._process = subprocess.Popen(self.command(), stdout=subprocess.DEVNULL, stderr=self._errors)
        except FileNotFoundError:
            raise AudioError("The recorder is missing. Install it with: sudo apt install pipewire-bin") from None
        self._started = self._grew = time.monotonic()
        try:
            self._process.wait(START_CHECK)
        except subprocess.TimeoutExpired:
            return
        raise AudioError(self.problem())

    @property
    def seconds(self) -> float:
        """Return how long this recording has been running."""
        return time.monotonic() - self._started if self._started else 0.0

    def problem(self) -> str:
        """Return why recording stopped by itself, or "" if all is well."""
        if self._process is None or self._process.poll() is None:
            return ""
        self._errors.seek(0)
        reason = self._errors.read().decode(errors="replace").strip().splitlines()
        log.error("The recorder stopped with code %s: %s", self._process.returncode, reason)
        detail = f" ({reason[0]})" if reason else ""
        return f"Recording stopped. Check that a microphone is connected.{detail}"

    def without_sound(self) -> float:
        """Return for how many seconds nothing has come from the microphone.

        A silent microphone still sends its silence. If nothing comes at all, it was
        unplugged: PipeWire's recorder does not end then, but waits for another one.
        """
        size = self.path.stat().st_size if self.path.exists() else 0
        if size != self._size:
            self._size, self._grew = size, time.monotonic()
        return time.monotonic() - self._grew

    def level(self) -> float:
        """Return how loud the microphone is right now, from 0 (silent) to 1 (very loud)."""
        if self.without_sound() > STALE:
            return 0.0
        try:
            with self.path.open("rb") as file:
                size = file.seek(0, 2)
                file.seek(max(44, (size - RATE // 5) & ~1))  # The last 100 ms, after the file header.
                newest = np.frombuffer(file.read(RATE // 5), dtype="<i2")
        except (OSError, ValueError):
            return 0.0
        # Loudness is heard in steps of ten, so quiet speech must still move the bars.
        return float(np.clip(1 + np.log10(max(loudness(newest), 1) / 32768) / 3, 0, 1))

    def stop(self) -> Path:
        """Finish the recording and return its file."""
        if self._process is None:
            raise AudioError("Nothing is being recorded.")
        if self._process.poll() is None:
            time.sleep(TAIL)
            self._process.send_signal(signal.SIGINT)  # Lets the recorder finish the file properly.
            try:
                self._process.wait(2)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait()
        self._process = None
        self._errors.close()
        return self.path


def choose_mic_return(current_source: str, preferred_source: str, available_ids: set[str]) -> str | None:
    """Return the preferred mic ID to switch back to once it is reconnected."""
    if current_source or not preferred_source:
        return None
    return preferred_source if preferred_source in available_ids else None


def append_wav(dest: Path, part: Path, gap_seconds: float = 0.0) -> None:
    """Safely append PCM frames from `part` onto `dest` and update WAV header sizes.

    Uses `_wav_layout` to respect arbitrary header chunks, streams in 64 KiB chunks,
    optionally inserts `gap_seconds` of silence frames between segments, and unlinks
    `part` only after `dest` has been flushed and its headers updated.
    """
    chunk_size = 65_536
    if not part.exists():
        return
    try:
        p_kind, p_channels, p_rate, p_bits, p_offset, p_size = _wav_layout(part)
        part_file_size = part.stat().st_size
    except (OSError, NoSound):
        part.unlink(missing_ok=True)
        return
    part_available = max(0, part_file_size - p_offset)
    part_bytes = min(p_size, part_available) if p_size else part_available
    frame_bytes = max(1, (p_bits // 8) * p_channels)
    part_bytes -= part_bytes % frame_bytes
    if part_bytes <= 0:
        part.unlink(missing_ok=True)
        return

    dest_has_pcm = False
    d_offset = 44
    d_rate, d_channels, d_bits = p_rate, p_channels, p_bits
    if dest.exists():
        try:
            d_kind, d_channels, d_rate, d_bits, d_offset, _ = _wav_layout(dest)
            dest_has_pcm = (
                (d_kind, d_channels, d_rate, d_bits) == (p_kind, p_channels, p_rate, p_bits)
                and dest.stat().st_size > d_offset
            )
        except (OSError, NoSound):
            dest_has_pcm = False

    if not dest_has_pcm:
        shutil.move(str(part), str(dest))
        return

    with part.open("rb") as src, dest.open("r+b") as dst:
        dst.seek(0, 2)
        if gap_seconds > 0.0:
            pad_frames = round(gap_seconds * d_rate)
            pad_bytes = pad_frames * frame_bytes
            silence_byte = b"\x80" if d_bits == 8 else b"\x00"
            pad_chunk = silence_byte * min(chunk_size, pad_bytes)
            remaining_pad = pad_bytes
            while remaining_pad > 0:
                to_write = min(len(pad_chunk), remaining_pad)
                dst.write(pad_chunk[:to_write])
                remaining_pad -= to_write

        src.seek(p_offset)
        remaining = part_bytes
        while remaining > 0:
            buf = src.read(min(chunk_size, remaining))
            if not buf:
                break
            dst.write(buf)
            remaining -= len(buf)

        total_size = dst.tell()
        data_size = max(0, total_size - d_offset)
        dst.seek(4)
        dst.write(struct.pack("<I", min(0xFFFFFFFF, max(0, total_size - 8))))
        dst.seek(d_offset - 4)
        dst.write(struct.pack("<I", min(0xFFFFFFFF, data_size)))
        dst.flush()

    part.unlink(missing_ok=True)


def microphones() -> list[dict[str, str]]:
    """Return the microphones to offer, starting with the system's own choice.

    The id is the device's lasting name. PipeWire also has short numbers, but
    those change after a restart and would then point to the wrong device.
    """
    found = [{"id": "", "name": "System default"}]
    for name, label in _pipewire_sources() or _pulse_sources():
        found.append({"id": name, "name": label})
    return found


def _ask(command: list[str]) -> str:
    """Run a small system command and return what it printed, or "" if it failed."""
    if not shutil.which(command[0]):
        return ""
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=3, check=True).stdout
    except (subprocess.SubprocessError, OSError) as error:
        log.warning("Could not ask %s: %s", command[0], error)
        return ""


def _pipewire_sources() -> list[tuple[str, str]]:
    try:
        everything = json.loads(_ask(["pw-dump"]) or "[]")
    except ValueError:
        return []
    found = []
    for item in everything:
        details = (item.get("info") or {}).get("props") or {}
        if details.get("media.class") in ("Audio/Source", "Audio/Source/Virtual") and details.get("node.name"):
            name = str(details["node.name"])
            found.append((name, str(details.get("node.description") or name)))
    return found


def _pulse_sources() -> list[tuple[str, str]]:
    rows = (line.split("\t") for line in _ask(["pactl", "list", "short", "sources"]).splitlines())
    names = [row[1] for row in rows if len(row) > 1 and not row[1].endswith(".monitor")]
    return [(name, name.replace("_", " ")) for name in names]


# --------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------
def read_audio(path: Path) -> np.ndarray:
    """Open a sound file as 16-bit, one channel, 16,000 samples per second.

    WAV files are read directly. Everything else goes through ffmpeg.
    """
    path = Path(path)
    try:
        with path.open("rb") as file:
            head = file.read(12)
    except OSError as error:
        raise AudioError(f"Cannot open {path.name}: {error.strerror}") from None
    if not head:
        raise NoSound(f"{path.name} is empty.")
    is_wav = head[:4] == b"RIFF" and head[8:] == b"WAVE"
    samples = _read_wav(path) if is_wav else _read_with_ffmpeg(path)
    if samples.size < RATE * SHORTEST:
        raise NoSound("There is no sound in this recording. Check that the microphone is on.")
    return samples


def _read_wav(path: Path) -> np.ndarray:
    kind, channels, rate, bits, start, size = _wav_layout(path)
    # A recorder that was cut off never wrote the real length, so trust the file's own size.
    available = path.stat().st_size - start
    size = min(size, available) if size else available
    width = bits // 8
    count = size // (width * channels) * channels
    if not count:
        return np.zeros(0, dtype="<i2")

    if (kind, bits) == (1, 16):
        samples = np.memmap(path, dtype="<i2", mode="r", offset=start, shape=(count,))
        if (channels, rate) == (1, RATE):
            return samples
        sound = samples.astype(np.float32) / 32768
    elif (kind, bits) == (1, 8):
        sound = np.fromfile(path, np.uint8, count, offset=start).astype(np.float32) / 128 - 1
    elif (kind, bits) == (1, 24):
        three = np.fromfile(path, np.uint8, count * 3, offset=start).reshape(-1, 3)
        whole = np.zeros((count, 4), np.uint8)
        whole[:, 1:] = three  # Three bytes become the top of a four-byte number.
        sound = whole.view("<i4").ravel().astype(np.float32) / 2**31
    elif (kind, bits) == (1, 32):
        sound = np.fromfile(path, "<i4", count, offset=start).astype(np.float32) / 2**31
    elif kind == 3 and bits in (32, 64):
        sound = np.fromfile(path, f"<f{width}", count, offset=start).astype(np.float32)
    else:
        return _read_with_ffmpeg(path)

    sound = _resample(sound.reshape(-1, channels).mean(axis=1), rate)
    return (np.clip(sound, -1, 1) * 32767).astype("<i2")


def _wav_layout(path: Path) -> tuple[int, int, int, int, int, int]:
    """Return kind, channels, rate, bits, and where the sound starts and how long it is."""
    layout = None
    with path.open("rb") as file:
        file.seek(12)
        while len(header := file.read(8)) == 8:
            name, size = struct.unpack("<4sI", header)
            if name == b"fmt ":
                detail = file.read(size)
                if len(detail) < 16:
                    break
                kind, channels, rate, _, _, bits = struct.unpack_from("<HHIIHH", detail)
                if kind == 0xFFFE and len(detail) >= 26:  # The real kind is stored further on.
                    kind = struct.unpack_from("<H", detail, 24)[0]
                if channels and rate and bits:
                    layout = (kind, channels, rate, bits)
            elif name == b"data" and layout:
                return (*layout, file.tell(), size)
            else:
                file.seek(size + size % 2, 1)
    raise NoSound(f"{path.name} ends before the sound starts.")


def _resample(sound: np.ndarray, rate: int) -> np.ndarray:
    """Change the number of samples per second to 16,000."""
    if rate == RATE or not sound.size:
        return sound
    if rate > RATE:
        # Remove the sounds that 16,000 samples cannot hold. Otherwise they come back as noise.
        width = 2 * int(16 * rate / RATE) + 1
        steps = np.arange(width) - width // 2
        smooth = np.sinc(steps * RATE / rate * 0.95) * np.hamming(width)
        sound = np.convolve(sound, smooth / smooth.sum(), mode="same")
    moments = np.arange(int(sound.size * RATE / rate)) * (rate / RATE)
    return np.interp(moments, np.arange(sound.size), sound).astype(np.float32)


def _read_with_ffmpeg(path: Path) -> np.ndarray:
    if not shutil.which("ffmpeg"):
        raise AudioError(f"To open {path.name}, SuperFlow needs ffmpeg. Install it with: sudo apt install ffmpeg")
    command = ["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-i", str(path.resolve())]
    command += ["-vn", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"]
    result = subprocess.run(command, capture_output=True)
    if result.returncode:
        log.error("ffmpeg could not read %s: %s", path, result.stderr.decode(errors="replace").strip())
        raise AudioError(f"{path.name} is not a sound file that SuperFlow can open.")
    return np.frombuffer(result.stdout, dtype="<i2")


def read_audio_slice(path: Path, start_sample: int = 0) -> tuple[np.ndarray, int]:
    """Read new 16 kHz mono samples from a growing WAV file starting at `start_sample`."""
    path = Path(path)
    try:
        kind, channels, rate, bits, data_offset, _ = _wav_layout(path)
        file_size = path.stat().st_size
    except (OSError, NoSound):
        return np.zeros(0, dtype="<i2"), start_sample
    if (kind, channels, rate, bits) != (1, 1, RATE, 16):
        try:
            full = _read_wav(path)
        except (OSError, AudioError):
            return np.zeros(0, dtype="<i2"), start_sample
        total = int(full.size)
        if total <= start_sample:
            return np.zeros(0, dtype="<i2"), total
        return np.asarray(full[start_sample:], dtype="<i2").copy(), total
    available_bytes = max(0, file_size - data_offset)
    total_samples = available_bytes // 2
    if total_samples <= start_sample:
        return np.zeros(0, dtype="<i2"), total_samples
    to_read = (total_samples - start_sample) * 2
    try:
        with path.open("rb") as file:
            file.seek(data_offset + start_sample * 2)
            raw = file.read(to_read)
    except OSError:
        return np.zeros(0, dtype="<i2"), start_sample
    actual = len(raw) // 2
    if actual <= 0:
        return np.zeros(0, dtype="<i2"), start_sample
    samples = np.frombuffer(raw[: actual * 2], dtype="<i2").copy()
    return samples, start_sample + actual


# --------------------------------------------------------------------------
# Cutting long recordings
# --------------------------------------------------------------------------
def loudness(samples: np.ndarray) -> float:
    """Return the average loudness (root mean square) of 16-bit sound."""
    return float(np.sqrt(np.mean(np.square(samples, dtype=np.float32)))) if samples.size else 0.0


def split_at_pauses(samples: np.ndarray, longest: float) -> list[tuple[int, int]]:
    """Cut a recording into pieces of at most `longest` seconds, at its quietest moments.

    Nothing is ever thrown away: each piece starts exactly where the last one
    ended. A speech model that is given too much sound at once can skip words
    without saying so, which is why the length matters.
    """
    block = RATE // 50  # 20 ms
    limit = int(longest * RATE)
    pieces, start = [], 0
    while samples.size - start > limit:
        # Look for the pause in the second half, so pieces do not become tiny.
        first = start + limit // 2
        window = np.asarray(samples[first : start + limit], dtype=np.float32)
        blocks = window[: window.size // block * block].reshape(-1, block)
        energy = np.convolve(np.mean(blocks * blocks, axis=1), np.ones(15), mode="valid")  # 0.3 s
        quietest = np.flatnonzero(energy <= energy.min() * 1.05 + 1)
        cut = first + (int(quietest[-1]) + 7) * block  # The last good pause, cut in its middle.
        pieces.append((start, cut))
        start = cut
    return [*pieces, (start, samples.size)]

"""Recording and reading sound (findings C1, H15, M1, M2, M3)."""

import itertools
import struct
import time
import wave

import numpy as np
import pytest
from conftest import RECORDER, SAMPLE

from superflow import audio
from superflow.audio import RATE, AudioError, Recorder, read_audio, split_at_pauses


def tone(seconds: float, rate: int = RATE, pitch: float = 440, volume: float = 0.5) -> np.ndarray:
    return volume * np.sin(2 * np.pi * pitch * np.arange(int(seconds * rate)) / rate)


def write_wav(path, frames: bytes, channels=1, width=2, rate=RATE):
    with wave.open(str(path), "wb") as file:
        file.setnchannels(channels)
        file.setsampwidth(width)
        file.setframerate(rate)
        file.writeframes(frames)
    return path


# ---- recording ----
def test_recorder_uses_only_options_that_ubuntu_knows(fake_program, tmp_path):
    fake_program("pw-record", RECORDER)
    recorder = Recorder(tmp_path / "take.wav", "alsa_input.usb-mic")
    assert "-a" not in recorder.command()
    assert recorder.command()[-3:] == ["--target", "alsa_input.usb-mic", str(tmp_path / "take.wav")]
    recorder.start()
    time.sleep(0.3)
    assert recorder.problem() == ""
    assert recorder.level() > 0.5
    path = recorder.stop()
    assert read_audio(path).size > RATE * 0.3
    assert path.stat().st_mode & 0o777 == 0o600


def test_a_recorder_that_fails_at_once_is_reported(fake_program, tmp_path):
    fake_program("pw-record", "import sys; sys.exit('pw-record: no microphone')")
    with pytest.raises(AudioError, match="no microphone"):
        Recorder(tmp_path / "take.wav").start()


def test_a_microphone_that_goes_away_is_noticed_and_the_sound_is_kept(fake_program, tmp_path):
    fake_program("pw-record", RECORDER)
    recorder = Recorder(tmp_path / "take.wav")
    recorder.start()
    time.sleep(0.2)
    recorder._process.kill()
    recorder._process.wait()
    assert "microphone" in recorder.problem()
    assert read_audio(recorder.stop()).size > RATE * 0.15


# ---- reading ----
def test_our_own_recordings_stay_on_disk():
    samples = read_audio(SAMPLE)
    assert isinstance(samples, np.memmap)
    assert samples.size / RATE == pytest.approx(9.77, abs=0.01)


@pytest.mark.parametrize(("width", "scale"), [(1, 127), (2, 2**15 - 1), (3, 2**23 - 1), (4, 2**31 - 1)])
def test_every_wav_size_is_read_correctly(tmp_path, width, scale):
    """A 24-bit file used to turn into loud noise, 1.5 times too long."""
    sound = tone(1)
    whole = np.round(sound * scale).astype("<i4")
    if width == 1:
        frames = (whole + 128).astype(np.uint8).tobytes()
    else:
        frames = whole.view(np.uint8).reshape(-1, 4)[:, :width].tobytes()
    samples = read_audio(write_wav(tmp_path / "a.wav", frames, width=width))
    assert samples.size == RATE
    assert np.abs(samples / 32768 - sound).max() < 0.02


def test_float_and_extensible_wav_files(tmp_path):
    frames = tone(1).astype("<f4").tobytes()
    detail = struct.pack("<HHIIHHHHI", 0xFFFE, 1, RATE, RATE * 4, 4, 32, 22, 32, 4)
    detail += struct.pack("<H", 3) + bytes(14)
    path = tmp_path / "float.wav"
    chunks = b"WAVEfmt " + struct.pack("<I", len(detail)) + detail + b"data" + struct.pack("<I", len(frames)) + frames
    path.write_bytes(b"RIFF" + struct.pack("<I", len(chunks)) + chunks)
    assert np.abs(read_audio(path) / 32768 - tone(1)).max() < 0.001


def test_stereo_at_another_speed_keeps_its_pitch_and_adds_no_noise(tmp_path):
    left = tone(1, 48_000) + tone(1, 48_000, pitch=12_000, volume=0.3)  # The second is too high to keep.
    frames = np.repeat((left * 32767).astype("<i2"), 2).tobytes()
    samples = read_audio(write_wav(tmp_path / "a.wav", frames, channels=2, rate=48_000))
    strength = np.abs(np.fft.rfft(samples * np.hanning(samples.size)))
    assert samples.size == RATE
    assert int(strength.argmax()) == 440
    assert strength[3_500:4_500].max() < strength.max() / 1000  # 12,000 would come back at 4,000.


def test_a_recording_that_was_cut_off_can_still_be_read(tmp_path):
    path = write_wav(tmp_path / "a.wav", (tone(2) * 32767).astype("<i2").tobytes())
    content = bytearray(path.read_bytes())
    content[40:44] = bytes(4)  # The length is written last, so a crash leaves it at zero.
    path.write_bytes(content)
    assert read_audio(path).size == 2 * RATE


@pytest.mark.parametrize("content", [b"", b"RIFF", b"RIFF1234WAVEfmt \x02\x00\x00\x00ab", b"RIFF1234WAVEdata1234"])
def test_damaged_files_give_a_clear_error(tmp_path, content):
    path = tmp_path / "a.wav"
    path.write_bytes(content)
    with pytest.raises(AudioError):
        read_audio(path)


def test_missing_file_and_empty_recording_give_a_clear_error(tmp_path):
    with pytest.raises(AudioError, match=r"Cannot open nothing\.wav"):
        read_audio(tmp_path / "nothing.wav")
    with pytest.raises(AudioError, match="no sound"):
        read_audio(write_wav(tmp_path / "a.wav", b""))


def test_other_formats_need_ffmpeg_and_say_so(tmp_path, monkeypatch):
    path = tmp_path / "song.mp3"
    path.write_bytes(b"ID3 not really a song")
    monkeypatch.setattr(audio.shutil, "which", lambda name: None)
    with pytest.raises(AudioError, match="sudo apt install ffmpeg"):
        read_audio(path)


def test_microphones_use_their_lasting_name(fake_program):
    """The short number that was saved before points to another device after a restart."""
    fake_program(
        "pw-dump",
        """print('[{"id": 57, "info": {"props": {"media.class": "Audio/Source", "node.name": "alsa_input.usb",'
        ' "node.description": "USB microphone"}}}, {"id": 58, "info": {"props": {"media.class": "Audio/Sink"}}},'
        ' {"id": 1, "info": null}]')""",
    )
    assert audio.microphones() == [
        {"id": "", "name": "System default"},
        {"id": "alsa_input.usb", "name": "USB microphone"},
    ]


# ---- cutting ----
def test_pieces_cover_every_sample_and_cut_in_the_pauses():
    speech = np.concatenate([tone(7), np.zeros(RATE)] * 12)  # Seven seconds of sound, one of silence.
    samples = (speech * 32767).astype("<i2")
    pieces = split_at_pauses(samples, 30)
    assert pieces[0][0] == 0
    assert pieces[-1][1] == samples.size
    assert all(earlier[1] == later[0] for earlier, later in itertools.pairwise(pieces))
    assert all(end - start <= 30 * RATE for start, end in pieces)
    for _, end in pieces[:-1]:
        assert audio.loudness(samples[end - 1600 : end + 1600]) == 0


@pytest.mark.parametrize("seconds", [0.2, 30, 30.01, 300])
def test_cutting_works_without_any_pause(seconds):
    samples = (tone(seconds) * 32767).astype("<i2")
    pieces = split_at_pauses(samples, 30)
    assert sum(end - start for start, end in pieces) == samples.size
    assert max(end - start for start, end in pieces) <= 30 * RATE
    assert min(end - start for start, end in pieces) > 0


def test_recorder_capture_sink_adds_pipewire_property(tmp_path):
    cmd = Recorder(tmp_path / "sys.wav", capture_sink=True).command()
    assert "-P" in cmd
    assert "stream.capture.sink=true" in cmd


def test_read_audio_slice_reads_growing_wav_incrementally(tmp_path):
    frames1 = (tone(0.5) * 32767).astype("<i2").tobytes()
    path = write_wav(tmp_path / "grow.wav", frames1)
    chunk1, cursor1 = audio.read_audio_slice(path, 0)
    assert cursor1 == int(0.5 * RATE)
    assert chunk1.size == int(0.5 * RATE)
    empty, cursor_same = audio.read_audio_slice(path, cursor1)
    assert empty.size == 0
    assert cursor_same == cursor1
    frames2 = (tone(0.25) * 32767).astype("<i2").tobytes()
    with path.open("ab") as file:
        file.write(frames2)
    chunk2, cursor2 = audio.read_audio_slice(path, cursor1)
    assert chunk2.size == int(0.25 * RATE)
    assert cursor2 == int(0.75 * RATE)

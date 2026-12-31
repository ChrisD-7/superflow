"""The settings file must never lose the user's words (finding C3)."""

import json
import multiprocessing
import stat

import pytest

from superflow import settings
from superflow.paths import config_file


def store(text: str) -> None:
    config_file().parent.mkdir(parents=True, exist_ok=True)
    config_file().write_text(text)


def spare_copies() -> list[str]:
    return [path.read_text() for path in config_file().parent.glob("config.broken-*.json")]


def test_first_start_uses_the_defaults_and_writes_nothing():
    assert settings.load() == settings.defaults()
    assert not config_file().exists()


def test_a_change_survives_and_the_file_is_private():
    settings.update({"theme": "dark"})
    assert settings.load()["theme"] == "dark"
    assert stat.S_IMODE(config_file().stat().st_mode) == 0o600
    assert stat.S_IMODE(config_file().parent.stat().st_mode) == 0o700


def test_only_real_choices_are_written():
    settings.update({"theme": "dark"})
    assert json.loads(config_file().read_text()) == {"theme": "dark"}


def test_a_half_written_file_is_kept_before_anything_is_saved():
    broken = '{"theme": "dark", "snippets": {"my email": "me@exa'
    store(broken)
    assert settings.load()["snippets"] == {}
    settings.update({"theme": "light"})
    assert spare_copies() == [broken]


def test_one_bad_value_does_not_cost_the_others():
    store('{"replacements": "oops", "snippets": {"sig": "Best"}, "language": 5}')
    loaded = settings.load()
    assert loaded["snippets"] == {"sig": "Best"}
    assert loaded["replacements"] == {}
    assert loaded["language"] == "auto"
    assert len(spare_copies()) == 1


def test_settings_from_a_newer_version_are_kept():
    store('{"from_the_future": 1}')
    settings.update({"pinned": True})
    assert json.loads(config_file().read_text()) == {"from_the_future": 1, "pinned": True}


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("replacements", "word"),
        ("replacements", {"a": 1}),
        ("insert_text", "yes"),
        ("theme", "purple"),
        ("model", ""),
        ("edge_monitor", True),
        ("user_name", "x" * 30_000),
    ],
)
def test_bad_values_are_refused_and_nothing_changes(name, value):
    settings.update({"user_name": "Ada"})
    with pytest.raises(settings.SettingsError, match=name):
        settings.update({name: value})
    assert settings.load() == settings.defaults() | {"user_name": "Ada"}


def test_settings_of_version_0_4_still_work():
    config_file().parent.mkdir(parents=True)
    old = {"model": "large-v3", "backend": "faster-whisper", "device": "cuda", "compute_type": "float16"}
    config_file().write_text(json.dumps(old))
    chosen = settings.load()
    assert (chosen["model"], chosen["device"]) == ("large-v3", "auto")
    settings.update({"theme": "dark"})
    assert json.loads(config_file().read_text())["compute_type"] == "float16"  # Version 0.4 can still read it.


def _add_words(worker: int) -> None:
    for number in range(20):
        with settings.editing() as chosen:
            chosen["replacements"][f"word {worker}-{number}"] = "x"


def test_words_added_by_several_programs_at_once_all_survive():
    """Before this was fixed, 2 of 40 words survived."""
    workers = [multiprocessing.get_context("spawn").Process(target=_add_words, args=(n,)) for n in range(4)]
    for worker in workers:
        worker.start()
    while any(worker.is_alive() for worker in workers):
        settings.load()  # Reading at the same time must never see half a file.
    assert all(worker.exitcode == 0 for worker in workers)
    assert len(settings.load()["replacements"]) == 80
    assert spare_copies() == []


def test_edge_x_defaults_to_none_and_saves_coordinates():
    assert settings.load()["edge_x"] is None
    settings.update({"edge_monitor": 2, "edge_x": 1200, "edge_y": 400})
    saved = settings.load()
    assert (saved["edge_monitor"], saved["edge_x"], saved["edge_y"]) == (2, 1200, 400)
    settings.update({"edge_x": None})
    assert settings.load()["edge_x"] is None


def test_meeting_system_audio_defaults_to_true_and_validates_bool():
    assert settings.load()["meeting_system_audio"] is True
    settings.update({"meeting_system_audio": False})
    assert settings.load()["meeting_system_audio"] is False
    with pytest.raises(settings.SettingsError, match="meeting_system_audio"):
        settings.update({"meeting_system_audio": "yes"})


def test_meeting_diarize_defaults_false_and_validates_bool():
    assert settings.load()["meeting_diarize"] is False
    settings.update({"meeting_diarize": True})
    assert settings.load()["meeting_diarize"] is True
    with pytest.raises(settings.SettingsError, match="meeting_diarize"):
        settings.update({"meeting_diarize": "yes"})


@pytest.mark.parametrize("bad_url", ["http://127.0.0.1:abc", "http://localhost:99999", "https://127.0.0.1:11434"])
def test_local_llm_url_rejects_bad_ports_and_schemes(bad_url):
    with pytest.raises(settings.SettingsError, match="llm_url"):
        settings.update({"llm_url": bad_url})
    assert settings.load()["llm_url"] == "http://127.0.0.1:11434"

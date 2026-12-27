"""The command line, which also works while the app is not running."""

import pytest
from conftest import SAMPLE

from superflow import cli, meetings, settings
from superflow.speech import catalogue, store


@pytest.fixture
def stand_in(stand_in_model, monkeypatch):
    """Choose the stand-in model."""
    model = stand_in_model("measure")
    monkeypatch.setitem(catalogue.MODELS, model.id, model)
    settings.update({"model": model.id, "language": "en"})
    return model


def test_a_file_becomes_text(stand_in, capsys):
    assert cli.main(["transcribe", str(SAMPLE)]) == 0
    assert capsys.readouterr().out == "9.8 s in en.\n"


def test_a_file_becomes_a_meeting(stand_in):
    assert cli.main(["meeting-file", str(SAMPLE)]) == 0
    (meeting,) = meetings.list_meetings()
    assert (meeting.transcript, meeting.model, meeting.status) == ("9.8 s in en", "Stand-in", "")
    assert meeting.audio.read_bytes() == SAMPLE.read_bytes()


@pytest.mark.parametrize(
    ("command", "message"),
    [
        (["transcribe", "/nowhere.wav"], "nowhere.wav"),
        (["transcribe", "--model", "tiny", str(SAMPLE)], "Whisper Tiny is not downloaded yet"),
        (["models", "use", "tiny"], "superflow models pull tiny"),
        (["models", "use", "../bad"], "no model called"),
        (["models", "pull", "someone/unknown"], "has not checked it"),
        (["models", "rm", "stand-in"], "in use"),
    ],
)
def test_problems_are_explained_without_a_traceback(stand_in, capsys, command, message):
    assert cli.main(command) == 1
    assert message in capsys.readouterr().err


def test_models_are_listed_chosen_and_deleted(stand_in, capsys, monkeypatch):
    assert cli.main(["models", "list"]) == 0
    assert "* stand-in" in capsys.readouterr().out
    monkeypatch.setattr(store, "is_installed", lambda *_: True)
    assert cli.main(["models", "use", "tiny"]) == 0
    assert settings.load()["model"] == "tiny"
    assert cli.main(["models", "rm", "stand-in"]) == 0
    assert not store.folder(stand_in).exists()


def test_doctor_says_how_to_get_the_model(capsys):
    assert cli.main(["doctor"]) == 1
    assert "superflow models pull cohere-transcribe-2-nano" in capsys.readouterr().out

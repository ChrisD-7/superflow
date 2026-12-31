"""Tests for local Gemma/Ollama LLM helpers, settings validation, meetings summary, and Hub API."""

from __future__ import annotations

import json
import urllib.error
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from superflow import llm, meetings, settings
from superflow.errors import UserError


class _FakeResponse:
    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


def test_settings_local_url_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "config_file", lambda: tmp_path / "config.json")
    cfg = settings.load()
    assert cfg["polish_mode"] == "off"
    assert cfg["llm_url"] == "http://127.0.0.1:11434"
    assert cfg["llm_model"] == "qwen3:0.6b"

    updated = settings.update({"polish_mode": "prompt", "llm_url": "http://localhost:11434/"})
    assert updated["polish_mode"] == "prompt"
    assert updated["llm_url"] == "http://localhost:11434"

    with pytest.raises(settings.SettingsError):
        settings.update({"llm_url": "https://api.openai.com/v1"})

    with pytest.raises(settings.SettingsError):
        settings.update({"llm_url": "http://evil.example.com:11434"})

    with pytest.raises(settings.SettingsError):
        settings.update({"polish_mode": "magic"})


def test_list_models_ollama_sorts_fast_small_first() -> None:
    payload = {
        "models": [
            {"name": "qwen3-vl:8b"},
            {"name": "gemma4:12b"},
            {"name": "gemma3:1b"},
            {"name": "qwen3:0.6b"},
            {"name": "lfm2:700m"},
            {"name": "llama3:8b"},
        ]
    }
    with patch("superflow.llm._LOCAL_OPENER.open", return_value=_FakeResponse(payload)):
        info = llm.list_models("http://127.0.0.1:11434")
    assert info["available"] is True
    assert info["models"][:3] == ["lfm2:700m", "qwen3:0.6b", "gemma3:1b"]
    assert llm.resolve_model("lfm2:700m", ["qwen3-vl:8b", "gemma4:12b"]) == "gemma4:12b"


def test_list_models_openai_and_offline() -> None:
    payload = {"data": [{"id": "gemma-3-4b"}, {"id": "mistral-7b"}]}
    with patch("superflow.llm._LOCAL_OPENER.open", return_value=_FakeResponse(payload)):
        info = llm.list_models("http://127.0.0.1:8000/v1")
    assert info["available"] is True
    assert info["models"] == ["gemma-3-4b", "mistral-7b"]

    with patch("superflow.llm._LOCAL_OPENER.open", side_effect=urllib.error.URLError("refused")):
        offline = llm.list_models("http://127.0.0.1:11434")
    assert offline["available"] is False
    assert "ollama serve" in offline["error"].lower()

    with patch("superflow.llm._LOCAL_OPENER.open", side_effect=urllib.error.URLError("refused")):
        openai_offline = llm.list_models("http://127.0.0.1:8000/v1")
    assert openai_offline["available"] is False
    assert "ollama serve" not in openai_offline["error"].lower()


def test_polish_text_modes_and_think_false() -> None:
    seen_payloads: list[dict] = []

    def fake_urlopen(req, timeout=0):
        if req.get_method() == "POST":
            seen_payloads.append(json.loads(req.data.decode("utf-8")))
            return _FakeResponse({"message": {"content": "Let's meet at 4pm tomorrow."}})
        return _FakeResponse({"models": [{"name": "gemma4:12b"}]})

    base = {"llm_url": "http://127.0.0.1:11434", "llm_model": "gemma4:e2b"}
    assert llm.polish_text("um let's meet at 3 no 4", {**base, "polish_mode": "off"}) == "um let's meet at 3 no 4"
    assert not seen_payloads

    with patch("superflow.llm._LOCAL_OPENER.open", side_effect=fake_urlopen):
        out = llm.polish_text("meet at 3 actually make that 4pm tomorrow", {**base, "polish_mode": "clean"})
    assert out == "Let's meet at 4pm tomorrow."
    assert seen_payloads[0]["model"] == "gemma4:12b"
    assert seen_payloads[0]["think"] is False
    assert seen_payloads[0]["stream"] is False

    # Graceful fallback when server is offline
    with patch("superflow.llm._LOCAL_OPENER.open", side_effect=urllib.error.URLError("down")):
        fallback = llm.polish_text("keep my original text", {**base, "polish_mode": "prompt"})
    assert fallback == "keep my original text"


def test_summarize_meeting_and_insights() -> None:
    def fake_urlopen(req, timeout=0):
        if req.get_method() == "POST":
            return _FakeResponse({"message": {"content": "Overview.\n\n### Key Points\n- Point A"}})
        return _FakeResponse({"models": [{"name": "gemma4:12b"}]})

    cfg = {"llm_url": "http://127.0.0.1:11434", "llm_model": "gemma4:12b"}
    with patch("superflow.llm._LOCAL_OPENER.open", side_effect=fake_urlopen):
        summary, model = llm.summarize_meeting("Sync", "[0:00] **You:** Ship Friday.", cfg)
        insights, ins_model, count = llm.generate_insights([{"text": "Note 1"}, {"text": "Note 2"}], cfg)

    assert "### Key Points" in summary
    assert model == "gemma4:12b"
    assert ins_model == "gemma4:12b"
    assert count == 2
    assert insights

    with pytest.raises(UserError):
        llm.summarize_meeting("Empty", "   ", cfg)
    with pytest.raises(UserError):
        llm.generate_insights([], cfg)


def test_meeting_summary_round_trip_and_speaker_rename(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(meetings, "meetings_dir", lambda: tmp_path)
    m = meetings.new_meeting()
    m = m.save(status="", transcript="[0:00] **Speaker 1:** Hello team.\n[0:05] **Speaker 2:** Hi!")
    loaded = meetings.read_meeting(m.stem)
    assert loaded is not None
    assert loaded.ai_summary == ""
    assert loaded.summary()["has_summary"] is False

    m = loaded.save(ai_summary="Quick greeting.\n\n### Key Points\n- Said hello")
    assert "## Summary" in m.markdown()
    reloaded = meetings.read_meeting(m.stem)
    assert reloaded is not None
    assert reloaded.ai_summary == "Quick greeting.\n\n### Key Points\n- Said hello"
    assert reloaded.summary()["has_summary"] is True
    assert "**Speaker 1:**" in reloaded.transcript

    renamed = meetings.rename_speaker(m.stem, "Speaker 1", "Chris")
    assert renamed is not None
    assert renamed.ai_summary == "Quick greeting.\n\n### Key Points\n- Said hello"
    assert "**Chris:**" in renamed.transcript


def test_hub_api_llm_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from superflow import hub_api

    monkeypatch.setattr(settings, "config_file", lambda: tmp_path / "config.json")
    monkeypatch.setattr(meetings, "meetings_dir", lambda: tmp_path / "meetings")
    (tmp_path / "meetings").mkdir()
    m = meetings.new_meeting().save(status="", transcript="[0:00] **You:** Launch next week.")

    changed: list[str] = []
    hub = SimpleNamespace(
        parts=[m.stem],
        engine=SimpleNamespace(
            saved_things_changed=lambda area: changed.append(area),
            history=SimpleNamespace(rows=lambda: [{"text": "Dictation one"}, {"text": "Dictation two"}]),
        ),
        body=lambda: {},
        rfile=BytesIO(),
    )

    fake_status = {
        "available": True,
        "url": "http://127.0.0.1:11434",
        "models": ["gemma4:12b"],
        "error": "",
    }
    with patch("superflow.hub_api.llm.list_models", return_value=fake_status):
        status = hub_api._llm_status(hub)
    assert status["available"] is True
    assert status["resolved_model"] == "gemma4:12b"

    with patch("superflow.hub_api.llm.summarize_meeting", return_value=("Launch summary.", "gemma4:12b")):
        res = hub_api._summarize_meeting(hub)
    assert res["ai_summary"] == "Launch summary."
    assert res["model"] == "gemma4:12b"
    assert "meetings" in changed

    with patch("superflow.hub_api.llm.generate_insights", return_value=("- Two notes recorded.", "gemma4:12b", 2)):
        ins = hub_api._generate_insights(hub)
    assert ins["insights"] == "- Two notes recorded."
    assert ins["count"] == 2


def test_llm_security_and_edge_cases() -> None:
    # Invalid port in URL is rejected cleanly.
    bad_port = llm.list_models("http://127.0.0.1:abc")
    assert bad_port["available"] is False
    assert "port" in bad_port["error"].lower()

    # Redirects are blocked by _NoRedirectHandler.
    handler = llm._NoRedirectHandler()
    with pytest.raises(UserError, match="redirect"):
        handler.redirect_request(None, None, 302, "Found", {}, "https://evil.example.com")

    # OpenAI /v1: <think> stripped, content=None -> UserError, non-dict JSON -> UserError, HTTPError detail.
    def openai_think(req, timeout=0):
        if req.get_method() == "POST":
            return _FakeResponse({"choices": [{"message": {"content": "<think>reasoning</think>\nFinal answer."}}]})
        return _FakeResponse({"data": [{"id": "qwen3:0.6b"}]})

    v1_cfg = {"llm_url": "http://127.0.0.1:8000/v1", "llm_model": "qwen3:0.6b"}
    with patch("superflow.llm._LOCAL_OPENER.open", side_effect=openai_think):
        assert llm.chat("sys", "user", v1_cfg) == "Final answer."

    def openai_none(req, timeout=0):
        if req.get_method() == "POST":
            return _FakeResponse({"choices": [{"message": {"content": None}}]})
        return _FakeResponse({"data": [{"id": "qwen3:0.6b"}]})

    with (
        patch("superflow.llm._LOCAL_OPENER.open", side_effect=openai_none),
        pytest.raises(UserError, match="empty response"),
    ):
        llm.chat("sys", "user", v1_cfg)

    class _ListResp:
        def read(self) -> bytes:
            return b"[1, 2, 3]"

        def __enter__(self):
            return self

        def __exit__(self, *exc: object) -> bool:
            return False

    with patch("superflow.llm._LOCAL_OPENER.open", return_value=_ListResp()):
        bad_json = llm.list_models("http://127.0.0.1:8000/v1")
    assert bad_json["available"] is False

    err = urllib.error.HTTPError(
        "http://127.0.0.1:8000/v1/chat/completions", 500, "Err", {}, BytesIO(b"backend overloaded")
    )
    with (
        patch("superflow.llm._LOCAL_OPENER.open", side_effect=[_FakeResponse({"data": [{"id": "qwen3:0.6b"}]}), err]),
        pytest.raises(UserError, match="backend overloaded"),
    ):
        llm.chat("sys", "user", v1_cfg)


def test_polish_text_spelling_hint_and_output_guards() -> None:
    seen_systems: list[str] = []

    def make_responder(reply: str):
        def _fake(req, timeout=0):
            if req.get_method() == "POST":
                body = json.loads(req.data.decode("utf-8"))
                seen_systems.append(body["messages"][0]["content"])
                return _FakeResponse({"message": {"content": reply}})
            return _FakeResponse({"models": [{"name": "qwen3:0.6b"}]})

        return _fake

    cfg = {
        "llm_url": "http://127.0.0.1:11434",
        "llm_model": "qwen3:0.6b",
        "polish_mode": "clean",
        "replacements": {"posthog": "PostHog", "superflow": "SuperFlow"},
    }

    reply = '```text\nHere is the cleaned text: "Use PostHog with SuperFlow."\n```'
    with patch("superflow.llm._LOCAL_OPENER.open", side_effect=make_responder(reply)):
        out = llm.polish_text("use post hog with super flow", cfg)
    assert out == "Use PostHog with SuperFlow."
    assert "PostHog" in seen_systems[-1]
    assert "SuperFlow" in seen_systems[-1]

    # Refusal falls back to original text.
    with patch("superflow.llm._LOCAL_OPENER.open", side_effect=make_responder("I'm sorry, I cannot assist with that.")):
        assert llm.polish_text("keep original", cfg) == "keep original"

    # Runaway expansion (> max(200, 3x)) falls back to original text.
    with patch("superflow.llm._LOCAL_OPENER.open", side_effect=make_responder("word " * 80)):
        assert llm.polish_text("short input", cfg) == "short input"

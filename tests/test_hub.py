"""The Hub's web server, and above all its lock (findings C5, M4, M13, M14)."""

import http.client
import json
import shutil
import time
from datetime import date, timedelta
from types import SimpleNamespace
from unittest import mock
from urllib.parse import quote

import pytest
from conftest import SAMPLE, until

from superflow import hub_api, meetings, settings
from superflow.engine import Engine
from superflow.hub_api import HubServer
from superflow.paths import data_dir
from superflow.speech import store
from superflow.speech.catalogue import MODELS

SECRET_READS = [
    "/api/stats",
    "/api/events",
    "/api/history",
    "/api/meetings",
    "/api/config",
    "/api/scratchpad",
    "/api/snippets",
    "/",
]


@pytest.fixture(scope="module")
def server():
    """Run one server for all tests. Every test gives it a fresh engine."""
    server = HubServer(None, port=0).start()
    yield server
    server.shutdown()
    server.server_close()


def ask(server, method, path, body=None, **headers):
    """Send a request exactly as written, and return the status, headers and content."""
    headers = {name.replace("_", "-"): value for name, value in headers.items()}
    if body is not None:
        body = json.dumps(body)
        headers.setdefault("Content-Type", "application/json")
    connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    connection.request(method, path, body, headers)
    answer = connection.getresponse()
    content = answer.read()
    connection.close()
    is_json = (answer.getheader("Content-Type") or "").startswith("application/json")
    return SimpleNamespace(
        status=answer.status, header=answer.getheader, raw=content, json=json.loads(content) if is_json else None
    )


@pytest.fixture(autouse=True)
def engine(server):
    """Connect the server to an engine that knows only this test's files."""
    server.engine = Engine()
    yield server.engine
    server.engine.close()


@pytest.fixture
def hub(server):
    """Return a function that asks the Hub as its own window does."""
    link = server.new_link()
    answer = ask(server, "GET", link.split(str(server.port), 1)[1])
    cookie = answer.header("Set-Cookie").split(";")[0]
    return lambda method, path, body=None, **headers: ask(server, method, path, body, Cookie=cookie, **headers)


# ---- the lock ----
@pytest.mark.parametrize("path", SECRET_READS)
def test_nothing_can_be_read_without_the_secret(server, path):
    answer = ask(server, "GET", path)
    assert answer.status == 403
    assert b"This page is locked" in answer.raw


@pytest.mark.parametrize("path", SECRET_READS)
def test_a_website_that_pretends_to_be_the_hub_is_refused(hub, path):
    """DNS rebinding: the attacker's name points to this computer, and even the cookie is present."""
    assert hub("GET", path, Host="evil.example:8765").status == 403


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
        {"Sec_Fetch_Site": "cross-site"},
        {"Sec_Fetch_Site": "same-site"},
        {"Host": ""},
        {"Host": "127.0.0.1"},
        {"Host": "127.0.0.1.evil.example"},
    ],
)
def test_requests_from_other_sites_are_refused(hub, headers):
    assert hub("GET", "/api/history", **headers).status == 403
    assert hub("POST", "/api/config", {"theme": "dark"}, **headers).status == 403
    assert settings.load()["theme"] == "light"


def test_the_link_works_once_and_only_for_a_minute(server, monkeypatch):
    path = server.new_link().split(str(server.port), 1)[1]
    first = ask(server, "GET", path)
    assert (first.status, first.header("Location")) == (303, "/")
    assert "HttpOnly; SameSite=Strict" in first.header("Set-Cookie")
    assert ask(server, "GET", path).status == 403

    late = server.new_link().split(str(server.port), 1)[1]
    now = hub_api.time.monotonic()
    monkeypatch.setattr(hub_api.time, "monotonic", lambda: now + 61)
    assert ask(server, "GET", late).status == 403


def test_the_link_can_lead_to_a_page_but_nowhere_else(server):
    for page, place in [("models", "/#models"), ("//evil.example", "/"), ("a\r\nSet-Cookie: x=1", "/")]:
        path = server.new_link(quote(page)).split(str(server.port), 1)[1]
        assert ask(server, "GET", path).header("Location") == place


def test_wrong_and_damaged_cookies_are_refused(server):
    for cookie in ("superflow=wrong", "superflow=", "superflow=\xe9", 'a="', "other=1"):
        assert ask(server, "GET", "/api/history", Cookie=cookie).status == 403


def test_every_answer_has_the_safety_headers(hub, server):
    for answer in (hub("GET", "/"), hub("GET", "/api/config"), hub("GET", "/nothing"), ask(server, "GET", "/")):
        assert answer.header("X-Frame-Options") == "DENY"
        assert "frame-ancestors 'none'" in answer.header("Content-Security-Policy")
        assert answer.header("X-Content-Type-Options") == "nosniff"


def test_files_outside_the_web_folder_are_never_sent(hub):
    for path in ("/../hub_api.py", "/%2e%2e/hub_api.py", "/..%2fhub_api.py", "/web/../../hub_api.py", "/.."):
        assert hub("GET", path).status == 404


# ---- pages and errors ----
def test_the_page_and_its_files(hub):
    assert b"<title>" in hub("GET", "/").raw
    assert hub("GET", "/app.js").header("Content-Type") == "text/javascript; charset=utf-8"
    assert hub("GET", "/styles.css").status == 200


def test_bad_requests_get_a_clear_answer(hub):
    assert hub("POST", "/api/config", {"theme": "purple"}).status == 400
    assert "theme" in hub("POST", "/api/config", {"theme": "purple"}).json["error"]
    assert hub("POST", "/api/config", [1]).status == 400
    assert hub("POST", "/api/config", {}, Content_Type="text/plain").status == 415
    assert hub("POST", "/api/config", Content_Type="application/json", Content_Length="-5").status == 413
    assert hub("POST", "/api/snippets", {"trigger": "x"}).json["error"] == "'expansion' is missing."
    assert hub("POST", "/api/action", {"action": "format disk"}).status == 400


def test_an_unexpected_error_shows_no_details(hub, monkeypatch):
    def fail(*_):
        raise RuntimeError("/home/someone/private")

    monkeypatch.setattr(hub_api.settings, "load", fail)
    answer = hub("GET", "/api/config")
    assert answer.status == 500
    assert b"private" not in answer.raw


# ---- the data ----
def test_history_and_its_numbers(hub, engine):
    rows = [
        {"id": "old", "ts": f"{date.today() - timedelta(days=1)}T10:00:00", "text": "a b c d e f", "duration": 3.0},
        {"id": "new", "ts": f"{date.today()}T09:15:00", "text": "a b c d", "duration": 2.0},
    ]
    (data_dir() / "history.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    stats = hub("GET", "/api/stats").json
    assert (stats["total_words"], stats["today_words"], stats["streak_days"], stats["avg_wpm"]) == (10, 4, 2, 120)
    assert stats["meetings_count"] == 0
    assert [row["id"] for row in hub("GET", "/api/history").json["items"]] == ["new", "old"]
    assert hub("DELETE", "/api/history/old").status == 200
    assert hub("DELETE", "/api/history/old").status == 404
    assert hub("GET", "/api/history").json["total"] == 1
    assert engine.status()["changes"]["history"] == 1  # So every other open window reads it again.


def test_buttons_reach_the_engine(hub, engine):
    for action, method in [
        ("dictate", "toggle"),
        ("cancel", "cancel"),
        ("meeting", "toggle_meeting"),
        ("retry", "retry"),
    ]:
        with mock.patch.object(engine, method) as called:
            assert hub("POST", "/api/action", {"action": action}).json == {"ok": True}
        called.assert_called_once_with()


def test_the_page_hears_about_every_change(server, hub, engine, monkeypatch):
    monkeypatch.setattr(hub_api, "SIGN_OF_LIFE", 0.2)
    cookie = ask(server, "GET", server.new_link().split(str(server.port), 1)[1]).header("Set-Cookie").split(";")[0]
    connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    connection.request("GET", "/api/events", headers={"Cookie": cookie})
    answer = connection.getresponse()
    assert answer.getheader("Content-Type") == "text/event-stream; charset=utf-8"
    assert answer.getheader("X-Frame-Options") == "DENY"

    def next_state():
        while not (line := answer.readline()).startswith(b"data: "):
            assert line
        return json.loads(line[6:])

    assert next_state()["state"] == "idle"
    engine._update(level=0.4)  # Only the pill shows this, so the page is left alone.
    began = time.monotonic()
    assert answer.readline() == b"\n"
    assert answer.readline() == b": nothing new\n"
    assert time.monotonic() - began > 0.1
    engine.tell("Hello")
    assert next_state()["notices"][-1]["text"] == "Hello"
    engine.close()
    assert next_state()["running"] is False
    assert answer.read().strip() == b""  # The server has finished.


def test_dictionary_and_snippets(hub):
    added = hub("POST", "/api/dictionary", {"wrong": "super flow", "right": "SuperFlow"})
    assert added.json["replacements"] == {"super flow": "SuperFlow"}
    assert hub("GET", "/api/dictionary").json["replacements"] == {"super flow": "SuperFlow"}
    assert hub("DELETE", "/api/dictionary?key=super%20flow").json["replacements"] == {}
    assert hub("DELETE", "/api/dictionary?key=super%20flow").status == 404
    hub("POST", "/api/snippets", {"trigger": "my cal", "expansion": "https://cal.example/me"})
    assert hub("GET", "/api/snippets").json["snippets"] == {"my cal": "https://cal.example/me"}
    assert hub("DELETE", "/api/snippets?trigger=my%20cal").json["snippets"] == {}


def test_scratchpad(hub):
    note = hub("POST", "/api/scratchpad", {"title": "Ideas", "body": "Ship"}).json["item"]
    hub("POST", "/api/scratchpad", {"id": note["id"], "title": "Ideas 2", "body": "Ship it"})
    assert [item["title"] for item in hub("GET", "/api/scratchpad").json["items"]] == ["Ideas 2"]
    assert hub("DELETE", f"/api/scratchpad/{note['id']}").status == 200
    assert hub("GET", "/api/scratchpad").json["items"] == []


def test_settings_ignore_unknown_names(hub):
    saved = hub("POST", "/api/config", {"theme": "dark", "model": "medium", "unknown": 1}).json["config"]
    assert (saved["theme"], saved["model"]) == ("dark", "medium")
    assert "unknown" not in saved
    assert hub("GET", "/api/config").json == saved


def test_the_hotkey_and_starting_at_login(hub, monkeypatch):
    """The Hub used to show Super+Alt+F to everybody, also where it did nothing (finding H1)."""
    before = hub("GET", "/api/desktop").json
    assert (before["hotkey"], before["can_set_hotkey"], before["starts_at_login"]) == ("", False, False)
    assert before["by_hand"].endswith("superflow toggle")
    refused = hub("POST", "/api/desktop", {"hotkey": True})
    assert (refused.status, refused.json["error"]) == (409, before["by_hand"])

    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "COSMIC")
    assert hub("POST", "/api/desktop", {"hotkey": True}).json["hotkey"] == "Super+Alt+F"
    after = hub("POST", "/api/desktop", {"starts_at_login": True}).json
    assert (after["hotkey"], after["starts_at_login"]) == ("Super+Alt+F", True)
    after = hub("POST", "/api/desktop", {"hotkey": False, "starts_at_login": False}).json
    assert (after["hotkey"], after["starts_at_login"]) == ("", False)
    assert hub("POST", "/api/desktop", {"hotkey": "yes", "starts_at_login": 1}).json == after


def test_microphones(hub):
    assert hub("GET", "/api/audio-sources").json["sources"][0] == {"id": "", "name": "System default"}


def install(model) -> None:
    """Make a model look downloaded, without using any disk space."""
    for part, file in store._parts(model, False):
        store.folder(part).mkdir(parents=True, exist_ok=True)
        with (store.folder(part) / file.name).open("wb") as empty:
            empty.truncate(file.size)


def test_choosing_and_deleting_models(hub):
    page = hub("GET", "/api/models").json
    assert [model["id"] for model in page["models"]] == list(MODELS)
    first = page["models"][0]
    assert first["active"] and first["recommended"] and not first["installed"]
    assert first["rating"] in ("Instant", "Good", "Slow", "Too slow", "Too big", "No space")
    assert "hi" not in page["languages"]

    assert "Download" in hub("POST", "/api/models/select", {"model": "tiny"}).json["error"]
    install(MODELS["tiny"])
    assert hub("POST", "/api/models/select", {"model": "tiny"}).status == 200
    assert settings.load()["model"] == "tiny"
    assert hub("DELETE", "/api/models?model=tiny").status == 409
    install(MODELS["base"])
    assert hub("DELETE", "/api/models?model=base").status == 200
    assert not store.is_installed(MODELS["base"])
    assert hub("POST", "/api/models/select", {"model": "../bad"}).status == 404
    assert hub("DELETE", "/api/models?model=../bad").status == 404


def test_unchecked_models_must_be_allowed_first(hub, monkeypatch):
    monkeypatch.setattr(store, "search", lambda words: [{"id": "a/b", "downloads": 1, "likes": 1}])
    monkeypatch.setattr(store, "look_up", mock.Mock(side_effect=store.StoreError("This model is not safe.")))
    assert hub("GET", "/api/models/search?q=x").status == 403
    assert hub("POST", "/api/models/download", {"model": "a/b"}).status == 403
    store.look_up.assert_not_called()
    settings.update({"unchecked_models": True})
    assert hub("GET", "/api/models/search?q=x").json["items"][0]["id"] == "a/b"
    assert hub("POST", "/api/models/download", {"model": "a/b"}).json["error"] == "This model is not safe."


def test_a_finished_download_is_used_at_once(hub, engine, monkeypatch):
    loaded = mock.Mock()
    monkeypatch.setattr(engine, "_load_model", loaded)
    monkeypatch.setattr(store, "fetch", lambda model, graphics, progress, cancelled: progress(5, 5))
    assert hub("POST", "/api/models/download", {"model": "tiny"}).status == 200
    until(lambda: loaded.called)
    download = next(model for model in hub("GET", "/api/models").json["models"] if model["id"] == "tiny")["download"]
    assert (download["state"], download["done"], download["total"]) == ("done", 5, 5)


def test_meetings_and_their_sound(hub, engine):
    meeting = meetings.new_meeting()
    shutil.copy(SAMPLE, meeting.audio)
    sound = SAMPLE.read_bytes()
    path = f"/api/meetings/{meeting.stem}"
    assert hub("DELETE", path).status == 409  # It is still being recorded.
    meeting.save(status="", transcript="We shipped it.")

    assert hub("GET", "/api/meetings").json["items"][0]["preview"] == "We shipped it."
    assert hub("GET", path).json["transcript"] == "We shipped it."
    assert hub("GET", f"{path}/audio").raw == sound
    for wanted, start, end in [("0-3", 0, 4), ("10-", 10, None), ("-10", -10, None), ("0-99999999", 0, None)]:
        answer = hub("GET", f"{path}/audio", Range=f"bytes={wanted}")
        assert (answer.status, answer.raw) == (206, sound[start:end])
    past_the_end = hub("GET", f"{path}/audio", Range="bytes=99999999-")
    assert (past_the_end.status, past_the_end.header("Content-Range")) == (416, f"bytes */{len(sound)}")

    with mock.patch.object(engine, "_transcribe_meeting") as transcribe:
        assert hub("POST", f"{path}/retry").status == 200
        until(lambda: transcribe.called)
    assert hub("POST", "/api/meetings/nothing/retry").status == 404

    assert hub("DELETE", path).status == 200
    assert hub("GET", path).status == 404
    assert not meeting.audio.exists()


# ---- the pill opens when the Hub is hidden ----
@pytest.fixture
def quick_pill(monkeypatch):
    from superflow import engine as engine_module

    monkeypatch.setattr(engine_module, "HUB_GONE_AFTER", 0.05)


def test_minimizing_the_last_visible_hub_calls_the_pill(hub, engine, quick_pill):
    assert hub("POST", "/api/hub-visibility", {"page": "one", "visible": True}).json == {"ok": True}
    assert engine.status()["hub_visible"] is True
    hub("POST", "/api/hub-visibility", {"page": "two", "visible": True})
    hub("POST", "/api/hub-visibility", {"page": "one", "visible": False})
    time.sleep(0.2)
    assert engine.status()["pill_calls"] == 0  # Another Hub window is still in front of the user.
    hub("POST", "/api/hub-visibility", {"page": "two", "visible": False})
    until(lambda: engine.status()["pill_calls"] == 1)
    assert engine.status()["hub_visible"] is False


def test_a_hub_that_comes_back_at_once_does_not_call_the_pill(engine, quick_pill, monkeypatch):
    from superflow import engine as engine_module

    monkeypatch.setattr(engine_module, "HUB_GONE_AFTER", 0.3)
    engine.hub_page("old", True)
    engine.hub_page("old", None)  # The page reloads ...
    engine.hub_page("new", True)  # ... and is back.
    time.sleep(0.5)
    assert engine.status()["pill_calls"] == 0


def test_the_pill_stays_closed_if_the_user_said_so(hub, engine, quick_pill):
    hub("POST", "/api/config", {"pill_when_hub_hides": False})
    engine.hub_page("one", True)
    engine.hub_page("one", False)
    time.sleep(0.2)
    assert engine.status()["pill_calls"] == 0


def test_a_hub_that_was_never_visible_does_not_call_the_pill(engine, quick_pill):
    engine.hub_page("one", False)
    engine.hub_page("one", None)
    time.sleep(0.2)
    assert engine.status()["pill_calls"] == 0


def test_hub_visibility_needs_a_good_name_and_a_yes_or_no(hub):
    for body in ({"page": "one"}, {"page": "", "visible": True}, {"page": "a/b", "visible": True}, {"visible": True}):
        assert hub("POST", "/api/hub-visibility", body).status == 400
    assert hub("POST", "/api/hub-visibility", {"page": "x" * 65, "visible": True}).status == 400


def test_the_number_of_followed_pages_has_a_limit(engine):
    for number in range(100):
        engine.hub_page(f"page{number}", False)
    assert len(engine._hub_pages) == 32


def test_closing_the_hub_window_calls_the_pill(server, engine, quick_pill, monkeypatch):
    monkeypatch.setattr(hub_api, "SIGN_OF_LIFE", 0.1)
    cookie = ask(server, "GET", server.new_link().split(str(server.port), 1)[1]).header("Set-Cookie").split(";")[0]
    connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    connection.request("GET", "/api/events?page=window1&visible=1", headers={"Cookie": cookie})
    answer = connection.getresponse()
    while not answer.readline().startswith(b"data: "):
        pass
    assert engine.status()["hub_visible"] is True
    answer.close()  # The window is closed. The server notices at its next message.
    connection.close()
    until(lambda: engine.status()["pill_calls"] == 1)
    assert engine.status()["hub_visible"] is False


# ---- the welcome page ----
def test_the_welcome_page_lists_what_is_missing(hub, monkeypatch):
    found = [
        hub_api.checks.Check("Writing text", False, "Not yet.", commands=(("sudo", "true"),)),
        hub_api.checks.Check("Recording", True, "pw-record"),
    ]
    monkeypatch.setattr(hub_api.checks, "check_everything", lambda: found)
    monkeypatch.setattr(hub_api.checks, "can_type", lambda: False)
    answer = hub("GET", "/api/setup").json
    assert answer["checks"][0] == {
        "name": "Writing text",
        "fine": False,
        "detail": "Not yet.",
        "needed": True,
        "advice": ["sudo true"],
    }
    assert answer["can_type"] is False
    assert answer["done"] is False
    hub("POST", "/api/config", {"welcome_done": True})
    assert hub("GET", "/api/setup").json["done"] is True


def test_the_welcome_page_can_allow_typing(hub, monkeypatch):
    monkeypatch.setattr(hub_api.checks, "check_everything", lambda: [])
    calls = []
    monkeypatch.setattr(hub_api.installer, "allow_typing", lambda: calls.append(1))
    assert hub("POST", "/api/setup/typing", {}).status == 200
    assert calls == [1]

    def refused():
        raise hub_api.installer.UserError("SuperFlow was not allowed to type for you.")

    monkeypatch.setattr(hub_api.installer, "allow_typing", refused)
    answer = hub("POST", "/api/setup/typing", {})
    assert answer.status == 409
    assert answer.json["error"] == "SuperFlow was not allowed to type for you."

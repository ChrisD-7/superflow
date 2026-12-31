"""Tests for the opt-in read-only local MCP server."""

from __future__ import annotations

import json
from io import StringIO
from pathlib import Path

import pytest

from superflow import mcp_server, meetings, settings
from superflow.history import History


def test_mcp_initialize_and_refuses_when_disabled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "config_file", lambda: tmp_path / "config.json")
    init = mcp_server.handle_message(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}
    )
    assert init is not None
    assert init["result"]["protocolVersion"] == "2025-06-18"
    assert init["result"]["serverInfo"]["name"] == "superflow"

    # Notification returns None.
    assert mcp_server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None

    listed = mcp_server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert listed is not None
    tool_names = [t["name"] for t in listed["result"]["tools"]]
    assert set(tool_names) == {"list_meetings", "get_meeting", "get_transcript", "search_meetings", "list_dictations"}

    # Disabled by default -> refuses with clear message.
    call = mcp_server.handle_message(
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_meetings", "arguments": {}}}
    )
    assert call is not None
    assert call["result"]["isError"] is True
    assert "disabled" in call["result"]["content"][0]["text"].lower()


def test_mcp_all_read_tools_when_enabled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "config_file", lambda: tmp_path / "config.json")
    monkeypatch.setattr(meetings, "meetings_dir", lambda: tmp_path / "meetings")
    monkeypatch.setattr(mcp_server, "History", lambda: History(tmp_path / "history.jsonl"))
    (tmp_path / "meetings").mkdir()
    settings.update({"mcp_enabled": True})

    m = meetings.new_meeting().save(
        status="",
        ai_summary="Discussed Friday launch.",
        transcript="[0:00] **You:** Ship the release on Friday.\n[0:05] **Alice:** Sounds good.",
    )
    History(tmp_path / "history.jsonl").add("Send the release notes today.")

    def call_tool(name: str, args: dict):
        resp = mcp_server.handle_message(
            {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": name, "arguments": args}}
        )
        assert resp is not None
        assert resp["result"]["isError"] is False
        return resp["result"]["content"][0]["text"]

    assert m.stem in call_tool("list_meetings", {"query": "friday"})
    detail = json.loads(call_tool("get_meeting", {"stem": m.stem}))
    assert detail["ai_summary"] == "Discussed Friday launch."
    assert detail["speakers"] == ["You", "Alice"]
    assert "Ship the release on Friday." in call_tool("get_transcript", {"stem": m.stem})
    search = json.loads(call_tool("search_meetings", {"query": "friday"}))
    assert len(search["results"]) == 1
    dictations = json.loads(call_tool("list_dictations", {"limit": 5}))
    assert dictations["dictations"][0]["text"] == "Send the release notes today."


def test_mcp_protocol_validation_and_error_handling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "config_file", lambda: tmp_path / "config.json")
    monkeypatch.setattr(meetings, "meetings_dir", lambda: tmp_path / "meetings")
    monkeypatch.setattr(mcp_server, "History", lambda: History(tmp_path / "history.jsonl"))
    (tmp_path / "meetings").mkdir()
    settings.update({"mcp_enabled": True})

    # Invalid JSON-RPC envelopes -> -32600
    for bad in ("not-a-dict", {"id": 1, "method": "ping"}, {"jsonrpc": "2.0", "id": 1, "method": 123}):
        resp = mcp_server.handle_message(bad)
        assert resp is not None
        assert resp["error"]["code"] == -32600

    # Explicit id: None is a request, not a notification
    null_id = mcp_server.handle_message({"jsonrpc": "2.0", "id": None, "method": "ping"})
    assert null_id == {"jsonrpc": "2.0", "id": None, "result": {}}

    # Malformed limit values are safely parsed/clamped without crashing
    for bad_limit in ("abc", [], True, 0, -5, float("inf"), 999):
        resp = mcp_server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "list_meetings", "arguments": {"limit": bad_limit}},
            }
        )
        assert resp is not None
        assert resp["result"]["isError"] is False

    # Unexpected exception in _call_tool returns JSON-RPC -32603 instead of crashing
    monkeypatch.setattr(mcp_server, "_call_tool", lambda name, args: (_ for _ in ()).throw(RuntimeError("boom")))
    err = mcp_server.handle_message(
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "list_meetings", "arguments": {}}}
    )
    assert err is not None
    assert err["error"]["code"] == -32603
    assert "boom" in err["error"]["message"]


def test_mcp_serve_stdio_and_broken_pipe() -> None:
    stdin = StringIO(
        'not json\n\n'
        '{"jsonrpc":"2.0","method":"notifications/initialized"}\n'
        '{"jsonrpc":"2.0","id":1,"method":"ping"}\n'
    )
    stdout = StringIO()
    assert mcp_server.serve_stdio(stdin, stdout) == 0
    lines = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert lines[0]["error"]["code"] == -32700
    assert lines[1] == {"jsonrpc": "2.0", "id": 1, "result": {}}

    class _BrokenStdout:
        def write(self, _data: str) -> int:
            raise BrokenPipeError

        def flush(self) -> None:
            pass

    assert mcp_server.serve_stdio(StringIO('{"jsonrpc":"2.0","id":1,"method":"ping"}\n'), _BrokenStdout()) == 0  # type: ignore[arg-type]

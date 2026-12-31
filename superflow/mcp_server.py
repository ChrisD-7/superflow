"""Opt-in, read-only local MCP server over stdio (JSON-RPC 2.0).

Lets local AI clients (Claude, Cursor, Antigravity) read SuperFlow meeting notes,
transcripts, and recent dictations when the user turns on "Local MCP server" in
Settings. Uses only Python's standard library.
"""

from __future__ import annotations

import json
import logging
import math
import sys
from typing import Any, TextIO

from . import meetings, settings
from .history import History

log = logging.getLogger(__name__)

SUPPORTED_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
_DISABLED_MSG = "SuperFlow MCP server is disabled. Turn on 'Local MCP server (read-only)' in SuperFlow Settings."

TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_meetings",
        "description": "List saved SuperFlow meetings, newest first. Optional query filters matches.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            },
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
    },
    {
        "name": "get_meeting",
        "description": "Get full metadata, summary, speakers, and transcript for one meeting by stem.",
        "inputSchema": {
            "type": "object",
            "properties": {"stem": {"type": "string"}},
            "required": ["stem"],
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
    },
    {
        "name": "get_transcript",
        "description": "Get only the transcript text for one meeting by stem.",
        "inputSchema": {
            "type": "object",
            "properties": {"stem": {"type": "string"}},
            "required": ["stem"],
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
    },
    {
        "name": "search_meetings",
        "description": "Search across meeting titles, summaries, and transcripts.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            },
            "required": ["query"],
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
    },
    {
        "name": "list_dictations",
        "description": "List recent local dictations, newest first.",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 200}},
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
    },
]


def _text_result(text: str, *, is_error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def _parse_limit(value: Any, *, default: int = 20, maximum: int = 100) -> int:
    """Safely parse and clamp a limit argument without raising on invalid types."""
    if value is None or isinstance(value, bool):
        return default
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(num):
        return default
    return max(1, min(maximum, int(num)))


def _call_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if not settings.load().get("mcp_enabled", False):
        return _text_result(_DISABLED_MSG, is_error=True)

    if name == "list_meetings":
        query = str(args.get("query") or "").strip().lower()
        limit = _parse_limit(args.get("limit"), default=20, maximum=100)
        items = []
        for item in meetings.list_meetings():
            hay = f"{item.title} {item.ai_summary} {item.transcript}".lower()
            if query and query not in hay:
                continue
            items.append(item.summary())
            if len(items) >= limit:
                break
        return _text_result(json.dumps({"meetings": items}, indent=2))

    if name == "get_meeting":
        stem = str(args.get("stem") or "").strip()
        meeting = meetings.read_meeting(stem)
        if meeting is None:
            return _text_result(f"Meeting '{stem}' not found.", is_error=True)
        payload = {
            **meeting.summary(),
            "ai_summary": meeting.ai_summary,
            "speakers": meetings.speakers_in(meeting.transcript),
            "transcript": meeting.transcript,
        }
        return _text_result(json.dumps(payload, indent=2))

    if name == "get_transcript":
        stem = str(args.get("stem") or "").strip()
        meeting = meetings.read_meeting(stem)
        if meeting is None:
            return _text_result(f"Meeting '{stem}' not found.", is_error=True)
        return _text_result(meeting.transcript or "(No speech recognized)")

    if name == "search_meetings":
        query = str(args.get("query") or "").strip().lower()
        if not query:
            return _text_result("Query must not be empty.", is_error=True)
        limit = _parse_limit(args.get("limit"), default=20, maximum=100)
        hits = []
        for item in meetings.list_meetings():
            hay = f"{item.title}\n{item.ai_summary}\n{item.transcript}"
            pos = hay.lower().find(query)
            if pos == -1:
                continue
            start = max(0, pos - 60)
            end = min(len(hay), pos + len(query) + 100)
            hits.append(
                {
                    "stem": item.stem,
                    "title": item.title,
                    "ts": item.started.isoformat(timespec="seconds"),
                    "snippet": " ".join(hay[start:end].split()),
                }
            )
            if len(hits) >= limit:
                break
        return _text_result(json.dumps({"query": query, "results": hits}, indent=2))

    if name == "list_dictations":
        limit = _parse_limit(args.get("limit"), default=20, maximum=200)
        rows = History().rows()[:limit]
        return _text_result(json.dumps({"dictations": rows}, indent=2))

    return _text_result(f"Unknown tool: {name}", is_error=True)


def handle_message(msg: Any) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 MCP message and return a response object (or None for notifications)."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        err_id = msg.get("id") if isinstance(msg, dict) and "id" in msg else None
        return {"jsonrpc": "2.0", "id": err_id, "error": {"code": -32600, "message": "Invalid Request"}}

    method = msg["method"]
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

    if "id" not in msg:
        return None  # Notification such as notifications/initialized.
    msg_id = msg["id"]

    if method == "initialize":
        requested = str(params.get("protocolVersion") or "")
        version = requested if requested in SUPPORTED_VERSIONS else SUPPORTED_VERSIONS[0]
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "superflow", "version": "1.0.0"},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        try:
            result = _call_tool(name, args)
        except Exception as exc:
            log.exception("MCP tool '%s' failed", name)
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32603, "message": f"Internal error: {exc}"}}
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio(stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout) -> int:
    """Serve MCP requests line by line over stdio until EOF."""
    for line in stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            resp = handle_message(msg)
        if resp is not None:
            try:
                stdout.write(json.dumps(resp) + "\n")
                stdout.flush()
            except BrokenPipeError:
                return 0
    return 0

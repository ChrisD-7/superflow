"""The Hub's private web server: the pages, and the data behind them.

The Hub shows everything the user has said, so it is locked twice:

* Every request must name this computer as its address. A website that pretends
  to be the Hub (called DNS rebinding) gives its own name and is refused.
* Every request must carry a secret cookie. The app gives it to the browser
  window that it opens itself, through a link that works only once.
"""

from __future__ import annotations

import hmac
import json
import logging
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import parse_qs, unquote, urlsplit

from . import desktop, llm, meetings, notes, settings
from .audio import microphones
from .engine import Engine
from .errors import UserError
from .paths import data_dir, private_folder
from .speech import fit, store
from .speech.catalogue import DEFAULT_MODEL, LANGUAGES, Model, missing_part
from .speech.service import graphics_cards, measured_speeds

log = logging.getLogger(__name__)

WEB_DIR = Path(__file__).resolve().parent / "web"
PORT = 8765
COOKIE = "superflow"
LINK_SECONDS = 60  # How long a one-time link works.
LARGEST_REQUEST = 5_000_000  # Bytes. Far more than any note needs.
SIGN_OF_LIFE = 15  # Seconds between two messages to a page when nothing happens.

# Sent with every answer. They stop other sites from showing the Hub inside
# their own page, and stop the Hub's page from loading anything from elsewhere.
SAFETY_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}

LOCKED_PAGE = b"""<!DOCTYPE html><html lang="en"><meta charset="utf-8"><title>SuperFlow Hub</title>
<body><h1>This page is locked</h1>
<p>Open the Hub from the SuperFlow pill, or run <code>superflow app</code>.</p></body></html>"""


class HubError(Exception):
    """A request that cannot be carried out. The message is for the user."""

    def __init__(self, status: HTTPStatus, message: str):
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------
# The server and its lock
# --------------------------------------------------------------------------
class HubServer(ThreadingHTTPServer):
    """Serves the Hub on this computer only."""

    daemon_threads = True

    def __init__(self, engine: Engine, port: int = PORT):
        try:
            super().__init__(("127.0.0.1", port), HubHandler)
        except OSError:  # Another program uses this port, so take any free one.
            super().__init__(("127.0.0.1", 0), HubHandler)
        self.engine = engine
        self.port = int(self.server_address[1])
        self.secret = secrets.token_urlsafe(32)
        self._links: dict[str, float] = {}

    def start(self) -> HubServer:
        """Answer requests in the background."""
        threading.Thread(target=self.serve_forever, daemon=True, name="hub").start()
        return self

    def new_link(self, page: str = "") -> str:
        """Return an address that opens the Hub once, within the next minute.

        A browser's address can be seen by other users of the computer. That is
        why it holds a code that is worthless after its first use, and not the
        real secret.
        """
        code = secrets.token_urlsafe(32)
        self._links[code] = time.monotonic() + LINK_SECONDS
        return f"http://127.0.0.1:{self.port}/open?code={code}&page={page}"

    def use_link(self, code: str) -> bool:
        """Accept a one-time code, and make sure it never works again."""
        return self._links.pop(code, 0.0) > time.monotonic()


# --------------------------------------------------------------------------
# What each address does
# --------------------------------------------------------------------------
Route = Callable[["HubHandler"], Any]
ROUTES: list[tuple[str, re.Pattern[str], Route]] = []


def route(method: str, pattern: str) -> Callable[[Route], Route]:
    """Connect a function to an address. "(...)" parts of the address go to `self.parts`."""

    def register(function: Route) -> Route:
        ROUTES.append((method, re.compile(pattern), function))
        return function

    return register


class HubHandler(BaseHTTPRequestHandler):
    """Checks one request, finds the function for it, and sends the answer."""

    server: HubServer
    server_version = "SuperFlow"
    sys_version = ""
    timeout = 30  # A connection that says nothing is closed.

    @property
    def engine(self) -> Engine:
        """Return the part of the app that does the work."""
        return self.server.engine

    def log_message(self, format: str, *args: object) -> None:
        """Stay quiet. Addresses can contain the user's words."""

    def do_GET(self) -> None:
        """Answer a request that reads something."""
        self._answer()

    do_POST = do_DELETE = do_GET

    def _answer(self) -> None:
        address = urlsplit(self.path)
        self.query = {name: values[0] for name, values in parse_qs(address.query).items()}
        try:
            if not self._is_from_this_computer():
                raise HubError(HTTPStatus.FORBIDDEN, "This address is not allowed.")
            if address.path == "/open" and self.command == "GET":
                self._open()
                return
            if not self._has_secret():
                self._send(HTTPStatus.FORBIDDEN, "text/html; charset=utf-8", LOCKED_PAGE)
                return
            for method, pattern, function in ROUTES:
                if method == self.command and (match := pattern.fullmatch(address.path)):
                    self.parts = [unquote(part) for part in match.groups()]
                    if (answer := function(self)) is not None:
                        self._send_json(HTTPStatus.OK, answer)
                    return
            raise HubError(HTTPStatus.NOT_FOUND, "There is nothing at this address.")
        except HubError as error:
            self._send_json(error.status, {"ok": False, "error": str(error)})
        except settings.SettingsError as error:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"This setting {error}."})
        except UserError as error:
            self._send_json(HTTPStatus.CONFLICT, {"ok": False, "error": str(error)})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True  # The browser went away.
        except Exception:
            log.exception("The Hub could not answer %s %s", self.command, address.path)
            message = "Something went wrong. The details are in SuperFlow's log."
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": message})

    # ---- the lock ----
    def _is_from_this_computer(self) -> bool:
        names = {f"127.0.0.1:{self.server.port}", f"localhost:{self.server.port}"}
        if self.headers.get("Host", "").lower() not in names:
            return False
        if self.headers.get("Sec-Fetch-Site", "none").lower() not in ("same-origin", "none"):
            return False
        origin = self.headers.get("Origin")
        return origin is None or origin.lower().removeprefix("http://") in names

    def _has_secret(self) -> bool:
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)
        except CookieError:
            return False
        return cookie is not None and hmac.compare_digest(cookie.value.encode(), self.server.secret.encode())

    def _open(self) -> None:
        """Swap a one-time code for the secret cookie, then show the Hub."""
        if not self.server.use_link(self.query.get("code", "")):
            self._send(HTTPStatus.FORBIDDEN, "text/html; charset=utf-8", LOCKED_PAGE)
            return
        cookie = f"{COOKIE}={self.server.secret}; HttpOnly; SameSite=Strict; Path=/"
        page = self.query.get("page", "")
        place = f"/#{page}" if re.fullmatch(r"[a-z]+", page) else "/"
        self._send(HTTPStatus.SEE_OTHER, "text/plain", b"", {"Location": place, "Set-Cookie": cookie})

    # ---- reading and answering ----
    def body(self) -> dict[str, Any]:
        """Return the JSON that came with the request."""
        if self.headers.get_content_type() != "application/json":
            raise HubError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "This request must contain JSON.")
        try:
            size = int(self.headers.get("Content-Length", ""))
        except ValueError:
            raise HubError(HTTPStatus.LENGTH_REQUIRED, "This request has no length.") from None
        if not 0 <= size <= LARGEST_REQUEST:
            self.close_connection = True
            raise HubError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "This request is too large.")
        try:
            content = json.loads(self.rfile.read(size) or b"{}")
        except ValueError:
            content = None
        if not isinstance(content, dict):
            raise HubError(HTTPStatus.BAD_REQUEST, "This request is damaged.")
        return content

    def text(self, content: dict[str, Any], name: str) -> str:
        """Return a required piece of text from a request."""
        value = content.get(name)
        if not isinstance(value, str) or not value.strip():
            raise HubError(HTTPStatus.BAD_REQUEST, f"'{name}' is missing.")
        return value.strip()

    def _send(self, status: HTTPStatus, kind: str, content: bytes, headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        for name, value in {**SAFETY_HEADERS, **(headers or {})}.items():
            self.send_header(name, value)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _send_json(self, status: HTTPStatus, content: Any) -> None:
        text = json.dumps(content, ensure_ascii=False)
        self._send(status, "application/json; charset=utf-8", text.encode())

    def send_sound(self, path: Path) -> None:
        """Send a recording, or the part of it that the player asked for."""
        size = path.stat().st_size
        start, end = 0, size - 1
        status = HTTPStatus.OK
        wanted = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", "").strip())
        if wanted and any(wanted.groups()):
            first, last = wanted.groups()
            if first:
                start, end = int(first), min(int(last or end), end)
            else:  # "bytes=-10" means the last ten bytes.
                start = max(0, size - int(last))
            status = HTTPStatus.PARTIAL_CONTENT
            if start > end:
                self._send(
                    HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE, "audio/wav", b"", {"Content-Range": f"bytes */{size}"}
                )
                return
        self.send_response(status)
        for name, value in SAFETY_HEADERS.items():
            self.send_header(name, value)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if status is HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with path.open("rb") as file:
            file.seek(start)
            self._copy(file, end - start + 1)

    def _copy(self, file: BinaryIO, remaining: int) -> None:
        while remaining > 0 and (chunk := file.read(min(remaining, 256 * 1024))):
            self.wfile.write(chunk)
            remaining -= len(chunk)

    def send_events(self) -> None:
        """Send the state of the app now, and again after every change, until the page is closed.

        This is a standard called "server-sent events". The browser connects again
        by itself if the connection breaks.
        """
        self.send_response(HTTPStatus.OK)
        for name, value in SAFETY_HEADERS.items():
            self.send_header(name, value)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.end_headers()
        seen, sent, sent_at, running = -1, None, 0.0, True
        while running:
            seen = self.engine.wait_for_change(seen, SIGN_OF_LIFE)
            status = self.engine.status()
            running = status["running"]
            for name in ("level", "seconds"):  # They change ten times a second, and only the pill shows them.
                del status[name]
            if status != sent:
                self.wfile.write(f"data: {json.dumps(status)}\n\n".encode())
            elif time.monotonic() - sent_at > SIGN_OF_LIFE:
                self.wfile.write(b": nothing new\n\n")  # Fails if the page is gone, and ends this loop.
            else:
                continue
            sent, sent_at = status, time.monotonic()


# ---- state and actions ----
@route("GET", "/api/events")
def _events(hub: HubHandler) -> Any:
    hub.send_events()


@route("GET", "/api/stats")
def _stats(hub: HubHandler) -> Any:
    return {**hub.engine.history.stats(), "meetings_count": len(meetings.list_meetings())}


@route("POST", "/api/action")
def _action(hub: HubHandler) -> Any:
    engine = hub.engine
    actions: dict[str, Callable[[], None]] = {
        "dictate": engine.toggle,
        "stop": engine.stop,
        "cancel": engine.cancel,
        "retry": engine.retry,
        "discard": engine.discard,
        "paste": engine.paste,
        "meeting": engine.toggle_meeting,
        "pin": engine.toggle_pin,
        "reveal_pill": engine.reveal_pill,
    }
    name = hub.text(hub.body(), "action")
    if name not in actions:
        raise HubError(HTTPStatus.BAD_REQUEST, f"Unknown action: {name}")
    actions[name]()
    return {"ok": True}


# ---- the desktop ----
@route("GET", "/api/desktop")
def _desktop(hub: HubHandler) -> Any:
    hub.engine.look_up_hotkey()
    return {
        "hotkey": hub.engine.status()["hotkey"],
        "can_set_hotkey": desktop.can_set_hotkey(),
        "by_hand": desktop.how_to_set_it_by_hand(),
        "starts_at_login": desktop.starts_at_login(),
    }


@route("POST", "/api/desktop")
def _change_desktop(hub: HubHandler) -> Any:
    wanted = hub.body()
    if wanted.get("hotkey") is True:
        desktop.set_hotkey()
    elif wanted.get("hotkey") is False:
        desktop.remove_hotkey()
    elif isinstance(wanted.get("hotkey_keys"), str) and wanted["hotkey_keys"].strip():
        desktop.set_hotkey(wanted["hotkey_keys"].strip())
    if isinstance(wanted.get("starts_at_login"), bool):
        desktop.start_at_login(wanted["starts_at_login"])
    return _desktop(hub)


# ---- settings, dictionary and snippets ----
@route("GET", "/api/config")
def _settings(hub: HubHandler) -> Any:
    return settings.load()


@route("POST", "/api/config")
def _change_settings(hub: HubHandler) -> Any:
    return {"ok": True, "config": hub.engine.change_settings(hub.body())}


@route("GET", "/api/audio-sources")
def _microphones(hub: HubHandler) -> Any:
    return {"sources": microphones()}


def _change_words(hub: HubHandler, name: str, spoken: str, written: str | None) -> dict[str, str]:
    """Add a pair to the dictionary or the snippets, or remove it if `written` is None."""
    with settings.editing() as chosen:
        if written is not None:
            chosen[name][spoken] = written
        elif chosen[name].pop(spoken, None) is None:
            raise HubError(HTTPStatus.NOT_FOUND, "This entry is not in the list.")
    hub.engine.reload_settings()
    return chosen[name]


@route("GET", "/api/dictionary")
def _dictionary(hub: HubHandler) -> Any:
    return {"replacements": settings.load()["replacements"]}


@route("POST", "/api/dictionary")
def _add_word(hub: HubHandler) -> Any:
    content = hub.body()
    spoken = hub.text(content, "wrong")
    written = hub.text(content, "right") if content.get("right") else spoken
    return {"ok": True, "replacements": _change_words(hub, "replacements", spoken, written)}


@route("DELETE", "/api/dictionary")
def _remove_word(hub: HubHandler) -> Any:
    return {"ok": True, "replacements": _change_words(hub, "replacements", hub.query.get("key", ""), None)}


@route("GET", "/api/snippets")
def _snippets(hub: HubHandler) -> Any:
    return {"snippets": settings.load()["snippets"]}


@route("POST", "/api/snippets")
def _add_snippet(hub: HubHandler) -> Any:
    content = hub.body()
    trigger, expansion = hub.text(content, "trigger"), hub.text(content, "expansion")
    return {"ok": True, "snippets": _change_words(hub, "snippets", trigger, expansion)}


@route("DELETE", "/api/snippets")
def _remove_snippet(hub: HubHandler) -> Any:
    return {"ok": True, "snippets": _change_words(hub, "snippets", hub.query.get("trigger", ""), None)}


# ---- history, notes and meetings ----
@route("GET", "/api/history")
def _history(hub: HubHandler) -> Any:
    rows = hub.engine.history.rows()
    return {"items": rows, "total": len(rows)}


@route("DELETE", "/api/history/([^/]+)")
def _forget(hub: HubHandler) -> Any:
    if not hub.engine.history.delete(hub.parts[0]):
        raise HubError(HTTPStatus.NOT_FOUND, "This dictation is already gone.")
    hub.engine.saved_things_changed("history")
    return {"ok": True}


@route("GET", "/api/scratchpad")
def _notes(hub: HubHandler) -> Any:
    return {"items": notes.read_notes()}


@route("POST", "/api/scratchpad")
def _save_note(hub: HubHandler) -> Any:
    content = hub.body()
    fields = (str(content.get(name) or "") for name in ("id", "title", "body"))
    return {"ok": True, "item": notes.save_note(*fields)}


@route("DELETE", "/api/scratchpad/([^/]+)")
def _delete_note(hub: HubHandler) -> Any:
    if not notes.delete_note(hub.parts[0]):
        raise HubError(HTTPStatus.NOT_FOUND, "This note is already gone.")
    return {"ok": True}


@route("GET", "/api/meetings")
def _meetings(hub: HubHandler) -> Any:
    found = [meeting.summary() for meeting in meetings.list_meetings()]
    return {"items": found, "total": len(found)}


def _meeting(hub: HubHandler) -> meetings.Meeting:
    meeting = meetings.read_meeting(hub.parts[0])
    if meeting is None:
        raise HubError(HTTPStatus.NOT_FOUND, "This meeting is already gone.")
    return meeting


@route("GET", "/api/meetings/([^/]+)")
def _read_meeting(hub: HubHandler) -> Any:
    meeting = _meeting(hub)
    return {
        **meeting.summary(),
        "ai_summary": meeting.ai_summary,
        "transcript": meeting.transcript,
        "markdown": meeting.markdown(),
        "speakers": meetings.speakers_in(meeting.transcript),
    }


def _llm_error_status(error: UserError) -> HTTPStatus:
    """Map local LLM errors: bad user/input state -> 400, upstream/connection/timeout -> 503."""
    msg = str(error).lower()
    if "no transcript" in msg or "record a few dictations" in msg or "localhost" in msg:
        return HTTPStatus.BAD_REQUEST
    return HTTPStatus.SERVICE_UNAVAILABLE


@route("POST", "/api/meetings/([^/]+)/summarize")
def _summarize_meeting(hub: HubHandler) -> Any:
    meeting = _meeting(hub)
    if meeting.status == meetings.RECORDING:
        raise HubError(HTTPStatus.CONFLICT, "Stop the meeting recording before summarizing.")
    if meeting.status:
        raise HubError(HTTPStatus.CONFLICT, "Wait for the meeting transcript to finish before summarizing.")
    cfg = settings.load()
    try:
        summary, model = llm.summarize_meeting(meeting.title, meeting.transcript, cfg)
    except UserError as error:
        raise HubError(_llm_error_status(error), str(error)) from None
    latest = meetings.read_meeting(meeting.stem)
    if latest is None:
        raise HubError(HTTPStatus.NOT_FOUND, "This meeting was deleted while summarizing.")
    updated = latest.save(ai_summary=summary)
    hub.engine.saved_things_changed("meetings")
    return {
        "stem": updated.stem,
        "ai_summary": updated.ai_summary,
        "model": model,
        "meeting": {
            **updated.summary(),
            "ai_summary": updated.ai_summary,
            "transcript": updated.transcript,
            "markdown": updated.markdown(),
            "speakers": meetings.speakers_in(updated.transcript),
        },
    }


@route("GET", "/api/llm/status")
def _llm_status(hub: HubHandler) -> Any:
    cfg = settings.load()
    info = llm.list_models(cfg["llm_url"])
    resolved = llm.resolve_model(cfg["llm_model"], info["models"]) if info["available"] else cfg["llm_model"]
    return {
        **info,
        "selected_model": cfg["llm_model"],
        "resolved_model": resolved,
        "polish_mode": cfg["polish_mode"],
    }


@route("POST", "/api/insights/generate")
def _generate_insights(hub: HubHandler) -> Any:
    cfg = settings.load()
    rows = hub.engine.history.rows()
    try:
        insights, model, count = llm.generate_insights(rows, cfg)
    except UserError as error:
        raise HubError(_llm_error_status(error), str(error)) from None
    return {"insights": insights, "count": count, "model": model}


@route("POST", "/api/meetings/([^/]+)/rename-speaker")
def _rename_meeting_speaker(hub: HubHandler) -> Any:
    content = hub.body()
    old_name = hub.text(content, "from")
    new_name = hub.text(content, "to")
    stem = _meeting(hub).stem
    updated = meetings.rename_speaker(stem, old_name, new_name)
    if updated is None:
        raise HubError(HTTPStatus.BAD_REQUEST, "Could not rename speaker. Avoid colons, asterisks, or empty names.")
    hub.engine.saved_things_changed("meetings")
    return {
        "ok": True,
        "meeting": {
            **updated.summary(),
            "ai_summary": updated.ai_summary,
            "transcript": updated.transcript,
            "markdown": updated.markdown(),
            "speakers": meetings.speakers_in(updated.transcript),
        },
    }


@route("GET", "/api/meetings/([^/]+)/audio")
def _meeting_sound(hub: HubHandler) -> Any:
    meeting = _meeting(hub)
    if not meeting.audio.is_file():
        raise HubError(HTTPStatus.NOT_FOUND, "This meeting has no recording.")
    hub.send_sound(meeting.audio)


@route("DELETE", "/api/meetings/([^/]+)")
def _delete_meeting(hub: HubHandler) -> Any:
    if _meeting(hub).status == meetings.RECORDING:
        raise HubError(HTTPStatus.CONFLICT, "This meeting is still being recorded.")
    meetings.delete_meeting(hub.parts[0])
    hub.engine.saved_things_changed("meetings")
    return {"ok": True}


@route("POST", "/api/meetings/([^/]+)/retry")
def _retry_meeting(hub: HubHandler) -> Any:
    hub.engine.retry_meeting(_meeting(hub).stem)
    return {"ok": True}


# ---- models ----
@route("GET", "/api/models")
def _models(hub: HubHandler) -> Any:
    chosen = settings.load()
    computer, speeds, cards = fit.this_computer(), measured_speeds(), graphics_cards()

    def describe(model: Model) -> dict[str, Any]:
        graphics = cards[model.engine] and chosen["device"] != "cpu"
        fitness = fit.rate(model, computer, speeds, graphics)
        return {
            **{
                name: getattr(model, name) for name in ("id", "name", "about", "repo", "license", "credit", "languages")
            },
            "word_errors": model.word_errors,
            "checked": model.listed,
            "recommended": model.id == DEFAULT_MODEL,
            "active": model.id == chosen["model"],
            "installed": store.is_installed(model, graphics),
            "size": sum(file.size for file in model.files_for(graphics)),
            "missing_part": missing_part(model.engine),
            "download": hub.engine.downloads.status(model.id),
            "rating": fitness.rating,
            "rating_reason": fitness.why,
            "wait": fitness.wait,
        }

    return {
        "models": [describe(model) for model in store.all_models()],
        "languages": LANGUAGES,
        "active_model": chosen["model"],
        "unchecked_models": chosen["unchecked_models"],
    }


def _model_from(hub: HubHandler, name: Any) -> Model:
    try:
        return store.find(str(name))
    except store.StoreError as error:
        raise HubError(HTTPStatus.NOT_FOUND, str(error)) from None


def _refuse_unchecked_models_unless_allowed() -> None:
    if not settings.load()["unchecked_models"]:
        raise HubError(HTTPStatus.FORBIDDEN, "Models that SuperFlow has not checked are switched off.")


@route("GET", "/api/models/search")
def _search_models(hub: HubHandler) -> Any:
    _refuse_unchecked_models_unless_allowed()
    try:
        return {"items": store.search(hub.query.get("q", ""))}
    except store.StoreError as error:
        raise HubError(HTTPStatus.BAD_GATEWAY, str(error)) from None


@route("POST", "/api/models/download")
def _download_model(hub: HubHandler) -> Any:
    name = hub.text(hub.body(), "model")
    try:
        model = store.find(name)
    except store.StoreError:
        _refuse_unchecked_models_unless_allowed()
        try:
            model = store.look_up(name)
        except store.StoreError as error:
            raise HubError(HTTPStatus.BAD_REQUEST, str(error)) from None
    graphics = graphics_cards()[model.engine] and settings.load()["device"] != "cpu"
    hub.engine.downloads.start(model, graphics)
    return {"ok": True}


@route("POST", "/api/models/cancel")
def _cancel_download(hub: HubHandler) -> Any:
    hub.engine.downloads.cancel(hub.text(hub.body(), "model"))
    return {"ok": True}


@route("POST", "/api/models/select")
def _select_model(hub: HubHandler) -> Any:
    model = _model_from(hub, hub.text(hub.body(), "model"))
    if not store.is_installed(model) and not store.adopt(model):
        raise HubError(HTTPStatus.CONFLICT, f"Download {model.name} first.")
    hub.engine.change_settings({"model": model.id})
    return {"ok": True}


@route("DELETE", "/api/models")
def _delete_model(hub: HubHandler) -> Any:
    model = _model_from(hub, hub.query.get("model"))
    if model.id == settings.load()["model"]:
        raise HubError(HTTPStatus.CONFLICT, "This model is in use. Choose another one first.")
    if (hub.engine.downloads.status(model.id) or {}).get("state") == "downloading":
        raise HubError(HTTPStatus.CONFLICT, "This model is still being downloaded.")
    store.delete(model)
    hub.engine.downloads.forget(model.id)
    return {"ok": True}


# ---- the pages themselves ----
@route("GET", r"/(|[\w.-]+)")  # No slashes, so an address can never leave the web folder.
def _page(hub: HubHandler) -> Any:
    path = WEB_DIR / (hub.parts[0] or "index.html")
    if not path.is_file():
        raise HubError(HTTPStatus.NOT_FOUND, "There is nothing at this address.")
    kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    hub._send(HTTPStatus.OK, f"{kind}; charset=utf-8", path.read_bytes())


# --------------------------------------------------------------------------
# Opening the window
# --------------------------------------------------------------------------
def open_hub(server: HubServer, page: str = "") -> None:
    """Show the Hub in its own window, or in the normal browser if that is not possible."""
    link = server.new_link(page)
    if browser := desktop.app_browser():
        profile = private_folder(data_dir() / "chrome-hub")
        command = [browser, f"--app={link}", "--class=SuperFlowHub", "--window-size=1220,780"]
        if os.environ.get("DISPLAY"):
            command.append("--ozone-platform=x11")
        command += ["--no-first-run", "--no-default-browser-check", f"--user-data-dir={profile}"]
    elif opener := shutil.which("xdg-open"):
        command = [opener, link]
    else:
        raise HubError(HTTPStatus.SERVICE_UNAVAILABLE, "No web browser was found. Install Chromium or Firefox.")
    subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )

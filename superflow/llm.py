"""Local LLM helper (Gemma via Ollama or any local OpenAI-compatible server).

Powers three optional features while keeping every word on this computer:
* Smart dictation polish ("clean" or "prompt" mode)
* Meeting note summaries (persisted in each meeting's Markdown note)
* Insights generated from recent dictations

Uses only Python's standard library and talks strictly to localhost endpoints.
"""

from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.request
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from .errors import UserError

log = logging.getLogger(__name__)

DEFAULT_LLM_URL = "http://127.0.0.1:11434"
DEFAULT_LLM_MODEL = "qwen3:0.6b"
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_MAX_MEETING_CHARS = 32_000
_MAX_INSIGHTS_CHARS = 12_000

_CLEAN_PROMPT = (
    "Clean the user's dictated speech into accurate, natural text. "
    "Fix grammar, punctuation, stutters, repeated words, and self-corrections "
    '(for example, "meet at 3 actually make that 4pm" becomes "meet at 4pm"). '
    "Preserve the speaker's exact intent, tone, and proper nouns. "
    "Output ONLY the cleaned text — never answer questions, never add quotes, "
    "and never add explanations."
)

_PROMPT_MODE_SYSTEM = (
    "Turn the user's spoken dictation into a clear, accurate, well-structured prompt "
    "ready to paste into an AI assistant. Keep every requirement, constraint, and detail. "
    "Remove hesitation and self-corrections. "
    "Output ONLY the rewritten prompt — never answer it, never add commentary."
)

_SUMMARIZE_PROMPT = (
    "Summarize this meeting transcript accurately in concise Markdown. "
    "Start with a 2 to 4 sentence overview, then include `### Key Points` as short bullets, "
    "and `### Action Items` as short bullets if concrete next steps were mentioned. "
    "Use only facts stated in the transcript; do not invent names, dates, or decisions."
)

_INSIGHTS_PROMPT = (
    "Review these recent voice dictations and write 3 to 5 concise Markdown bullet points "
    "covering the main recurring topics, speaking or phrasing patterns, and one or two "
    "practical suggestions (such as vocabulary terms or snippets to add). "
    "Stay strictly grounded in the provided dictations; avoid generic advice."
)


_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_CODE_FENCE = re.compile(r"^\s*```[a-zA-Z0-9_-]*\s*\n([\s\S]*?)\n```\s*$")
_CHATTY_LEAD = re.compile(
    r"^(?:(?:sure|certainly|of course)[,!.:]?\s*)?"
    r"(?:here(?:'s|’s| is) the (?:cleaned|polished|rewritten) (?:text|prompt|version)\s*[:\-]?\s*)",
    re.IGNORECASE,
)
_REFUSAL_RE = re.compile(
    r"^(?:sorry|i(?:'m|’m| am) (?:sorry|unable)|"
    r"i (?:can(?:not|'t|’t)|won't|won’t|apologize|don't have access)|"
    r"as an? (?:ai|language model))\b",
    re.IGNORECASE,
)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        raise UserError("Local AI server attempted an HTTP redirect, which is blocked.")


_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())


def _normalize_url(raw_url: str) -> str:
    url = (raw_url or DEFAULT_LLM_URL).strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme != "http" or parts.hostname not in _LOCAL_HOSTS:
        raise UserError("Local AI URL must be on localhost (http://127.0.0.1 or http://localhost).")
    try:
        port = parts.port
    except ValueError as error:
        raise UserError(f"Invalid Local AI URL port ({error}).") from None
    if port is not None and not (1 <= port <= 65535):
        raise UserError("Local AI URL port must be between 1 and 65535.")
    return url


def _is_openai(url: str) -> bool:
    return url.rstrip("/").endswith("/v1")


def _is_vision_model(name: str) -> bool:
    low = name.lower()
    return "-vl" in low or "vision" in low or "llava" in low


def _sort_models(names: list[str]) -> list[str]:
    """Put fast text-only sub-1B / small models first (LFM2, Qwen3, Gemma 3 1B, Granite, SmolLM2)."""
    preferred_order = (
        "lfm2:700m",
        "lfm2:350m",
        "lfm2",
        "qwen3:0.6b",
        "gemma3:1b",
        "qwen3:1.7b",
        "granite",
        "smollm2",
        "gemma4:e2b",
        "gemma",
    )

    def key(name: str) -> tuple[int, int, str]:
        low = name.lower()
        if not _is_vision_model(low):
            for rank, hint in enumerate(preferred_order):
                if hint in low:
                    return (0, rank, low)
        return (1, 0, low)

    return sorted(dict.fromkeys(names), key=key)


def _get_json(url: str, timeout: float) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with _LOCAL_OPENER.open(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Expected JSON object from Local AI server.")
    return data


def _post_json(url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    with _LOCAL_OPENER.open(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Expected JSON object from Local AI server.")
    return data


def list_models(base_url: str = DEFAULT_LLM_URL, timeout: float = 1.5) -> dict[str, Any]:
    """Check whether the local LLM server is reachable and list installed models."""
    try:
        url = _normalize_url(base_url)
    except UserError as error:
        return {"available": False, "url": base_url, "models": [], "error": str(error)}

    endpoint = f"{url}/models" if _is_openai(url) else f"{url}/api/tags"
    try:
        data = _get_json(endpoint, timeout=timeout)
    except (UserError, urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        hint = "Start the local OpenAI-compatible server." if _is_openai(url) else "Run 'ollama serve' to start it."
        return {
            "available": False,
            "url": url,
            "models": [],
            "error": f"Local AI server offline ({error}). {hint}",
        }

    if _is_openai(url):
        items = data.get("data") or []
        raw_names = (
            [str(item.get("id", "")).strip() for item in items if isinstance(item, dict)]
            if isinstance(items, list)
            else []
        )
    else:
        items = data.get("models") or []
        raw_names = (
            [str(item.get("name", "")).strip() for item in items if isinstance(item, dict)]
            if isinstance(items, list)
            else []
        )
    models = _sort_models([n for n in raw_names if n])
    return {"available": True, "url": url, "models": models, "error": ""}


def resolve_model(preferred: str, installed: list[str]) -> str:
    """Use the preferred model if installed, otherwise prefer an installed fast small text model."""
    wanted = (preferred or "").strip()
    if wanted and wanted in installed:
        return wanted
    text_models = [name for name in installed if not _is_vision_model(name)]
    for family in ("lfm2", "qwen3", "gemma", "granite", "smollm"):
        for name in text_models:
            if family in name.lower():
                return name
    if text_models:
        return text_models[0]
    if installed:
        return installed[0]
    return wanted or DEFAULT_LLM_MODEL


def _selected_model(url: str, settings: Mapping[str, Any]) -> str:
    preferred = str(settings.get("llm_model") or DEFAULT_LLM_MODEL).strip()
    status = list_models(url, timeout=1.5)
    if not status["available"]:
        raise UserError(status["error"] or "Local AI server is not running. Start Ollama with 'ollama serve'.")
    return resolve_model(preferred, status["models"])


def chat(
    system: str,
    user: str,
    settings: Mapping[str, Any],
    *,
    timeout: float = 15.0,
    max_tokens: int = 512,
    model: str | None = None,
) -> str:
    """Send a single non-streaming chat completion request to the local LLM server."""
    url = _normalize_url(str(settings.get("llm_url") or DEFAULT_LLM_URL))
    chosen_model = model or _selected_model(url, settings)
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]

    if _is_openai(url):
        endpoint = f"{url}/chat/completions"
        payload: dict[str, Any] = {
            "model": chosen_model,
            "messages": messages,
            "temperature": 0.1,
            "max_tokens": max_tokens,
            "stream": False,
        }
    else:
        endpoint = f"{url}/api/chat"
        payload = {
            "model": chosen_model,
            "messages": messages,
            "stream": False,
            "think": False,
            "options": {"temperature": 0.1, "num_predict": max_tokens},
        }

    try:
        data = _post_json(endpoint, payload, timeout=timeout)
    except urllib.error.HTTPError as error:
        detail = ""
        try:
            raw_err = error.read(512)
            if raw_err:
                detail = " ".join(raw_err.decode("utf-8", errors="replace").split())[:200]
        except (OSError, ValueError):
            detail = ""
        if detail:
            raise UserError(f"Local AI error (HTTP {error.code}): {detail}") from None
        raise UserError(f"Local AI error (HTTP {error.code}). Check that '{chosen_model}' is installed.") from None
    except (UserError, urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        raise UserError(f"Local AI request failed ({error}).") from None

    if _is_openai(url):
        choices = data.get("choices")
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            msg = choices[0].get("message")
            content = msg.get("content", "") if isinstance(msg, dict) else ""
        else:
            content = ""
    else:
        msg = data.get("message")
        content = msg.get("content", "") if isinstance(msg, dict) else ""

    raw_text = "" if content is None else str(content)
    result = _THINK_BLOCK.sub("", raw_text).strip()
    if not result:
        raise UserError("Local AI returned an empty response.")
    return result


def _spelling_hint(text: str, settings: Mapping[str, Any], *, max_terms: int = 40, max_chars: int = 400) -> str:
    raw = settings.get("replacements")
    if not isinstance(raw, Mapping) or not raw:
        return ""
    terms = list(dict.fromkeys(str(v).strip() for v in raw.values() if isinstance(v, str) and str(v).strip()))
    if not terms:
        return ""
    lowered = text.lower()
    mentioned = [t for t in terms if t.lower() in lowered]
    other = [t for t in terms if t.lower() not in lowered]
    kept: list[str] = []
    used = 0
    for term in (*mentioned, *other):
        cost = len(term) + (2 if kept else 0)
        if used + cost > max_chars or len(kept) >= max_terms:
            continue
        kept.append(term)
        used += cost
    if not kept:
        return ""
    return (
        " Spelling: preserve these exact spellings when these words or similar-sounding words appear: "
        + ", ".join(kept)
        + "."
    )


def _guard_polish_output(original: str, output: str) -> str:
    cleaned = output.strip()
    fence = _CODE_FENCE.match(cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    cleaned = _CHATTY_LEAD.sub("", cleaned).strip()
    orig_s = original.strip()
    if (
        len(cleaned) >= 2
        and cleaned[0] == cleaned[-1]
        and cleaned[0] in ('"', "'")
        and not (orig_s.startswith(cleaned[0]) and orig_s.endswith(cleaned[0]))
    ):
        cleaned = cleaned[1:-1].strip()
    if not cleaned or _REFUSAL_RE.match(cleaned):
        return original
    if len(cleaned) > max(200, len(original) * 3):
        return original
    return cleaned


def polish_text(text: str, settings: Mapping[str, Any]) -> str:
    """Rewrite dictated text using the local LLM when polish_mode is 'clean' or 'prompt'.

    Falls back silently to the original regex-cleaned text on any error or timeout so a
    dictation is never delayed past the budget or lost.
    """
    mode = str(settings.get("polish_mode") or "off")
    if mode == "off" or not text.strip():
        return text

    system = (_PROMPT_MODE_SYSTEM if mode == "prompt" else _CLEAN_PROMPT) + _spelling_hint(text, settings)
    max_tokens = max(256, len(text) // 2 + 128)
    try:
        raw = chat(system, text, settings, timeout=4.5, max_tokens=max_tokens)
    except UserError as error:
        log.warning("Smart polish skipped, using regex-cleaned text: %s", error)
        return text
    return _guard_polish_output(text, raw)


def summarize_meeting(title: str, transcript: str, settings: Mapping[str, Any]) -> tuple[str, str]:
    """Return (summary_markdown, model_used) for a meeting transcript."""
    body = transcript.strip()
    if not body:
        raise UserError("This meeting has no transcript to summarize yet.")
    if len(body) > _MAX_MEETING_CHARS:
        body = body[:_MAX_MEETING_CHARS] + "\n\n[Transcript truncated for length.]"
    url = _normalize_url(str(settings.get("llm_url") or DEFAULT_LLM_URL))
    model = _selected_model(url, settings)
    user = f"Meeting title: {title}\n\nTranscript:\n{body}"
    summary = chat(_SUMMARIZE_PROMPT, user, settings, timeout=60.0, max_tokens=700, model=model)
    return summary, model


def generate_insights(entries: list[Mapping[str, Any]], settings: Mapping[str, Any]) -> tuple[str, str, int]:
    """Return (insights_markdown, model_used, entry_count) from recent dictations."""
    texts = [str(row.get("text", "")).strip() for row in entries if str(row.get("text", "")).strip()]
    if not texts:
        raise UserError("Record a few dictations first before generating insights.")

    selected: list[str] = []
    total = 0
    for item in texts[:40]:
        line = f"- {item}"
        if total + len(line) > _MAX_INSIGHTS_CHARS and selected:
            break
        selected.append(line)
        total += len(line) + 1

    url = _normalize_url(str(settings.get("llm_url") or DEFAULT_LLM_URL))
    model = _selected_model(url, settings)
    user = "Recent dictations:\n" + "\n".join(selected)
    insights = chat(_INSIGHTS_PROMPT, user, settings, timeout=45.0, max_tokens=450, model=model)
    return insights, model, len(selected)

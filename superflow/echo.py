"""Acoustic echo-leak detection and transcript deduplication for dual-channel meetings.

When a user joins a call without headphones, the other side's voice leaks from the
speakers back into the microphone. The system-audio track ("Other") is clean, so
duplicated segments on the microphone track ("You") can be dropped safely — but ONLY
when the audio itself proves a steady-lag correlation between the two tracks.
With headphones on, no lines are ever dropped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

BLOCK_MS = 10
WINDOW_BLOCKS = 200  # 2.0 s windows
SHORT_MAX_LAG = 30  # 0..300 ms room speaker-to-mic lag
FAR_MAX_LAG = 200  # 310 ms..2.0 s Bluetooth / pipeline offset

THEM_LOUD = 0.004
ME_SOME = 0.0006
CORRELATED = 0.60
MIN_ACTIVE = 6
STRONG_MIN_ACTIVE = 3
MIN_LAG_WINDOWS = 3
MIN_RATE = 0.40
STRONG_RATE = 0.55
MIN_STEADY = 0.70
FAR_MIN_ACTIVE = 10
FAR_STRONG_CORR = 0.70

WINDOW_SEC = 1.5
TAIL_SEC = 0.5
LONG_TOKENS = 8
MID_TOKENS = 6
MIN_TOKENS = 3
LONG_OVERLAP = 0.60
MID_OVERLAP = 0.80
SHORT_OVERLAP = 0.95

_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_ACK = frozenset(
    {
        "yeah",
        "yes",
        "yep",
        "yup",
        "no",
        "nope",
        "right",
        "okay",
        "ok",
        "sure",
        "exactly",
        "true",
        "agreed",
        "fine",
        "great",
        "good",
        "thanks",
        "thank",
        "you",
        "please",
        "sorry",
        "absolutely",
        "definitely",
        "indeed",
        "correct",
        "cool",
        "perfect",
        "hi",
        "hello",
        "bye",
        "alright",
        "well",
        "so",
        "and",
        "but",
        "i",
        "me",
        "too",
        "also",
    }
)


@dataclass(frozen=True)
class EchoReport:
    """Result of comparing the microphone and system-audio loudness envelopes."""

    has_echo: bool = False
    offset_ms: float = 0.0
    correlated_windows: frozenset[int] = field(default_factory=frozenset)


def _to_float(samples: np.ndarray) -> np.ndarray:
    arr = np.asarray(samples)
    if arr.size == 0:
        return np.empty(0, dtype=np.float32)
    if np.issubdtype(arr.dtype, np.integer):
        return arr.astype(np.float32) / 32768.0
    return arr.astype(np.float32)


def envelopes(samples: np.ndarray, rate: int = 16_000, block_ms: int = BLOCK_MS) -> np.ndarray:
    """Compute per-block RMS loudness envelopes (default 10 ms blocks)."""
    floats = _to_float(samples)
    per_block = max(1, int(rate * block_ms / 1000))
    count = floats.size // per_block
    if count == 0:
        return np.empty(0, dtype=np.float32)
    trimmed = floats[: count * per_block].reshape(count, per_block)
    return np.sqrt(np.mean(trimmed * trimmed, axis=1, dtype=np.float64)).astype(np.float32)


def _pearson(a: np.ndarray, b: np.ndarray) -> float:
    if a.size < 2 or a.size != b.size:
        return 0.0
    da = a - a.mean()
    db = b - b.mean()
    denom = float(np.sqrt(np.dot(da, da) * np.dot(db, db)))
    if denom <= 1e-12:
        return 0.0
    return float(np.dot(da, db) / denom)


def _dominant_lag(hits: list[tuple[int, int, float]]) -> tuple[int, set[int]]:
    """Return (lag_blocks, matching_window_indices) for the tightest lag cluster (±1 block)."""
    if not hits:
        return 0, set()
    lags = sorted({lag for _, lag, _ in hits})
    best_lag = lags[0]
    best_windows: set[int] = set()
    for candidate in lags:
        matched = {win for win, lag, _ in hits if abs(lag - candidate) <= 1}
        if len(matched) > len(best_windows):
            best_windows = matched
            best_lag = candidate
    return best_lag, best_windows


def detect_echo(me_samples: np.ndarray, them_samples: np.ndarray, rate: int = 16_000) -> EchoReport:
    """Detect whether the system track ("them") leaks into the microphone track ("me").

    Checks room speaker lags (0..300 ms) first, then Bluetooth/pipeline offsets (310 ms..2 s).
    Returns `has_echo=False` whenever there is insufficient active audio or no steady lag.
    """
    me_env = envelopes(me_samples, rate=rate)
    them_env = envelopes(them_samples, rate=rate)
    usable = min(me_env.size, them_env.size)
    if usable < WINDOW_BLOCKS + SHORT_MAX_LAG:
        return EchoReport()

    active = 0
    short_hits: list[tuple[int, int, float]] = []
    far_pending: list[int] = []
    num_windows = (usable - SHORT_MAX_LAG) // WINDOW_BLOCKS

    for win in range(num_windows):
        start = win * WINDOW_BLOCKS
        end = start + WINDOW_BLOCKS
        t_win = them_env[start:end]
        m_win = me_env[start:end]
        if float(t_win.mean()) < THEM_LOUD or float(m_win.mean()) < ME_SOME:
            continue
        speaking = t_win >= THEM_LOUD
        if int(speaking.sum()) < 20:
            continue
        t_spk = t_win[speaking]
        active += 1
        best_corr = 0.0
        best_lag = 0
        for lag in range(SHORT_MAX_LAG + 1):
            m_win_lag = me_env[start + lag : end + lag]
            corr = _pearson(t_spk, m_win_lag[speaking])
            if corr > best_corr:
                best_corr = corr
                best_lag = lag
        if best_corr >= CORRELATED:
            short_hits.append((win, best_lag, best_corr))
        else:
            far_pending.append(win)

    if active >= STRONG_MIN_ACTIVE and short_hits:
        short_lag, short_wins = _dominant_lag(short_hits)
        hit_rate = len(short_hits) / active
        steady_share = len(short_wins) / len(short_hits)
        short_ok = False
        if active >= MIN_ACTIVE:
            short_ok = hit_rate >= MIN_RATE and (
                hit_rate >= STRONG_RATE or (len(short_wins) >= MIN_LAG_WINDOWS and steady_share >= MIN_STEADY)
            )
        else:
            short_ok = len(short_wins) >= STRONG_MIN_ACTIVE and (len(short_wins) / active) >= 0.75
        if short_ok:
            chosen = short_wins if len(short_wins) >= MIN_LAG_WINDOWS else {w for w, _, _ in short_hits}
            return EchoReport(
                has_echo=True,
                offset_ms=float(short_lag * BLOCK_MS),
                correlated_windows=frozenset(chosen),
            )

    # Far search for steady Bluetooth or software pipeline delay (310 ms .. 2.0 s).
    far_active = 0
    far_hits: list[tuple[int, int, float]] = []
    for win in far_pending:
        start = win * WINDOW_BLOCKS
        end = start + WINDOW_BLOCKS
        if end + FAR_MAX_LAG > me_env.size:
            continue
        t_win = them_env[start:end]
        speaking = t_win >= THEM_LOUD
        if int(speaking.sum()) < 20:
            continue
        t_spk = t_win[speaking]
        far_active += 1
        best_corr = 0.0
        best_lag = SHORT_MAX_LAG + 1
        for lag in range(SHORT_MAX_LAG + 1, FAR_MAX_LAG + 1):
            m_win_lag = me_env[start + lag : end + lag]
            corr = _pearson(t_spk, m_win_lag[speaking])
            if corr > best_corr:
                best_corr = corr
                best_lag = lag
        if best_corr >= CORRELATED:
            far_hits.append((win, best_lag, best_corr))

    if far_active >= FAR_MIN_ACTIVE and far_hits:
        far_lag, far_wins = _dominant_lag(far_hits)
        steady_corrs = [corr for win, _, corr in far_hits if win in far_wins]
        mean_corr = sum(steady_corrs) / len(steady_corrs) if steady_corrs else 0.0
        if (
            len(far_wins) >= MIN_LAG_WINDOWS
            and len(far_wins) / far_active >= MIN_RATE
            and len(far_wins) / len(far_hits) >= MIN_STEADY
            and mean_corr >= FAR_STRONG_CORR
            and len(far_wins) > len(short_hits)
        ):
            return EchoReport(
                has_echo=True,
                offset_ms=float(far_lag * BLOCK_MS),
                correlated_windows=frozenset(far_wins),
            )

    return EchoReport()


def _tokens(text: str) -> list[str]:
    out: list[str] = []
    for word in _WORD.findall(text):
        low = word.lower()
        if _CJK.search(low):
            out.extend(list(low))
        else:
            out.append(low)
    return out


def _token_overlap(a: list[str], b: list[str]) -> float:
    if not a or not b:
        return 0.0
    counts: dict[str, int] = {}
    for word in b:
        counts[word] = counts.get(word, 0) + 1
    shared = 0
    for word in a:
        have = counts.get(word, 0)
        if have > 0:
            shared += 1
            counts[word] = have - 1
    return shared / min(len(a), len(b))


def _estimate_end(start: float, tokens: list[str], next_start: float | None = None) -> float:
    est = start + max(0.8, len(tokens) * 0.35)
    if next_start is not None and next_start > start:
        return min(est, next_start)
    return est


def _window_correlated(me_start: float, me_end: float, report: EchoReport) -> bool:
    if not report.correlated_windows:
        return True
    win_sec = (WINDOW_BLOCKS * BLOCK_MS) / 1000.0
    shift = report.offset_ms / 1000.0
    for t in (me_start, (me_start + me_end) / 2.0, me_end):
        win = int((t - shift) // win_sec)
        if win in report.correlated_windows:
            return True
    return False


def _is_echo_text(
    me_start: float,
    me_end: float,
    me_text: str,
    them_shifted: list[tuple[float, float, list[str]]],
) -> bool:
    mine = _tokens(me_text)
    if not mine or len(mine) < MIN_TOKENS or all(w in _ACK for w in mine):
        return False

    near = [
        toks
        for o_start, o_end, toks in them_shifted
        if me_start <= o_end + WINDOW_SEC and me_end >= o_start - WINDOW_SEC and me_start < o_end + TAIL_SEC
    ]
    if not near:
        return False

    if len(mine) < MID_TOKENS:
        needed = SHORT_OVERLAP
    elif len(mine) < LONG_TOKENS:
        needed = MID_OVERLAP
    else:
        needed = LONG_OVERLAP

    if any(len(toks) >= MIN_TOKENS and _token_overlap(mine, toks) >= needed for toks in near):
        return True
    if len(mine) >= LONG_TOKENS and len(near) > 1:
        joined = [w for toks in near for w in toks]
        return _token_overlap(mine, joined) >= 0.75
    return False


def drop_echo_pieces(
    pieces: list[tuple[float, str, str]],
    report: EchoReport,
) -> list[tuple[float, str, str]]:
    """Drop duplicated 'You' segments when acoustic echo was confirmed by `detect_echo`."""
    if not report.has_echo:
        return pieces

    offset_sec = report.offset_ms / 1000.0
    them_raw = [(ts, _tokens(text)) for ts, speaker, text in pieces if speaker != "You" and text.strip()]
    if not them_raw:
        return pieces

    them_raw.sort(key=lambda item: item[0])
    them_shifted: list[tuple[float, float, list[str]]] = []
    for idx, (ts, toks) in enumerate(them_raw):
        nxt = them_raw[idx + 1][0] if idx + 1 < len(them_raw) else None
        end = _estimate_end(ts, toks, nxt)
        them_shifted.append((ts + offset_sec, end + offset_sec, toks))

    me_starts = sorted(ts for ts, speaker, _ in pieces if speaker == "You")
    kept: list[tuple[float, str, str]] = []
    for ts, speaker, text in pieces:
        if speaker == "You":
            mine = _tokens(text)
            nxt_me = next((t for t in me_starts if t > ts), None)
            me_end = _estimate_end(ts, mine, nxt_me)
            if _window_correlated(ts, me_end, report) and _is_echo_text(ts, me_end, text, them_shifted):
                continue
        kept.append((ts, speaker, text))
    return kept

"""Turning what the speech model heard into the text that is written.

The rule is to do as little as possible. Good speech models already write
capitals and punctuation, and every extra rule can damage a normal sentence.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

# Sounds that are not words. A sound may only be on a language's list if it is never
# a word in that language: "um" means "around" in German and "a" in Portuguese.
_ANY_LANGUAGE = r"uh+m*|e+hm+|um{2,}"
_FILLERS = {
    "en": r"uh+m*|e+hm+|um+|erm+",
    "de": r"uh+m*|e+hm+|[äö]h+m*",
    "fr": r"e+uh+|h+e+u+m*",
    "nl": r"uh+m*|e+hm*",
}
_ENGLISH_WORDS = frozenset({
    "the", "and", "to", "of", "you", "i", "it", "that", "is", "was", "we", "this", "for", "with", "but", "they",
    "what", "have", "be", "are", "not", "just", "like", "yeah", "there", "can", "do", "don't", "it's", "i'm",
    "my", "your", "about", "know", "think",
})
_STUTTER = frozenset({
    "i", "i'm", "i've", "i'll", "i'd", "me", "my", "we", "we're", "we've", "we'll", "us", "our", "you", "you're",
    "you've", "your", "he", "he's", "she", "she's", "it", "it's", "its", "they", "they're", "their", "them",
    "this", "these", "those", "there", "there's", "here", "the", "a", "an", "and", "but", "or", "so", "if",
    "then", "because", "cause", "of", "in", "on", "at", "for", "with", "from", "by", "about", "as", "into",
    "was", "were", "are", "be", "been", "have", "has", "can", "could", "will", "would", "should", "just", "like",
    "what", "what's", "which", "who", "when", "where", "why", "how", "yeah", "yes", "no", "okay", "ok", "well",
    "oh", "all", "any", "some", "that's", "don't", "didn't", "doesn't", "can't", "won't", "isn't", "wasn't",
    "also", "maybe",
})
_COMMA_STUTTER = frozenset({
    "yeah", "yes", "no", "okay", "ok", "oh", "well", "i", "i'm", "i've", "we", "we're", "they", "they're", "he",
    "she", "my", "our", "your", "their", "and", "but", "or", "of", "in", "on", "at", "for", "with", "from",
    "the", "a", "an",
})
_BE = frozenset({
    "be", "been", "being", "is", "was", "were", "are", "am", "i'm", "he's", "she's", "it's", "we're", "they're",
    "you're",
})
_LISTING = frozenset(("and", "or"))
_INTERJECTIONS = frozenset({
    "yeah", "yes", "no", "okay", "ok", "so", "well", "oh", "right", "sure", "alright", "cool", "hey", "hi", "now",
})
_STARTS_CLAUSE = frozenset({
    "i", "i'm", "i've", "i'll", "i'd", "we", "we're", "we'll", "you", "you're", "it", "it's", "they", "they're",
    "he", "he's", "she", "she's", "this", "that", "that's", "there", "there's", "so", "and", "but", "or",
    "because", "if", "when", "then", "yeah", "yes", "no", "okay",
})
_NUMBER_WORDS = frozenset({
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
    "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty", "thirty", "forty",
    "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "thousand", "million", "billion",
})
_FUZZY_MIN_LEN = 6

_LINES = {"new line": "\n", "new paragraph": "\n\n"}
_MARKS = {
    "comma": ",",
    "colon": ":",
    "semicolon": ";",
    "period": ".",
    "full stop": ".",
    "question mark": "?",
    "exclamation mark": "!",
    "exclamation point": "!",
}
_COMMAND = re.compile(
    r"(?P<before>[\s,.;:?!]*)\b(?P<name>" + "|".join([*_LINES, *_MARKS]).replace(" ", r"\s+") + r")\b[\s,.;:?!]*", re.I
)
# "The period was long" is not a command, and neither is "a new line of products".
_POINTING_WORDS = {"a", "an", "the", "this", "that", "these", "those", "each", "every", "any", "some", "no"}
_POINTING_WORDS |= {"my", "your", "his", "her", "its", "our", "their"}
_CAPITAL_NEXT = "\0"  # Marks where a sentence starts, until the letter after it is known.
_WRITTEN_WITHOUT_SPACES = re.compile(r"[\u0e00-\u0eff\u3040-\u30ff\u3400-\u9fff]")  # Thai, Lao, Japanese, Chinese
_QUOTED_SPAN = re.compile(r'("[^"]*"|“[^”]*”)')


def looks_english(text: str) -> bool:
    """Return True when at least 20% of words in `text` are common English words."""
    words = 0
    common = 0
    for word in re.findall(r"[A-Za-z']+", text.lower().replace("’", "'")):
        words += 1
        if word in _ENGLISH_WORDS:
            common += 1
        if words >= 500:
            break
    return words > 0 and (common / words) >= 0.2


def clean_text(heard: str, settings: Mapping[str, Any], language: str = "") -> str:
    """Return the text to write.

    `language` is a code such as "en", or "" if nobody knows. The dictionary and
    the snippets come last, so no other rule can change what the user chose.
    """
    text = heard = " ".join(heard.split())
    snippets = {_key(spoken): written for spoken, written in settings["snippets"].items()}
    if _key(text) in snippets:
        return snippets[_key(text)]

    is_english = language == "en" or (language == "" and looks_english(text))
    model_writes_sentences = text != text.lower()
    if settings["spoken_punctuation"] and language in ("", "en"):
        text = _COMMAND.sub(_write_mark, text)
    if settings["remove_fillers"]:
        filler_lang = "en" if is_english else language
        text = _apply_outside_quotes(text, lambda part: _remove_fillers(part, filler_lang, is_english))
    text = _apply_outside_quotes(text, lambda part: _collapse_stutters(part, is_english))
    if text != heard:  # Close the gaps that the removed words left behind.
        text = re.sub(r"[ ,]+(?=[.?!](?:\s|$))| +(?=[,;:](?:\s|$)|\n)|(?<=\n) +", "", text).strip(" ")
    text = re.sub(r"\0(\s*)(\w?)", lambda found: found[1] + found[2].upper(), text)
    if not model_writes_sentences:
        text = _write_sentences(text, language, tuple(snippets))
    text = text[:1].upper() + text[1:]

    replacements = {_key(spoken): written for spoken, written in settings["replacements"].items()}
    replacements.pop("", None)
    custom_words = list(
        dict.fromkeys(
            w
            for s, w in settings["replacements"].items()
            if isinstance(w, str) and w.strip() and _key(s) == _key(w)
        )
    )
    return _apply_dictionary(text, replacements, snippets, custom_words)


def _apply_outside_quotes(text: str, fn: Any) -> str:
    """Apply `fn` only to text outside double-quoted spans, preserving quotes verbatim."""
    parts = _QUOTED_SPAN.split(text)
    if len(parts) == 1:
        return fn(text)
    out: list[str] = []
    for idx, part in enumerate(parts):
        if idx % 2 == 1:
            out.append(part)
        else:
            out.append(fn(part) if part else part)
    return "".join(out)


def _key(text: str) -> str:
    """Return a phrase in the form used to compare it: small letters, no marks around it."""
    return " ".join(text.lower().split()).strip(" .,;:?!…。、")


def _pattern(phrase: str) -> str:
    """Return a search pattern that finds a phrase, but not inside of another word."""
    pattern = r"\s+".join(map(re.escape, phrase.split()))
    if _WRITTEN_WITHOUT_SPACES.search(phrase):
        return pattern
    return rf"(?<![\w@/]){pattern}(?![\w@/])"


def _in_address(text: str, start: int, end: int) -> bool:
    """Return True when the match is part of a domain or email dot-joined token."""
    before = text[max(0, start - 2) : start]
    after = text[end : end + 2]
    return bool(re.search(r"[\w]\.$", before) or re.match(r"^\.[\w]", after))


def _one_off(a: str, b: str) -> bool:
    """Return True when `a` and `b` differ by at most 1 insertion, deletion, or substitution."""
    if abs(len(a) - len(b)) > 1:
        return False
    i = 0
    while i < len(a) and i < len(b) and a[i] == b[i]:
        i += 1
    return (
        a[i + 1 :] == b[i + 1 :]
        or a[i + 1 :] == b[i:]
        or a[i:] == b[i + 1 :]
    )


def _spell_words(text: str, words: list[str]) -> str:
    """Fix split/hyphenated or 1-edit-off custom vocabulary words on unmatched text."""
    if not words or not text:
        return text
    out = text
    for word in words:
        compact = re.sub(r"[\s-]+", "", word)
        if len(compact) < 2 or not all(ch.isalnum() for ch in compact):
            continue
        joined = "[ -]?".join(map(re.escape, compact))
        pattern = re.compile(rf"(?<![\w@/]){joined}(?![\w@/])", re.I)
        edits: list[tuple[int, int]] = []
        for m in pattern.finditer(out):
            if _in_address(out, m.start(), m.end()):
                continue
            if m.group(0) != word:
                edits.append((m.start(), m.end()))
        for start, end in reversed(edits):
            out = out[:start] + word + out[end:]

    fuzzy = [(w, re.sub(r"[^\w]", "", w).lower()) for w in words]
    fuzzy = [(w, p) for w, p in fuzzy if len(p) >= _FUZZY_MIN_LEN]
    if not fuzzy:
        return out

    spans = [(m.start(), m.end(), m.group(0).lower()) for m in re.finditer(r"[^\W_]+", out)]
    fuzzy_edits: list[tuple[int, int, str]] = []
    i = 0
    while i < len(spans):
        matched = False
        for n in (2, 1):
            if i + n > len(spans):
                continue
            first_start, first_end, _ = spans[i]
            last_start, last_end, _ = spans[i + n - 1]
            if n == 2 and out[first_end:last_start] not in (" ", "-"):
                continue
            if _in_address(out, first_start, last_end):
                continue
            heard = "".join(spans[k][2] for k in range(i, i + n))
            hits = [w for w, p in fuzzy if heard != p and heard and heard[0] == p[0] and _one_off(heard, p)]
            if len(hits) == 1:
                fuzzy_edits.append((first_start, last_end, hits[0]))
                i += n
                matched = True
                break
        if not matched:
            i += 1
    for start, end, w in reversed(fuzzy_edits):
        out = out[:start] + w + out[end:]
    return out


def _apply_dictionary(
    text: str,
    replacements: Mapping[str, str],
    snippets: Mapping[str, str],
    custom_words: list[str],
) -> str:
    """Single-pass non-re-entrant replacement; run split/fuzzy jargon only on unmatched gaps."""
    combined = dict(replacements) | dict(snippets)
    if not combined:
        return _spell_words(text, custom_words)
    # Protect target spellings too so a shorter rule cannot match inside an already-correct target.
    protected: set[str] = set()
    for written in list(combined.values()):
        k = _key(written)
        if k and k not in combined:
            combined[k] = written
            protected.add(k)

    longest_first = sorted(combined, key=len, reverse=True)
    regex = re.compile("|".join(map(_pattern, longest_first)), flags=re.I)
    out: list[str] = []
    pos = 0
    for m in regex.finditer(text):
        start, end = m.start(), m.end()
        if _in_address(text, start, end):
            continue
        out.append(_spell_words(text[pos:start], custom_words))
        matched_key = _key(m.group(0))
        out.append(m.group(0) if matched_key in protected else combined[matched_key])
        pos = end
    out.append(_spell_words(text[pos:], custom_words))
    return "".join(out)


def _write_mark(found: re.Match[str]) -> str:
    """Turn a spoken command into its mark, unless it is a normal word here."""
    name = " ".join(found["name"].lower().split())
    words_before = re.findall(r"[\w']+", found.string[: found.start("name")].lower())[-2:]
    follows = found.string[found.end() :]
    if words_before and words_before[-1] in _POINTING_WORDS:
        return found[0]
    if name == "period" and (
        re.match(r"of\b", follows) or (follows[:1].islower() and _POINTING_WORDS.intersection(words_before))
    ):
        return found[0]  # "the Victorian period was long"
    if name in _LINES:
        return found["before"].strip() + _LINES[name] + _CAPITAL_NEXT
    # The model often writes a mark of its own next to the spoken one. Only one may stay.
    return _MARKS[name] + (_CAPITAL_NEXT if _MARKS[name] in ".?!" else "") + " "


def _word_of(core: str) -> str:
    return core.lower().replace("’", "'").replace("‘", "'")


def _is_number(core: str) -> bool:
    return any(ch.isdigit() for ch in core) or _word_of(core) in _NUMBER_WORDS


def _is_i(core: str) -> bool:
    return bool(re.match(r"^i(['’](?:m|ve|ll|d))?$", core, re.I))


def _remove_fillers(text: str, language: str, is_english: bool = False) -> str:
    fillers = _FILLERS.get(language, _ANY_LANGUAGE)

    def remove(found: re.Match[str]) -> str:
        return _CAPITAL_NEXT if found["sound"][0].isupper() else ""

    text = re.sub(rf"(?<![\w'’-])(?P<sound>{fillers})(?![\w'’-])(?!\s+oh\b)[\s,…]*", remove, text, flags=re.I)
    if not is_english:
        return text

    # Remove punctuated "you know" asides ("The cake was, you know, fine." -> "The cake was fine.")
    def _drop_you_know(m: re.Match[str]) -> str:
        before = m.group("before")
        yk = m.group("yk")
        trail = m.group("trail")
        end_mark = next((c for c in trail.replace("?", ".") if c in ".!…"), "")
        if end_mark:
            return end_mark + " " + (_CAPITAL_NEXT if yk[0].isupper() else "")
        cap = _CAPITAL_NEXT if (not before.strip() and yk[0].isupper()) else ""
        if "," in before:
            prev_word = re.findall(r"[\w']+", m.string[: m.start()].lower())
            next_word = re.findall(r"[\w']+", m.string[m.end() :].lower())
            if (prev_word and prev_word[-1] in _INTERJECTIONS) or (next_word and next_word[0] in _STARTS_CLAUSE):
                return ", " + cap
            return " " + cap
        return cap

    text = re.sub(
        r"(?P<before>(?:^|[,.?!…])\s*)(?P<yk>you\s+know)(?=[,.?!…])(?P<trail>[,.?!…]+)\s*",
        _drop_you_know,
        text,
        flags=re.I,
    )

    # Remove punctuated "like," asides, preserving "was, like, wow" and "like, five".
    def _drop_like(m: re.Match[str]) -> str:
        before = m.group("before")
        lk = m.group("lk")
        prev_words = re.findall(r"[\w']+", m.string[: m.start()].lower())
        next_words = re.findall(r"[\w']+", m.string[m.end() :].lower())
        if not before.strip() and not lk[0].isupper():
            return m.group(0)
        if prev_words and prev_words[-1] in _BE:
            return m.group(0)
        if next_words and (next_words[0].isdigit() or next_words[0] in _NUMBER_WORDS):
            return m.group(0)
        cap = _CAPITAL_NEXT if (not before.strip() and lk[0].isupper()) else ""
        if "," in before:
            if (prev_words and prev_words[-1] in _INTERJECTIONS) or (next_words and next_words[0] in _STARTS_CLAUSE):
                return ", " + cap
            return " " + cap
        return cap

    text = re.sub(
        r"(?P<before>(?:^|[,.?!…])\s*)(?P<lk>like),\s*",
        _drop_like,
        text,
        flags=re.I,
    )
    return text


def _collapse_stutters(text: str, is_english: bool) -> str:
    return "\n".join(_collapse_line_stutters(line, is_english) for line in text.split("\n"))


def _collapse_line_stutters(line: str, is_english: bool) -> str:
    raw_tokens = line.split(" ")
    tokens: list[list[str]] = []
    for raw in raw_tokens:
        if not raw:
            continue
        m = re.match(r"^([^\w]*)(.*?)([^\w]*)$", raw, re.U)
        if not m:
            tokens.append(["", raw, ""])
        else:
            tokens.append([m.group(1), m.group(2), m.group(3)])
    if len(tokens) < 2:
        return line

    def repeat_at(i: int, n: int) -> bool:
        if i + 2 * n > len(tokens):
            return False
        a = tokens[i : i + n]
        b = tokens[i + n : i + 2 * n]
        if any(not a[k][1] or _word_of(a[k][1]) != _word_of(b[k][1]) for k in range(n)):
            return False
        if any(_is_number(t[1]) for t in (*a, *b)):
            return False
        if any(t[2] for t in (*a[:-1], *b[:-1])) or any(t[0] for t in b):
            return False
        if b[0][1][:1].isupper() and not _is_i(b[0][1]):
            return False
        gap = a[-1][2]
        if is_english:
            words = [_word_of(t[1]) for t in a]
            if gap and (gap != "," or words[-1] not in _COMMA_STUTTER):
                return False
            if words[0] not in _STUTTER:
                return False
            return not (n > 1 and (words[-1] in _LISTING or (i > 0 and _word_of(tokens[i - 1][1]) == words[-1])))
        if gap:
            return False
        return n > 1 or (
            i + 2 < len(tokens)
            and _word_of(tokens[i + 2][1]) == _word_of(a[0][1])
            and not tokens[i + 1][2]
            and not tokens[i + 2][0]
        )

    i = 0
    while i < len(tokens):
        matched_n = next((n for n in (2, 1) if repeat_at(i, n)), 0)
        if not matched_n:
            i += 1
            continue
        copies = matched_n
        if matched_n == 1:
            while i + copies + 1 < len(tokens):
                cur, nxt = tokens[i + copies], tokens[i + copies + 1]
                if (
                    _word_of(nxt[1]) == _word_of(cur[1])
                    and (not cur[2] or (is_english and cur[2] == "," and _word_of(cur[1]) in _COMMA_STUTTER))
                    and not nxt[0]
                    and not (nxt[1][:1].isupper() and not _is_i(nxt[1]))
                ):
                    copies += 1
                else:
                    break
        gone = tokens[i]
        del tokens[i : i + copies]
        kept = tokens[i]
        kept[0] = gone[0] + kept[0]
        if gone[1][:1].isupper() and kept[1][:1].islower():
            kept[1] = kept[1][0].upper() + kept[1][1:]

    rebuilt = " ".join(lead + core + trail for lead, core, trail in tokens)
    if line.startswith(" ") and not rebuilt.startswith(" "):
        rebuilt = " " + rebuilt
    if line.endswith(" ") and not rebuilt.endswith(" "):
        rebuilt = rebuilt + " "
    return rebuilt


def _write_sentences(text: str, language: str, snippets: tuple[str, ...]) -> str:
    """Add capitals and a full stop, for models that only write small letters."""
    text = re.sub(r"([.?!]\s+)(\w)", lambda found: found[1] + found[2].upper(), text)
    if language == "en":
        text = re.sub(r"(?<![\w.])i(?=['’\s]|$)", "I", text)
    ends_with_a_letter = text[-1:].lower() != text[-1:].upper()  # Not so in Japanese, for example.
    if ends_with_a_letter and not text.lower().endswith(snippets):
        text += "."
    return text

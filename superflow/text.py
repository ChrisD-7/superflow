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


def clean_text(heard: str, settings: Mapping[str, Any], language: str = "") -> str:
    """Return the text to write.

    `language` is a code such as "en", or "" if nobody knows. The dictionary and
    the snippets come last, so no other rule can change what the user chose.
    """
    text = heard = " ".join(heard.split())
    snippets = {_key(spoken): written for spoken, written in settings["snippets"].items()}
    if _key(text) in snippets:
        return snippets[_key(text)]

    model_writes_sentences = text != text.lower()
    if settings["spoken_punctuation"] and language in ("", "en"):
        text = _COMMAND.sub(_write_mark, text)
    if settings["remove_fillers"]:
        text = _remove_fillers(text, language)
    if text != heard:  # Close the gaps that the removed words left behind.
        text = re.sub(r"[ ,]+(?=[.?!](?:\s|$))| +(?=[,;:](?:\s|$)|\n)|(?<=\n) +", "", text).strip(" ")
    text = re.sub(r"\0(\s*)(\w?)", lambda found: found[1] + found[2].upper(), text)
    if not model_writes_sentences:
        text = _write_sentences(text, language, tuple(snippets))
    text = text[:1].upper() + text[1:]

    words = {_key(spoken): written for spoken, written in settings["replacements"].items()} | snippets
    words.pop("", None)
    if not words:
        return text
    longest_first = sorted(words, key=len, reverse=True)
    return re.sub("|".join(map(_pattern, longest_first)), lambda found: words[_key(found[0])], text, flags=re.I)


def _key(text: str) -> str:
    """Return a phrase in the form used to compare it: small letters, no marks around it."""
    return " ".join(text.lower().split()).strip(" .,;:?!…。、")


def _pattern(phrase: str) -> str:
    """Return a search pattern that finds a phrase, but not inside of another word."""
    pattern = r"\s+".join(map(re.escape, phrase.split()))
    if _WRITTEN_WITHOUT_SPACES.search(phrase):
        return pattern
    return rf"(?<!\w){pattern}(?!\w)"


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


def _remove_fillers(text: str, language: str) -> str:
    fillers = _FILLERS.get(language, _ANY_LANGUAGE)

    def remove(found: re.Match[str]) -> str:
        return _CAPITAL_NEXT if found["sound"][0].isupper() else ""

    return re.sub(rf"(?<![\w'’-])(?P<sound>{fillers})(?![\w'’-])[\s,…]*", remove, text, flags=re.I)


def _write_sentences(text: str, language: str, snippets: tuple[str, ...]) -> str:
    """Add capitals and a full stop, for models that only write small letters."""
    text = re.sub(r"([.?!]\s+)(\w)", lambda found: found[1] + found[2].upper(), text)
    if language == "en":
        text = re.sub(r"(?<![\w.])i(?=['’\s]|$)", "I", text)
    ends_with_a_letter = text[-1:].lower() != text[-1:].upper()  # Not so in Japanese, for example.
    if ends_with_a_letter and not text.lower().endswith(snippets):
        text += "."
    return text

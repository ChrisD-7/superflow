"""Cleaning up must never damage a normal sentence (finding H5)."""

import pytest

from superflow import settings
from superflow.text import clean_text


def clean(heard: str, language: str = "en", **changes) -> str:
    return clean_text(heard, settings.defaults() | changes, language)


@pytest.mark.parametrize(
    ("language", "sentence"),
    [
        ("en", "It costs 3.5 dollars."),
        ("en", "Visit github.com today, e.g. the docs."),
        ("en", "Install node.js first."),
        ("en", "Ah, I see. The iPhone is here."),
        ("en", "The Victorian period was long."),
        ("en", "Hmm, that is a well-known uh-oh moment."),
        ("de", "Wir treffen uns um acht Uhr."),
        ("pt", "Eu quero um livro."),
        ("", "Wir treffen uns um acht Uhr."),  # The language is not known.
        ("", "Eu quero um livro."),
        ("it", "Ho visto i ragazzi."),
        ("ja", "今日はいい天気です"),
        ("ar", "مرحبا بالعالم"),
        ("fr", "Il est là, n'est-ce pas ?"),
        ("en", "It costs .5 percent more."),
    ],
)
def test_good_text_stays_as_it_is(language, sentence):
    assert clean(sentence, language) == sentence


@pytest.mark.parametrize(
    ("language", "heard", "written"),
    [
        ("en", "um hello uh world", "Hello world."),
        ("en", "Yes. Um, the thing is ready.", "Yes. The thing is ready."),
        ("en", "Uhm, it works, um.", "It works."),
        ("de", "Ähm, wir gehen um acht, äh, los.", "Wir gehen um acht, los."),
        ("fr", "Euh, je pense.", "Je pense."),
        ("", "Uh, eu quero um livro.", "Eu quero um livro."),
        ("en", "um", ""),
        ("en", "  ", ""),
    ],
)
def test_fillers_are_removed(language, heard, written):
    assert clean(heard, language) == written


def test_fillers_stay_if_the_user_wants_them():
    assert clean("Um, hello.", remove_fillers=False) == "Um, hello."


def test_models_that_only_write_small_letters_get_sentences():
    assert clean("hello world. i think i'm late, see node.js") == "Hello world. I think I'm late, see node.js."
    assert clean("ho visto i ragazzi", "it") == "Ho visto i ragazzi."


@pytest.mark.parametrize(
    ("heard", "written"),
    [
        ("hello comma how are you question mark new line thanks", "Hello, how are you?\nThanks."),
        ("Hello, comma, how are you? Question mark.", "Hello, how are you?"),
        ("Hello. New paragraph. How are you?", "Hello.\n\nHow are you?"),
        ("Please send me the file period", "Please send me the file."),
        ("Send the file, period. Then call me.", "Send the file. Then call me."),
        ("The Victorian period was long period", "The Victorian period was long."),
        ("A new line of products, and a comma.", "A new line of products, and a comma."),
        ("Over a period of time.", "Over a period of time."),
        ("Three things colon one semicolon two", "Three things: one; two"),
        ("wow exclamation point new line new line bye", "Wow!\n\nBye."),
        ("the 1990s full stop next", "The 1990s. Next."),
    ],
)
def test_spoken_punctuation(heard, written):
    assert clean(heard, spoken_punctuation=True) == written


def test_spoken_punctuation_is_english_only():
    assert clean("Das Comma period", "de", spoken_punctuation=True) == "Das Comma period"


def test_dictionary_words_keep_their_own_capitals():
    words = {"i phone": "iPhone", "postgres": "PostgreSQL", "c++": "C++", "super  flow": "SuperFlow"}
    assert clean("i phone is here", replacements=words) == "iPhone is here."
    assert clean("Use Postgres, c++ and Super Flow.", replacements=words) == "Use PostgreSQL, C++ and SuperFlow."
    assert clean("postgresql", replacements=words) == "Postgresql."  # Not inside of another word.


def test_dictionary_works_without_spaces_between_words():
    assert (
        clean("私はスーパーフローが好き", "ja", replacements={"スーパーフロー": "SuperFlow"}) == "私はSuperFlowが好き"
    )


def test_a_snippet_alone_is_written_exactly():
    snippets = {"my email": "a@example.com", "sig": "Best,\nAlex", "um": "Universal Music"}
    for heard in ("my email", "My email.", " My  Email! "):
        assert clean(heard, snippets=snippets) == "a@example.com"
    assert clean("Sig.", snippets=snippets) == "Best,\nAlex"
    assert clean("um", snippets=snippets) == "Universal Music"


def test_snippets_inside_a_sentence():
    snippets = {"my email": "a@example.com", "cal": "https://short", "cal link": "https://cal.example/30m"}
    assert clean("reach me at my email please", snippets=snippets) == "Reach me at a@example.com please."
    assert clean("book via cal link", snippets=snippets) == "Book via https://cal.example/30m"
    assert clean("Reach me at My Email, please.", snippets=snippets) == "Reach me at a@example.com, please."
    assert clean("Book via cal link.", snippets=snippets) == "Book via https://cal.example/30m."
    assert clean("This is typical.", snippets=snippets) == "This is typical."


def test_special_characters_in_words_are_written_as_they_are():
    assert clean("path", snippets={"path": r"C:\new\1"}) == r"C:\new\1"
    assert clean("use path now", replacements={"path": r"\g<0>\1"}) == r"Use \g<0>\1 now."


def test_split_and_fuzzy_custom_vocabulary_and_non_reentrant_replacement():
    words = {"posthog": "PostHog", "openai": "OpenAI", "frigate": "Frigate", "a": "b", "b": "c"}
    assert clean("we use post hog and open-ai daily", replacements=words) == "We use PostHog and OpenAI daily."
    assert clean("check frigat and posthod today", replacements=words) == "Check Frigate and PostHog today."
    # Non-re-entrant: "a" -> "b" must not be chained into "c".
    assert clean("say a", replacements=words) == "Say b."
    # Email/domain dot-adjacent tokens are not rewritten.
    assert clean("visit posthog.com now", replacements=words) == "Visit posthog.com now."


def test_quoted_spans_asides_stutters_and_looks_english():
    assert clean('He said "um, I I think" yesterday.') == 'He said "um, I I think" yesterday.'
    assert clean("The cake was, you know, fine.") == "The cake was fine."
    assert clean("You know, it works.") == "It works."
    assert clean("The garden, you know?") == "The garden."
    assert clean("It was, like, wow.") == "It was, like, wow."
    assert clean("There were like, five of them.") == "There were like, five of them."
    assert clean("Like, we should go.") == "We should go."
    assert clean("I I think in the in the morning.") == "I think in the morning."
    # Legitimate doubled grammar stays intact.
    assert clean("I know that that had had an effect.") == "I know that that had had an effect."
    # Empty language with German text does not strip "um" (looks_english is False).
    assert clean("Wir treffen uns um acht Uhr", "") == "Wir treffen uns um acht Uhr"
    # Empty language with English text strips English "um".
    assert clean("I think um we are ready", "") == "I think we are ready"

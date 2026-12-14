"""The chat page's own words (webchat_words.py): every language has every word, written in its own script and
with the same blanks to fill, and the page offers each language the bot speaks with its first message."""
import re

import pytest

from angatlo.adapters.sarvam import SUPPORTED_LANGUAGES
from angatlo.agent.messages import FIRST_MESSAGES
from angatlo.languages import script_language
from angatlo.webchat_words import (
    ENGLISH_NAMES,
    NAMES,
    ORDER,
    OTHER_FIRST_MESSAGES,
    OTHER_LANGUAGES,
    WORDS,
    html_lang,
)

BLANK = re.compile(r"\{[A-Za-z_]+\}")  # a blank the page fills, or a {ZWNJ} an f-string left unfilled
INDIAN = [language for language in ORDER if language != "en-IN"]


def test_the_page_offers_each_language_the_bot_speaks_with_its_first_message():
    assert len(ORDER) == len(set(ORDER)) == 4
    assert set(ORDER) == set(NAMES) == set(WORDS) == set(FIRST_MESSAGES)


@pytest.mark.parametrize("language", ORDER)
def test_every_language_has_every_word_with_the_same_blanks(language):
    english = WORDS["en-IN"]
    assert set(WORDS[language]) == set(english)
    for key, text in WORDS[language].items():
        assert text.strip() == text and text, key
        assert sorted(BLANK.findall(text)) == sorted(BLANK.findall(english[key])), key


@pytest.mark.parametrize("language", INDIAN)
def test_each_languages_words_are_written_in_its_own_script(language):
    """A line pasted into the wrong language's place would show a maker a script she may not read."""
    for key, text in WORDS[language].items():
        assert script_language(text) == language, key
    assert script_language(NAMES[language]) == script_language(FIRST_MESSAGES[language]) == language


def test_the_english_words_are_plain_english():
    assert all(script_language(text) == "" for text in WORDS["en-IN"].values())


def test_the_first_screen_names_every_language_she_can_use_once_in_its_own_script():
    """The four rows and the seven behind "more languages" cover every language Sarvam reads and speaks."""
    assert set(ORDER) | set(OTHER_LANGUAGES) == SUPPORTED_LANGUAGES
    assert not set(ORDER) & set(OTHER_LANGUAGES)
    for language, name in OTHER_LANGUAGES.items():
        assert script_language(name) == language


def test_english_comes_first_and_every_language_has_its_english_name():
    """English is the neutral start, and its name beside each script lets anyone read the list (user, 14 Dec)."""
    assert ORDER[0] == "en-IN"
    assert set(ENGLISH_NAMES) == SUPPORTED_LANGUAGES
    assert all(name.isascii() and name.istitle() for name in ENGLISH_NAMES.values())


def test_a_tap_on_one_of_the_other_languages_starts_her_chat_in_it():
    """The page sends the row's first message as she would type it, and its script sets her language."""
    assert list(OTHER_FIRST_MESSAGES) == list(OTHER_LANGUAGES)
    for language, words in OTHER_FIRST_MESSAGES.items():
        assert script_language(words) == language


@pytest.mark.parametrize("language", ORDER)
def test_the_more_languages_row_counts_the_languages_behind_it(language):
    assert re.findall(r"\d+", WORDS[language]["more_languages"]) == [str(len(OTHER_LANGUAGES))]


@pytest.mark.parametrize(("language", "tag"), [("kn-IN", "kn"), ("en-IN", "en"), ("od-IN", "or"), ("pa-IN", "pa")])
def test_each_language_gets_the_html_tag_a_browser_knows(language, tag):
    """Sarvam calls Odia od-IN; the web's tag for it is or, so a browser picks the right font and voice."""
    assert html_lang(language) == tag

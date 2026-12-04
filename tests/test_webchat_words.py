"""The chat page's own words (webchat_words.py): every language has every word, written in its own script and
with the same blanks to fill, and the page offers each language the bot speaks with its first message."""
import re

import pytest

from angatlo.agent.messages import FIRST_MESSAGES
from angatlo.languages import script_language
from angatlo.webchat_words import NAMES, ORDER, WORDS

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

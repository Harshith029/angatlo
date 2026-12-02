"""The guide as she receives it: in her language once it is known, with every number and command kept."""
import re

import pytest

from angatlo.adapters.sarvam import MAX_TRANSLATE_CHARACTERS
from angatlo.adapters.whatsapp import MAX_TEXT
from angatlo.agent.events import Intent, Say
from angatlo.agent.messages import GUIDE, LANGUAGE_HINTS, MESSAGES
from angatlo.languages import script_language
from angatlo.runtime.answers import RuleAnswerParser
from angatlo.runtime.compose import compose
from angatlo.runtime.fakes import IdentityTranslator


class Rewrites:
    """A translator that changes one piece of the text, as a machine translation might."""

    def __init__(self, old: str, new: str) -> None:
        self.old, self.new = old, new

    def translate(self, text: str, source: str, target: str) -> str:
        return text.replace(self.old, self.new)


def test_while_her_language_is_not_known_the_guide_ends_with_a_line_in_each_language():
    body = compose(Say(GUIDE), "", IdentityTranslator()).body
    assert body.startswith(MESSAGES[GUIDE])
    assert body.endswith("\n".join(LANGUAGE_HINTS.values()))


@pytest.mark.parametrize("language", ["en-IN", "kn-IN"])
def test_once_her_language_is_known_the_guide_has_no_lines_in_other_languages(language):
    assert compose(Say(GUIDE), language, IdentityTranslator()).body == MESSAGES[GUIDE]


def test_each_language_line_is_written_in_its_own_script():
    """Typing in that script switches her replies to that language (languages.py)."""
    assert {language: script_language(line) for language, line in LANGUAGE_HINTS.items()} == {
        language: language for language in LANGUAGE_HINTS}


def test_a_translation_that_changes_a_command_is_not_sent():
    """She would type the translated "/help", and it would not work: the guide goes in English instead."""
    assert compose(Say(GUIDE), "kn-IN", Rewrites("/help ", "/ಸಹಾಯ ")).body == MESSAGES[GUIDE]


def test_a_translation_that_keeps_every_number_and_command_is_sent():
    assert compose(Say(GUIDE), "kn-IN", Rewrites("Namaste", "ನಮಸ್ತೆ")).body.startswith("ನಮಸ್ತೆ")


def test_the_guide_fits_one_sarvam_translation_and_one_whatsapp_message():
    assert len(MESSAGES[GUIDE]) <= MAX_TRANSLATE_CHARACTERS
    assert len(compose(Say(GUIDE), "", IdentityTranslator()).body) <= MAX_TEXT


def test_every_command_the_guide_names_does_what_it_says():
    parser = RuleAnswerParser()
    named = re.findall(r"/[a-z]+", MESSAGES[GUIDE])
    assert {command: parser.intent(command) for command in named} == {
        "/help": Intent.HELP, "/helper": Intent.HUMAN, "/delete": Intent.DELETE}

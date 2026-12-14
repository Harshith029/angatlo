"""The guide as she receives it: in her language once it is known, with every number and command kept."""
import re

import pytest

from angatlo.adapters.sarvam import MAX_TRANSLATE_CHARACTERS
from angatlo.adapters.whatsapp import MAX_TEXT
from angatlo.agent.events import Button, Intent, Say
from angatlo.agent.messages import GUIDE, GUIDE_WEB, LANGUAGE_HINTS, MESSAGES
from angatlo.languages import script_language
from angatlo.runtime.answers import RuleAnswerParser
from angatlo.runtime.compose import compose, keeps_fixed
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


class OneWord:
    """Translates every text into one short word, and notes each text it was given, as Sarvam charges by those."""

    def __init__(self) -> None:
        self.given: list[str] = []

    def translate(self, text: str, source: str, target: str) -> str:
        self.given.append(text)
        return "ಸರಿ"


def test_it_counts_the_english_characters_given_to_translation_not_the_translations():
    """CodeRabbit, 5 Dec: Sarvam charges by the English it is given (runtime/spend.py), so that is what is metered."""
    say = Say("ask_veg", buttons=(Button("V:yes", "btn_yes"), Button("V:no", "btn_no")))
    translator = OneWord()
    composed = compose(say, "kn-IN", translator)
    assert composed.body == "ಸರಿ" and translator.given == [MESSAGES["ask_veg"], MESSAGES["btn_yes"], MESSAGES["btn_no"]]
    assert composed.translated_characters == len("Is this food vegetarian?") + len("Yes") + len("No")
    assert compose(say, "en-IN", translator).translated_characters == 0


def test_a_translation_not_sent_still_counts_the_english_it_was_made_from():
    say = Say("fssai_on_label", {"number": "20123456789012"}, (Button("F:yes", "btn_yes"),))
    composed = compose(say, "kn-IN", OneWord())  # the number did not come through: her message goes in English
    assert composed.body == MESSAGES["fssai_on_label"].format(number="20123456789012")
    assert composed.translated_characters == len(composed.body)  # its button titles were never sent


def test_a_translation_that_keeps_every_number_and_command_is_sent():
    assert compose(Say(GUIDE), "kn-IN", Rewrites("Namaste", "ನಮಸ್ತೆ")).body.startswith("ನಮಸ್ತೆ")


@pytest.mark.parametrize(("english", "translated"), [
    ("Send 20 photos.", "ಕಳುಹಿಸಿ 120 ಫೋಟೋ."),
    ("Send 2 and 5 photos.", "ಕಳುಹಿಸಿ 25 ಫೋಟೋ."),
    ("Send 1 photo, then 1 more.", "1 ಫೋಟೋ ಕಳುಹಿಸಿ."),
    ("Is this food vegetarian?", "ಇದು ಸಸ್ಯಾಹಾರಿ ಆಹಾರವೇ? /delete"),
], ids=["changed-around-it", "run-together", "one-of-two", "a-command-added"])
def test_a_translation_keeps_each_number_whole_and_names_no_command_of_its_own(english, translated):
    """Code review, 4 Dec: "120" passed for "20", because the English number was found inside it. Security review,
    4 Dec: a team correction could name a /command the English does not, which she would then type."""
    assert not keeps_fixed(english, translated)


def test_a_translation_may_put_the_numbers_in_its_own_order_and_add_one():
    assert keeps_fixed("Send 2 photos, then wait 5 minutes.", "5 ನಿಮಿಷ ಕಾಯಿರಿ, ನಂತರ 2 ಫೋಟೋ ಕಳುಹಿಸಿ. ಹಂತ 1.")


def test_the_guide_fits_one_sarvam_translation_and_one_whatsapp_message():
    assert len(MESSAGES[GUIDE]) <= MAX_TRANSLATE_CHARACTERS
    assert len(compose(Say(GUIDE), "", IdentityTranslator()).body) <= MAX_TEXT


def test_every_command_the_guide_names_does_what_it_says():
    parser = RuleAnswerParser()
    named = re.findall(r"/[a-z]+", MESSAGES[GUIDE])
    assert {command: parser.intent(command) for command in named} == {
        "/help": Intent.HELP, "/helper": Intent.HUMAN, "/delete": Intent.DELETE}


def test_the_web_chat_guide_points_at_the_menu_not_at_whatsapps_commands():
    """Live run, 4 Dec: the web chat's guide said "send /help, /helper or /delete", WhatsApp's commands, while
    her page has a Menu with the same three choices."""
    body = compose(Say(GUIDE), "en-IN", IdentityTranslator(), web=True).body
    assert body == MESSAGES[GUIDE_WEB]
    assert "Menu" in body and not re.search(r"/[a-z]+", body)


def test_on_the_web_the_guide_is_in_one_language_as_the_first_screen_names_the_others():
    """The user, 14 Dec: three more scripts under an English message are noise to a reader of one. The page's
    first screen lists every language (webchat_words.py), and the guide says she can answer in hers."""
    assert compose(Say(GUIDE), "", IdentityTranslator(), web=True).body == MESSAGES[GUIDE_WEB]
    assert "in your own language" in MESSAGES[GUIDE_WEB]


def test_the_web_guide_differs_from_whatsapps_only_in_its_last_line():
    assert MESSAGES[GUIDE].rsplit("\n\n", 1)[0] == MESSAGES[GUIDE_WEB].rsplit("\n\n", 1)[0]
    assert len(MESSAGES[GUIDE_WEB]) <= MAX_TRANSLATE_CHARACTERS


def test_other_messages_read_the_same_on_both_channels():
    say = Say("ask_fssai")
    assert compose(say, "en-IN", IdentityTranslator(), web=True) == compose(say, "en-IN", IdentityTranslator())


@pytest.mark.parametrize("original, changed", [
    ("Cost Rs 80, price Rs 95", "Cost Rs 95, price Rs 80"),  # BUG-18: swapped values
    ("Rs 90", "Rs 90,000"),  # a value grown by a comma group
    ("Rs 90", "Rs 90 and 7"),  # an extra number
])
def test_a_translation_that_swaps_grows_or_adds_numbers_is_never_kept(original, changed):
    assert keeps_fixed(original, changed, strict=True) is False


def test_numbers_in_the_same_order_are_kept():
    assert keeps_fixed("Cost Rs 80, price Rs 95", "Cost 80 rupees, price 95 rupees", strict=True) is True


def test_a_money_message_is_checked_strictly_and_others_keep_their_room_to_reorder():
    from angatlo.runtime.compose import STRICT_MESSAGES
    assert {"price_review", "price_below_floor", "price_above_mrp", "listing_passes", "readback"} <= STRICT_MESSAGES
    assert keeps_fixed("Cost Rs 80, price Rs 95", "Cost Rs 95, price Rs 80") is True  # the loose check, as before


def test_a_warning_that_names_the_mrp_and_the_floor_keeps_them_in_their_order():
    """CodeRabbit on #16: a translation that swapped the floor and the MRP would pass the loose check."""
    from angatlo.runtime.compose import STRICT_MESSAGES
    assert "mrp_below_floor" in STRICT_MESSAGES
    assert not keeps_fixed("floor Rs 120.00, MRP Rs 90.00", "MRP Rs 90.00, floor Rs 120.00", strict=True)


@pytest.mark.parametrize("english, translated", [("Rs 1,000", "Rs 1.000"), ("Rs 85.50", "Rs 85,50")])
def test_a_changed_mark_inside_an_amount_is_a_changed_amount(english, translated):
    """CodeRabbit on #16: digit runs alone let "1,000" become "1.000"."""
    assert not keeps_fixed(english, translated, strict=True)
    assert keeps_fixed(english, english, strict=True)


def test_the_counts_of_a_label_check_keep_their_order_so_each_gets_its_own_colour():
    """CodeRabbit on #16: the page colours the three counts by their order (chat-words.js), so a translation that
    puts "Missing" first would show it with the green tick."""
    say = Say("summary", {"total": "11", "fine": "8", "missing": "2", "unclear": "1"})

    class PutsMissingFirst:
        def translate(self, text: str, source: str, target: str) -> str:
            return "11. Missing: 2. Fine: 8. Not clear: 1."

    assert compose(say, "hi-IN", PutsMissingFirst()).body == compose(say, "en-IN", IdentityTranslator()).body

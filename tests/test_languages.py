"""The language she writes in, found from the script of her words, on this laptop with no network."""
import pytest

from angatlo.adapters.sarvam import SUPPORTED_LANGUAGES
from angatlo.languages import SCRIPTS, asked_language, script_language


@pytest.mark.parametrize("text, language", [
    ("ನನ್ನ ಆಹಾರ ಲೇಬಲ್ ಪರಿಶೀಲಿಸಿ", "kn-IN"),  # Kannada: the presentation is in Bengaluru
    ("నా ఆహార లేబుల్ తనిఖీ చేయండి", "te-IN"),
    ("मेरा फ़ूड लेबल जाँचें", "hi-IN"),
    ("வணக்கம்", "ta-IN"), ("നമസ്കാരം", "ml-IN"), ("নমস্কার", "bn-IN"), ("નમસ્તે", "gu-IN"),
    ("ਸਤ ਸ੍ਰੀ ਅਕਾਲ", "pa-IN"), ("ନମସ୍କାର", "od-IN"),
    ("ಹೌದು 200 g", "kn-IN"),  # her script wins over Latin letters and digits beside it
    ("೨೦೦ ಗ್ರಾಂ", "kn-IN"),  # Kannada digits are Kannada too
])
def test_the_script_she_writes_in_names_her_language(text, language):
    assert script_language(text) == language


@pytest.mark.parametrize("text", ["hi", "ok", "200 g", "Mango pickle, 1 kg", "", "   ", "ಕ", "?!"])
def test_latin_letters_digits_or_one_stray_letter_name_no_language(text):
    """An English word or "200 g" in a Kannada chat must not switch her replies to English."""
    assert script_language(text) == ""


@pytest.mark.parametrize("text", ["१२", "।।", "॥ ॥", "ok १२", "೧೨", "౧౨ ।"])
def test_a_scripts_digits_and_signs_name_no_language(text):
    """CodeRabbit, 5 Dec: Devanagari digits typed in a Kannada chat switched her replies to Hindi."""
    assert script_language(text) == ""


@pytest.mark.parametrize("text, language", [("हाँ", "hi-IN"), ("ಸರಿ १२", "kn-IN"), ("అవును ౨", "te-IN")])
def test_her_letters_name_her_language_whatever_digits_she_types(text, language):
    assert script_language(text) == language


@pytest.mark.parametrize("text", [
    "माझे फूड लेबल तपासा",  # the page's Marathi first message (webchat_words.py)
    "मराठी", "हे आंब्याचे लोणचे आहे", "मीठ आणि मसाला", "मला मदत पाहिजे", "तिळाची चटणी, हळद",
])
def test_marathi_is_told_from_hindi_by_its_own_words_and_letter(text):
    """Both are written in Devanagari: a maker who typed Marathi was answered in Hindi."""
    assert script_language(text) == "mr-IN"


@pytest.mark.parametrize("text", [
    "मेरा फ़ूड लेबल जाँचें", "हाँ, यह सही है", "आम का अचार", "नमक और मसाला", "मुझे मदद चाहिए", "नहीं",
    "आमआहेर",  # a Marathi word inside another word says nothing
])
def test_hindi_stays_hindi(text):
    assert script_language(text) == "hi-IN"


@pytest.mark.parametrize("text, language", [
    ("120 ग्रॅम", "mr-IN"), ("मसाला", "mr-IN"),  # could be either: her chat is in Marathi, so it stays so
    ("यह सही है", "hi-IN"), ("मुझे मदद चाहिए", "hi-IN"),  # plainly Hindi: she has changed to it
    ("ಹೌದು ಸರಿ", "kn-IN"), ("ok", ""),
])
def test_in_a_marathi_chat_devanagari_stays_marathi_unless_it_is_plainly_hindi(text, language):
    assert script_language(text, now="mr-IN") == language


@pytest.mark.parametrize("text", ["मुझे ग्रॅम में बताओ", "बॅटरी खत्म है", "120 ग्रॅम"])
def test_the_short_a_of_a_loanword_does_not_turn_a_hindi_chat_marathi(text):
    """Marathi writes it, and some keyboards put it in a Hindi maker's loanwords too."""
    assert script_language(text, now="hi-IN") == "hi-IN"


def test_the_short_a_says_marathi_while_nothing_else_tells():
    assert script_language("120 ग्रॅम") == "mr-IN"


def test_every_script_names_a_language_sarvam_reads_and_speaks():
    assert {language for _, _, language in SCRIPTS} <= SUPPORTED_LANGUAGES


@pytest.mark.parametrize("code", sorted(SUPPORTED_LANGUAGES))
def test_her_choice_on_the_page_names_the_language_to_go_on_in(code):
    assert asked_language(f"/language {code}") == code
    assert asked_language(f"  /Language {code.lower()} ") == code


@pytest.mark.parametrize("text", ["/language", "/language xx-IN", "/language fr-FR", "language kn-IN",
                                  "/language kn-IN please", "change the language", "", "/start"])
def test_other_words_choose_no_language(text):
    assert asked_language(text) == ""

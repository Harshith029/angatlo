"""The language she writes in, found from the script of her words, on this laptop with no network."""
import pytest

from angatlo.adapters.sarvam import SUPPORTED_LANGUAGES
from angatlo.languages import SCRIPTS, script_language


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


def test_every_script_names_a_language_sarvam_reads_and_speaks():
    assert {language for _, _, language in SCRIPTS} <= SUPPORTED_LANGUAGES

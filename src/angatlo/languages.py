"""The language she writes in, found from the script of her words, with no network.

Her replies follow the language she last wrote or spoke in (runtime/engine.py). Sarvam reads and speaks
each of these (adapters/sarvam.SUPPORTED_LANGUAGES), so a maker in Bengaluru who types in Kannada is
answered in Kannada from her first message. Latin letters say nothing about her language: "ok" or "200 g"
in a Kannada chat keeps it in Kannada. Marathi and Hindi share a script, so their own words tell them apart.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter

# (first, last code point, Sarvam's language code) for each Indian script's Unicode block
SCRIPTS = (
    (0x0900, 0x097F, "hi-IN"),  # Devanagari: Hindi, unless the words are Marathi's (_hindi_or_marathi)
    (0x0980, 0x09FF, "bn-IN"),  # Bengali
    (0x0A00, 0x0A7F, "pa-IN"),  # Gurmukhi: Punjabi
    (0x0A80, 0x0AFF, "gu-IN"),  # Gujarati
    (0x0B00, 0x0B7F, "od-IN"),  # Odia
    (0x0B80, 0x0BFF, "ta-IN"),  # Tamil
    (0x0C00, 0x0C7F, "te-IN"),  # Telugu
    (0x0C80, 0x0CFF, "kn-IN"),  # Kannada
    (0x0D00, 0x0D7F, "ml-IN"),  # Malayalam
)
MIN_SIGNS = 2  # one stray letter is too little to go on
WRITING = ("L", "M")  # Unicode's letters and the vowel signs and marks on them; not digits or the danda
HINDI, MARATHI = "hi-IN", "mr-IN"
LANGUAGES = frozenset({"en-IN", MARATHI, *(language for _, _, language in SCRIPTS)})
# What the chat page sends when she picks a language in the middle of her chat: "/language kn-IN"
_CHOICE = re.compile(r"\s*/language\s+([a-z]{2})-in\s*", re.IGNORECASE)


def _any_word(words: str) -> str:
    """A pattern for any of these words, each whole: not a part of a longer Devanagari word."""
    return rf"(?<![\u0900-\u097F])(?:{'|'.join(words.split())})(?![\u0900-\u097F])"


# Common words, and the letter ळ, that Marathi has and Hindi has not. Words the two share, or that Hindi's dialects
# use (नाही, होय), are left out: they would turn a Hindi chat Marathi.
_MARATHI = re.compile("ळ|" + _any_word("मराठी आहे आहेत आणि माझे माझं माझा माझी माझ्या पाहिजे तपासा काय"))
_HINDI = re.compile(_any_word("हिन्दी हिंदी है हैं हूँ हूं नहीं हाँ हां और मेरा मेरी मेरे मुझे यह क्या चाहिए करें कीजिए जाँचें"))
_MARATHI_SHORT_A = re.compile("[ॅॲ]")  # of ग्रॅम and ॲप: Marathi's, though some keyboards put it in Hindi loanwords


def asked_language(text: str) -> str:
    """The language she chose on her page, or "" for any other words."""
    found = _CHOICE.fullmatch(text)
    code = f"{found[1].lower()}-IN" if found else ""
    return code if code in LANGUAGES else ""


def script_language(text: str, now: str = "") -> str:
    """Sarvam's code for the Indian script most of her text is in, or "" when it has none (Latin letters,
    digits and signs, a script's own digits and danda too: "१२" in a Kannada chat) or too little to tell.
    `now` is the language her chat is in: it settles Devanagari that could be Hindi or Marathi."""
    found = Counter(language for char in text if unicodedata.category(char).startswith(WRITING)
                    for first, last, language in SCRIPTS if first <= ord(char) <= last)
    if not found:
        return ""
    language, count = found.most_common(1)[0]
    if count < MIN_SIGNS:
        return ""
    return _hindi_or_marathi(text, now) if language == HINDI else language


def _hindi_or_marathi(text: str, now: str) -> str:
    """Her Devanagari's language, by the words only one of the two has. With none of them ("मसाला" is both), it is
    the one her chat is already in, and in a chat that is in neither the short "a" decides."""
    if _MARATHI.search(text):
        return MARATHI
    if _HINDI.search(text):
        return HINDI
    if now in (HINDI, MARATHI):
        return now
    return MARATHI if _MARATHI_SHORT_A.search(text) else HINDI

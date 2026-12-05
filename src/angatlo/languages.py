"""The language she writes in, found from the script of her words, on this laptop with no network.

Her replies follow the language she last wrote or spoke in (runtime/engine.py). Sarvam reads and speaks
each of these (adapters/sarvam.SUPPORTED_LANGUAGES), so a maker in Bengaluru who types in Kannada is
answered in Kannada from her first message. Latin letters say nothing about her language: "ok" or "200 g"
in a Kannada chat keeps it in Kannada.
"""
from __future__ import annotations

import unicodedata
from collections import Counter

# (first, last code point, Sarvam's language code) for each Indian script's Unicode block
SCRIPTS = (
    (0x0900, 0x097F, "hi-IN"),  # Devanagari: Hindi, the likelier language of the ones written in it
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


def script_language(text: str) -> str:
    """Sarvam's code for the Indian script most of her text is in, or "" when it has none (Latin letters,
    digits and signs, a script's own digits and danda too: "१२" in a Kannada chat) or too little to tell."""
    found = Counter(language for char in text if unicodedata.category(char).startswith(WRITING)
                    for first, last, language in SCRIPTS if first <= ord(char) <= last)
    if not found:
        return ""
    language, count = found.most_common(1)[0]
    return language if count >= MIN_SIGNS else ""

"""Text with its numbers made plain, so the quantity, the nutrition table and the printed dates read the same number
from the same words, in whatever digits, dashes and commas a pack or a phone writes them."""
from __future__ import annotations

import re
import unicodedata

# Letters and vowel signs of India's scripts, for a pattern's [...]. The danda (। and ॥) is left out: it is their full
# stop, so a word may begin right after it.
INDIAN_LETTERS = "ऀ-ॣ०-෿"
_DASHES = str.maketrans(dict.fromkeys("‐‑‒–—―−﹣－", "-"))  # every other dash and minus sign
_WITH_COMMAS = re.compile(r"(?<![\d.,])\d++(?:,\d++)++")  # a whole run: "1,046", "1,00,000", but also "1,5"
# Commas in thousands ("1,046", "1,000,000") or in lakhs ("1,00,000", "12,34,567"), as they are written in India.
_GROUPED = re.compile(r"[1-9]\d{0,2}(?:,\d{3})+|[1-9]\d?(?:,\d{2})*,\d{3}")


def plain(text: str) -> str:
    """Lower case, one space where there were several (line ends stay), digits of any Indian script as 0-9, every dash
    as "-", and no commas in a number grouped in thousands or lakhs. Any other comma stays, so that "1,5" is never
    taken for 15, nor for 1."""
    lines = (" ".join(line.split()) for line in unicodedata.normalize("NFC", text).lower().splitlines())
    folded = "\n".join(line for line in lines if line).translate(_DASHES)
    digits = "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in folded)
    return _WITH_COMMAS.sub(_without_grouping, digits)


def _without_grouping(number: re.Match[str]) -> str:
    written = number.group()
    return written.replace(",", "") if _GROUPED.fullmatch(written) else written

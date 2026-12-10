"""The fonts of her chat page: Noto Sans, the family UX4G (the Government of India's design system for public
services) sets for every Indian script. tools/make_web_fonts.py cuts each one from the label's own fonts
(label_assets/fonts) into one small WOFF file, holding its script's characters at normal width with every
weight from regular to bold. chat.css names each file in an @font-face rule with the same characters as its
unicode-range, so her browser fetches a file only when the page shows one of them: a maker who chats in
Kannada gets the Latin file and the Kannada one, never Telugu or Devanagari."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class WebFont:
    file: str  # its name under /static/
    family: str  # its CSS family, as chat.css names it
    source: str  # the label font it is cut from, in label_assets/fonts
    ranges: str  # the characters it holds, written as CSS writes a unicode-range


# In chat.css's font-family order: a character is drawn from the first font whose range holds it. The danda
# (U+0964-0965) is only Devanagari's, so a Hindi sentence never fetches the Kannada file for its full stop.
# The joiners (U+200C-200D) and the dotted circle (U+25CC) are in every Indic file and in no other, so a joiner
# inside a word is drawn by the font of the letters round it, and the word is shaped as one.
WEB_FONTS = (
    WebFont("noto-sans-latin.woff", "Noto Sans", "NotoSans.ttf",
            "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, U+0308, U+0329, "
            "U+2000-200B, U+200E-206F, U+20AC, U+20B9, U+2122, U+2190-2193, U+2212, U+2215, U+FEFF, U+FFFD"),
    WebFont("noto-sans-kannada.woff", "Noto Sans Kannada", "NotoSansKannada.ttf",
            "U+0C80-0CFF, U+200C-200D, U+25CC"),
    WebFont("noto-sans-telugu.woff", "Noto Sans Telugu", "NotoSansTelugu.ttf",
            "U+0C00-0C7F, U+200C-200D, U+25CC"),
    WebFont("noto-sans-devanagari.woff", "Noto Sans Devanagari", "NotoSansDevanagari.ttf",
            "U+0900-097F, U+200C-200D, U+25CC"),
)
WEIGHTS = (400, 700)  # regular to bold, the page's lightest and heaviest
WOFF_TYPE = "font/woff"


def code_points(ranges: str) -> list[int]:
    """Every character of a CSS unicode-range such as "U+0000-00FF, U+20B9"."""
    found: list[int] = []
    for part in ranges.split(","):
        first, _, last = part.strip().removeprefix("U+").partition("-")
        found.extend(range(int(first, 16), int(last or first, 16) + 1))
    return found

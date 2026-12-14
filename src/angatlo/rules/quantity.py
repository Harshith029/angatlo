"""One reading of a net quantity, used by her answers, the label check and the ONDC listing (BUG-08).

Three places once read quantities with their own patterns, so "1/2 kg" became 2 kg and "200 gm" passed one
check and failed another. A quantity here is one positive amount with one unit. Anything else ("2 x 250 g",
"20 g + 30 g", "200-250 g", "0 g", "1/3 kg") is unclear: she is asked again, never guessed.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

_VULGAR = {"½": " 1/2", "¼": " 1/4", "¾": " 3/4", "⅛": " 1/8"}
_UNIT_WORDS = (r"kilograms?|kilogram|kilos?|kgs?|किलोग्राम|किलो|millilit(?:re|er)s?|ml|lit(?:re|er)s?|ltrs?|लीटर|"
               r"grams?|gms?|ग्राम|g|l")
_AMOUNT = r"\d+\s+\d+\s*/\s*\d+|\d+\s*/\s*\d+|\d+(?:\.\d+)?"
QUANTITY = re.compile(rf"(?P<amount>{_AMOUNT})\s*(?P<unit>{_UNIT_WORDS})(?![^\W\d_])")
_FRACTION = re.compile(r"(?:(\d+)\s+)?(\d+)\s*/\s*(\d+)")
_THOUSANDS =re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
_STRAY_BEFORE = re.compile(r"(?:\d|,|\d\s*(?:[-–+&/×*]|x|to|and))$")
_STRAY_AFTER = re.compile(r"^(?:[-–+&×*x]|to\s|and\s)\s*\d")  # "/" is left out: "200 g / 7.05 oz" is one amount
_KILO, _MILLI, _LITRE = {"kg", "kgs", "किलो", "किलोग्राम"}, {"ml"}, {"l", "ltr", "ltrs", "लीटर"}
_MAX_DECIMAL_PLACES = 3


class UnclearQuantity(ValueError):
    """There is a quantity in her words, but not one clear amount with one unit."""


@dataclass(frozen=True)
class Quantity:
    amount: Decimal
    unit: str  # g, kg, ml or l

    def __str__(self) -> str:
        return f"{self.amount.normalize():f} {self.unit}"


def _fold(text: str) -> str:
    """Lower case, digits of any Indian script as 0-9, and the common vulgar fractions as "1/2"."""
    folded = unicodedata.normalize("NFC", text).lower()
    for sign, plain in _VULGAR.items():
        folded = folded.replace(sign, plain)
    digits = "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in folded)
    return _THOUSANDS.sub("", digits)


def _unit(word: str) -> str:
    if word.startswith("kilo") or word in _KILO:
        return "kg"
    if word.startswith("milli") or word in _MILLI:
        return "ml"
    if word.startswith(("litre", "liter")) or word in _LITRE:
        return "l"
    return "g"


def _amount(text: str) -> Decimal:
    """A plain, decimal or fraction amount ("1/2", "1 1/2"); a fraction that is not exact in decimals is unclear."""
    try:
        written = _FRACTION.fullmatch(text)
        if written:
            whole, top, bottom = written.groups()
            value = Fraction(int(top), int(bottom)) + int(whole or 0)
        else:
            value = Fraction(Decimal(text))
    except ZeroDivisionError as error:
        raise UnclearQuantity(text) from error
    if (value * 10 ** _MAX_DECIMAL_PLACES).denominator != 1:
        raise UnclearQuantity(text)
    return Decimal(value.numerator) / Decimal(value.denominator)


def parse_quantity(text: str) -> Quantity | None:
    """Her quantity, None when her words hold no quantity with a unit, UnclearQuantity when they hold more or less
    than one clear amount."""
    clean = _fold(text)
    found = list(QUANTITY.finditer(clean))
    if not found:
        return None
    if len(found) > 1:
        raise UnclearQuantity(text)
    one = found[0]
    if _STRAY_BEFORE.search(clean[:one.start()].rstrip()) or _STRAY_AFTER.match(clean[one.end():].lstrip()):
        raise UnclearQuantity(text)
    amount = _amount(one.group("amount"))
    if amount <= 0:
        raise UnclearQuantity(text)
    return Quantity(amount, _unit(one.group("unit")))

"""One reading of a net quantity, used by her answers, the label check and the ONDC listing (BUG-08).

Three places once read quantities with their own patterns, so "1/2 kg" became 2 kg and "200 gm" passed one
check and failed another. A quantity here is one positive amount with one unit. A pack may print it twice, in two
languages ("200 g / 200 ग्राम") or two units ("1 kg (1000 g)"). Anything else ("2 x 250 g", "2 packs of 500 g",
"20 g + 30 g", "200-250 g", "-200 g", "0 g", "1/3 kg") is unclear: she is asked again, never guessed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType

from angatlo.rules.plain_numbers import INDIAN_LETTERS, plain

_VULGAR = MappingProxyType({"½": "1/2", "¼": "1/4", "¾": "3/4", "⅛": "1/8"})
_VULGAR_AFTER_A_DIGIT = re.compile(rf"(?<=\d)(?=[{''.join(_VULGAR)}])")  # "1½" is 1 1/2, never 11/2
_UNITS = (("kg", r"kilograms?|kilos?|kgs?|किलोग्राम|किलो"), ("ml", r"millilit(?:re|er)s?|ml"),
          ("l", r"lit(?:re|er)s?|ltrs?|लीटर|l"), ("g", r"grams?|gms?|ग्राम|g"))
_UNIT = "|".join(f"(?P<{unit}>{words})" for unit, words in _UNITS)
# Pack words in her script, most of them the English word written in it, with any ending ("ప్యాకెట్లు"): "1 पैकेट"
# is one pack, not an amount. Not yet read by a native speaker.
_LOCAL_PACKS = ("पैकेट", "पैक", "पाकीट", "पाउच", "डिब्ब", "बोतल", "जार", "थैल", "ಪ್ಯಾಕೆಟ್", "ಪ್ಯಾಕ್", "ಡಬ್ಬ", "ಬಾಟಲ್",
                "ప్యాకెట్", "ప్యాక్", "డబ్బ", "సీసా", "బాటిల్", "பாக்கெட்", "பேக்", "டப்பா", "பாட்டில்", "പാക്കറ്റ്",
                "പായ്ക്ക്", "കുപ്പി", "প্যাকেট", "প্যাক", "বোতল", "પેકેટ", "પેક", "બોટલ", "ପ୍ୟାକେଟ", "ବୋତଲ", "ਪੈਕੇਟ", "ਪੈਕ",
                "ਬੋਤਲ")
_LOCAL_PACK = f"(?:{'|'.join(sorted(_LOCAL_PACKS, key=len, reverse=True))})[{INDIAN_LETTERS}]*"
# An amount with its unit. One beside any other word in an Indian script ("200 ಗ್ರಾಂ") is found without a unit: the
# word may be the same unit in her language, so it counts only as the first amount printed again.
_NUMBER = re.compile(rf"(?<!\d)(?P<amount>\d++(?:\.\d++|(?:\s\d++)?\s?/\s?\d++)?)\s?"
                     rf"(?:(?:{_UNIT})(?![^\W\d_])|(?=(?!{_LOCAL_PACK})[{INDIAN_LETTERS}]))")
_SIZES = MappingProxyType({"g": ("weight", 1), "kg": ("weight", 1000), "ml": ("volume", 1), "l": ("volume", 1000)})
_THOUSAND = 1000
_FRACTION = re.compile(r"(?:(\d+)\s)?(\d+)\s?/\s?(\d+)")
_LARGEST_BOTTOM = 10  # of a fraction she would say: "200/250 g" is two amounts, not 0.8 g
_MAX_DECIMAL_PLACES = 3
_LONGEST_AMOUNT = 12  # characters; a longer number is no pack's weight

# The words before an amount end in another number ("1,5 kg", "200-250 g", "200 to 250 g", "200 ± 5 g"), or in the dot
# of one ("1.2.5 kg", ".5 kg").
_NUMBER_BEFORE = re.compile(r"(?:\A|\s|\d)\.\Z|\d\s?(?:[-+/,&~±]|to|or|and)?\s?\Z")
_NUMBER_AFTER = re.compile(r"\s?(?:[-+&]|to|or|and)\s?\d")  # "/" is left out: "200 g / 7.05 oz" is one amount
_SUM = re.compile(r"[+&]|\b(?:and|plus|with)\b")
# A count is read whole, so "x 1.5" or "pack of 1/2" is never a count of one. It starts only where a number starts,
# so a long run of digits and commas is read once, not once from each digit.
_COUNT = (r"(?P<count>(?<![\d.,/])\d++(?:[.,/]\d++)*+|(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|dozen"
          r"|twin|double|triple)\b)")
_PACK = (r"(?:packs?|packets?|pkts?|pouch(?:es)?|bags?|bottles?|jars?|box(?:es)?|tins?|cans?|sachets?|cartons?|tubs?|"
         rf"sets?|combos?|{_LOCAL_PACK})")
_COUNTED = tuple(re.compile(pattern) for pattern in (
    rf"(?<!\w)(?<!\d\.){_COUNT}[\s-]?{_PACK}(?![\w{INDIAN_LETTERS}])",  # "2 packs", "2-pack", "twin pack", "1 पैकेट"
    rf"\b{_PACK}\s?(?:of|:|-)\s?{_COUNT}",  # "pack of 2"
    rf"(?<!\w)(?<!\d\.){_COUNT}\s?(?:[a-z]+\.?\s?)?[x*×]\s?\Z",  # "2 x", "2 N x", before the amount
    rf"\A\s?[x*×]\s?{_COUNT}",  # "x 2", after the amount
    rf"(?<!\w)(?<!\d\.){_COUNT}\s(?:[a-z]+\s){{1,3}}of\s?\Z",  # "20 pieces of", before the amount
))


class UnclearQuantity(ValueError):
    """There is a quantity in her words, but not one clear amount with one unit."""


@dataclass(frozen=True)
class Quantity:
    amount: Decimal
    unit: str  # g, kg, ml or l

    def __str__(self) -> str:
        return f"{self.amount.normalize():f} {self.unit}"


def _fold(text: str) -> str:
    """Her words made plain (plain_numbers.py), with the common vulgar fractions as "1/2"."""
    folded = _VULGAR_AFTER_A_DIGIT.sub(" ", plain(text))
    for sign, written in _VULGAR.items():
        folded = folded.replace(sign, written)
    return folded


def _amount(written: str) -> Decimal:
    """A plain, decimal or fraction amount ("1/2", "1 1/2"). Nothing, a fraction that is not exact in decimals
    ("1/3"), or one that is really two amounts ("200/250") is unclear."""
    if len(written) > _LONGEST_AMOUNT:
        raise UnclearQuantity(written)
    if fraction := _FRACTION.fullmatch(written):
        whole, top, bottom = (int(part or 0) for part in fraction.groups())
        if not 0 < top < bottom <= _LARGEST_BOTTOM:
            raise UnclearQuantity(written)
        value = whole + Fraction(top, bottom)
    else:
        value = Fraction(written)
    if value <= 0 or (value * 10 ** _MAX_DECIMAL_PLACES).denominator != 1:
        raise UnclearQuantity(written)
    return Decimal(value.numerator) / Decimal(value.denominator)


def _same(quantity: Quantity, amount: Decimal, unit: str) -> bool:
    """Whether another amount on the pack is her quantity again. Beside an Indian-script word no unit is known: it
    may be the same unit, or the one a thousand times larger or smaller ("1 kg / 1000 ಗ್ರಾಂ")."""
    if not unit:
        return amount in (quantity.amount, quantity.amount * _THOUSAND, quantity.amount / _THOUSAND)
    (kind, size), (own_kind, own_size) = _SIZES[unit], _SIZES[quantity.unit]
    return kind == own_kind and amount * size == quantity.amount * own_size


def _joined_to_another_number(around: list[str]) -> bool:
    """A minus, or a number that belongs to the amount: "-200 g", "1,5 kg", "200-250 g", "200 g + 200 g"."""
    return (around[0].strip() == "-" or any(_NUMBER_BEFORE.search(words) for words in around[:-1])
            or any(_NUMBER_AFTER.match(words) for words in around[1:])
            or any(_SUM.search(words) for words in around[1:-1]))


def _several_packs(around: list[str]) -> bool:
    """A count of packs or pieces beside the amount, so it is not the whole: "2 packs of 500 g", "2 N x 250 g".
    A count of one is fine: "1 pack of 500 g"."""
    counts = (found["count"] for pattern in _COUNTED for words in around for found in pattern.finditer(words))
    return any(count.lstrip("0") != "1" for count in counts)


def parse_quantity(text: str) -> Quantity | None:
    """Her quantity, None when her words hold no quantity with a unit, UnclearQuantity when they hold more or less
    than one clear amount."""
    clean = _fold(text)
    found = list(_NUMBER.finditer(clean))
    units = ["" if one.lastgroup == "amount" else one.lastgroup or "" for one in found]
    if not any(units):
        return None
    amounts = [_amount(one["amount"]) for one in found]
    quantity = next(Quantity(amount, unit) for amount, unit in zip(amounts, units, strict=True) if unit)
    edges = [0, *(edge for one in found for edge in one.span()), len(clean)]
    around = [clean[start:end] for start, end in zip(edges[::2], edges[1::2], strict=True)]  # the words between them
    if (not all(_same(quantity, amount, unit) for amount, unit in zip(amounts, units, strict=True))
            or _joined_to_another_number(around) or _several_packs(around)):
        raise UnclearQuantity(text)
    return quantity

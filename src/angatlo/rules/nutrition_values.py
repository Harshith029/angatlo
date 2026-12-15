"""Simple sanity checks on the numbers of a nutrition table (BUG-11).

These catch values that cannot be right, such as 120 g of protein in 100 g or more sugars than carbohydrate. They
do not prove a table is right: a table that passes still needs the lab report. A table copied as "|"-divided cells
has several columns (per 100 g, per serving), so its numbers are not read here: it is only checked for having
numbers at all. A table nobody can read cleanly is never called wrong; it simply gets no number checks. An amount
given only as under a bound ("<0.1 g") counts as given, but its number is not checked.

The text is read word by word, once from start to end, so a long or odd one never takes long.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType

from angatlo.rules.plain_numbers import plain

# The heading that says what the values are for: "per 100 g", "Per (100g)", "kcal/100 ml".
PER_100 = re.compile(r"(?:\bper|/)\s*+(?:[(\[]\s*+)?100\s*+(?P<unit>ml|g(?:ms?|rams?)?)\b", re.IGNORECASE)
# A column for one serving or one pack, printed before the per-100 column: "Per serving (30 g), per 100 g".
_SERVING_COLUMN = re.compile(r"\bper\s++(?:serving|serve|pack|portion)\b", re.IGNORECASE)
# What such a heading may say besides, on a line of its own: the size of the serving ("200 g", "4 x 50 g").
_SERVING_SIZE = re.compile(r"(?:\d++\s*+[x×*]\s*+)?\d++(?:[.,]\d++)?\s*+(?:g(?:ms?|rams?)?|ml)\b", re.IGNORECASE)
# Marks that end one part of a heading's line: "Per 100 g, per serving", "(Per 100 g) (Per serving)", "100 g: per serve".
_PART_MARK = re.compile(r"[,;:.()\[\]/*-]")
# "Servings per pack" counts them, and so does "4 servings": such a line is about the pack, not a column.
_SERVINGS = re.compile(r"\bservings\b", re.IGNORECASE)
# One nutrient's name; "saturated fat" is one name, not two.
_NAME = re.compile(r"\b(?:(?P<saturated>saturate[ds])(?: fats?)?|(?P<trans>trans)(?: fats?)?|(?P<energy>energy|calories?)"
                   r"|(?P<protein>proteins?)|(?P<carbohydrate>carb(?:ohydrate)?s?)|(?P<sugars>sugars?)|(?P<fat>fats?))\b")
REQUIRED = frozenset({"energy", "protein", "carbohydrate", "sugars", "fat"})
# Words beside a name that make it a part of that nutrient: "added sugars", "calories from fat".
_PARTS = frozenset({"added", "from", "alcohol", "alcohols", "polyol", "polyols", "reducing", "unsaturated",
                    "monounsaturated", "polyunsaturated", "mono", "poly", "mufa", "pufa", "omega", "soluble", "free"})
# Words that begin another row, so the number after them is not the nutrient's before: "Fat g; Serving size 30 g".
# Not after "per": "Energy: per serve 75 kcal".
_OTHER_ROWS = frozenset({"serving", "servings", "serve", "serves", "portion", "pack", "weight", "wt", "quantity", "rda",
                         "fibre", "fiber", "sodium", "salt", "cholesterol", "vitamin", "vitamins", "calcium", "iron",
                         "potassium", "starch", "moisture", "ash", "water", "mineral", "minerals"})
# Numbers that belong to a name, not to a value: "Protein (N x 6.25)", "Omega-3".
_NAME_NUMBER = re.compile(r"\bn\s?[x×*]\s?\d+(?:\.\d+)?|(?<=\bomega)[\s-]?\d+")
# An amount given only as under a bound ("<0.1 g", "less than 0.5 g") is there, but its number is not its value.
# A part of an amount: ".5 g" or "1/2 g" is read as no value, never as 5 g or 1 g (CodeRabbit on #16). A fraction
# counts only before a unit of mass: "Energy 1046/250" is two values.
_MASS = r"g(?:ms?|rams?)?|mg|mcg|[uµμ]g"
_TOKEN = re.compile(
    rf"(?P<part>(?<![\d.])\.\d++|\d++\s?/\s?\d++(?=\s?(?:{_MASS})(?![^\W\d_])))"
    r"(?:\s?(?P<part_unit>kcal|kj|cals?|g(?:ms?|rams?)?|mg|mcg|[uµμ]g)(?![^\W\d_]))?"
    r"|(?P<below>(?:[<≤]|\bless than|\bbelow)\s?)?"
    r"(?P<number>\d+(?:[.,]\d+)*)(?:\s?(?:(?P<share>%)|(?P<unit>kcal|kj|cals?|g(?:ms?|rams?)?|mg|mcg|[uµμ]g)(?![^\W\d_])))?"
    r"|(?P<nothing>\b(?:nil|none|zero|traces?|absent|negligible|detected|nd|bdl)\b)|(?P<open>[(\[])|(?P<word>[^\W\d_]+)"
    r"|(?P<stop>[,;:|.)\]\n])")
_STOP = ","  # any mark that ends a name, in a row's words (a closing bracket too)
_OPEN = "("  # a bracket that opens, in a row's words
_LONGEST_NUMBER = 9  # characters; a longer one is no value of a nutrition table
_GRAMS = MappingProxyType({"g": Decimal(1), "gm": Decimal(1), "gms": Decimal(1), "gram": Decimal(1), "grams": Decimal(1),
                           "mg": Decimal("0.001"), "mcg": Decimal("0.000001"), "ug": Decimal("0.000001"),
                           "µg": Decimal("0.000001"), "μg": Decimal("0.000001")})
KJ_PER_KCAL = Decimal("4.184")
_KCAL = MappingProxyType({"kcal": Decimal(1), "cal": Decimal(1), "cals": Decimal(1), "kj": 1 / KJ_PER_KCAL})
MAX_GRAMS_PER_100 = Decimal(100)
MAX_ENERGY_KCAL = Decimal(950)  # pure fat is about 900 kcal per 100 g
KCAL_PER_GRAM = (("protein", 4), ("carbohydrate", 4), ("fat", 9))
ENERGY_RATIO = (Decimal("0.5"), Decimal("1.6"))  # a wide band: fibre, polyols and rounding all move the sum
ENERGY_SLACK_KCAL = Decimal(30)  # below this much difference a small value is never called wrong
NUTRIENTS_IN_GRAMS = ("protein", "carbohydrate", "sugars", "fat", "saturated", "trans")
_KINDS_OF_FAT = ("saturated", "trans")
_FEWEST_COLUMNS = 3  # names in a row of titles, with the values after them


@dataclass(frozen=True)
class _Amount:
    value: Decimal | None  # None: a number that cannot be read, such as "2,5"
    unit: str = ""


@dataclass(frozen=True)
class _Row:
    """The words up to a value, and the value with any others beside it: "energy kcal ,", then 250 and 75."""

    words: str
    amounts: tuple[_Amount, ...]


def has_values(text: str) -> bool:
    """Whether each required nutrient the text names has an amount beside it. A copied "|" table, or one that names
    none of them in English, only needs a number besides its heading."""
    if "|" in text:
        return bool(re.search(r"\d", PER_100.sub(" ", text)))
    named, values = _read(text)
    if named & REQUIRED:
        return named & REQUIRED <= values.keys()
    return any(row.amounts and not _another_row(row.words) for row in _rows(text))


def read_values(text: str) -> dict[str, Decimal]:
    """The first value of each nutrient the text names, in g (energy in kcal), where it can be read for sure. Empty
    for a copied "|" table."""
    return {} if "|" in text else {kind: value for kind, value in _read(text)[1].items() if value is not None}


def _rows(text: str) -> list[_Row]:
    rows: list[_Row] = []
    words: list[str] = []
    amounts: list[_Amount] = []
    for token in _TOKEN.finditer(_NAME_NUMBER.sub(" ", PER_100.sub(f" {_STOP} ", plain(text)))):
        if token["share"]:  # "12%" of the daily need is no amount
            continue
        if token["part"]:
            amounts.append(_Amount(None, token["part_unit"] or ""))
        elif token["number"]:
            amounts.append(_Amount(None if token["below"] else _decimal(token["number"]), token["unit"] or ""))
        elif token["nothing"]:
            amounts.append(_Amount(Decimal(0)))
        elif token["stop"]:
            words.append(_STOP)
        elif token["open"]:
            words.append(_OPEN)
        else:
            if amounts:
                rows.append(_Row(" ".join(words), tuple(amounts)))
                words, amounts = [], []
            words.append(token["word"])
    rows.append(_Row(" ".join(words), tuple(amounts)))
    title = rows[0].words  # no name, or only a title such as "Nutrition" in a table that gives its values first
    if not _NAME.search(title) and not _another_row(title) and _NAME.search(rows[-1].words) and not rows[-1].amounts:
        return [_Row(name.words, value.amounts) for value, name in zip(rows, rows[1:])]  # "250 kcal energy, 2 g protein"
    return rows


def _decimal(number: str) -> Decimal | None:
    """A number token as it stands; None for one with a comma that groups nothing ("2,5") or with two points."""
    return Decimal(number) if re.fullmatch(r"\d+(?:\.\d+)?", number) and len(number) <= _LONGEST_NUMBER else None


def _read(text: str) -> tuple[set[str], dict[str, Decimal | None]]:
    """The nutrients the text names, and the first amount of each that has one (None when it cannot be read)."""
    named: set[str] = set()
    values: dict[str, Decimal | None] = {}
    column = _per_100_column(text)
    for row in _rows(text):
        names = _names(row.words)
        kinds = {kind for kind, _ in names if kind}
        named |= kinds
        if len(row.amounts) >= len(kinds) >= _FEWEST_COLUMNS:  # a row of titles, then its values: there, not matched up
            values = {**dict.fromkeys(kinds), **values}
        elif row.amounts and names:
            kind, after = names[-1]  # a number belongs to the name just before it
            found = _amount(kind, after.split(), row.amounts, column) if kind and not _another_row(after) else None
            if found is not None:
                values.setdefault(kind, found.value)
    return named, values


def _names(words: str) -> list[tuple[str, str]]:
    """Each nutrient the words name, in order, with all the words after its name. One that is only a part of a nutrient
    ("added sugars") has the kind "". A name in brackets that only describes the nutrient before them is left out, so
    the value after the brackets stays with the nutrient the row is about, as the label check reads it."""
    found = [name for name in _NAME.finditer(words) if not _describes(words, name)]
    starts, ends = [0, *(one.end() for one in found)], [*(one.start() for one in found[1:]), len(words)]
    names = []
    for name, start, end in zip(found, starts, ends):  # its own words run from the last name or stop to the next
        beside = f"{words[start:name.start()].rpartition(_STOP)[2]} {words[name.end():end].partition(_STOP)[0]}".split()
        kind = name.lastgroup or ""
        names.append(("" if kind not in _KINDS_OF_FAT and _PARTS.intersection(beside) else kind, words[name.end():]))
    return names


def _describes(words: str, name: re.Match[str]) -> bool:
    """Whether the name stands in brackets that follow another name and close before the row's value: "Carbohydrate
    (including sugars) 10 g" is carbohydrate. "Fat (saturated) 2 g" is the saturated fat, unless the row calls itself
    the total: "Total fat (saturated) 22 g". A value inside the brackets is the bracketed name's own."""
    before = words[:name.start()]
    opened = before.rfind(_OPEN)
    if opened == -1 or opened < before.rfind(_STOP) or not _NAME.search(before[:opened]):
        return False
    if _STOP not in words[name.end():]:
        return False
    return name.lastgroup not in _KINDS_OF_FAT or "total" in before[:opened].split()


def _another_row(words: str) -> bool:
    """Whether the words begin a row about something else: "g , dietary fibre"."""
    each = words.split()
    return any(word in _OTHER_ROWS and before != "per" for before, word in zip(["", *each], each))


def _per_100_column(text: str) -> int:
    """Which value of each row is for 100 g or 100 ml: the second when a serving's column is printed before it, else
    the first. On the heading's own line, a serving's column before it counts, and so does one printed after it, which
    keeps the per-100 column first (CodeRabbit on fc3a001). When the line has neither, a serving's heading on the line
    above counts (CodeRabbit on #16)."""
    heading = PER_100.search(text)
    if heading is None:
        return 0
    line = text.rfind("\n", 0, heading.start()) + 1
    line_end = text.find("\n", heading.end())
    line_end = len(text) if line_end == -1 else line_end
    if _names_a_serving_column(text, line, heading.start()):
        return 1
    if _serving_column_after(text, heading.end(), line_end):
        return 0
    return 1 if _heads_a_serving(text[:line].rstrip().rpartition("\n")[2]) else 0


def _serving_column_after(text: str, start: int, end: int) -> bool:
    """Whether the text from start to end, after the per-100 heading, names a serving's column. Such a heading begins
    its own part of the line: "Per 100 g, per serving (30 g)", "(Per 100 g) (Per serving (30 g))", "Per 100 g: per
    serve" (CodeRabbit on e8ac9cc). With words before it in its part, it only describes the per-100 column: "Per 100 g
    (2 pieces per serving)" (CodeRabbit on 3c01fa1)."""
    return any(not _PART_MARK.split(text[start:named.start()])[-1].strip()
               for named in _SERVING_COLUMN.finditer(text, start, end))


def _names_a_serving_column(text: str, start: int, end: int) -> bool:
    """Whether the text from start to end names a serving's column. "Servings per pack" counts the servings in a pack:
    it names no column."""
    return any(not text[start:named.start()].rstrip().lower().endswith("servings")
               for named in _SERVING_COLUMN.finditer(text, start, end))


def _heads_a_serving(line: str) -> bool:
    """Whether the line is only a serving's heading: "Per serving (200 g)", "Per serving (4 x 50 g)". One with a value
    or a count in it is a note ("Per serving (30 g): 150 kcal"), and the table below it has one column (CodeRabbit on
    #17)."""
    if not _SERVING_COLUMN.search(line) or _SERVINGS.search(line):
        return False
    return re.search(r"\d", _SERVING_SIZE.sub(" ", line, count=1)) is None


def _amount(kind: str, after: list[str], amounts: tuple[_Amount, ...], column: int = 0) -> _Amount | None:
    """The amount in this column that can be one of this nutrient, in kcal or g; None when there is none. Its unit
    stands right after it, or after the name: "Protein (mg) 2000". With both energy units there, the first value has
    the first unit: "Energy (kcal/kJ) 250/1046". A unit that is not certain leaves the value out. So does a row of a
    two-column table whose values may not be one for each column: too few, too many, or one for each energy unit."""
    units, others = (_KCAL, _GRAMS) if kind == "energy" else (_GRAMS, _KCAL)
    own = [amount for amount in amounts if amount.unit not in others]
    if not own:
        return None
    beside_name = list(dict.fromkeys(word for word in after if word in units))
    if column and not _one_for_each_column(own, column, beside_name):
        return _Amount(None)
    first = own[column]
    if first.unit:
        unit = first.unit
    elif len(beside_name) == 1 or (beside_name and kind == "energy" and len(own) > 1):
        unit = beside_name[0]
    elif beside_name or (kind == "energy" and len(own) > 1):  # "Energy (kcal/kJ) 250", "Energy 1046/250"
        return _Amount(None)
    else:
        unit = next(iter(units))
    return _Amount(None if first.value is None else first.value * units[unit])


def _one_for_each_column(own: list[_Amount], column: int, beside_name: list[str]) -> bool:
    """Whether the row's values are surely one for each column: as many as columns, and not one amount in two units.
    Two spellings of one unit are one unit: "18 g 120 gm" (CodeRabbit on 3c01fa1)."""
    units = {_meaning(amount.unit) for amount in own}
    in_one_unit = len(units) == 1 and None not in units  # "300 kcal 1000 kcal", whatever its name says
    named = {_meaning(unit) for unit in beside_name}
    return len(own) == column + 1 and (in_one_unit or (len(units - {None}) < 2 and len(named) < 2))


def _meaning(unit: str) -> tuple[str, Decimal] | None:
    """What a unit stands for, whatever its spelling: "g" and "gm" are one unit, "kcal" and "kJ" two. None: no unit."""
    if unit in _GRAMS:
        return "g", _GRAMS[unit]
    if unit in _KCAL:
        return "kcal", _KCAL[unit]
    return None


def nutrition_problems(text: str) -> list[str]:
    """Plain sentences for values that cannot be right; empty when none is found (which proves nothing)."""
    values = read_values(text)
    by_volume = any(heading["unit"].lower() == "ml" for heading in PER_100.finditer(text))
    problems = [] if by_volume else _weight_problems(values)  # 100 ml can weigh more than 100 g, as syrup does
    if "sugars" in values and "carbohydrate" in values and values["sugars"] > values["carbohydrate"]:
        problems.append("Sugars are more than carbohydrate.")
    parts = values.get("saturated", Decimal(0)) + values.get("trans", Decimal(0))
    if "fat" in values and parts > values["fat"]:
        problems.append("Saturated plus trans fat is more than total fat.")
    return [*problems, *_energy_problems(values, "100 ml" if by_volume else "100 g")]


def _weight_problems(values: dict[str, Decimal]) -> list[str]:
    problems = [f"{name.capitalize()} is more than 100 g in 100 g." for name in NUTRIENTS_IN_GRAMS
                if values.get(name, 0) > MAX_GRAMS_PER_100]
    if sum(values.get(name, 0) for name in ("protein", "carbohydrate", "fat")) > MAX_GRAMS_PER_100:
        problems.append("Protein, carbohydrate and fat together are more than 100 g in 100 g.")
    return problems


def _energy_problems(values: dict[str, Decimal], basis: str) -> list[str]:
    energy = values.get("energy")
    if energy is None:
        return []
    if energy > MAX_ENERGY_KCAL:
        return [f"Energy is over 950 kcal in {basis}, more than any food has."]
    if not all(name in values for name, _ in KCAL_PER_GRAM):
        return []
    worked = sum(values[name] * factor for name, factor in KCAL_PER_GRAM)
    low, high = ENERGY_RATIO[0] * worked, ENERGY_RATIO[1] * worked
    if (energy < low or energy > high) and abs(energy - worked) > ENERGY_SLACK_KCAL:
        return [f"Energy ({energy.quantize(Decimal(1))} kcal) does not fit the protein, carbohydrate and fat "
                f"({worked.quantize(Decimal(1))} kcal)."]
    return []

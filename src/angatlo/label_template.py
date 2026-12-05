"""Her corrected label as HTML: one A6 label for the picture she gets on WhatsApp, and an A4 sheet of four
to print and cut. A browser draws them (adapters/render.py, ADR 0003); this module only writes the pages,
so it is tested without one.

Everything printed comes from the corrected reading she approves at G1 (agent/draft.merge), word for word.

Sizes, for an A6 label (105 mm x 148 mm, a display panel of 155 sq cm):
- FSS (Labelling and Display) Regulations 2020, Reg 5(4)(c): on a panel above 100 and up to 500 sq cm, the
  veg mark's circle is at least 4 mm across, in a square of at least 8 mm; the non-veg mark's triangle has
  sides of at least 3.5 mm.
- The same regulations: letters and numerals at least 2 mm high on a panel of 100 to 500 sq cm. Net
  quantity, price, dates and consumer care follow the Legal Metrology rules instead.
- Legal Metrology (Packaged Commodities) Rules 2011, Rule 7(2) as substituted in 2017, Table-I: at least
  2.5 mm on a panel of 100 to 500 sq cm, for the declarations those rules require.
A letter's height is taken as that of capitals and numerals, the strictest reading.
"""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from angatlo.agent.draft import MANUFACTURED_BY
from angatlo.agent.hashing import short
from angatlo.models import Additive, LabelReading, Product
from angatlo.rules.label_rules import INS_LIST_SEPARATOR, declared_in_place, is_amount

ASSET_ORIGIN = "https://label.angatlo.example"  # never fetched: the drawer serves it from the bundled files
LABEL_VERSION = 1  # raise it whenever the label's design or sizes change, so every kept label is drawn again
LABEL_MM = (105, 148)  # A6
MIN_LETTER_MM = 2.0  # FSS (Labelling and Display) Regulations 2020, a panel of 100 to 500 sq cm
MIN_DECLARATION_MM = 2.5  # Legal Metrology (Packaged Commodities) Rules 2011, Rule 7(2), Table-I, 100 to 500 sq cm
CAP_HEIGHT_EM = 0.714  # Noto Sans capitals and numerals are 714 of its 1000 units high
TEXT_FONT_MM = 3.0  # capitals 2.14 mm high
DECLARATION_FONT_MM = 3.6  # capitals 2.57 mm high
FONT_FILES = MappingProxyType({
    "Noto Sans": "NotoSans.ttf",  # Latin, and the rupee sign
    "Noto Sans Devanagari": "NotoSansDevanagari.ttf",
    "Noto Sans Telugu": "NotoSansTelugu.ttf",
    "Noto Sans Kannada": "NotoSansKannada.ttf",
})
LOGO_FILE = "fssai-logo.png"
NOT_APPLICABLE = "NA"
# An FSSAI licence number starts with 1, a registration number with 2 (FoSCoS, FAQs on licence and registration).
NUMBER_WORDS = MappingProxyType({"1": "Lic. No.", "2": "Reg. No."})
PER_100 = re.compile(r"^\s*per\s*100\s*(?P<unit>g|ml)\b\s*:?\s*", re.IGNORECASE)
# A nutrition table the label reader copied as one line: cells divided by "|", each row's last value running
# into the next nutrient's name, as in "1.50 Protein (g)". A value may have thousands commas, as in "1,200"; a
# comma that is not one, as in "1,5", makes the value unclear.
VALUE = r"[<>]?\s*(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?!,?\d)"
NUMBER = re.compile(VALUE)
VALUE_AT_START = re.compile(rf"\s*(?P<value>{VALUE}|\*)")
NUTRIENT_AT_END = re.compile(r"(?P<name>[A-Za-z][^()|]*?)\s*\((?:kcal|kj|g|mg|mcg|µg)\)\s*$", re.IGNORECASE)
COLUMN_TITLE = re.compile(r"\bper\b|%|\brda\b", re.IGNORECASE)
PER_100_TITLE = re.compile(r"100\s*(?P<unit>g|ml)\b", re.IGNORECASE)
TITLE_WORDS = frozenset({"rda", "per", "serve", "serving", "nutritional", "nutrition", "information", "facts"})
MIN_COPIED_ROWS = 2
TEMPLATES = Path(__file__).parent / "templates"
ASSETS_DIR = Path(__file__).parent / "label_assets"  # the bundled fonts, and the official FSSAI logo once added


@dataclass(frozen=True)
class VegMarkSize:
    circle_mm: float
    triangle_mm: float
    square_mm: float


VEG_MARK = VegMarkSize(circle_mm=4.5, triangle_mm=4.5, square_mm=9.0)  # Reg 5(4)(c): at least 4, 3.5 and 8 mm


@dataclass(frozen=True)
class NutritionTable:
    """Her nutrition values: rows of (nutrient, value, ...) under the table's own column titles. Without
    titles it is one column, per 100 g or ml."""

    rows: tuple[tuple[str, ...], ...]
    columns: tuple[str, ...] = ()
    unit: str = "g"


@dataclass(frozen=True)
class LabelView:
    """The lines of her label, ready to print."""

    name: str
    net_quantity: str
    mrp: str
    veg_mark: str  # "veg", "non-veg" or ""
    ingredients: str
    allergens: str
    nutrition: NutritionTable | None
    nutrition_text: str  # as she approved it, when it is no clear table
    maker: str
    fssai_word: str
    fssai_number: str
    batch: str
    dates: tuple[str, ...]
    storage: str
    consumer_care: str
    footer: str
    has_logo: bool


_ENV = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=True, undefined=StrictUndefined,
                   trim_blocks=True, lstrip_blocks=True)


def logo_bundled() -> bool:
    """Whether the official FSSAI logo has been added to the bundled files; until then labels are drafts."""
    return (ASSETS_DIR / LOGO_FILE).is_file()


def label_html(reading: LabelReading, product: Product, label_hash: str, has_logo: bool) -> str:
    """One A6 label: the page drawn as the picture she gets on WhatsApp."""
    return _page("label.html", label_view(reading, product, label_hash, has_logo))


def sheet_html(reading: LabelReading, product: Product, label_hash: str, has_logo: bool) -> str:
    """Four copies on an A4 sheet with cut lines: the page drawn as the PDF she prints."""
    return _page("label_sheet.html", label_view(reading, product, label_hash, has_logo))


def label_view(reading: LabelReading, product: Product, label_hash: str, has_logo: bool) -> LabelView:
    table = nutrition_table(reading.nutrition_text)
    nutrition = reading.nutrition_text.strip()
    ingredients = _declared_ingredients(reading)
    return LabelView(
        name=reading.food_name_front or product.name, net_quantity=reading.net_quantity, mrp=reading.mrp_text,
        veg_mark=reading.veg_mark if reading.veg_mark in ("veg", "non-veg") else "",
        ingredients=", ".join(ingredients), allergens=reading.allergen_statement,
        nutrition=table,
        nutrition_text="" if table or nutrition.upper() in ("", NOT_APPLICABLE) else nutrition,
        maker=_maker_line(reading),
        fssai_word=NUMBER_WORDS.get(reading.fssai_number[:1], "No."), fssai_number=reading.fssai_number,
        batch=reading.batch,
        dates=tuple(date for date in (reading.mfg_or_pack_date, reading.best_before, reading.use_by_or_expiry) if date),
        storage=reading.storage, consumer_care=reading.consumer_care,
        footer=f"Label by Angatlo · {short(label_hash)}", has_logo=has_logo,
    )


def _page(template: str, view: LabelView) -> str:
    width, height = LABEL_MM
    return _ENV.get_template(template).render(
        view=view, origin=ASSET_ORIGIN, fonts=FONT_FILES, logo_file=LOGO_FILE, width=width, height=height,
        text_mm=TEXT_FONT_MM, declaration_mm=DECLARATION_FONT_MM, veg=VEG_MARK)


def _maker_line(reading: LabelReading) -> str:
    """"Manufactured by: ..." in her label's own words, which may already end in a colon."""
    if not reading.address_text:
        return ""
    prefix = (reading.address_prefix or MANUFACTURED_BY).rstrip(" :")
    return f"{prefix}: {reading.address_text}"


def _ingredients(reading: LabelReading) -> tuple[str, ...]:
    if reading.ingredients:
        return reading.ingredients
    return (reading.ingredients_text,) if reading.ingredients_text else ()


def _declared_ingredients(reading: LabelReading) -> tuple[str, ...]:
    """Her ingredients with each additive declared by class, with name or INS number (Reg 5(5)): one her
    ingredients name without its class beside it gets the class in place, and one they leave out is added at
    the end. Its class counts in its own entry, or as the heading of the bracket it sits in ("Preservatives
    (INS 211, INS 202)"), never as another additive's class elsewhere in her text."""
    entries = _ingredients(reading)
    missing: tuple[str, ...] = ()
    for additive in reading.additives:
        kind, found = additive.functional_class, _first_mention(entries, additive)
        if found is None:
            named = additive.name or (f"INS {additive.ins}" if additive.ins else "")
            entry = f"{kind} ({named})" if kind and named else named
            missing = (*missing, entry) if entry else missing
            continue
        at, mention = found
        entry = entries[at]
        if kind and not declared_in_place(entry, mention.start(), re.compile(rf"(?<!\w){re.escape(kind)}", re.I)):
            classed = f"{entry[:mention.start()]}{kind} ({mention.group()}){entry[mention.end():]}"
            entries = (*entries[:at], classed, *entries[at + 1:])
    return (*entries, *missing)


def _first_mention(entries: tuple[str, ...], additive: Additive) -> tuple[int, re.Match[str]] | None:
    """Which of her ingredients names the additive, and where in it: by its name if any of them has it, else by its
    INS numbers, listed as she may list them, each with or without "INS" or "E" ("INS 322,E471" for 322 and 471).
    Never an amount that shares the number: "Sugar (330 g)" or "Sugar (0.330)" is no INS 330."""
    if additive.name:
        name = re.compile(rf"(?<!\w){re.escape(additive.name)}(?!\w)", re.IGNORECASE)
        named = next(((at, found) for at, entry in enumerate(entries) if (found := name.search(entry))), None)
        if named is not None:
            return named
    numbers = _ins_numbers(additive)
    if not numbers:
        return None
    mark = r"(?:(?:INS|E)[\s-]?)?"
    first, *more = (re.escape(number) for number in numbers)
    listed = INS_LIST_SEPARATOR.join([rf"{mark}(?P<number>{first})", *(mark + number for number in more)])
    mention = re.compile(rf"(?<!\w){listed}(?!\w)", re.IGNORECASE)
    return next(((at, found) for at, entry in enumerate(entries) for found in mention.finditer(entry)
                 if not is_amount(entry, found.start("number"), found.end())), None)


def _ins_numbers(additive: Additive) -> list[str]:
    """Its INS numbers alone, without "INS" or "E": "322, E471" is 322 and 471."""
    parts = re.split(INS_LIST_SEPARATOR, additive.ins, flags=re.IGNORECASE)
    return [number for part in parts if (number := re.sub(r"^(?:INS|E)[\s-]?(?=\d)", "", part.strip(), flags=re.I))]


def nutrition_table(text: str) -> NutritionTable | None:
    """Her nutrition values as a table: typed as "Name=value" pairs (the console's form), or copied by the
    label reader as one line of "|"-divided cells. None when she has none, is exempt, or the text is no clear
    table; it is then printed as she approved it, since nothing may be guessed onto her label."""
    cleaned = text.strip()
    if not cleaned or cleaned.upper() == NOT_APPLICABLE:
        return None
    return _typed_pairs(cleaned) or _copied_table(cleaned)


def _typed_pairs(text: str) -> NutritionTable | None:
    found = PER_100.match(text)
    pairs = [part.split("=", 1) for part in PER_100.sub("", text).split(";") if part.strip()]
    if not pairs or not all(len(pair) == 2 and pair[0].strip() and pair[1].strip() for pair in pairs):
        return None
    return NutritionTable(rows=tuple((name.strip(), value.strip()) for name, value in pairs),
                          unit=found.group("unit").lower() if found else "g")


def _copied_table(text: str) -> NutritionTable | None:
    """A copied table with a column per 100 g or ml, every row of which reads cleanly, and no cell after its
    first row that is in no row (such as a nutrient in a unit it does not know); else None."""
    cells = [cell.strip() for cell in text.split("|")]
    first_value = next((index for index, cell in enumerate(cells) if NUMBER.fullmatch(cell)), None)
    if first_value is None:
        return None
    titles = tuple(_title(cell) for cell in cells[:first_value] if COLUMN_TITLE.search(cell))
    per_100 = next((index for index, title in enumerate(titles) if PER_100_TITLE.search(title)), None)
    if per_100 is None:
        return None
    rows, read = [], set()
    for index, cell in enumerate(cells):
        named = _split_name(cell)
        if named is None:
            continue
        values = tuple(_leading_value(value) for value in cells[index + 1: index + 1 + len(titles)])
        if len(values) != len(titles) or None in values or values[per_100] == "*":
            return None
        rows.append((named[1], *values))
        read.update(range(index, index + 1 + len(titles)))
    if len(rows) < MIN_COPIED_ROWS or not read.issuperset(range(min(read), len(cells))):
        return None
    unit = PER_100_TITLE.search(titles[per_100])
    return NutritionTable(rows=tuple(rows), columns=titles, unit=unit.group("unit").lower() if unit else "g")


def _split_name(cell: str) -> tuple[str, str] | None:
    """A cell that ends in a nutrient and its unit, such as "% RDA Per Serve Energy Value (kcal)": the text
    before the nutrient (a column title, or the row above's last value), and the nutrient with its unit."""
    found = NUTRIENT_AT_END.search(cell)
    if found is None:
        return None
    words = itertools.dropwhile(lambda word: word.group().lower() in TITLE_WORDS,
                                re.finditer(r"\S+", found.group("name")))
    first = next(words, None)
    if first is None:
        return None
    start = found.start("name") + first.start()
    return cell[:start].strip(), cell[start:found.end()].strip()


def _title(cell: str) -> str:
    named = _split_name(cell)
    return named[0] if named else cell


def _leading_value(cell: str) -> str | None:
    found = VALUE_AT_START.match(cell)
    return re.sub(r"\s+", "", found.group("value")) if found else None

"""Decides each of the 15 label items from what the label reader copied.

The AI only reads the label; these plain rules decide, and every decision cites
its regulation so that a person can check it.
"""
import re
from collections.abc import Callable
from dataclasses import dataclass
from types import MappingProxyType

from angatlo.models import Finding, FixKind, LabelReading, Product, Status
from angatlo.rules.allergens import SULPHITE, declared_groups, detect_allergen_groups
from angatlo.rules.items import ITEMS, ItemSpec
from angatlo.rules.nutrition_values import has_values, nutrition_problems
from angatlo.rules.printed_dates import printed_date
from angatlo.rules.quantity import UnclearQuantity, parse_quantity

FSSAI_DIGITS = 14
SHORT_SHELF_LIFE_DAYS = 7  # Reg 8(3): may leave out the manufacture date
NUTRITION_EXEMPT_CATEGORIES = frozenset({"herb", "spice", "spice_mix", "curry_powder"})
REQUIRED_NUTRIENTS = ("energy", "protein", "carbohydrate", "sugars", "fat")
# The words that name each required nutrient in a table row, checked in this order.
NUTRIENT_WORDS = MappingProxyType({
    "energy": frozenset({"energy", "calories", "calorie", "kcal", "kj"}),
    "protein": frozenset({"protein", "proteins"}),
    "carbohydrate": frozenset({"carbohydrate", "carbohydrates", "carb", "carbs"}),
    "sugars": frozenset({"sugar", "sugars"}),
    "fat": frozenset({"fat", "fats"}),
})
# Words that make a row a part or a kind of the nutrient, not the total the label must show.
NOT_THE_TOTAL = MappingProxyType({
    "energy": frozenset({"from"}),  # "Calories from fat"
    "sugars": frozenset({"added", "alcohol", "alcohols", "polyol", "polyols", "reducing", "free"}),
    "fat": frozenset({"saturated", "saturates", "trans", "unsaturated", "monounsaturated", "polyunsaturated",
                      "mono", "poly", "mufa", "pufa", "omega", "soluble", "free"}),
})
# The table's values must be per 100 g or 100 ml (Reg 5(3)), not only per serving: "per 100 g",
# "Per (100g)" or "kcal/100 g". A pack size of 100 g says nothing about what the values are for.
PER_100 = re.compile(r"(?:\bper|/)\s*[(\[]?\s*100\s*(?:g|gm|gms|grams?|ml)\b", re.IGNORECASE)
ALLOWED_LANGUAGES = frozenset({"english", "hindi"})
VEG_MARKS = frozenset({"veg", "non-veg", "nonveg", "non veg"})

# An Indian PIN code: six digits, never starting with 0, and never straight after another number.
# Printed as 3 + 3 ("110 001") it counts only at the end of the address, where a PIN goes, so that
# two shop numbers or a phone number are not taken for one.
PIN_CODE = re.compile(
    r"(?<!\w)(?<!\d\s)(?<!\d-)(?:[1-9]\d{5}(?!\w)|[1-9]\d{2} \d{3}(?=[\s.,;)]*(?:india)?[\s.,;)]*$))",
    re.IGNORECASE)
PHONE = re.compile(r"(?:\+?91[\s-]?)?\b[6-9]\d{9}\b|\b1800[\s-]?\d{3}[\s-]?\d{3,4}\b|\b0\d{2,4}[\s-]?\d{6,8}\b")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
TAX_WORDS = re.compile(r"incl(?:usive|\.)?\s*(?:of)?\s*all\s*taxes", re.IGNORECASE)
# An additive written into the ingredient list: an INS or E number, or a functional class (Reg 5(5)).
_INS_NUMBER = r"\b(?:INS|E)[\s-]?\d{3,4}[a-z]?\b"
# What follows a number that is an amount, not an INS number: a decimal part, which no INS number has ("100.5"), or
# a unit ("100 ppm", "1000 mg/kg", "250 g", "100 gm", "0.5 %"). A unit is a whole word: the "L" of "L-ascorbic acid"
# is no litre.
_AFTER_AMOUNT = re.compile(
    r"\.\d|\s*(?:%|(?:per\s?cent|ppm|ppb|iu|(?:milli|micro|kilo)?gram(?:me)?s?|kilos?|kgs?|gms?|g|mgs?|mcg|µg|ug|"
    r"(?:milli)?lit(?:re|er)s?|ltrs?|lt|ml|l)(?![\w-]))", re.IGNORECASE)
# What stands before a number that is part of an amount: a figure and its decimal point, as the "0." of "0.211".
_BEFORE_AMOUNT = re.compile(r"(?<=\d\.)")
# What stands between the INS numbers of one additive: "322, 471", "322/471", "322 & 471", "322 and 471".
INS_LIST_SEPARATOR = r"\s*(?:,|/|&|and)\s*"
_CLASS_WORDS = (r"\b(?:preservatives?|colou?rs?|flavou?r enhancers?|acidity regulators?|antioxidants?|"
                r"emulsifi(?:ers?|ying salts?)|stabili[sz]ers?|thickeners?|anti-?caking agents?|raising agents?|"
                r"sweeteners?|gelling agents?|humectants?|glazing agents?|firming agents?|bulking agents?|"
                r"(?:anti-?)?foaming agents?|sequestrants?|flour treatment agents?)\b")
ADDITIVE_HINT = re.compile(f"{_INS_NUMBER}|{_CLASS_WORDS}", re.IGNORECASE)
ADDITIVE_CLASS = re.compile(_CLASS_WORDS, re.IGNORECASE)
# Words that can stand beside a class without naming the additive, as in "Contains permitted class II
# preservative". Anything else beside it (a name, "(INS 211)", or a bare "(635)") names it.
CLASS_FILLER = frozenset({"contains", "contain", "permitted", "class", "i", "ii", "iii", "added", "natural",
                          "synthetic", "nature", "identical", "artificial", "food", "and", "of", "the", "a", "an"})
# Additives often written by their own names. They still need their class beside them (Reg 5(5)).
# Gum arabic is left out: it is part of compounded asafoetida's own standard. So is papad khar, a
# traditional papad ingredient, until the team settles whether it counts.
ADDITIVE_NAMES = (
    "sodium bicarbonate", "sodium bi carbonate", "sodium hydrogen carbonate", "sodium carbonate",
    "ammonium bicarbonate", "ammonium hydrogen carbonate", "baking soda", "baking powder",
    "citric acid", "acetic acid", "lactic acid", "malic acid", "tartaric acid", "fumaric acid", "ascorbic acid",
    "sodium citrate", "sodium acetate", "sodium ascorbate", "tocopherol", "tocopherols",
    "sodium benzoate", "benzoic acid", "potassium sorbate", "sorbic acid", "calcium propionate", "sodium propionate",
    "sodium metabisulphite", "sodium metabisulfite", "sodium meta bisulphite", "potassium metabisulphite",
    "potassium metabisulfite", "potassium meta bisulphite", "kms", "sodium nitrite", "sodium nitrate",
    "potassium nitrate",
    "monosodium glutamate", "msg", "disodium inosinate", "disodium guanylate",
    "guar gum", "xanthan gum", "gellan gum", "carrageenan", "pectin", "agar", "sodium alginate", "modified starch",
    "carboxymethyl cellulose", "lecithin", "diglycerides", "di glycerides", "polysorbate",
    "silicon dioxide", "tricalcium phosphate", "disodium phosphate", "trisodium phosphate",
    "sodium tripolyphosphate", "sodium hexametaphosphate", "calcium silicate", "calcium carbonate",
    "calcium chloride", "glycerol", "glycerine", "glycerin", "sorbitol",
    "tartrazine", "sunset yellow", "carmoisine", "ponceau", "erythrosine", "brilliant blue", "indigo carmine",
    "caramel", "annatto", "curcumin", "beta carotene", "paprika extract", "paprika oleoresin",
    "bha", "bht", "tbhq", "sucralose", "aspartame", "acesulfame", "saccharin", "cyclamate", "steviol glycosides",
)
ADDITIVE_NAME = re.compile(
    r"\b(?:" + "|".join(r"[\s-]+".join(map(re.escape, name.split())) for name in ADDITIVE_NAMES) + r")\b"
    r"(?![\s-]+(?:bacteria|bacillus|cultures?)\b)",  # "lactic acid bacteria" is a culture, not an additive
    re.IGNORECASE)
# Names of one additive, so that declaring it by one name covers the others in the ingredients.
SAME_ADDITIVE = (
    ("sodium bicarbonate", "sodium bi carbonate", "sodium hydrogen carbonate", "baking soda"),
    ("ammonium bicarbonate", "ammonium hydrogen carbonate"),
    ("monosodium glutamate", "msg"),
    ("potassium metabisulphite", "potassium metabisulfite", "potassium meta bisulphite", "kms"),
    ("sodium metabisulphite", "sodium metabisulfite", "sodium meta bisulphite"),
    ("glycerol", "glycerine", "glycerin"),
    ("diglycerides", "di glycerides"),
    ("tocopherol", "tocopherols"),
)
_OTHER_NAMES = MappingProxyType({name: names for names in SAME_ADDITIVE for name in names})
_OPEN, _CLOSE, _SEPARATORS = "([", ")]", ",;"
_BRACKETS = re.compile(r"\([^)]*\)|\[[^\]]*\]")
_NOT_LETTERS = re.compile(r"[\W\d_]+")

RETAKE_NOTE = "Couldn't read this part; please send a clearer photo."
OUTER_PACK_NOTE = "Small pack: this may go on the outer multi-unit pack instead (Reg 8(1))."


@dataclass(frozen=True)
class Verdict:
    status: Status
    note: str = ""
    fix_kind: FixKind | None = None  # overrides the item's usual fixer when set
    settled: bool = False  # decided by the product's own facts, so no reading can change it


# Items judged from other items' text: allergens are looked for in the ingredients and the additives,
# and additives named on their own in the ingredients too.
DEPENDS_ON: MappingProxyType[str, tuple[str, ...]] = MappingProxyType({
    "allergens": ("ingredients", "additives"), "additives": ("ingredients",)})


def _present_if(value: str, missing_note: str) -> Verdict:
    return Verdict(Status.PRESENT) if value.strip() else Verdict(Status.MISSING, missing_note)


def _ingredient_list(reading: LabelReading) -> tuple[str, ...]:
    if reading.ingredients:
        return reading.ingredients
    return tuple(part.strip() for part in reading.ingredients_text.split(",") if part.strip())


def _name_front(reading: LabelReading, product: Product) -> Verdict:
    return _present_if(reading.food_name_front, "No food name seen on the front.")


def _ingredients(reading: LabelReading, product: Product) -> Verdict:
    if product.single_ingredient:
        return Verdict(Status.NOT_NEEDED, "Single-ingredient food.", settled=True)
    return _present_if(", ".join(_ingredient_list(reading)), "No ingredient list seen.")


def _nutrition_exempt(product: Product) -> bool:
    if product.category == "sprinkler_masala":  # eaten directly, like chaat masala
        return False
    unprocessed_single = product.single_ingredient and not product.processed
    return product.category in NUTRITION_EXEMPT_CATEGORIES or unprocessed_single


def _nutrition(reading: LabelReading, product: Product) -> Verdict:
    if _nutrition_exempt(product):
        return Verdict(Status.NOT_NEEDED, "Exempt under Reg 5(3)(c).", settled=True)
    if not reading.nutrition_text.strip() and not reading.nutrients:
        return Verdict(Status.MISSING, "No nutrition table seen.")
    listed = {_nutrient(name) for name in reading.nutrients}
    absent = [n for n in REQUIRED_NUTRIENTS if n not in listed]
    if absent:
        return Verdict(Status.MISSING, "The table lacks: " + ", ".join(absent) + ".")
    if not PER_100.search(reading.nutrition_text):  # not seen: the table may lack it, or the reader its heading
        return Verdict(Status.UNCLEAR, "Couldn't see values per 100 g or per 100 ml; values only per serving "
                                       "are not enough.")
    if not has_values(reading.nutrition_text):
        return Verdict(Status.UNCLEAR, "The table names its nutrients but no value could be read.", FixKind.LAB)
    problems = nutrition_problems(reading.nutrition_text)
    if problems:
        return Verdict(Status.UNCLEAR, "These values cannot all be right: " + " ".join(problems) +
                       " They need checking against the lab report.", FixKind.LAB)
    return Verdict(Status.PRESENT)


def _nutrient(row: str) -> str:
    """The required nutrient a table row stands for, or "" for any other row.

    Tables word their rows in many ways: "Energy Value (kcal)", "PROTEIN (g)", "Fat, Total",
    "Sugars / Sucres". Units, brackets and extra words do not matter. A part or a kind of a nutrient,
    such as added sugars, sugar alcohols or saturated, trans or omega-3 fat, is not its total, even
    when it is named in brackets, as in "Fat (saturated)".
    """
    lowered = row.lower()
    words = set(_NOT_LETTERS.sub(" ", _BRACKETS.sub(" ", lowered)).split())  # what the row is about
    every_word = set(_NOT_LETTERS.sub(" ", lowered).split())  # with the bracketed words, which may name a part
    nutrient = next((key for key, names in NUTRIENT_WORDS.items() if words & names), "")
    # A row that calls itself the total stays the total, even when its brackets describe the parts.
    checked = words if "total" in words else every_word
    if not nutrient or checked & NOT_THE_TOTAL.get(nutrient, frozenset()):
        return ""
    return nutrient


def _veg_mark(reading: LabelReading, product: Product) -> Verdict:
    if reading.veg_mark.strip().lower() in VEG_MARKS:
        return Verdict(Status.PRESENT)
    return Verdict(Status.MISSING, "No veg or non-veg mark seen.")


def _describe_additive(functional_class: str, name: str, ins: str) -> str:
    return functional_class or name or (f"INS {ins}" if ins else "an unnamed additive")


def _additives(reading: LabelReading, product: Product) -> Verdict:
    """Each additive by its class, with its name or INS number. As the grading guide says, an additive
    the label's own words show without its class, or a class without the name or number, is missing,
    whether the reader listed it or only the ingredients show it."""
    unclassed, unnamed = _unclassed_additives(reading), _unnamed_classes(reading)
    if not reading.additives:
        if unclassed or unnamed:
            return Verdict(Status.MISSING, f"The ingredients name {', '.join(unclassed + unnamed)}, but no "
                                           "additive is declared: write each one by its class, with its name or "
                                           "INS number.")
        if any(ADDITIVE_HINT.search(text) for text in _ingredient_list(reading)):
            # The ingredients declare an additive the reader left out of its list: a person checks which is right.
            return Verdict(Status.UNCLEAR, "The ingredients name an additive, but no additive is declared: write "
                                           "each one by its class, with its name or INS number.")
        return Verdict(Status.NOT_NEEDED, "No additives listed.")
    incomplete = [a for a in reading.additives
                  if not a.functional_class.strip() or not (a.name.strip() or a.ins.strip())]
    if incomplete:
        names = ", ".join(_describe_additive(a.functional_class, a.name, a.ins) for a in incomplete)
        return Verdict(Status.MISSING, f"Needs its class plus a name or INS number: {names}.")
    if unclassed:
        return Verdict(Status.MISSING, f"The ingredients name {', '.join(unclassed)} without a class: write each "
                                       "additive by its class, with its name or INS number.")
    if unnamed:  # judged from the ingredients themselves, whatever the reader declared
        return Verdict(Status.MISSING, f"The ingredients give {', '.join(unnamed)} without its name or INS "
                                       "number: write each additive by its class, with its name or INS number.")
    return Verdict(Status.PRESENT)


def _unnamed_classes(reading: LabelReading) -> list[str]:
    """Classes the ingredients give with nothing to name the additive, as a bare "preservative".
    A name or a number anywhere in the class's own entry names it. Lower case, in order."""
    text = ", ".join(_ingredient_list(reading))
    found: list[str] = []
    for match in ADDITIVE_CLASS.finditer(text):
        start, end = _entry(text, match.start())
        beside = f"{text[start:match.start()]} {text[match.end():end]}".lower()
        naming = [word for word in re.findall(r"[a-z0-9]+", beside) if word not in CLASS_FILLER]
        name = _plain(match.group(0))
        if not naming and name not in found:
            found.append(name)
    return found


def _unclassed_additives(reading: LabelReading) -> list[str]:
    """Additives the ingredients name with no class or INS number beside them, and that no declared
    additive covers. Lower case, in the order they appear."""
    text = ", ".join(_ingredient_list(reading))  # rejoined, so a bracket the reader split is whole again
    declared = _plain(" ".join(f"{a.functional_class} {a.name}" for a in reading.additives))
    found: list[str] = []
    for match in ADDITIVE_NAME.finditer(text):
        name = _plain(match.group(0))
        covered = any(re.search(rf"\b{re.escape(other)}\b", declared) for other in _OTHER_NAMES.get(name, (name,)))
        if name not in found and not covered and not declared_in_place(text, match.start()):
            found.append(name)
    return found


def declared_in_place(text: str, at: int, declaration: re.Pattern[str] = ADDITIVE_HINT) -> bool:
    """Whether the additive named at text[at] has its declaration (by default, any class or number) beside it:
    in its own entry, as in "Sodium benzoate (INS 211)" or "Raising agent: sodium bicarbonate", or as the
    heading of the bracket it sits in, as in "Thickener (Guar gum, Xanthan gum)". Never one beside another
    additive further on, and a compound ingredient's heading, as in "Seasoning (Salt, Citric acid)", is not a
    class."""
    start, end = _entry(text, at)
    if declaration.search(text[start:end]):
        return True
    opener = _opening_bracket(text, at)
    return opener >= 0 and bool(declaration.search(text[_entry(text, opener)[0]:opener]))


def is_amount(text: str, start: int, end: int) -> bool:
    """Whether the number at text[start:end] is an amount, not an INS number: it is the part of a decimal after its
    point, as in "0.211", or a decimal part or a unit follows it, as in "100.5 ppm" or "Sugar (330 g)"."""
    return _BEFORE_AMOUNT.match(text, start) is not None or _AFTER_AMOUNT.match(text, end) is not None


def _entry(text: str, at: int) -> tuple[int, int]:
    """Where the list entry around text[at] starts and ends, at its own bracket depth."""
    start, depth = 0, 0
    for i in range(at - 1, -1, -1):
        if text[i] in _CLOSE:
            depth += 1
        elif text[i] in _OPEN and depth:
            depth -= 1
        elif text[i] in _OPEN or (text[i] in _SEPARATORS and not depth):
            start = i + 1
            break
    end, depth = len(text), 0
    for i in range(at, len(text)):
        if text[i] in _OPEN:
            depth += 1
        elif text[i] in _CLOSE and depth:
            depth -= 1
        elif text[i] in _CLOSE or (text[i] in _SEPARATORS and not depth):
            end = i
            break
    return start, end


def _opening_bracket(text: str, at: int) -> int:
    """Where the bracket that encloses text[at] opens, or -1 at the top level of the list."""
    depth = 0
    for i in range(at - 1, -1, -1):
        if text[i] in _CLOSE:
            depth += 1
        elif text[i] in _OPEN:
            if not depth:
                return i
            depth -= 1
    return -1


def _plain(text: str) -> str:
    return " ".join(re.split(r"[\s-]+", text.lower())).strip()


def _address(reading: LabelReading, product: Product) -> Verdict:
    if not reading.address_text.strip():
        return Verdict(Status.MISSING, "No name and address seen.")
    if not reading.address_prefix.strip():
        return Verdict(Status.MISSING, "Add 'Manufactured by' or 'Marketed by' before the name.")
    if not PIN_CODE.search(reading.address_text):
        return Verdict(Status.UNCLEAR, "No PIN code seen; the full address is needed.")
    return Verdict(Status.PRESENT)


def _fssai(reading: LabelReading, product: Product) -> Verdict:
    digits = re.sub(r"\D", "", reading.fssai_number)
    if not digits:
        return Verdict(Status.MISSING, "No FSSAI number seen.")
    if len(digits) < FSSAI_DIGITS:
        return Verdict(Status.UNCLEAR, f"Only {len(digits)} of {FSSAI_DIGITS} digits could be read; "
                                       "a helper checks the number on FoSCoS.")
    if len(digits) > FSSAI_DIGITS:
        return Verdict(Status.UNCLEAR, f"{len(digits)} digits seen; an FSSAI number has {FSSAI_DIGITS}.")
    if not reading.fssai_logo:
        return Verdict(Status.MISSING, "FSSAI logo not seen next to the number.", FixKind.DRAFT)
    return Verdict(Status.PRESENT)


def _net_qty(reading: LabelReading, product: Product) -> Verdict:
    text = reading.net_quantity.strip()
    if not text:
        return Verdict(Status.MISSING, "No net quantity seen.")
    try:
        found = parse_quantity(text)
    except UnclearQuantity:
        return Verdict(Status.UNCLEAR, "The net quantity is not one clear amount with one unit, such as 200 g.")
    if found is None:
        return Verdict(Status.MISSING, "The net quantity needs its unit: g, kg, ml or l.")
    return Verdict(Status.PRESENT)


def _mrp(reading: LabelReading, product: Product) -> Verdict:
    text = reading.mrp_text.strip()
    if not re.search(r"\d", text):
        return Verdict(Status.MISSING, "No MRP seen.")
    if not TAX_WORDS.search(text):
        return Verdict(Status.PRESENT, "Add 'inclusive of all taxes' after the MRP.")
    return Verdict(Status.PRESENT)


def _consumer_care(reading: LabelReading, product: Product) -> Verdict:
    text = reading.consumer_care
    if PHONE.search(text) or EMAIL.search(text):
        return Verdict(Status.PRESENT)
    if text.strip():
        return Verdict(Status.UNCLEAR, "No phone number or email seen in the customer care line.")
    return Verdict(Status.MISSING, "No customer care phone or email seen.")


def _batch(reading: LabelReading, product: Product) -> Verdict:
    return _present_if(reading.batch, "No batch, lot or code number seen.")


def _may_skip_packing_date(product: Product) -> bool:
    keeps_a_week = product.shelf_life_days is not None and product.shelf_life_days <= SHORT_SHELF_LIFE_DAYS
    return keeps_a_week or product.tiny_pack


def _dates(reading: LabelReading, product: Product) -> Verdict:
    if not reading.use_by_or_expiry.strip():
        note = ("Best before alone is not enough; add a use-by or expiry date."
                if reading.best_before.strip() else "No use-by or expiry date seen.")
        return Verdict(Status.MISSING, note, FixKind.LAB)
    if not reading.mfg_or_pack_date.strip() and not _may_skip_packing_date(product):
        return Verdict(Status.MISSING, "No packing or manufacture date seen.", FixKind.HER_FACT)
    packed = printed_date(reading.mfg_or_pack_date)
    use_by = printed_date(reading.use_by_or_expiry, last_day=True)
    if packed is not None and use_by is not None and use_by <= packed:
        return Verdict(Status.UNCLEAR, "The use-by date is on or before the packing date; the dates need a check.",
                       FixKind.HER_FACT)
    return Verdict(Status.PRESENT)


def _storage(reading: LabelReading, product: Product) -> Verdict:
    if reading.storage.strip():
        return Verdict(Status.PRESENT)
    return Verdict(Status.UNCLEAR, "No storage words seen; they are needed if the shelf life depends on storage.")


def _allergens(reading: LabelReading, product: Product) -> Verdict:
    additive_words = tuple(f"{a.name} INS {a.ins}" for a in reading.additives)
    found = detect_allergen_groups(_ingredient_list(reading) + additive_words)
    if not found:
        return Verdict(Status.NOT_NEEDED, "None of FSSAI's eight allergen groups is in the ingredients.",
                       settled=product.single_ingredient)
    if product.single_ingredient:
        return Verdict(Status.NOT_NEEDED, "The food itself is the allergen.", settled=True)
    undeclared = sorted(found - declared_groups(reading.allergen_statement))
    if not undeclared:
        return Verdict(Status.PRESENT)
    if undeclared == [SULPHITE]:
        return Verdict(Status.UNCLEAR, "Sulphite needs a 'Contains' line only at 10 mg/kg or more; "
                                       "check the amount.", FixKind.LAB)
    return Verdict(Status.MISSING, "Add 'Contains: ...' for " + ", ".join(undeclared) + ".")


def _language(reading: LabelReading, product: Product) -> Verdict:
    languages = {language.strip().lower() for language in reading.languages}
    if not languages:
        return Verdict(Status.UNCLEAR, "Couldn't tell which languages the label uses.")
    if languages & ALLOWED_LANGUAGES:
        return Verdict(Status.PRESENT)
    return Verdict(Status.MISSING, "Required details must be in English or Hindi; other languages can be added.")


Check = Callable[[LabelReading, Product], Verdict]

CHECKS: MappingProxyType[str, Check] = MappingProxyType({
    "name_front": _name_front, "ingredients": _ingredients, "nutrition": _nutrition,
    "veg_mark": _veg_mark, "additives": _additives, "address": _address, "fssai": _fssai,
    "net_qty": _net_qty, "mrp": _mrp, "consumer_care": _consumer_care, "batch": _batch,
    "dates": _dates, "storage": _storage, "allergens": _allergens, "language": _language,
})

VALUES: MappingProxyType[str, Callable[[LabelReading], str]] = MappingProxyType({
    "name_front": lambda r: r.food_name_front,
    "ingredients": lambda r: ", ".join(_ingredient_list(r)),
    "nutrition": lambda r: r.nutrition_text,
    "veg_mark": lambda r: r.veg_mark,
    "additives": lambda r: "; ".join(_describe_additive(a.functional_class, a.name, a.ins) for a in r.additives),
    "address": lambda r: f"{r.address_prefix} {r.address_text}".strip(),
    "fssai": lambda r: r.fssai_number,
    "net_qty": lambda r: r.net_quantity,
    "mrp": lambda r: r.mrp_text,
    "consumer_care": lambda r: r.consumer_care,
    "batch": lambda r: r.batch,
    "dates": lambda r: " / ".join(x for x in (r.mfg_or_pack_date, r.use_by_or_expiry, r.best_before) if x),
    "storage": lambda r: r.storage,
    "allergens": lambda r: r.allergen_statement,
    "language": lambda r: ", ".join(r.languages),
})


def _join(first: str, second: str) -> str:
    return f"{first} {second}".strip()


def _finding(item: ItemSpec, reading: LabelReading, product: Product) -> Finding:
    verdict = CHECKS[item.key](reading, product)
    # What the reader could not fully read cannot pass on the part it did read, and neither can an
    # item judged from such a part (allergens, from the ingredients): both become a retake.
    parts = (item.key, *DEPENDS_ON.get(item.key, ()))
    retake = not verdict.settled and any(part in reading.unreadable for part in parts)
    if retake:
        verdict = Verdict(Status.UNCLEAR, RETAKE_NOTE)
    note = verdict.note
    if item.may_go_on_outer_pack and product.small_pack and verdict.status == Status.MISSING:
        note = _join(note, OUTER_PACK_NOTE)
    is_gap = verdict.status in (Status.MISSING, Status.UNCLEAR)
    fix_kind = (verdict.fix_kind or item.fix_kind) if is_gap and not retake else None
    return Finding(key=item.key, label=item.label, rule=item.rule, status=verdict.status,
                   value=VALUES[item.key](reading), note=note, fix_kind=fix_kind, retake=retake)


def check_label(reading: LabelReading, product: Product) -> tuple[Finding, ...]:
    """Return one finding per label item, in the fixed order of ITEMS."""
    return tuple(_finding(item, reading, product) for item in ITEMS)

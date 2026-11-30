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

FSSAI_DIGITS = 14
SHORT_SHELF_LIFE_DAYS = 7  # Reg 8(3): may leave out the manufacture date
NUTRITION_EXEMPT_CATEGORIES = frozenset({"herb", "spice", "spice_mix", "curry_powder"})
REQUIRED_NUTRIENTS = ("energy", "protein", "carbohydrate", "sugars", "fat")
NUTRIENT_ALIASES = MappingProxyType({
    "calories": "energy", "kcal": "energy", "carbohydrates": "carbohydrate", "sugar": "sugars",
    "total sugars": "sugars", "total sugar": "sugars", "total fat": "fat", "fats": "fat",
})
ALLOWED_LANGUAGES = frozenset({"english", "hindi"})
VEG_MARKS = frozenset({"veg", "non-veg", "nonveg", "non veg"})

PIN_CODE = re.compile(r"\b\d{6}\b")
PHONE = re.compile(r"(?:\+?91[\s-]?)?\b[6-9]\d{9}\b|\b1800[\s-]?\d{3}[\s-]?\d{3,4}\b|\b0\d{2,4}[\s-]?\d{6,8}\b")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
QUANTITY = re.compile(r"\d+(?:\.\d+)?\s*(?:g|gm|gms|grams?|kg|kgs|ml|l|ltr|litres?|liters?)\b", re.IGNORECASE)
TAX_WORDS = re.compile(r"incl(?:usive|\.)?\s*(?:of)?\s*all\s*taxes", re.IGNORECASE)
# An additive written into the ingredient list: an INS or E number, or a class name (Reg 5(5)).
ADDITIVE_HINT = re.compile(
    r"\b(?:INS|E)[\s-]?\d{3,4}[a-z]?\b|\b(?:preservatives?|permitted (?:synthetic |natural )?(?:food )?colou?rs?|"
    r"flavou?r enhancers?|acidity regulators?|antioxidants?|emulsifiers?|stabili[sz]ers?|thickeners?|"
    r"anti-?caking agents?|raising agents?)\b", re.IGNORECASE)

RETAKE_NOTE = "Couldn't read this part; please send a clearer photo."
OUTER_PACK_NOTE = "Small pack: this may go on the outer multi-unit pack instead (Reg 8(1))."


@dataclass(frozen=True)
class Verdict:
    status: Status
    note: str = ""
    fix_kind: FixKind | None = None  # overrides the item's usual fixer when set
    settled: bool = False  # decided by the product's own facts, so no reading can change it


# Items judged from other items' text: allergens are looked for in the ingredients and additives.
DEPENDS_ON: MappingProxyType[str, tuple[str, ...]] = MappingProxyType({"allergens": ("ingredients", "additives")})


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
    listed = {NUTRIENT_ALIASES.get(n.strip().lower(), n.strip().lower()) for n in reading.nutrients}
    absent = [n for n in REQUIRED_NUTRIENTS if n not in listed]
    if absent:
        return Verdict(Status.MISSING, "The table lacks: " + ", ".join(absent) + ".")
    return Verdict(Status.PRESENT)


def _veg_mark(reading: LabelReading, product: Product) -> Verdict:
    if reading.veg_mark.strip().lower() in VEG_MARKS:
        return Verdict(Status.PRESENT)
    return Verdict(Status.MISSING, "No veg or non-veg mark seen.")


def _describe_additive(functional_class: str, name: str, ins: str) -> str:
    return functional_class or name or (f"INS {ins}" if ins else "an unnamed additive")


def _additives(reading: LabelReading, product: Product) -> Verdict:
    if not reading.additives:
        if any(ADDITIVE_HINT.search(text) for text in _ingredient_list(reading)):
            return Verdict(Status.UNCLEAR, "The ingredients name an additive, but none is declared: write each one "
                                           "by its class, with its name or INS number.")
        return Verdict(Status.NOT_NEEDED, "No additives listed.")
    incomplete = [a for a in reading.additives
                  if not a.functional_class.strip() or not (a.name.strip() or a.ins.strip())]
    if not incomplete:
        return Verdict(Status.PRESENT)
    names = ", ".join(_describe_additive(a.functional_class, a.name, a.ins) for a in incomplete)
    return Verdict(Status.MISSING, f"Needs its class plus a name or INS number: {names}.")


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
    if not QUANTITY.search(text):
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

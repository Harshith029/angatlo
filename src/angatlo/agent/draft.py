"""Turns her answers (facts) plus the photo reading into the corrected label and the listing.

The rules engine checks the merged reading after every answer, so it, not the AI, decides
what is still missing.
"""
import re
from dataclasses import replace
from datetime import date, timedelta
from types import MappingProxyType

from angatlo.agent.state import Case
from angatlo.models import Additive, LabelReading, Product
from angatlo.rules.allergens import GLUTEN, NUTS, SOY, SULPHITE
from angatlo.rules.printed_dates import printed_date
from angatlo.rules.label_rules import ADDITIVE_CLASS, ADDITIVE_HINT, ADDITIVE_NAME, INS_LIST_SEPARATOR, is_amount
from angatlo.rules.plain_numbers import plain

MANUFACTURED_BY = "Manufactured by"
NOT_APPLICABLE = "NA"
NO_ALLERGEN_LINE = "none"  # a helper emptied her allergen line, so her label prints none
# The heading a pack prints before its quantity ("NET WEIGHT:", "Net Wt.", "NETWT", "Nett Wt", "net-weight:",
# "Weight:"). Her label prints its own. Only a whole heading at the very start counts.
_HEADING_WORD = r"(?:weight|wt|quantity|qty|contents?|vol(?:ume)?|mass)"
QUANTITY_HEADING = re.compile(rf"^\s*(?:nett?(?:[\s.\-–]*{_HEADING_WORD})?|{_HEADING_WORD})\b\.?\s*[:\-–]?\s*",
                              re.IGNORECASE)
# The heading before a batch ("Batch No.", "B.No.", "Lot number:"), which her label prints too. A code that only starts
# like one ("B-14", "Lot 5") stays whole.
BATCH_HEADING = re.compile(r"^\s*(?:(?:batch|lot|b)[\s.]*(?:no|number|code)\b|(?:batch|lot)(?=\s*:))[\s.:\-–]*", re.IGNORECASE)
ADDITIVE_NUMBER = re.compile(r"\b(?:INS|E)?[\s-]?(\d{3,4}[a-z]?)\b", re.IGNORECASE)  # "INS 211", "E211", "211"
NEXT_NUMBER = re.compile(INS_LIST_SEPARATOR + r"(?:INS|E)?[\s-]?(\d{3,4}[a-z]?)\b", re.IGNORECASE)  # the ", 471"
MARK = re.compile(r"(?:INS|E)[\s-]?$", re.IGNORECASE)  # what marks a number as an INS number: "INS ", "E"

ONDC_CATEGORY = MappingProxyType({
    "spice_mix": "Masala & Seasoning",
    "pickle": "Pickles and Chutney",
    "snack": "Snacks and Namkeen",
})

# Words for a 'Contains:' line; each is recognised by rules.allergens for exactly its own group.
ALLERGEN_LABEL_WORDS = MappingProxyType({
    GLUTEN: "cereals containing gluten",  # never "wheat": oats or barley do not make wheat (BUG-10)
    "crustaceans": "crustaceans",  # never "prawn": a crab is not one
    "milk": "milk",
    "egg": "egg",
    "fish": "fish",
    NUTS: "peanuts and tree nuts",
    SOY: "soy",
    SULPHITE: "sulphite",
})

AMOUNT = re.compile(r"(\d+(?:\.\d{1,2})?)")
_WHOLE_NUMBER = re.compile(r"\d++(?:[.,]\d++)*+")


def _date(iso: str | None) -> date | None:
    try:
        return date.fromisoformat(iso) if iso else None
    except ValueError:
        return None


def day_month_year(value: date) -> str:
    """A date as her label prints it: 31/03/2027."""
    return value.strftime("%d/%m/%Y")


def _additives(value: str) -> tuple[Additive, ...]:
    """Her additives answer, in her own words ("acidity regulator INS 260 and preservative INS 211").

    Each class she names starts an additive, which takes the INS number and the known additive name that
    follow it, up to the next class. Her other words never reach the label: an additive with no class, or
    a class with neither a name nor a number, stays incomplete, and the label check asks about it."""
    if value.strip().lower() in ("", "none"):
        return ()
    cuts = sorted({0, *(found.start() for found in ADDITIVE_CLASS.finditer(value))})
    parts = (_additive(value[start:end]) for start, end in zip(cuts, [*cuts[1:], len(value)]))
    return _joined([part for part in parts if part != Additive()])


def _additive(words: str) -> Additive:
    kind, name = ADDITIVE_CLASS.search(words), ADDITIVE_NAME.search(words)
    named = kind.group(0) if kind else ""
    return Additive(functional_class=named[:1].upper() + named[1:], name=name.group(0) if name else "",
                    ins=_numbers(words))


def _numbers(words: str) -> str:
    """An additive's INS numbers, as she listed them ("INS 322, 471", "322, E471"): the first list with a number
    marked "INS" or "E" in it, else the first list. An amount is never one ("211 100 ppm", "100 ppm (INS 211)",
    "INS 330, 100 gm", "0.211"), and a figure that only stands beside a marked number is not in its list ("1000 INS
    211")."""
    first: list[str] = []
    end = 0
    for found in ADDITIVE_NUMBER.finditer(words):
        if found.start() < end or is_amount(words, found.start(1), found.end()):
            continue  # a number of the list just read, or an amount
        numbers, marked, end = _listed(words, found)
        if marked:
            return ", ".join(numbers)
        first = first or numbers
    return ", ".join(first)


def _listed(words: str, found: re.Match[str]) -> tuple[list[str], bool, int]:
    """The numbers listed from the one found on, whether any of them is marked, and where the list ends."""
    numbers, marked, end = [found.group(1)], _marked(found), found.end()
    while (more := NEXT_NUMBER.match(words, end)) is not None and not is_amount(words, more.start(1), more.end()):
        numbers, marked, end = [*numbers, more.group(1)], marked or _marked(more), more.end()
    return numbers, marked, end


def _marked(found: re.Match[str]) -> bool:
    """Whether "INS" or "E" stands right before the number found."""
    return MARK.search(found.string, found.start(), found.start(1)) is not None


def _declared_in(ingredients: str) -> tuple[Additive, ...]:
    """The additives her own ingredient list fully declares in place, as labels do ("preservative INS 211"):
    each with its class and a name or number. They stand as her additives until she answers the additives
    question herself, so she is not asked again; anything less ("no added preservative") is left to it. One
    ingredient may declare several ("seasoning (preservative INS 211; acidity regulator INS 330)")."""
    found = (additive for entry in _entries(ingredients) if ADDITIVE_HINT.search(entry)
             for additive in _additives(entry))
    return tuple(additive for additive in found if additive.functional_class and (additive.name or additive.ins))


def _entries(text: str) -> list[str]:
    """Her ingredients, split at commas and semicolons outside brackets: "emulsifier (INS 322, 471)" is one."""
    entries, depth, start = [], 0, 0
    for at, char in enumerate(text):
        if char in "([":
            depth += 1
        elif char in ")]":
            depth = max(depth - 1, 0)
        elif char in ",;" and depth == 0:
            entries.append(text[start:at])
            start = at + 1
    entries.append(text[start:])
    return [entry.strip() for entry in entries if entry.strip()]


def _joined(additives: list[Additive]) -> tuple[Additive, ...]:
    """A name or number said before its class, as in "sodium benzoate as preservative", joins that class."""
    joined: list[Additive] = []
    for additive in additives:
        before = joined[-1] if joined else None
        if (before is not None and not before.functional_class and additive.functional_class
                and not (additive.name or additive.ins)):
            joined[-1] = replace(before, functional_class=additive.functional_class)
        else:
            joined.append(additive)
    return tuple(joined)


def _dates(case: Case, reading: LabelReading) -> LabelReading:
    packed = _date(case.fact("packing_date"))
    if packed is None:
        return reading
    days = case.fact("shelf_life_days")
    use_by = (f"Use by: {day_month_year(packed + timedelta(days=int(days)))}"
              if days and days.isdecimal() else reading.use_by_or_expiry)  # isdigit() lets "²" through
    return replace(reading, mfg_or_pack_date=f"Pkd: {day_month_year(packed)}", use_by_or_expiry=use_by)


def _simple_overrides(case: Case) -> dict[str, object]:
    fields: dict[str, object] = {}
    simple = {"food_name": "food_name_front", "veg_mark": "veg_mark", "net_quantity": "net_quantity",
              "consumer_care": "consumer_care", "batch": "batch", "storage": "storage",
              "allergen_line": "allergen_statement", "nutrition": "nutrition_text"}
    for fact_name, reading_field in simple.items():
        value = case.fact(fact_name)
        if value:
            fields[reading_field] = value
    if case.fact("allergen_line") == NO_ALLERGEN_LINE:
        fields["allergen_statement"] = ""
    return fields


def _structured_overrides(case: Case) -> dict[str, object]:
    fields: dict[str, object] = {}
    if case.fact("ingredients"):
        items = tuple(_entries(case.fact("ingredients") or ""))  # "Emulsifier (INS 322, 471)" stays one
        fields.update(ingredients=items, ingredients_text=", ".join(items))
    if case.fact("additives") is not None:
        fields["additives"] = _additives(case.fact("additives") or "")
    elif case.fact("ingredients") and not (case.reading and case.reading.additives):
        fields["additives"] = _declared_in(case.fact("ingredients") or "")
    if case.fact("maker_address"):
        fields.update(address_prefix=MANUFACTURED_BY, address_text=case.fact("maker_address"))
    if case.fact("fssai_number"):
        fields.update(fssai_number=re.sub(r"\D", "", case.fact("fssai_number") or ""), fssai_logo=True)
    if case.fact("mrp"):
        fields["mrp_text"] = f"MRP Rs {case.fact('mrp')} (incl. of all taxes)"
    if case.fact("nutrition"):
        fields["nutrients"] = tuple(p.split("=")[0].strip() for p in (case.fact("nutrition") or "").split(";") if p)
    return fields


def quantity_only(text: str) -> str:
    """Her net quantity without the heading her pack printed before it: "NET WEIGHT: 200 g" is "200 g". Her label
    prints "Net quantity: " itself, which said it twice (live run, 4 Dec)."""
    return QUANTITY_HEADING.sub("", text, count=1).strip() or text.strip()


def batch_only(text: str) -> str:
    """The batch number without the heading printed before it; all of it when nothing is left."""
    return BATCH_HEADING.sub("", text, count=1).strip() or text.strip()


def merge(case: Case) -> LabelReading:
    """The corrected label: the photo reading with every confirmed fact applied on top."""
    reading = case.reading or LabelReading()
    merged = replace(reading, **_simple_overrides(case), **_structured_overrides(case))
    languages = merged.languages if "English" in merged.languages else (*merged.languages, "English")
    tidy = replace(merged, languages=languages, unreadable=(), net_quantity=quantity_only(merged.net_quantity),
                   batch=batch_only(merged.batch))
    return _dates(case, tidy)


def product_of(case: Case) -> Product | None:
    category = case.fact("category")
    if not category:
        return None
    name = case.fact("food_name") or (case.reading.food_name_front if case.reading else "") or "Product"
    days = case.fact("shelf_life_days")
    return Product(name=name, category=category, shelf_life_days=int(days) if days and days.isdecimal() else None)


def contains_line(groups: frozenset[str]) -> str:
    return "Contains: " + ", ".join(ALLERGEN_LABEL_WORDS[g] for g in sorted(groups))


def _amount(text: str) -> str:
    """The first amount in the words, read whole: "" when it is printed in part, as "2,50" or "95.5.0" (CodeRabbit on
    #16), so she is asked instead of a smaller price being checked."""
    found = _WHOLE_NUMBER.search(plain(text))
    whole = AMOUNT.fullmatch(found.group()) if found else None
    return whole.group(1) if whole else ""


def mrp_of(case: Case) -> str:
    """Her MRP in rupees as digits: the one she gave, else the one her label prints; "" when there is none."""
    return case.fact("mrp") or _amount(merge(case).mrp_text)


def _month_year(case: Case) -> str:
    packed = _date(case.fact("packing_date")) or printed_date(merge(case).mfg_or_pack_date)  # as printed (BUG-06)
    return packed.strftime("%m/%Y") if packed else ""


def listing_facts(case: Case) -> dict[str, str]:
    """The facts an ONDC catalogue item needs, taken from the corrected label and her answers."""
    merged = merge(case)
    mrp = case.fact("mrp") or _amount(merged.mrp_text)
    additives = "; ".join(f"{a.functional_class} ({a.name or 'INS ' + a.ins})" for a in merged.additives)
    return {
        "category_id": ONDC_CATEGORY.get(case.fact("category") or "", "Grocery"),
        "name": f"{merged.food_name_front} {merged.net_quantity}".strip(),
        "common_name": merged.food_name_front,
        "net_quantity": merged.net_quantity,
        "mrp": mrp,
        "price": case.fact("selling_price") or mrp,
        "month_year_of_packing": _month_year(case),
        "maker_name_address": merged.address_text,
        "consumer_care": merged.consumer_care,
        "fssai_number": merged.fssai_number,
        "ingredients": ", ".join(merged.ingredients),
        "nutrition": merged.nutrition_text or NOT_APPLICABLE,
        "additives": additives or NOT_APPLICABLE,
        "batch": merged.batch,
        "veg_mark": merged.veg_mark,
        "radius": case.fact("radius") or "state",
    }

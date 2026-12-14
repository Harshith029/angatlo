"""Simple sanity checks on the numbers of a nutrition table (BUG-11).

These catch values that cannot be right, such as 120 g of protein in 100 g or more sugars than carbohydrate. They
do not prove a table is right: a table that passes still needs the lab report. A table copied as "|"-divided cells
has several columns (per 100 g, per serving), so its numbers are not read here: it is only checked for having
numbers at all. A table nobody can read cleanly is never called wrong; it simply gets no number checks.
"""
from __future__ import annotations

import re
from decimal import Decimal

PER_100 = re.compile(r"(?:\bper|/)\s*[(\[]?\s*100\s*(?:g|gm|gms|grams?|ml)\b", re.IGNORECASE)
_PAIR = re.compile(r"(?P<name>[a-z][a-z ,\-/()]*?)\s*[=:]?\s*(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>kcal|kj|mg|mcg|µg|g)?"
                   r"(?![a-z\d])")
_WORDS = re.compile(r"[a-z]+")
_PARTS = frozenset({"added", "from", "alcohol", "alcohols", "polyol", "polyols", "reducing", "unsaturated",
                    "monounsaturated", "polyunsaturated", "mono", "poly", "mufa", "pufa", "omega", "soluble", "free"})
_NAMES = (("saturated", {"saturated", "saturates"}), ("trans", {"trans"}),
          ("energy", {"energy", "calories", "calorie", "kcal", "kj"}), ("protein", {"protein", "proteins"}),
          ("carbohydrate", {"carbohydrate", "carbohydrates", "carb", "carbs"}), ("sugars", {"sugar", "sugars"}),
          ("fat", {"fat", "fats"}))
KJ_PER_KCAL = Decimal("4.184")
MAX_GRAMS_PER_100 = Decimal(100)
MAX_ENERGY_KCAL = Decimal(950)  # pure fat is about 900 kcal per 100 g
KCAL_PER_GRAM = (("protein", 4), ("carbohydrate", 4), ("fat", 9))
ENERGY_RATIO = (Decimal("0.5"), Decimal("1.6"))  # a wide band: fibre, polyols and rounding all move the sum
ENERGY_SLACK_KCAL = Decimal(30)  # below this much difference a small value is never called wrong
NUTRIENTS_IN_GRAMS = ("protein", "carbohydrate", "sugars", "fat", "saturated", "trans")


def has_values(text: str) -> bool:
    """Any number in the table besides its "per 100 g" heading."""
    return bool(re.search(r"\d", PER_100.sub(" ", text)))


def _kind(name: str) -> str:
    words = set(_WORDS.findall(name.lower()))
    if words & _PARTS and not words & {"saturated", "saturates", "trans"}:
        return ""
    return next((kind for kind, names in _NAMES if words & names), "")


def read_values(text: str) -> dict[str, Decimal]:
    """The first value of each nutrient the text names, in g (energy in kcal). Empty for a copied "|" table."""
    if "|" in text:
        return {}
    values: dict[str, Decimal] = {}
    for found in _PAIR.finditer(PER_100.sub(" ", text).lower()):
        kind = _kind(found["name"])
        if not kind or kind in values:
            continue
        amount, unit = Decimal(found["value"]), found["unit"] or ""
        if kind == "energy":
            in_kj = unit == "kj" or (not unit and "kj" in _WORDS.findall(found["name"].lower()))
            values[kind] = amount / KJ_PER_KCAL if in_kj else amount
        elif unit in ("", "g"):  # a nutrient in mg or mcg is a different part of the table
            values[kind] = amount
    return values


def nutrition_problems(text: str) -> list[str]:
    """Plain sentences for values that cannot be right; empty when none is found (which proves nothing)."""
    values = read_values(text)
    problems = [f"{name.capitalize()} is more than 100 g in 100 g." for name in NUTRIENTS_IN_GRAMS
                if values.get(name, 0) > MAX_GRAMS_PER_100]
    major = [values[n] for n in ("protein", "carbohydrate", "fat") if n in values]
    if sum(major) > MAX_GRAMS_PER_100:
        problems.append("Protein, carbohydrate and fat together are more than 100 g in 100 g.")
    if values.get("sugars", 0) > values.get("carbohydrate", MAX_GRAMS_PER_100):
        problems.append("Sugars are more than carbohydrate.")
    parts = values.get("saturated", Decimal(0)) + values.get("trans", Decimal(0))
    if "fat" in values and parts > values["fat"]:
        problems.append("Saturated plus trans fat is more than total fat.")
    problems.extend(_energy_problems(values))
    return problems


def _energy_problems(values: dict[str, Decimal]) -> list[str]:
    energy = values.get("energy")
    if energy is None:
        return []
    if energy > MAX_ENERGY_KCAL:
        return ["Energy is over 950 kcal in 100 g, more than any food has."]
    if not all(name in values for name, _ in KCAL_PER_GRAM):
        return []
    worked = sum(values[name] * factor for name, factor in KCAL_PER_GRAM)
    low, high = ENERGY_RATIO[0] * worked, ENERGY_RATIO[1] * worked
    if (energy < low or energy > high) and abs(energy - worked) > ENERGY_SLACK_KCAL:
        return [f"Energy ({energy.quantize(Decimal(1))} kcal) does not fit the protein, carbohydrate and fat "
                f"({worked.quantize(Decimal(1))} kcal)."]
    return []

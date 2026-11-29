"""FSSAI's eight allergen groups (Reg 5(14)) and how to spot them in an ingredient list.

Mustard and sesame are not on FSSAI's list, so they are never flagged. Oils made
from peanuts, tree nuts or soy are exempt. Sulphite counts only at 10 mg/kg or
more, so finding it means the amount must be checked.
"""
import re
from collections.abc import Iterable
from types import MappingProxyType

GLUTEN = "cereals containing gluten"
NUTS = "peanuts and tree nuts"
SOY = "soybeans"
SULPHITE = "sulphite"

ALLERGEN_WORDS = MappingProxyType({
    GLUTEN: ("wheat", "atta", "maida", "sooji", "suji", "rava", "semolina", "barley", "rye",
             "oat", "oats", "spelt", "gluten"),
    "crustaceans": ("prawn", "prawns", "shrimp", "shrimps", "crab", "crabs", "lobster", "crayfish"),
    "milk": ("milk", "ghee", "butter", "curd", "yogurt", "yoghurt", "paneer", "khoa", "khoya",
             "cream", "whey", "cheese", "casein", "lactose"),
    "egg": ("egg", "eggs"),
    "fish": ("fish", "anchovy", "anchovies", "sardine", "sardines", "mackerel", "tuna", "salmon"),
    NUTS: ("peanut", "peanuts", "groundnut", "groundnuts", "almond", "almonds", "badam", "cashew",
           "cashews", "kaju", "walnut", "walnuts", "akhrot", "pistachio", "pistachios", "pista",
           "hazelnut", "hazelnuts", "pecan", "pecans", "macadamia"),
    SOY: ("soy", "soya", "soybean", "soybeans", "soyabean", "soyabeans"),
    SULPHITE: ("sulphite", "sulfite", "sulphites", "sulfites", "sulphur dioxide", "sulfur dioxide",
               "metabisulphite", "metabisulfite"),
})

# Phrases that contain an allergen word but are not that allergen.
NOT_ALLERGENS = ("coconut milk", "cocoa butter", "egg plant", "eggplant")
# Oils made from these groups are exempt; butter oil (ghee) stays flagged as milk.
OIL_EXEMPT_GROUPS = frozenset({NUTS, SOY})
# INS / E numbers 220 to 228 are sulphites.
SULPHITE_CODE = re.compile(r"\b(?:ins|e)\s*-?\s*(22[0-8])\b")
CONTAINS = re.compile(r"\bcontains\b")

_PATTERNS = MappingProxyType({
    group: tuple(re.compile(rf"\b{re.escape(word)}\b") for word in words)
    for group, words in ALLERGEN_WORDS.items()
})


def _groups_in(text: str) -> frozenset[str]:
    lowered = text.lower()
    for phrase in NOT_ALLERGENS:
        lowered = lowered.replace(phrase, " ")
    found = {group for group, patterns in _PATTERNS.items() if any(p.search(lowered) for p in patterns)}
    if SULPHITE_CODE.search(lowered):
        found.add(SULPHITE)
    return frozenset(found)


def detect_allergen_groups(ingredients: Iterable[str]) -> frozenset[str]:
    """Return the FSSAI allergen groups present in an ingredient list."""
    found: set[str] = set()
    for ingredient in ingredients:
        groups = _groups_in(ingredient)
        if re.search(r"\boil\b", ingredient.lower()):
            groups = groups - OIL_EXEMPT_GROUPS
        found |= groups
    return frozenset(found)


def declared_groups(statement: str) -> frozenset[str]:
    """Return the allergen groups a 'Contains: ...' statement declares."""
    lowered = statement.lower()
    match = CONTAINS.search(lowered)
    if not match:
        return frozenset()
    return _groups_in(lowered[match.end():])

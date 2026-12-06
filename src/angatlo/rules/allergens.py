"""FSSAI's eight allergen groups (Reg 5(14)) and how to spot them in an ingredient list.

Mustard and sesame are not on FSSAI's list, so they are never flagged. Oils made
from peanuts, tree nuts or soy are exempt, but only the oil: "groundnut oil" is
exempt, while "peanuts (roasted in palm oil)" still contains peanuts. Brackets
after a plain oil can say what it is made from, as in "vegetable oil (soyabean,
palmolein)"; after any other oil they list what it holds, so "chilli oil
(groundnut, garlic)" contains peanuts. Sulphite counts only at 10 mg/kg or more,
so finding it means the amount must be checked.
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
             "oat", "oats", "spelt", "gluten", "dalia", "daliya", "vermicelli", "semiya"),
    "crustaceans": ("prawn", "prawns", "shrimp", "shrimps", "crab", "crabs", "lobster", "crayfish"),
    "milk": ("milk", "ghee", "butter", "curd", "yogurt", "yoghurt", "paneer", "khoa", "khoya",
             "cream", "whey", "cheese", "casein", "lactose", "buttermilk", "dahi", "malai", "mawa", "mava",
             "chhena", "chenna", "lassi", "chaas", "chhaas", "caseinate", "caseinates", "dairy", "smp"),
    "egg": ("egg", "eggs", "mayonnaise"),
    "fish": ("fish", "anchovy", "anchovies", "sardine", "sardines", "mackerel", "tuna", "salmon"),
    NUTS: ("peanut", "peanuts", "groundnut", "groundnuts", "almond", "almonds", "badam", "cashew",
           "cashews", "kaju", "walnut", "walnuts", "akhrot", "pistachio", "pistachios", "pista",
           "hazelnut", "hazelnuts", "pecan", "pecans", "macadamia", "nut", "nuts", "chestnut", "chestnuts",
           "dry fruit", "dry fruits", "chilgoza", "chironji"),
    SOY: ("soy", "soya", "soybean", "soybeans", "soyabean", "soyabeans"),
    SULPHITE: ("sulphite", "sulfite", "sulphites", "sulfites", "sulphur dioxide", "sulfur dioxide",
               "metabisulphite", "metabisulfite"),
})

# Phrases that contain an allergen word but are not that allergen.
NOT_ALLERGENS = ("coconut milk", "coconut cream", "cocoa butter", "cream of tartar", "egg plant", "eggplant",
                 "eggless mayonnaise", "veg mayonnaise", "vegetarian mayonnaise", "vegan mayonnaise", "betel nut",
                 "areca nut", "fox nut", "water chestnut", "rice vermicelli", "non-dairy", "non dairy")
# An oil made from peanuts, tree nuts or soy is exempt, and only the oil, so these are the singular names an oil
# takes them by: "groundnut oil", "soya bean oil". The food never is: "peanuts and groundnut oil" contains peanuts.
EXEMPT_OIL_SOURCES = ("peanut", "groundnut", "ground nut", "almond", "badam", "cashew", "kaju", "walnut", "akhrot",
                      "pistachio", "pista", "hazelnut", "pecan", "macadamia", "chestnut", "chironji", "chilgoza", "nut",
                      "soy", "soya", "soybean", "soyabean")
# Other oils, which can share a name with one of those: "palmolein & soyabean oil".
OTHER_OIL_SOURCES = ("palm", "palmolein", "palm olein", "palm kernel", "sunflower", "mustard", "rice bran",
                     "coconut", "cottonseed", "cotton seed", "sesame", "til", "gingelly", "olive", "corn", "maize",
                     "rapeseed", "canola", "safflower", "vegetable")
# The words a plain oil goes by, before brackets that say what it is made from: "edible vegetable oil (soyabean,
# palmolein)", "refined oil (groundnut)", "wood-pressed oil (groundnut)". After any other word the brackets list what
# that ingredient holds: the groundnut in "chilli oil (groundnut, sesame)" is pieces of it.
PLAIN_OIL_WORDS = ("edible", "refined", "cooking", "blended", "vegetable", "pressed", "filtered")
# INS / E numbers 220 to 228 are sulphites.
SULPHITE_CODE = re.compile(r"\b(?:ins|e)\s*-?\s*(22[0-8])\b")
CONTAINS = re.compile(r"\bcontains\b")

_PATTERNS = MappingProxyType({
    group: tuple(re.compile(rf"\b{re.escape(word)}\b") for word in words)
    for group, words in ALLERGEN_WORDS.items()
})


def _any_of(words: Iterable[str]) -> str:
    return "|".join(re.escape(word) for word in sorted(words, key=len, reverse=True))


# One name an oil is made from, read one way only (an atomic group): "soybean" could also be read as "soy" then "bean",
# so a long list of such names with no "oil" after it took 2^n tries to give up on (CodeRabbit on #9).
_SOURCE = rf"(?>(?:{_any_of(EXEMPT_OIL_SOURCES + OTHER_OIL_SOURCES)})(?:[\s-]*(?:bean|nut|seed|kernel))?)"
# "groundnut oil", "cold-pressed groundnut-oil", "palmolein & soyabean oils": the oil and the names it is made from.
OIL_NAMED = re.compile(rf"\b{_SOURCE}(?:\s*(?:&|/|\band\b)\s*{_SOURCE})*+[\s-]*oils?\b")
# "vegetable oil (soyabean, palmolein)": an oil, the word just before it, and the brackets just after it.
OIL_MADE_FROM = re.compile(r"(?:\b([a-z]+)[\s-]*)?\boils?\s*\(([^()]*)\)")
_ONE_SOURCE = re.compile(rf"{_SOURCE}(?:[\s-]*oils?)?")  # "soyabean", "palmolein oil"
_LIST_BREAK = re.compile(r"[,;&/+]|\band\b")


def _groups_in(text: str) -> frozenset[str]:
    lowered = text.lower()
    for phrase in NOT_ALLERGENS:
        lowered = lowered.replace(phrase, " ")
    found = {group for group, patterns in _PATTERNS.items() if any(p.search(lowered) for p in patterns)}
    if SULPHITE_CODE.search(lowered):
        found.add(SULPHITE)
    return frozenset(found)


def _plain_oil(found: re.Match[str]) -> str:
    """A plain oil without the brackets that say what it is made from: "vegetable oil (soyabean, palmolein)" is
    "vegetable oil". Any other brackets stay, as in "chilli oil (peanut pieces, garlic)"."""
    word, names = found.group(1), [name.strip() for name in _LIST_BREAK.split(found.group(2)) if name.strip()]
    if (word is None or word in PLAIN_OIL_WORDS) and names and all(_ONE_SOURCE.fullmatch(name) for name in names):
        return f"{word or ''} oil"
    return found.group(0)


def _without_exempt_oils(ingredient: str) -> str:
    """The ingredient with its oils made from peanuts, tree nuts or soy taken out, and nothing else."""
    return OIL_NAMED.sub(" ", OIL_MADE_FROM.sub(_plain_oil, ingredient.lower()))


def detect_allergen_groups(ingredients: Iterable[str]) -> frozenset[str]:
    """Return the FSSAI allergen groups present in an ingredient list."""
    found: set[str] = set()
    for ingredient in ingredients:
        found |= _groups_in(_without_exempt_oils(ingredient))
    return frozenset(found)


def declared_groups(statement: str) -> frozenset[str]:
    """Return the allergen groups a 'Contains: ...' statement declares."""
    lowered = statement.lower()
    match = CONTAINS.search(lowered)
    if not match:
        return frozenset()
    return _groups_in(lowered[match.end():])

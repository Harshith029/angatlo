"""FSSAI's eight allergen groups (Reg 5(14)) and how to spot them in an ingredient list.

Mustard and sesame are not on FSSAI's list, so they are never flagged. Oils made
from peanuts, tree nuts or soy are exempt, but only the oil: "groundnut oil" is
exempt, while "peanuts (roasted in palm oil)" still contains peanuts. Brackets
after a plain oil can say what it is made from, as in "vegetable oil (soyabean,
palmolein)"; after any other oil they list what it holds, so "chilli oil
(groundnut, garlic)" contains peanuts. Sulphite counts only at 10 mg/kg or more,
so finding it means the amount must be checked.

Words in the scripts of Angatlo's languages (INDIC_WORDS) were written without a native speaker's review. Nothing
here proves that a food is free of an allergen: a word that is not in these lists is simply not found, so a person
still checks the allergen line (BUG-10).
"""
import re
import unicodedata
from collections.abc import Iterable
from types import MappingProxyType

from angatlo.rules.plain_numbers import INDIAN_LETTERS

GLUTEN = "cereals containing gluten"
NUTS = "peanuts and tree nuts"
SOY = "soybeans"
SULPHITE = "sulphite"

ALLERGEN_WORDS = MappingProxyType({
    GLUTEN: ("wheat", "atta", "maida", "sooji", "suji", "rava", "semolina", "barley", "rye",
             "oat", "oats", "spelt", "gluten", "dalia", "daliya", "vermicelli", "semiya"),
    "crustaceans": ("prawn", "prawns", "shrimp", "shrimps", "crab", "crabs", "lobster", "crayfish", "crustacean",
                    "crustaceans", "shellfish"),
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


# Everyday words in the scripts of Angatlo's 11 languages (Hindi and Marathi share Devanagari). Written without a native
# speaker's review: a word may be missing or an ending unusual, so a missing match never proves a food is free of an
# allergen (BUG-10), and a word is matched at its start with anything after it, so "ending" forms are found too.
# A name that could be read wider than its allergen (a nut word for any nut, "milk" for any white juice) errs
# towards flagging. The food itself is flagged even when only its oil is meant: Indian-script oil names are not read.
INDIC_WORDS = MappingProxyType({
    GLUTEN: ("गेहूं", "गेहूँ", "गहू", "मैदा", "आटा", "सूजी", "रवा", "जौ", "जव", "ओट्स", "जई", "ग्लूटेन", "दलिया", "सेवई",
             "গম", "ময়দা", "আটা", "সুজি", "যব", "ওটস", "গ্লুটেন", "সেমাই",
             "ਕਣਕ", "ਮੈਦਾ", "ਆਟਾ", "ਸੂਜੀ", "ਜੌਂ", "ਓਟਸ", "ਗਲੂਟਨ",
             "ઘઉં", "મેંદો", "સોજી", "રવો", "જવ", "ઓટ્સ", "ગ્લુટેન",
             "ଗହମ", "ମୟଦା", "ଆଟା", "ସୁଜି", "ଯବ", "ଓଟ୍ସ",
             "கோதுமை", "மைதா", "ரவை", "சேமியா", "பார்லி", "ஓட்ஸ்", "குளூட்டன்", "ஆட்டா",
             "గోధుమ", "మైదా", "ఆటా", "సూజీ", "రవ్వ", "బార్లీ", "ఓట్స్", "గ్లూటెన్", "సేమియా",
             "ಗೋಧಿ", "ಮೈದಾ", "ಆಟಾ", "ರವೆ", "ಸೂಜಿ", "ಬಾರ್ಲಿ", "ಓಟ್ಸ್", "ಗ್ಲುಟೆನ್", "ಶ್ಯಾವಿಗೆ",
             "ഗോതമ്പ്", "ഗോതമ്പു", "മൈദ", "ആട്ട", "റവ", "ബാർലി", "ഓട്സ്", "ഗ്ലൂട്ടൻ", "സേമിയ"),
    "crustaceans": ("झींगा", "झिंगा", "केकड़ा", "खेकडा", "कोळंबी", "लॉबस्टर",
                    "চিংড়ি", "কাঁকড়া", "গলদা", "ਝੀਂਗਾ", "ਕੇਕੜਾ", "ઝીંગા", "કરચલો", "ଚିଂଡ଼ି", "କଙ୍କଡ଼ା",
                    "இறால்", "நண்டு", "రొయ్య", "పీత", "ఎండ్రకాయ", "ಸೀಗಡಿ", "ಏಡಿ", "ചെമ്മീൻ", "ഞണ്ട്"),
    "milk": ("दूध", "दुग्ध", "घी", "तूप", "मक्खन", "लोणी", "दही", "ताक", "पनीर", "मलाई", "क्रीम", "खोया", "मावा", "छाछ",
             "लस्सी", "चीज", "छेना", "व्हे",
             "দুধ", "ঘি", "মাখন", "দই", "পনির", "ক্রিম", "ক্ষীর", "ছানা", "খোয়া", "ঘোল", "চিজ",
             "ਦੁੱਧ", "ਘਿਓ", "ਮੱਖਣ", "ਦਹੀਂ", "ਪਨੀਰ", "ਕਰੀਮ", "ਖੋਆ", "ਲੱਸੀ", "ਮਲਾਈ", "ਚੀਜ਼",
             "દૂધ", "ઘી", "માખણ", "દહીં", "પનીર", "ક્રીમ", "માવો", "છાશ", "મલાઈ", "ચીઝ",
             "ଦୁଧ", "ଘିଅ", "ଲହୁଣୀ", "ଦହି", "ଛେନା", "ପନୀର", "କ୍ରିମ୍", "ଖୁଆ",
             "பால்", "நெய்", "வெண்ணெய்", "தயிர்", "பனீர்", "க்ரீம்", "கிரீம்", "மோர்", "சீஸ்", "கோவா",
             "పాలు", "పాలపొడి", "పాల పొడి", "నెయ్యి", "వెన్న", "పెరుగు", "పన్నీర్", "క్రీమ్", "మజ్జిగ", "చీజ్", "కోవా",
             "ಹಾಲು", "ತುಪ್ಪ", "ಬೆಣ್ಣೆ", "ಮೊಸರು", "ಪನೀರ್", "ಕ್ರೀಮ್", "ಮಜ್ಜಿಗೆ", "ಚೀಸ್", "ಖೋವಾ",
             "പാൽ", "നെയ്യ്", "നെയ്യ", "വെണ്ണ", "തൈര്", "പനീർ", "ക്രീം", "മോര്", "ചീസ്", "ഖോവ"),
    "egg": ("अंडा", "अंडे", "अंडी", "अण्डा", "ডিম", "ਆਂਡਾ", "ਅੰਡਾ", "ਆਂਡੇ", "ਅੰਡੇ", "ઈંડ", "ઇંડ", "ଅଣ୍ଡା", "முட்டை",
            "గుడ్డు", "గుడ్లు", "ಮೊಟ್ಟೆ", "മുട്ട"),
    "fish": ("मछली", "मच्छी", "मासे", "मासा", "মাছ", "ਮੱਛੀ", "માછલી", "ମାଛ", "மீன்", "చేప", "ಮೀನು", "മീൻ", "മത്സ്യം"),
    NUTS: ("मूंगफली", "मूँगफली", "शेंगदाणे", "बादाम", "काजू", "अखरोट", "पिस्ता", "मेवे", "চিনাবাদাম", "বাদাম", "কাজু",
           "আখরোট", "পেস্তা", "ਮੂੰਗਫਲੀ", "ਬਦਾਮ", "ਕਾਜੂ", "ਅਖਰੋਟ", "ਪਿਸਤਾ", "મગફળી", "બદામ", "કાજુ", "અખરોટ", "પિસ્તા",
           "ଚିନାବାଦାମ", "ବାଦାମ", "କାଜୁ", "ଆଖରୋଟ", "வேர்க்கடலை", "நிலக்கடலை", "பாதாம்", "முந்திரி", "அக்ரூட்", "பிஸ்தா",
           "వేరుశెనగ", "వేరుశనగ", "పల్లీ", "బాదం", "జీడిపప్పు", "వాల్నట్", "అక్రోట్", "పిస్తా",
           "ಕಡಲೆಕಾಯಿ", "ನೆಲಗಡಲೆ", "ಬಾದಾಮಿ", "ಗೋಡಂಬಿ", "ವಾಲ್ನಟ್", "ಪಿಸ್ತಾ",
           "നിലക്കടല", "കപ്പലണ്ടി", "ബദാം", "കശുവണ്ടി", "വാൾനട്ട്", "പിസ്ത"),
    SOY: ("सोया", "সয়া", "ਸੋਇਆ", "ਸੋਯਾ", "સોયા", "ସୋୟା", "சோயா", "సోయా", "ಸೋಯಾ", "സോയ"),
})
# Phrases that contain an allergen word but are not that allergen.
NOT_ALLERGENS = ("coconut milk", "coconut cream", "cocoa butter", "shea butter", "cream of tartar", "egg plant",
                 "eggplant", "eggless mayonnaise", "veg mayonnaise", "vegetarian mayonnaise", "vegan mayonnaise",
                 "betel nut", "areca nut", "fox nut", "water chestnut", "rice vermicelli", "non-dairy", "non dairy",
                 "नारियल का दूध", "नारियल दूध", "दूधी", "चावल का आटा", "चावल आटा", "बेसन", "रागी का आटा", "बाजरे का आटा",
                 "ज्वार का आटा", "मक्के का आटा", "चने का आटा", "सिंघाड़े का आटा", "कुट्टू का आटा", "राजगिरा आटा",
                 "घीया", "जवस", "కొబ్బరి పాలు", "కొబ్బరిపాలు", "ತೆಂಗಿನ ಹಾಲು", "ತೆಂಗಿನಹಾಲು", "தேங்காய் பால்",
                 "தேங்காய்ப் பால்", "தேங்காய்ப்பால்", "തേങ്ങാപ്പാൽ", "തേങ്ങാ പാൽ", "തേങ്ങാപാൽ")
# A nut butter is the nut, not milk: the whole word "butter" is taken out and the nut is kept. "Peanut buttermilk" is
# peanuts and buttermilk, so it stays as it is.
NUT_BUTTER = re.compile(r"(almond|cashew|nut) butter\b")  # "peanut", "walnut" and "hazelnut" end in "nut"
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
SULPHITE_CODE = re.compile(r"\b(?:ins|e)\s*+(?:-\s*+)?22[0-8]\b")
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
# "groundnut oil", "cold-pressed groundnut-oil", "palmolein & soyabean oils": the oil and the names it is made from. Such
# names with no "oil" after them are found too, and stay: a long list of them is then read once, not from each name on.
OIL_NAMED = re.compile(rf"\b{_SOURCE}(?:\s*(?:&|/|\band\b)\s*{_SOURCE})*+(?P<oil>[\s-]*oils?\b)?")
# "vegetable oil (soyabean, palmolein)": an oil, the word just before it, and the brackets just after it.
OIL_MADE_FROM = re.compile(r"(?:\b([a-z]+)[\s-]*)?\boils?\s*\(([^()]*)\)")
_ONE_SOURCE = re.compile(rf"{_SOURCE}(?:[\s-]*oils?)?")  # "soyabean", "palmolein oil"
_LIST_BREAK = re.compile(r"[,;&/+]|\band\b")


# An Indian-script word counts from its start, with anything after it (endings, joined words), but never from the
# middle of another word: no letter or vowel sign of these scripts may come just before it. A danda may ("नमक।दूध").
_INDIC_START = f"(?<![{INDIAN_LETTERS}])"
_INDIC_PATTERNS = MappingProxyType({
    group: re.compile(_INDIC_START + "(?:" + _any_of(words) + ")") for group, words in INDIC_WORDS.items()})


def _groups_in(text: str) -> frozenset[str]:
    lowered = unicodedata.normalize("NFC", text).lower()
    lowered = NUT_BUTTER.sub(r"\1", lowered)
    for phrase in NOT_ALLERGENS:
        lowered = lowered.replace(phrase, " ")
    found = {group for group, patterns in _PATTERNS.items() if any(p.search(lowered) for p in patterns)}
    found |= {group for group, pattern in _INDIC_PATTERNS.items() if pattern.search(lowered)}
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
    return OIL_NAMED.sub(lambda found: " " if found["oil"] else found.group(),
                         OIL_MADE_FROM.sub(_plain_oil, ingredient.lower()))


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

"""Reads her answers with plain rules first: digits in any Indian script, lakh and crore, day-first
dates, and yes or no in Telugu, Hindi, Kannada and English. An LLM is needed only when these fail.

These answers end up as claims on a food label, so the parser prefers "not understood" (she is
asked again) over a guess: a negated keyword never counts, and a sentence with both a yes and a
no word is ambiguous.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from types import MappingProxyType

from angatlo.agent.events import Intent
from angatlo.agent.questions import NO_FSSAI, Kind, Question
from angatlo.rules.plain_numbers import plain
from angatlo.rules.quantity import UnclearQuantity, parse_quantity

# Zero of Devanagari, Bengali, Gurmukhi, Gujarati, Odia, Tamil, Telugu, Kannada and Malayalam digits.
_ZEROS = (0x0966, 0x09E6, 0x0A66, 0x0AE6, 0x0B66, 0x0BE6, 0x0C66, 0x0CE6, 0x0D66)
INDIC_DIGITS = str.maketrans({chr(zero + n): str(n) for zero in _ZEROS for n in range(10)})
PUNCTUATION = str.maketrans({"’": "'", "‘": "'", "।": " ", "॥": " "})

YES_WORDS = frozenset({"yes", "yeah", "yep", "ok", "okay", "haan", "han", "ha", "ji", "avunu", "aunu", "sare",
                       "sari", "houdu", "correct", "right", "అవును", "సరే", "हाँ", "हां", "जी", "ಹೌದು"})
NO_WORDS = frozenset({"no", "nope", "nahi", "nahin", "na", "ledu", "kadu", "vaddu", "illa", "beda",
                      "లేదు", "వద్దు", "కాదు", "नहीं", "ना", "ಇಲ್ಲ"})
NEGATIONS = NO_WORDS | {"not", "never", "dont", "don't", "doesnt", "doesn't", "isnt", "isn't"}
NEGATION_WINDOW = 2  # a negation this many words before a keyword cancels it ("no lab report")
# Telugu and Hindi put the no after the noun ("lab report ledu"), and "pending" means she does not have it yet.
AFTER_NEGATIONS = frozenset({"ledu", "nahi", "nahin", "illa", "kadu", "not", "pending", "లేదు", "కాదు", "नहीं", "ಇಲ್ಲ"})
CONTRADICTING_YES_WORDS = YES_WORDS - {"ji"}  # a yes before a no ("yes no") says both; "nahi ji" is a no
MAX_YES_NO_WORDS = 3  # a longer answer to a text question is the answer itself, not a yes or no
# Her reply to "Is that correct?" is a plain yes or no only when each of its words is one of these, as in "Yes,
# that is correct." A reply with more in it, such as a corrected number, is read as her answer instead.
CONFIRM_WORDS = YES_WORDS | {"sahi", "theek", "thik", "fine", "exactly", "sure", "true", "ಸರಿ", "सही", "ठीक"}
# A no that says all is well is a yes to "Is that right?": "ok no problem", "yes, no changes", "koi problem nahi".
# "No changes" counts only at the end of her words ("no changes please" may ask for them), and "no change" never
# does: it may be "no, change it".
ALL_WELL = re.compile(r"\bno\s+(?:problems?|issues?)\b|\bno\s+changes(?:\s+needed)?(?=\s*(?:[.!,;]|$))"
                      r"|\b(?:koi\s+)?(?:problem|dikkat)\s+(?:nahi|nahin|ledu)\b")
WRONG_WORDS = frozenset({"wrong", "incorrect", "galat", "tappu", "गलत", "ತಪ್ಪು", "తప్పు"})
FILLER_WORDS = frozenset({"that", "that's", "thats", "this", "it", "it's", "its", "is", "all", "the", "very", "good",
                          "absolutely", "bilkul", "number", "date", "price", "name", "address", "same", "thank",
                          "thanks", "you", "please", "sir", "madam", "ma'am", "andi", "hai", "है", "ಇದೆ", "అండి"})
READBACK_WORDS = CONFIRM_WORDS | WRONG_WORDS | NEGATIONS | FILLER_WORDS
CORRECT_OBJECTS = frozenset({"it", "this", "that", "the", "all", "please"})  # "correct it" asks for a change
FIELD_WORDS = frozenset({"number", "date", "price", "name", "address"})  # "correct address": a yes or a change?
TOKEN_PUNCTUATION = ".,!?;:'\"()"  # taken off each word's ends
WORD_BREAKS = tuple(".,!?;:")  # these keep two words apart: "not wrong" goes together, "no, wrong" does not

DELETE_WORDS = ("delete", "erase", "mitao", "mita do", "hatao", "తొలగించు", "తొలగించండి", "हटाओ", "मिटाओ", "ಅಳಿಸಿ")
HUMAN_WORDS = ("helper", "human", "real person", "madad", "sahayam", "సహాయం", "मदद", "ಸಹಾಯ")
# A request for the guide or a command opens a short message ("help", "help me please", "/start"). Anywhere
# else "help" is part of her answer: many home food makers sell as a "Self Help Group".
HELP_WORDS = frozenset({"help", "/help"})
HELP_POLITE = frozenset({"me", "please", "pls", "plz"})  # "help me please" asks for the guide; "Help Foods" is a name
START_COMMAND = "/start"
NEW_CHAT_COMMAND = "/new"  # from the chat page only, after it has asked her (engine.py)
MAX_COMMAND_WORDS = 3
TODAY_WORDS = ("today", "aaj", "ivvala", "eeroju", "ఈరోజు", "ఇవాళ", "आज", "ಇಂದು")
YESTERDAY_WORDS = ("yesterday", "ninna", "నిన్న", "ನಿನ್ನೆ")
MAX_PAST_DAYS = 730  # a packing date older than two years is a mishearing
# She has not packed the batch yet, so a date she names is not its packing date. "Will" or a no alone says nothing of
# the kind: "packed 2/12/2026, will send photo".
NOT_PACKED = re.compile(r"\bnot\s+(?:packed|yet)\b|\bplan(?:s|ned|ning)?\b")
MAX_FUTURE_DAYS = 0  # a batch not packed yet is a plan, not a batch (BUG-07)

MULTIPLIERS = MappingProxyType({"lakh": 100_000, "lakhs": 100_000, "laakh": 100_000, "laakhs": 100_000,
                                "lac": 100_000, "lacs": 100_000, "crore": 10_000_000,
                                "crores": 10_000_000, "thousand": 1_000, "hazar": 1_000, "hazaar": 1_000, "k": 1_000})
AMOUNT = re.compile(r"(\d+(?:\.\d+)?)\s*(laa?khs?|lacs?|crores?|thousand|hazaa?r|k\b)?")
SPOKEN_JOIN = re.compile(r"[\s,]*(?:and\s+)?")
RANGE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:-|to|or)\s*(\d+(?:\.\d+)?)")
DMY = re.compile(r"\b(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4}|\d{2})\b")
YMD = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
SHELF_LIFE_FIELD = "shelf_life_days"
NEGATIVE_NUMBER = re.compile(r"(?:^|[^\d\s.])\s*-\s*\d")  # "-5 days", "life: -5"; after a number it is a range: "3 - 4"
ONLY_NUMBERS = re.compile(r"\d+(?:\s*(?:-|to|or)\s*\d+)?")  # her whole reply is a number or a range: "120", "90 to 120"
GUESS_WORDS = frozenset({"about", "around", "approx", "approximately", "roughly", "nearly", "almost", "lagbhag", "maybe",
                         "probably"})
# A week, a month and a year in English, Hindi, Telugu (also in English letters) and Kannada, and a day in each language
# she can choose, in its own letters and in English ones. A number with any other word is asked again: "6 manthu" may
# be months.
DAYS_PER_UNIT = MappingProxyType({
    365: ("year", "years", "yr", "yrs", "saal", "samvatsaram", "samvatsaralu", "साल", "సంవత్సరం", "సంవత్సరాలు",
          "ವರ್ಷ"),
    30: ("month", "months", "mahina", "mahine", "nela", "nelalu", "महीना", "महीने", "నెల", "నెలలు", "ತಿಂಗಳು"),
    7: ("week", "weeks", "hafta", "hafte", "vaaram", "vaaralu", "varam", "varalu", "हफ्ता", "हफ्ते", "వారం", "వారాలు",
        "ವಾರ"),
    1: ("day", "days", "din", "dino", "dinon", "roju", "rojulu", "rojula", "dina", "dinagalu", "naal", "naatkal",
        "natkal", "divasam", "divasangal", "divas", "diwas", "दिन", "दिनों", "दिवस", "రోజు", "రోజులు", "రోజుల", "ದಿನ",
        "ದಿನಗಳು", "நாள்", "நாட்கள்", "ദിവസം", "ദിവസങ്ങൾ", "দিন", "દિવસ", "ଦିନ", "ਦਿਨ"),
})
MAX_SHELF_DAYS = 3650  # ten years is a mishearing for food from a home kitchen
NUMBER = re.compile(r"\d+(?:\.\d+)?")
GLUED_UNIT = re.compile(r"(\d)(?=[^\d\s.,])")  # "12months" is read as "12 months"
FSSAI_DIGITS = 14
# "no" is also short for "number" ("my FSSAI no is on the pack"), and "na" is Telugu for "my".
NO_OR_ANOTHER_WORD = frozenset({"no", "na", "ना"})
NO_FSSAI_PHRASES = ("don't have", "dont have", "do not have", "not have", "not yet", "no licence", "no license")
INDIA_CODE = "91"
MOBILE_FIRST_DIGITS = "6789"
MIN_TEXT = 2
# Her words are kept as they are, not read as "none", when they name something after it: "no preservatives, only salt".
EXCEPTION_QUESTIONS = frozenset({"q_additives"})
EXCEPTION_WORDS = frozenset({"only", "but", "except", "besides", "apart", "just"})
CODE_QUESTIONS = frozenset({"q_batch"})  # a batch code with a digit in it ("NEW-91") is never the word "new"

# Words that pick a choice, checked in order, so "not tested" wins over "lab" and "non veg" over "veg".
CHOICE_WORDS = MappingProxyType({
    "q_category": (("spice_mix", ("masala", "spice", "powder", "podi", "karam")),
                   ("pickle", ("pickle", "pachadi", "achar", "avakaya", "uragaya")),
                   ("snack", ("snack", "namkeen", "murukku", "chips", "mixture", "chakli"))),
    "q_veg": (("non-veg", ("non veg", "non-veg", "nonveg", "egg", "eggs", "meat", "chicken", "fish", "mutton")),
              ("veg", ("veg", "vegetarian", "shakahari", "no egg", "no meat", "no fish"))),
    "q_shelf_basis": (("none", ("not tested", "never tested", "no test", "not checked", "not yet", "pending")),
                      ("lab", ("lab", "report")), ("own_trial", ("own", "myself", "trial", "home test"))),
    "q_nutrition": (("not_yet", ("not yet", "don't have", "dont have", "do not have", "no report")),
                    ("have", ("have",))),
    "q_batch": (("new", ("new", "naya", "kotha", "కొత్త", "नया")),),
    "q_additives": (("none", ("none", "nothing", "no additive", "no preservative")),),
})
YES_VALUE = MappingProxyType({"q_veg": "veg", "q_nutrition": "have", "q_storage": "yes", "q_allergens": "yes",
                              "q_other_states": "yes", "q_gst_registered": "yes"})
NO_VALUE = MappingProxyType({"q_veg": "non-veg", "q_nutrition": "not_yet", "q_storage": "change",
                             "q_allergens": "change", "q_other_states": "no", "q_gst_registered": "no",
                             "q_shelf_basis": "none", "q_additives": "none"})
IS_THAT_RIGHT_QUESTIONS = frozenset({"q_storage", "q_allergens"})  # "I will write: ... Is that right?", no read-back


def normalise(text: str) -> str:
    """NFC, Indian-script digits to 0-9, curly quotes and dandas folded, lower case, single spaces."""
    folded = unicodedata.normalize("NFC", text).translate(INDIC_DIGITS).translate(PUNCTUATION)
    return " ".join(folded.lower().split())


def _tokens(clean: str) -> list[str]:
    return [token.strip(TOKEN_PUNCTUATION) for token in clean.split()]


def _joined(clean: str) -> list[tuple[str, str]]:
    """Each two neighbouring words with no punctuation between them: "not wrong" is a pair, "no, wrong" is not."""
    words = clean.split()
    return [(first.strip(TOKEN_PUNCTUATION), second.strip(TOKEN_PUNCTUATION)) for first, second in zip(words, words[1:])
            if not first.endswith(WORD_BREAKS) and not second.startswith(WORD_BREAKS)]


def _negated(tokens: list[str], index: int) -> bool:
    return any(token in NEGATIONS for token in tokens[max(0, index - NEGATION_WINDOW):index])


def _negated_after(clean: str, end: int) -> bool:
    """A no word right after the phrase, in the same clause: "lab report ledu", "lab report nahi hai"."""
    clause = re.split(r"[.,!?;:]", clean[end:], maxsplit=1)[0]
    return any(token in AFTER_NEGATIONS for token in _tokens(clause)[:NEGATION_WINDOW])


def _says(clean: str, phrase: str) -> bool:
    """True when the phrase appears without a negation just before or right after it. A phrase that starts
    with a negation itself ("not yet", "no test") is taken as it is."""
    if phrase.isascii() and " " not in phrase:
        found = list(re.finditer(rf"\b{re.escape(phrase)}\b", clean))
    else:
        found = list(re.finditer(re.escape(phrase), clean))
    if phrase.split()[0] in NEGATIONS:
        return bool(found)
    return any(not _negated(_tokens(clean[:m.start()]) + [""], len(_tokens(clean[:m.start()])))
               and not _negated_after(clean, m.end()) for m in found)


def _all_well(clean: str) -> str:
    """Her words, with each no that says all is well ("no problem", "koi problem nahi") read as a yes."""
    return ALL_WELL.sub("yes", clean)


def _yes_before_no(tokens: list[str]) -> bool:
    """A yes word and then a no word in one reply: she contradicts herself, so the read-back comes again."""
    first_yes = next((i for i, token in enumerate(tokens) if token in CONTRADICTING_YES_WORDS), None)
    return first_yes is not None and any(token in NO_WORDS for token in tokens[first_yes + 1:])


def _spoken_in_parts(text: str, parts: list[re.Match[str]]) -> bool:
    """Parts of one spoken amount: each but the last has a bigger word than the next ("2 lakh 50 thousand"), the last
    may have none ("... 500"), and only spaces, "and" or a comma stand between them."""
    sizes = [MULTIPLIERS.get(part.group(2) or "", 1) for part in parts]
    if any(size <= nxt for size, nxt in zip(sizes, sizes[1:])) or 1 in sizes[:-1]:
        return False
    return all(SPOKEN_JOIN.fullmatch(text[a.end():b.start()]) for a, b in zip(parts, parts[1:]))


def _amount(clean: str) -> str | None:
    """One amount, or the parts of a spoken one added up ("2 lakh 50 thousand" is 250000). A sign, a range, a sum
    or two unrelated numbers is asked again: reading only the first would change her amount (BUG-09)."""
    text = plain(clean)
    parts = list(AMOUNT.finditer(text))
    if not parts:
        return None
    if len(parts) > 1 and not _spoken_in_parts(text, parts):
        return None
    if text[:parts[0].start()].strip() in ("-", "+"):  # "-120"; after a word it only stands between: "MRP - 120"
        return None
    try:
        value = sum(Decimal(part.group(1)) * MULTIPLIERS.get(part.group(2) or "", 1) for part in parts)
    except InvalidOperation:
        return None
    if value <= 0:
        return None
    return str(int(value)) if value == value.to_integral_value() else str(value)


def _days(clean: str) -> str | None:
    """A shelf life in days. The question asks for days, so a reply that is only a number ("120", "90 to 120") is
    days; a week counts 7, a month 30 and a year 365, and the read-back shows her the days. A number with an unknown
    word ("6 manthu"), a minus in any dash, a guess ("about 3 months"), two kinds of unit ("1 year 6 months"), no
    digits, or a length no food keeps is asked again."""
    folded = plain(clean)  # every dash a phone types becomes "-", so "−5" is caught as a minus too
    spaced = GLUED_UNIT.sub(r"\1 ", folded)
    words = set(_tokens(spaced))
    units = [days for days, names in DAYS_PER_UNIT.items() if words.intersection(names)]
    if not units and ONLY_NUMBERS.fullmatch(folded.strip(TOKEN_PUNCTUATION + " ")):
        units = [1]
    if len(units) != 1 or words & GUESS_WORDS or NEGATIVE_NUMBER.search(folded):
        return None
    numbers = NUMBER.findall(spaced)
    ranged = RANGE.search(spaced)
    if not numbers or len(numbers) > 2 or (len(numbers) == 2 and not ranged):
        return None
    # A range ("3 to 4 months") keeps its shorter end: a label may never promise more life than she said.
    shortest = min(Decimal(ranged.group(1)), Decimal(ranged.group(2))) if ranged else Decimal(numbers[0])
    days = int(shortest * units[0])
    return str(days) if 1 <= days <= MAX_SHELF_DAYS else None


def _date(clean: str, today: date) -> str | None:
    if _not_a_packing(clean):  # "today, not packed yet" names no packing day either
        return None
    if any(_says(clean, word) for word in TODAY_WORDS):
        found = today
    elif any(_says(clean, word) for word in YESTERDAY_WORDS):
        found = today - timedelta(days=1)
    else:
        parsed = _calendar_date(clean)
        if parsed is None:
            return None
        found = parsed
    if not today - timedelta(days=MAX_PAST_DAYS) <= found <= today + timedelta(days=MAX_FUTURE_DAYS):
        return None
    return found.isoformat()


def _not_a_packing(clean: str) -> bool:
    """She says the batch is not packed yet ("not yet packed, 2/12/2026 was the plan"): her date is not a packing
    date. Any other date is read back for her yes."""
    return NOT_PACKED.search(clean) is not None


def _calendar_date(clean: str) -> date | None:
    ymd, dmy = YMD.search(clean), DMY.search(clean)
    if ymd:
        year, month, day = (int(g) for g in ymd.groups())
    elif dmy:
        day, month, year = (int(g) for g in dmy.groups())
        year = year if year >= 100 else 2000 + year
    else:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _care(clean: str) -> str | None:
    email = EMAIL.search(clean)
    if email:
        return email.group(0)
    digits = re.sub(r"\D", "", clean)
    if len(digits) == 12 and digits.startswith(INDIA_CODE):
        digits = digits[len(INDIA_CODE):]
    if len(digits) == 10 and digits[0] in MOBILE_FIRST_DIGITS:
        return digits
    if len(digits) == 11 and digits.startswith("0"):  # a landline with its trunk 0
        return digits
    return None


def _quantity(clean: str) -> str | None:
    """Her net quantity as one amount and unit, such as "0.5 kg" for "1/2 kg"; None (she is asked again) when her
    words hold no quantity or an unclear one: "2 x 250 g", "20 g + 30 g", "0 g" (BUG-08)."""
    try:
        found = parse_quantity(clean)
    except UnclearQuantity:
        return None
    return str(found) if found else None


def _has_no_fssai(clean: str) -> bool:
    """She says she has no FSSAI number: a no word, or "do not have one", with no digits of a number in it."""
    if re.search(r"\d", clean):  # a mistyped number ("FSSAI no 1234567890123") is asked again, not taken as "none"
        return False
    tokens = _tokens(clean)
    if any(token in NO_WORDS - NO_OR_ANOTHER_WORD for token in tokens) or any(p in clean for p in NO_FSSAI_PHRASES):
        return True
    if re.match(r"no\s?[.:#]\s?\S", clean):  # "No. on pack": short for "number", with words after it
        return False
    return (tokens[0] == "no" and len(tokens) <= MAX_YES_NO_WORDS) or tokens in (["na"], ["ना"])


def _fssai(clean: str) -> str | None:
    digits = re.sub(r"\D", "", clean)
    return digits if len(digits) == FSSAI_DIGITS else None


class RuleAnswerParser:
    """Parses an answer to the pending question into the value the core stores, or None."""

    def parse(self, text: str, question: Question | None, today: date) -> str | None:
        clean = normalise(text)
        if question is None or not clean:
            return None
        chosen = self._choice(clean, question)
        if chosen is not None or question.kind == Kind.CHOICE:
            return chosen
        if question.kind == Kind.NUMBER:
            return _days(clean) if question.field == SHELF_LIFE_FIELD else _amount(clean)
        if question.kind == Kind.DATE:
            return _date(clean, today)
        return self._text(clean, text.strip(), question.field)

    def intent(self, text: str) -> Intent:
        clean = normalise(text)
        if any(_says(clean, word) for word in DELETE_WORDS):
            return Intent.DELETE
        if any(_says(clean, word) for word in HUMAN_WORDS):
            return Intent.HUMAN
        tokens = _tokens(clean)
        if not tokens or len(tokens) > MAX_COMMAND_WORDS:
            return Intent.ANSWER
        if tokens[0] == START_COMMAND:
            return Intent.START
        if tokens[0] in HELP_WORDS and set(tokens[1:]) <= HELP_POLITE:
            return Intent.HELP
        return Intent.ANSWER

    def confirmation(self, text: str) -> bool | None:
        """Her reply to a read-back ("I understood: ... Is that correct?"): True for a plain yes, False for a
        plain no, None for anything else. Any no, negation or "wrong" makes it a no, "no, ok" too, and so does
        "correct it": being asked again costs her one answer, while a wrong yes puts a wrong value on her label.
        A no that says all is well ("ok no problem", "yes, no changes") is a yes. A question back ("Is it
        correct?"), "not wrong", "correct address" (the correct one, or correct it?) and a yes with a no ("yes no")
        are neither, so the read-back comes again."""
        clean = _all_well(normalise(text))
        tokens = [token for token in _tokens(clean) if token]
        if not tokens or any(token not in READBACK_WORDS for token in tokens):
            return None
        if "?" in clean or tokens[0] == "is":  # she asks back: "Is that right?"
            return None
        if _yes_before_no(tokens):
            return None  # "yes no" says both
        pairs = _joined(clean)
        if any({first, second} & NEGATIONS and {first, second} & WRONG_WORDS for first, second in pairs):
            return None  # "not wrong", "ತಪ್ಪು ಇಲ್ಲ" (no mistake): most likely a yes, so never a no
        if any((first == "correct" and second in CORRECT_OBJECTS) or (first, second) == ("please", "correct")
               for first, second in pairs):
            return False  # "correct it", "please correct": she asks for a change
        if any(token in NEGATIONS or token in WRONG_WORDS for token in tokens):
            return False
        if any(first == "correct" and second in FIELD_WORDS for first, second in pairs):
            return None  # "correct address, please": it may ask for the address to be corrected
        return True if any(token in CONFIRM_WORDS for token in tokens) else None

    def _choice(self, clean: str, question: Question) -> str | None:
        # No read-back follows these, so only a plain yes keeps the line, as it would answer a read-back: "ok no
        # problem" does, while "no problem but add peanuts" asks for the change below.
        if question.id in IS_THAT_RIGHT_QUESTIONS and self.confirmation(clean) is True:
            return YES_VALUE[question.id]
        tokens = _tokens(clean)
        if question.id in EXCEPTION_QUESTIONS and EXCEPTION_WORDS & set(tokens):
            return None
        if question.id in CODE_QUESTIONS and len(tokens) == 1 and re.search(r"\d", clean):
            return None
        for value, words in CHOICE_WORDS.get(question.id, ()):
            if any(_says(clean, word) for word in words):
                return value
        if question.kind != Kind.CHOICE and len(tokens) > MAX_YES_NO_WORDS:
            return None
        yes = [i for i, token in enumerate(tokens) if token in YES_WORDS]
        no = any(token in NO_WORDS for token in tokens)
        if (yes and no) or any(_negated(tokens, i) for i in yes):
            return None  # "nahi ji", "not correct", "no, ok": ask again rather than guess
        if yes and question.id in YES_VALUE:
            return YES_VALUE[question.id]
        if no and question.id in NO_VALUE:
            return NO_VALUE[question.id]
        return None

    @staticmethod
    def _text(clean: str, original: str, field: str) -> str | None:
        if field == "fssai_number":
            return _fssai(clean) or (NO_FSSAI if _has_no_fssai(clean) else None)
        if field == "consumer_care":
            return _care(clean)
        if field == "net_quantity":
            return _quantity(clean)
        return original if len(original) >= MIN_TEXT else None

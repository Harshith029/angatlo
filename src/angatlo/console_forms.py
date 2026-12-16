"""What a café helper fills in to close each kind of task, and the facts that go back to her case.

Pure: no web and no storage. Answers to the bot's own questions go through the bot's own answer
parser, so a helper's "1/12/2026" is stored exactly as a maker's would be, and every fact reaches
the case in the format the decision core reads (agent/draft.py). A task this module does not know
only needs marking done.
"""
from __future__ import annotations

import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from types import MappingProxyType

from angatlo.agent.draft import NO_ALLERGEN_LINE, merge
from angatlo.agent.planner import CHECKED_NUMBER
from angatlo.areas import state_named, states_of
from angatlo.agent.messages import MESSAGES, topic
from angatlo.agent.questions import LABEL_QUESTIONS, NO_FSSAI, QUESTIONS, Kind, Question
from angatlo.agent.state import Case
from angatlo.catalogue import Address, Shop, WorkingHours
from angatlo.models import LabelReading
from angatlo.rules.allergens import CONTAINS
from angatlo.runtime.answers import RuleAnswerParser
from angatlo.runtime.listing import SellerProfile
from angatlo.runtime.shops import TEST_SELLER_APP, shop_problems

FOSCOS = "https://foscos.fssai.gov.in/"
MAX_TEXT = 300
MAX_LONG_TEXT = 1000  # her ingredients or her address, which can run long
FSSAI_DIGITS = 14
MAX_NUTRIENT = Decimal("10000")  # per 100 g: even pure fat is about 900 kcal
NUTRIENTS = MappingProxyType({  # form field -> (the name the label rules read, its unit)
    "energy": ("Energy", "kcal"), "protein": ("Protein", "g"), "carbohydrate": ("Carbohydrate", "g"),
    "total_sugars": ("Total sugars", "g"), "total_fat": ("Total fat", "g"),
})
DONE_TASKS = MappingProxyType({
    "unreadable_label": "The bot could not read her label photos. Marking this done asks her for new photos.",
    "maker_asked": "She asked to talk to a person. Call or message her, then mark this done.",
    "message_lost": "One of her messages could not be handled. Call or message her, then mark this done.",
    "fssai_licence": "Her yearly sales need an FSSAI licence, not a registration. Help her apply, then mark this done.",
    "render_failed": "Her new label could not be made. Mark this done to try again.",
    "label_delivery": "Her label was made but could not be sent to her. Mark this done, and the bot makes her label "
                      "again and sends it to her.",
    "listing_error": "Her online listing failed its check (see the details). Fix it, then mark this done to check again.",
})
# A web chat maker has no number to call: a helper reaches her through her task page's box (live run, 4 Dec).
WRITE_BOX = 'the "Write to her" box on this page'
WEB_DONE_TASKS = MappingProxyType({
    "maker_asked": f"She asked to talk to a person. Write to her in {WRITE_BOX}, then mark this done.",
    "message_lost": f"One of her messages could not be handled. Write to her in {WRITE_BOX}, then mark this done.",
})
HINTS = MappingProxyType({Kind.DATE: "Day/month/year, such as 1/12/2026.", Kind.NUMBER: "A number, such as 120."})
# The helper's wording for the two questions whose WhatsApp wording points at her buttons: (label, hint).
CONSOLE_LABELS = MappingProxyType({
    "q_additives": ("Her additives, each by its class with its name or INS number", "Type none if she adds none."),
    "q_batch": ("Her batch number for this lot", "Type the number she uses. Only her own New batch button makes one."),
})
# Typed answers that stand for a button only the bot acts on: saved as they are, "new" would be printed as her batch.
# Read, but only her own answer acts on them: "new" makes her batch number, and "none" opens help to register.
BOT_ONLY_ANSWERS = MappingProxyType({"q_batch": ("new",), "q_fssai": (NO_FSSAI,)})
_PARSER = RuleAnswerParser()
_ODD_CHARACTERS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_PLAIN_AMOUNT = re.compile(r"\d{1,5}(?:\.\d{1,2})?")


@dataclass(frozen=True)
class FormField:
    name: str  # the fact it fills; for a nutrient, its key in NUTRIENTS
    label: str  # what the helper sees
    kind: str  # "choice", "question", "fssai", "nutrient", "allergen_line", "text" or "long_text" (a large box)
    choices: tuple[tuple[str, str], ...] = ()  # (value, what the helper sees)
    question: str = ""  # for "question": the question whose parser reads the answer
    hint: str = ""  # the form it is read in, shown under the field and with a problem
    max_length: int = MAX_TEXT
    empty_means: str | None = None  # the fact saved when the helper empties it; None: it must be filled


@dataclass(frozen=True)
class Form:
    kind: str
    task: str  # what the helper does, in a sentence
    fields: tuple[FormField, ...] = ()
    link: str = ""  # where the helper checks something, such as FoSCoS
    always: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))  # saved with every answer
    only_changes: bool = False  # save only the answers that differ from what her case says now


# The lines of her label a reader copies, which a helper corrects when she presses "Change" on her label.
# Each fills a fact that agent/draft.merge prints over the reading.
LABEL_LINES = (
    FormField("food_name", "The name on the front", "text"),
    FormField("ingredients", "Ingredients, heaviest first", "long_text", max_length=MAX_LONG_TEXT,
              hint="Separated by commas, with any percentages and INS numbers, such as Mango (60%), Salt."),
    FormField("allergen_line", "Allergen line", "allergen_line", empty_means=NO_ALLERGEN_LINE,
              hint='Such as "Contains: milk, peanuts". Leave it empty if her label needs none.'),
    FormField("maker_address", "Her business name and full address", "long_text", max_length=MAX_LONG_TEXT,
              hint="With the PIN code."),
)


def form_for(kind: str, detail: Mapping[str, str], web: bool = False) -> Form:
    """The form that closes a task of this kind, given the details the bot opened it with. For a maker on the web
    chat (`web`), the words say to write to her, not to call her; the fields are the same."""
    if kind == "verify_fssai":  # what FoSCoS said holds for this number only, so the number is saved with it
        number = detail.get("number", "")
        return Form(kind, f"Check FSSAI number {number or '(not given)'} on FoSCoS, then say what you found.",
                    (FormField("fssai_verified", "On FoSCoS, this number is", "choice",
                               (("yes", "valid and active"), ("no", "not found, or not active"))),),
                    link=FOSCOS, always=MappingProxyType({CHECKED_NUMBER: number} if number else {}))
    if kind == "register_fssai":
        return Form(kind, "Help her register with FSSAI, then type her new 14-digit number.",
                    (FormField("fssai_number", "Her new FSSAI number", "fssai"),),
                    always=MappingProxyType({"fssai_verified": "yes"}))
    if kind == "couldnt_understand" and detail.get("question") in QUESTIONS:
        question = QUESTIONS[detail["question"]]
        reach = f"Ask her in {WRITE_BOX}" if web else "Call her"
        return Form(kind, f"The bot could not understand her answer. {reach}, then type her answer here. It asked: "
                          f"\"{MESSAGES[question.prompt]}\"", _fields_for((question,)))
    if kind.startswith("resolve:"):
        item = kind.split(":", 1)[1]
        questions = tuple(QUESTIONS[q] for q in LABEL_QUESTIONS.get(item, ()))
        return Form(kind, f"Her label still fails on \"{item.replace('_', ' ')}\" after her answers. Check with "
                          "her, then correct the answers.", _fields_for(questions))
    if kind in ("nutrition_report", "book_lab"):
        return Form(kind, "Type the values per 100 g from her lab report.",
                    tuple(FormField(key, f"{name} ({unit} per 100 g)", "nutrient")
                          for key, (name, unit) in NUTRIENTS.items()))
    if kind == "shelf_life_test":
        return Form(kind, "Record how her shelf life was tested, and for how many days.",
                    (FormField("shelf_life_basis", "Tested by", "choice", (("lab", "a lab test"),
                                                                           ("own_trial", "her own trial"))),
                     *_fields_for((QUESTIONS["q_shelf_days"],))))
    if kind == "label_change":
        ask = f"Ask her what is wrong in {WRITE_BOX}" if web else "Call her, ask what is wrong"
        return Form(kind, f"She wants to change her label. {ask}, and correct only those lines. Everything else on "
                          "her label stays as it is.", LABEL_LINES, only_changes=True)
    words = WEB_DONE_TASKS.get(kind) if web else None
    return Form(kind, words or DONE_TASKS.get(kind, f"Finish \"{topic(kind)}\" with her, then mark this done."))


def label_lines(reading: LabelReading) -> dict[str, str]:
    """The lines of her label in LABEL_LINES, as her label has them now."""
    return {"food_name": reading.food_name_front,
            "ingredients": ", ".join(reading.ingredients) or reading.ingredients_text,
            "allergen_line": reading.allergen_statement, "maker_address": reading.address_text}


def current_answers(form: Form, case: Case | None) -> dict[str, str]:
    """Her answers as they stand, so a helper corrects them instead of typing them all again. A label change
    starts from her label as it is now, whether the reader copied a line or she gave it."""
    if case is None:
        return {}
    if form.kind == "label_change":
        return label_lines(merge(case))
    return {item.name: value for item in form.fields if (value := case.fact(item.name)) is not None}


# Her shop as ONDC needs it, filled once by a café helper. Each hint shows the form an answer is read in.
SHOP_FIELDS = (
    FormField("shop_name", "Shop name, as buyers will see it", "text", hint="Such as Lakshmi Home Foods."),
    FormField("street", "Door number and street", "text", hint="Such as 2-14 Main Road."),
    FormField("locality", "Area", "text", hint="Such as Brodipet."),
    FormField("city", "Town or city", "text", hint="Such as Guntur."),
    FormField("state", "State", "text", hint="Such as Andhra Pradesh."),
    FormField("pin_code", "PIN code", "text", hint="6 digits."),
    FormField("std_code", "Her city's STD code", "text", hint="Such as 0863 for Guntur."),
    FormField("gps", "Her location pin", "text", hint="Latitude,longitude copied from the map, such as 16.306652,80.436540."),
    FormField("phone", "Shop phone", "text", hint="10 digits."),
    FormField("email", "Shop email", "text"),
    FormField("days", "Days she takes orders", "text", hint="1 is Monday and 7 is Sunday: 1-7, or 1-6 for Monday to Saturday."),
    FormField("opens_at", "Opens at", "text", hint="24-hour time, such as 09:00."),
    FormField("closes_at", "Closes at", "text", hint="24-hour time, such as 19:00."),
    FormField("photo_url", "A photo of her product", "text", hint="An https link that anyone can open."),
    FormField("care_name", "Customer-care name", "text", hint="Who buyers' complaints go to."),
    FormField("care_email", "Customer-care email", "text"),
    FormField("ean", "Barcode number, if her pack has one", "text",
              hint="The 8 or 13 digits under the barcode. Leave it empty if there is none."),
)
OPTIONAL_SHOP_FIELDS = frozenset({"ean"})
INDIA_LATITUDES, INDIA_LONGITUDES = (6.0, 37.5), (68.0, 97.5)
MIN_PIN_DECIMALS = 4  # about 10 metres: anything coarser is not her door
_PIN = re.compile(r"(-?\d{1,2}\.(\d+))\s*[,\s]\s*(-?\d{1,3}\.(\d+))")
_DAYS = re.compile(r"([1-7])(?:\s*(?:-|to)\s*([1-7]))?")
# 9:30, 0930 or 9; never 930, which could be 9:30 or a slip, and is asked again rather than guessed.
_TIME = re.compile(r"([01]?\d|2[0-3]):([0-5]\d)|([01]\d|2[0-3])([0-5]\d)|([01]?\d|2[0-3])")


def read_shop(submitted: Mapping[str, str], now: datetime,
              provider_id: str | None = None) -> tuple[SellerProfile | None, list[str]]:
    """Her shop profile from the form, or None and what to fix: first each answer in its own form, then
    ONDC's checks on the whole shop, in the catalogue's own words. `provider_id` is the id ONDC already
    knows her shop by, kept when she saves again; a first save makes one."""
    values: dict[str, str] = {}
    problems: list[str] = []
    for item in SHOP_FIELDS:
        raw = submitted.get(item.name, "").strip()
        if not raw and item.name in OPTIONAL_SHOP_FIELDS:
            values[item.name] = ""
        elif not raw or len(raw) > MAX_TEXT or _ODD_CHARACTERS.search(raw):
            problems.append(f"{item.label}: please type it, in {MAX_TEXT} characters or fewer.")
        else:
            value, problem = _shop_value(item.name, raw)
            if value is None:
                problems.append(f"{item.label}: {problem}")
            else:
                values[item.name] = value
    if not problems and values["closes_at"] <= values["opens_at"]:
        problems.append("Closes at: it must be after the time she opens.")
    if not problems and (listed := states_of(values["pin_code"])) and values["state"] not in listed:
        problems.append(f"PIN code: India Post lists {values['pin_code']} in {', '.join(sorted(listed))}, "
                        f"not {values['state']}. Check both.")  # a new code India Post lacks is kept
    if problems:
        return None, problems
    profile = _profile(values, provider_id or _new_provider_id(values["shop_name"]))
    found = shop_problems(profile, now)
    return (None, found) if found else (profile, [])


def shop_answers(profile: SellerProfile) -> dict[str, str]:
    """Her saved profile as the form shows it, so a helper corrects it instead of typing it again."""
    shop, hours = profile.shop, profile.shop.hours
    return {"shop_name": shop.name, "street": shop.address.street, "locality": shop.address.locality,
            "city": shop.address.city, "state": shop.address.state, "pin_code": shop.address.pin_code,
            "std_code": profile.std_code, "gps": shop.gps, "phone": shop.phone, "email": shop.email,
            "days": f"{hours.day_from}-{hours.day_to}", "opens_at": f"{hours.opens_at[:2]}:{hours.opens_at[2:]}",
            "closes_at": f"{hours.closes_at[:2]}:{hours.closes_at[2:]}",
            "photo_url": profile.image_urls[0] if profile.image_urls else shop.symbol_url,
            "care_name": profile.care_name, "care_email": profile.care_email, "ean": profile.ean}


def _shop_value(name: str, raw: str) -> tuple[str | None, str]:
    """One answer in the form ONDC wants, or None and how to type it."""
    digits = re.sub(r"[\s-]", "", raw)
    if name == "pin_code":
        return (digits if re.fullmatch(r"\d{6}", digits) else None), "a PIN code has 6 digits."
    if name == "state":  # saved as India Post spells it, so her listing's area can find its PIN codes
        return state_named(raw), "type her state's full name, such as Andhra Pradesh."
    if name == "std_code":
        code = digits if digits.startswith("0") else f"0{digits}"
        return (code if re.fullmatch(r"0\d{2,4}", code) else None), "type the city's STD code, such as 0863."
    if name == "gps":
        return _pin(raw)
    if name == "phone":
        local = digits[2:] if len(digits) == 12 and digits.startswith("91") else digits.removeprefix("+91")
        sound = re.fullmatch(r"[6-9]\d{9}|0\d{10}", local)  # a mobile, or a landline with its STD code
        return (local if sound else None), "give the shop phone as 10 digits."
    if name == "days":
        found = _DAYS.fullmatch(raw)
        first, last = (int(found.group(1)), int(found.group(2) or found.group(1))) if found else (0, 0)
        ok = found is not None and first <= last
        return (f"{first}-{last}" if ok else None), "type the days as 1-7, or 1-6 for Monday to Saturday."
    if name in ("opens_at", "closes_at"):
        found = _TIME.fullmatch(raw)
        if found is None:
            return None, "type a 24-hour time, such as 09:00."
        hour, minute = found.group(1) or found.group(3) or found.group(5), found.group(2) or found.group(4) or "00"
        return f"{int(hour):02d}{minute}", ""
    if name == "photo_url":
        ok = re.fullmatch(r"https://[^\s/@]+\.[^\s/@]+/\S*", raw) is not None  # no user hidden before the site
        return (raw if ok else None), "give an https link that anyone can open."
    if name == "ean":
        return (digits if re.fullmatch(r"\d{8}|\d{13}", digits) else None), "the barcode number has 8 or 13 digits."
    return raw, ""


def _pin(raw: str) -> tuple[str | None, str]:
    found = _PIN.fullmatch(raw.strip())
    if not found or min(len(found.group(2)), len(found.group(4))) < MIN_PIN_DECIMALS:
        return None, "copy her location pin from the map as latitude,longitude, such as 16.306652,80.436540."
    latitude, longitude = float(found.group(1)), float(found.group(3))
    inside = INDIA_LATITUDES[0] <= latitude <= INDIA_LATITUDES[1] and INDIA_LONGITUDES[0] <= longitude <= INDIA_LONGITUDES[1]
    if not inside:
        return None, "this pin is outside India; copy latitude,longitude from the map again."
    return f"{latitude:.6f},{longitude:.6f}", ""


def _new_provider_id(name: str) -> str:
    """Her shop's id on ONDC: its name in plain letters and a random tag, made once and then kept. Nothing
    in it comes from her phone number, and a name in Telugu or Hindi letters becomes "shop"."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return f"{slug or 'shop'}-{secrets.token_hex(3)}"


def _profile(values: Mapping[str, str], provider_id: str) -> SellerProfile:
    name, city, state = values["shop_name"], values["city"], values["state"]
    first, last = (int(day) for day in values["days"].split("-"))
    shop = Shop(provider_id=provider_id, name=name,
                symbol_url=values["photo_url"], short_desc=f"Home food by {name}",
                long_desc=f"Home-made food by {name}, {city}, {state}.",
                address=Address(street=values["street"], locality=values["locality"], city=city, state=state,
                                pin_code=values["pin_code"]),
                gps=values["gps"], phone=values["phone"], email=values["email"],
                hours=WorkingHours(day_from=first, day_to=last, opens_at=values["opens_at"],
                                   closes_at=values["closes_at"]))
    return SellerProfile(seller_app=TEST_SELLER_APP, shop=shop, image_urls=(values["photo_url"],),
                         care_name=values["care_name"], care_email=values["care_email"], ean=values["ean"],
                         std_code=values["std_code"])


def read_form(form: Form, submitted: Mapping[str, str], today: date,
              current: Mapping[str, str] | None = None) -> tuple[dict[str, str], list[str]]:
    """The facts for her case, or no facts and the problems to show the helper. A form that keeps only
    changes saves only the answers that differ from `current`, her case as it is now (current_answers)."""
    facts, problems, nutrients = dict(form.always), [], []
    for item in form.fields:
        raw = submitted.get(item.name, "").strip()
        if form.only_changes and _same(raw, (current or {}).get(item.name, "")):
            continue
        if not raw and item.empty_means is not None:
            facts[item.name] = item.empty_means
            continue
        if not raw or len(raw) > item.max_length or _ODD_CHARACTERS.search(raw):
            problems.append(f"{item.label}: please type it, in {item.max_length} characters or fewer.")
            continue
        value, hint = _read(item, raw, today)
        if value is None:
            problems.append(f"{item.label}: {hint}")
        elif item.kind == "nutrient":
            name, unit = NUTRIENTS[item.name]
            nutrients.append(f"{name}={value} {unit}")
        else:
            facts[item.name] = value
    if problems:
        return {}, problems
    if nutrients:
        facts["nutrition"] = "Per 100 g: " + "; ".join(nutrients)
    if facts.get("fssai_verified") == "yes" and "fssai_number" in facts:  # a number she was just registered with
        facts[CHECKED_NUMBER] = facts["fssai_number"]
    return facts, []


def _fields_for(questions: tuple[Question, ...]) -> tuple[FormField, ...]:
    """A field for each question a helper can answer. A choice question offers only its plain answers:
    the others open another task or ask a further question, which only the maker's own taps do."""
    fields = []
    for question in questions:
        if question.kind != Kind.CHOICE:
            label, hint = CONSOLE_LABELS.get(question.id, (MESSAGES[question.prompt], HINTS.get(question.kind, "")))
            fields.append(FormField(question.field, label, "question", question=question.id, hint=hint))
            continue
        plain = tuple((c.value, MESSAGES[c.title]) for c in question.choices if not (c.handoff or c.follow_up))
        if plain:
            fields.append(FormField(question.field, MESSAGES[question.prompt], "choice", plain))
    return tuple(fields)


def _read(item: FormField, raw: str, today: date) -> tuple[str | None, str]:
    """The value to save, or None and a hint saying what was expected."""
    if item.kind == "choice":
        chosen = next((value for value, _ in item.choices if value == raw), None)
        return chosen, "please pick one of the answers given."
    if item.kind == "fssai":
        digits = re.sub(r"[\s-]", "", raw)
        return (digits if digits.isdigit() and len(digits) == FSSAI_DIGITS else None,
                f"an FSSAI number has {FSSAI_DIGITS} digits.")
    if item.kind == "nutrient":
        return _amount(raw), "type a plain amount, such as 2.5."
    if item.kind == "allergen_line":  # read as the label rules read it: by the word "contains", anywhere in it
        declares = CONTAINS.search(raw.lower()) is not None
        return (raw if declares else None), 'it needs the word "Contains", such as "Contains: milk", or leave it empty.'
    if item.kind == "question":
        typed = f"{raw.strip()} days" if item.question == "q_shelf_days" and raw.strip().isdecimal() else raw
        value = _PARSER.parse(typed, QUESTIONS[item.question], today)  # its form asks for days: a bare number is days
        if value in BOT_ONLY_ANSWERS.get(item.question, ()):
            return None, item.hint  # read, but not hers to save: only her own button acts on it
        return value, f"the bot could not read that. {item.hint or 'Type it plainly.'}"
    return raw, ""


def _same(typed: str, now: str) -> bool:
    """Whether an answer says what her case says now: spaces alone are no change."""
    return " ".join(typed.split()) == " ".join(now.split())


def _amount(raw: str) -> str | None:
    if not _PLAIN_AMOUNT.fullmatch(raw):
        return None
    try:
        amount = Decimal(raw)
    except InvalidOperation:
        return None
    return raw if amount < MAX_NUTRIENT else None

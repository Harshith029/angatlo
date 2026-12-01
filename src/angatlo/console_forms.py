"""What a café helper fills in to close each kind of task, and the facts that go back to her case.

Pure: no web and no storage. Answers to the bot's own questions go through the bot's own answer
parser, so a helper's "1/12/2026" is stored exactly as a maker's would be, and every fact reaches
the case in the format the decision core reads (agent/draft.py). A task this module does not know
only needs marking done.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from types import MappingProxyType

from angatlo.agent.messages import MESSAGES, topic
from angatlo.agent.questions import LABEL_QUESTIONS, QUESTIONS, Kind, Question
from angatlo.runtime.answers import RuleAnswerParser

FOSCOS = "https://foscos.fssai.gov.in/"
MAX_TEXT = 300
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
    "listing_error": "Her online listing failed its check (see the details). Fix it, then mark this done to check again.",
})
HINTS = MappingProxyType({Kind.DATE: "Day/month/year, such as 1/12/2026.", Kind.NUMBER: "A number, such as 120."})
# The helper's wording for the two questions whose WhatsApp wording points at her buttons: (label, hint).
CONSOLE_LABELS = MappingProxyType({
    "q_additives": ("Her additives, each by its class with its name or INS number", "Type none if she adds none."),
    "q_batch": ("Her batch number for this lot", "Type the number she uses. Only her own New batch button makes one."),
})
# Typed answers that stand for a button only the bot acts on: saved as they are, "new" would be printed as her batch.
BOT_ONLY_ANSWERS = MappingProxyType({"q_batch": ("new",)})
_PARSER = RuleAnswerParser()
_ODD_CHARACTERS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_PLAIN_AMOUNT = re.compile(r"\d{1,5}(?:\.\d{1,2})?")


@dataclass(frozen=True)
class FormField:
    name: str  # the fact it fills; for a nutrient, its key in NUTRIENTS
    label: str  # what the helper sees
    kind: str  # "choice", "question", "fssai", "nutrient" or "text"
    choices: tuple[tuple[str, str], ...] = ()  # (value, what the helper sees)
    question: str = ""  # for "question": the question whose parser reads the answer
    hint: str = ""  # the form it is read in, shown under the field and with a problem


@dataclass(frozen=True)
class Form:
    kind: str
    task: str  # what the helper does, in a sentence
    fields: tuple[FormField, ...] = ()
    link: str = ""  # where the helper checks something, such as FoSCoS
    always: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))  # saved with every answer


def form_for(kind: str, detail: Mapping[str, str]) -> Form:
    """The form that closes a task of this kind, given the details the bot opened it with."""
    if kind == "verify_fssai":
        return Form(kind, f"Check FSSAI number {detail.get('number', '(not given)')} on FoSCoS, then say what "
                          "you found.",
                    (FormField("fssai_verified", "On FoSCoS, this number is", "choice",
                               (("yes", "valid and active"), ("no", "not found, or not active"))),),
                    link=FOSCOS)
    if kind == "register_fssai":
        return Form(kind, "Help her register with FSSAI, then type her new 14-digit number.",
                    (FormField("fssai_number", "Her new FSSAI number", "fssai"),),
                    always=MappingProxyType({"fssai_verified": "yes"}))
    if kind == "couldnt_understand" and detail.get("question") in QUESTIONS:
        question = QUESTIONS[detail["question"]]
        return Form(kind, f"The bot could not understand her answer. Call her and type it here. It asked: "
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
        return Form(kind, "She wants a different allergen line. Type the line she agrees to, starting with "
                          "\"Contains:\".", (FormField("allergen_line", "Allergen line", "text"),))
    return Form(kind, DONE_TASKS.get(kind, f"Finish \"{topic(kind)}\" with her, then mark this done."))


def read_form(form: Form, submitted: Mapping[str, str], today: date) -> tuple[dict[str, str], list[str]]:
    """The facts for her case, or no facts and the problems to show the helper."""
    facts, problems, nutrients = dict(form.always), [], []
    for item in form.fields:
        raw = submitted.get(item.name, "").strip()
        if not raw or len(raw) > MAX_TEXT or _ODD_CHARACTERS.search(raw):
            problems.append(f"{item.label}: please type it, in {MAX_TEXT} characters or fewer.")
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
    if item.kind == "question":
        value = _PARSER.parse(raw, QUESTIONS[item.question], today)
        if value in BOT_ONLY_ANSWERS.get(item.question, ()):
            return None, item.hint  # read, but not hers to save: only her own button acts on it
        return value, f"the bot could not read that. {item.hint or 'Type it plainly.'}"
    return raw, ""


def _amount(raw: str) -> str | None:
    if not _PLAIN_AMOUNT.fullmatch(raw):
        return None
    try:
        amount = Decimal(raw)
    except InvalidOperation:
        return None
    return raw if amount < MAX_NUTRIENT else None

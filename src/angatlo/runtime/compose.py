"""Turns a Say command into the text and buttons she receives, in her language.

WhatsApp rejects a message whose button title is over 20 characters, so a translated title that
is too long falls back to the reviewed English one.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from angatlo.agent.events import Say
from angatlo.agent.messages import GUIDE, LANGUAGE_HINTS, MAX_TITLE, MESSAGES, WEB_WORDING
from angatlo.runtime.ports import OutgoingButton, ServiceError, Translator

ENGLISH = "en-IN"
DIGIT_RUN = re.compile(r"\d+")
WHOLE_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")  # "1,000" and "1.000" differ: the marks are kept (CodeRabbit on #16)
# Messages that carry her money, dates or FSSAI number, and the counts of her label's check, which the chat page
# colours by their order: a translation of these must keep their numbers in order.
STRICT_MESSAGES = frozenset({"price_review", "price_review_courier", "price_below_floor", "price_above_mrp",
                             "listing_passes", "readback", "fssai_on_label", "dates_expired", "dates_in_future",
                             "use_by_passed", "freshness", "submitted", "mrp_below_floor", "summary"})
COMMAND = re.compile(r"(?<![\w/])/[a-z]+")  # "/help", which she types as it is written


class _KeepUnknown(dict[str, str]):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


@dataclass(frozen=True)
class Composed:
    body: str
    buttons: tuple[OutgoingButton, ...]
    translated_characters: int = 0  # the English given to translation, which Sarvam charges by, whatever came back


def is_english(language: str) -> bool:
    return not language or language.startswith("en")


def compose(say: Say, language: str, translator: Translator, web: bool = False) -> Composed:
    """`web`: she chats on the web chat, whose page has a Menu where WhatsApp has commands (WEB_WORDING)."""
    message = WEB_WORDING.get(say.message, say.message) if web else say.message
    body = MESSAGES[message].format_map(_KeepUnknown(say.params))
    buttons = tuple(OutgoingButton(b.id, MESSAGES[b.title]) for b in say.buttons)
    if not web and not language and say.message == GUIDE:  # her language is not known yet: say how to switch to it
        body = "\n\n".join((body, "\n".join(LANGUAGE_HINTS.values())))
    if is_english(language):
        return Composed(body, buttons)
    translated = _translate(body, language, translator)
    # Never risk a changed price, date, FSSAI number or command in her language: she gets the English instead.
    if translated is None or not keeps_fixed(body, translated, strict=say.message in STRICT_MESSAGES):
        return Composed(body, buttons, len(body))
    titles = tuple(_translated_title(b, language, translator) for b in buttons)
    return Composed(translated, titles, len(body) + sum(len(b.title) for b in buttons))


def _translate(text: str, language: str, translator: Translator) -> str | None:
    try:
        translated = translator.translate(text, ENGLISH, language)
    except ServiceError:
        return None
    return translated.strip() or None


def keeps_fixed(original: str, translated: str, strict: bool = False) -> bool:
    """Every number and every /command of the English came through translation whole, as often as the English has
    it, and the translation names no /command of its own. "120" keeps no "20", nor "25" a "2" and a "5" (code
    review, 4 Dec); she would type a command the English never named (security review, 4 Dec). The phrase cache
    keeps only such a translation (runtime/phrases.py)."""
    numbers = Counter(DIGIT_RUN.findall(original)) <= Counter(DIGIT_RUN.findall(translated))
    if strict:  # a message about her money or dates: the same numbers in the same order and no extra one (BUG-18)
        numbers = WHOLE_NUMBER.findall(original) == WHOLE_NUMBER.findall(translated)
    commands = Counter(COMMAND.findall(original)) <= Counter(COMMAND.findall(translated))
    return numbers and commands and not added_commands(original, translated)


def added_commands(original: str, translated: str) -> list[str]:
    """The /commands a translation names that its English does not, in order."""
    return sorted(set(COMMAND.findall(translated)) - set(COMMAND.findall(original)))


def _translated_title(button: OutgoingButton, language: str, translator: Translator) -> OutgoingButton:
    title = _translate(button.title, language, translator)
    return OutgoingButton(button.id, title if title and len(title) <= MAX_TITLE else button.title)

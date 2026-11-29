"""Turns a Say command into the text and buttons she receives, in her language.

WhatsApp rejects a message whose button title is over 20 characters, so a translated title that
is too long falls back to the reviewed English one.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from angatlo.agent.events import Say
from angatlo.agent.messages import MAX_TITLE, MESSAGES
from angatlo.runtime.ports import OutgoingButton, ServiceError, Translator

ENGLISH = "en-IN"
DIGIT_RUN = re.compile(r"\d+")


class _KeepUnknown(dict[str, str]):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


@dataclass(frozen=True)
class Composed:
    body: str
    buttons: tuple[OutgoingButton, ...]


def is_english(language: str) -> bool:
    return not language or language.startswith("en")


def compose(say: Say, language: str, translator: Translator) -> Composed:
    body = MESSAGES[say.message].format_map(_KeepUnknown(say.params))
    buttons = tuple(OutgoingButton(b.id, MESSAGES[b.title]) for b in say.buttons)
    if is_english(language):
        return Composed(body, buttons)
    translated = _translate(body, language, translator)
    if translated is None or not _keeps_numbers(body, translated):
        return Composed(body, buttons)  # never risk a changed price, date or FSSAI number in her language
    return Composed(translated, tuple(_translated_title(b, language, translator) for b in buttons))


def _translate(text: str, language: str, translator: Translator) -> str | None:
    try:
        translated = translator.translate(text, ENGLISH, language)
    except ServiceError:
        return None
    return translated.strip() or None


def _keeps_numbers(original: str, translated: str) -> bool:
    return all(run in translated for run in DIGIT_RUN.findall(original))


def _translated_title(button: OutgoingButton, language: str, translator: Translator) -> OutgoingButton:
    title = _translate(button.title, language, translator)
    return OutgoingButton(button.id, title if title and len(title) <= MAX_TITLE else button.title)

"""Ports: what the runtime needs from the outside world.

Each port has a fake (tests and the offline simulator) and a real adapter (WhatsApp, Sarvam,
the label reader, the renderer, ONDC). Ports are synchronous; the webhook only queues work.
Adapters raise only the errors defined here, never a library's own exceptions.

Fields that say who a maker is or what she said are left out of repr(), so a stray log line or
traceback cannot leak them.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from typing import Protocol

from angatlo.agent.events import Intent
from angatlo.agent.questions import Question
from angatlo.agent.state import Case
from angatlo.models import LabelReading, Product


class ServiceError(Exception):
    """An outside service failed."""


class TemporaryError(ServiceError):
    """Worth retrying later: a timeout, a rate limit, a server error."""


class PermanentError(ServiceError):
    """Retrying will not help: bad input, a 4xx, an unsupported file."""


DAY_LIMIT, CASE_LIMIT = "day", "case"  # the two spending limits: the day's, for every case, and each case's own


class BudgetReached(PermanentError):
    """A paid call was refused, because it would pass a spending limit (runtime/spend.py): `limit` is DAY_LIMIT,
    until midnight India time, or CASE_LIMIT, for the rest of her case. Trying again soon cannot help."""

    def __init__(self, service: str, limit: str) -> None:
        which = "daily Sarvam spend cap" if limit == DAY_LIMIT else "case's Sarvam spend limit"
        super().__init__(f"{service}: the {which} is reached")
        self.limit = limit


class ConflictError(Exception):
    """The case changed after it was loaded, so this save would overwrite newer work."""


WEB_MAKER = "web:"  # how a web chat maker's id starts (adapters/webchat.py); every other id is WhatsApp's


class InboundKind(str, Enum):
    TEXT = "text"
    AUDIO = "audio"
    IMAGE = "image"
    BUTTON = "button"


@dataclass(frozen=True)
class Inbound:
    message_id: str  # the channel's id for her message; the inbox drops repeats
    maker_id: str = field(repr=False)  # wa_id, a WhatsApp username's user_id, or WEB_MAKER and a hash
    kind: InboundKind
    text: str = field(default="", repr=False)
    media_id: str = ""
    button_id: str = ""


@dataclass(frozen=True)
class Media:
    media_id: str
    mime_type: str
    data: bytes = field(default=b"", repr=False)


@dataclass(frozen=True)
class Transcript:
    text: str = field(repr=False)  # what she said, in her language
    language: str  # BCP-47, for example "te-IN"
    english: str = field(default="", repr=False)  # the same speech in English, which the answer parser reads


@dataclass(frozen=True)
class OutgoingButton:
    id: str
    title: str


class Messenger(Protocol):
    """One channel to the makers: WhatsApp, or the web chat. One runs at a time (settings.CHANNELS)."""

    def reaches(self, maker_id: str) -> bool: ...  # whether this channel can write to her at all
    def send_text(self, to: str, text: str) -> str: ...
    def send_buttons(self, to: str, body: str, buttons: Sequence[OutgoingButton]) -> str: ...
    def send_media(self, to: str, media: Media, caption: str = "") -> str: ...
    def fetch_media(self, media_id: str) -> Media: ...


class SpeechToText(Protocol):
    def transcribe(self, audio: Media) -> Transcript: ...


class TextToSpeech(Protocol):
    # audio/ogg (Opus, mono) for a WhatsApp voice note; audio/mpeg in web mode, and on WhatsApp if Opus ever fails
    def speak(self, text: str, language: str) -> Media: ...


class Translator(Protocol):
    def translate(self, text: str, source: str, target: str) -> str: ...


class PhotoQuality(Protocol):
    def problem(self, photo: Media) -> str: ...  # "" when the photo is fine, else e.g. "blurry"


class LabelReader(Protocol):
    def read(self, photos: Sequence[Media]) -> LabelReading: ...


class AnswerParser(Protocol):
    def parse(self, text: str, question: Question | None, today: date) -> str | None: ...
    def intent(self, text: str) -> Intent: ...
    def confirmation(self, text: str) -> bool | None: ...  # her plain yes or no to "Is that correct?"


class LabelRenderer(Protocol):
    def render(self, maker_id: str, reading: LabelReading, product: Product,
               label_hash: str) -> tuple[Media, Media]: ...  # her label as a PNG and a PDF, by id
    def load(self, maker_id: str, media_id: str) -> Media: ...  # a rendered file's bytes, to send her


class LabelDrawer(Protocol):
    def draw(self, label_page: str, sheet_page: str) -> tuple[bytes, bytes]: ...  # PNG of the label, PDF of the sheet


class ListingChecker(Protocol):
    def check(self, maker_id: str, listing: Mapping[str, str]) -> tuple[str, ...]: ...  # failing field paths


class ListingSubmitter(Protocol):
    def submit(self, maker_id: str, idempotency_key: str, listing: Mapping[str, str]) -> str: ...  # its reference


class CaseStore(Protocol):
    def load(self, maker_id: str) -> Case | None: ...
    def save(self, case: Case, expected_version: int) -> Case: ...  # raises ConflictError
    def purge(self, maker_id: str) -> None: ...


class Inbox(Protocol):
    def accept(self, message_id: str) -> bool: ...  # False when this message was already claimed
    def release(self, message_id: str) -> None: ...  # processing failed; let a retry claim it again


class HandoffQueue(Protocol):
    def open(self, case_id: str, kind: str, detail: Mapping[str, str], again: bool = False) -> None:
        """One open task of a kind for each case: opening it again (a message run again after its turn failed) only
        brings its details up to date. `again`: a helper is closing the open one now, so this is a new task."""
        ...

    def purge(self, case_id: str) -> None: ...


class Timers(Protocol):
    def schedule(self, maker_id: str, name: str, seconds: int) -> None: ...


class AuditLog(Protocol):
    def record(self, case_id: str, kind: str, name: str) -> None: ...  # names only, never message text
    def purge(self, case_id: str) -> None: ...


class Meter(Protocol):
    def record(self, case_id: str, service: str, unit: str, quantity: float) -> None: ...


class CaseSpending(Protocol):
    """Whose case the paid calls are for: each call made inside for_case counts against that case's own limit too
    (runtime/spend.py)."""

    def for_case(self, case_id: str) -> AbstractContextManager[None]: ...


class NoCaseSpending:
    """For a runtime with no spend guard (the tests' fakes, the offline simulator): no case has a limit."""

    def for_case(self, case_id: str) -> AbstractContextManager[None]:
        return nullcontext()


class BatchLog(Protocol):
    """Each batch she labelled, kept while she has a case here: deleting her case deletes her batches."""

    def record(self, maker_id: str, case_id: str, batch: str, packed_on: str, shelf_life_days: int,
               label_hash: str) -> None: ...  # a batch she labels again keeps one entry, with the latest

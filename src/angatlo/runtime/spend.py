"""The spend guard: a daily cap on what the bot spends on Sarvam, and a limit on what each case may spend, so a
bug, a busy day or one maker who chats for hours cannot use up the team's credit.

Each paid call is priced before it is made and charged to a ledger (the SQLite spend table). A call made for a
case (SpendGuard.for_case, which the runtime opens around each of her turns) counts against that case too. A
call that would take the day's total past the cap, or her case's total past its limit, is refused with
BudgetReached, a PermanentError, and the runtime's own fallbacks take over: replies go out in English text
without a voice note, a voice note she sends gets "please type it", and her label photos go to a café helper,
with a word on why. The day is India's, midnight to midnight IST; a case's limit lasts as long as her case.
Fixed messages already kept (runtime/phrases.py) cost nothing, so they still go out in her language.

Prices are Sarvam's pay-as-you-go rates (sarvam.ai/api-pricing, read on 30 Nov 2026), rounded up to
whole paise per call, so the guard counts high rather than low:
- speech to text: Rs 0.49 a minute; a voice note is at most 30 s, so 25 paise a call;
- translation: Rs 2 per 1,000 characters;
- text to speech (Bulbul v3): Rs 3 per 1,000 characters;
- Document AI extraction: Rs 1 a page, one page a photo. A read takes a second job only when the first
  result is unusable, so each job is charged just before it is sent (ReadCharge): a read is charged for the
  jobs it sends, not for two at once.

A call that failed is not refunded, and a retry is charged again: the guard errs high, never low, as long as
Sarvam bills nothing for a request it turned away, which one charge may send up to three times
(adapters/http.py; Sarvam's docs do not say). A call Sarvam would refuse before any work (too long, an
unsupported language, an empty voice note) is not made, so it is not charged: the guard asks Sarvam's client
first, which keeps the one copy of those limits. The one it cannot tell is a WebM or MP4 voice note over 30
seconds (adapters/sarvam.py, check_audio).
"""
from __future__ import annotations

import logging
import math
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from angatlo.agent.india_time import INDIA
from angatlo.runtime.ports import (
    CASE_LIMIT,
    DAY_LIMIT,
    BudgetReached,
    Media,
    SpeechToText,
    TextToSpeech,
    Transcript,
    Translator,
)

LOG = logging.getLogger(__name__)
STT_PAISE_PER_CALL = 25
TRANSLATE_PAISE_PER_1000_CHARACTERS = 200
TTS_PAISE_PER_1000_CHARACTERS = 300
DOC_AI_PAISE_PER_PAGE = 100
DOC_AI_SERVICE = "sarvam_doc_ai"
# The case the calls of this thread are for, while the runtime handles her turn (SpendGuard.for_case). A context
# variable belongs to the thread that set it, so workers handling other makers at the same time never see it.
_CASE: ContextVar[str] = ContextVar("angatlo_spend_case", default="")


class Ledger(Protocol):
    def charge(self, service: str, paise: int, case_id: str = "") -> None: ...

    def spent_since(self, since: datetime) -> int: ...

    def spent_on_case(self, case_id: str) -> int: ...


class Voice(SpeechToText, TextToSpeech, Translator, Protocol):
    """Sarvam's voice and translation client (adapters.sarvam.SarvamClient). Each check raises PermanentError
    for a call Sarvam would refuse."""

    def check_audio(self, audio: Media) -> None: ...

    def check_speech(self, text: str, language: str) -> None: ...

    def check_translation(self, text: str, source: str, target: str) -> None: ...


def start_of_indian_day(now: datetime) -> datetime:
    return now.astimezone(INDIA).replace(hour=0, minute=0, second=0, microsecond=0)


class SpendGuard:
    """Charges each paid call before it is made, or refuses it once the day's cap, or her case's limit, would be
    passed. Without `case_rupees` no case has a limit of its own. Safe to share between threads: the checks and
    the charge happen together."""

    def __init__(self, ledger: Ledger, daily_rupees: Decimal, clock: Callable[[], datetime],
                 case_rupees: Decimal | None = None) -> None:
        self._ledger = ledger
        self._cap = int(daily_rupees * 100)
        self._case_cap = None if case_rupees is None else int(case_rupees * 100)
        self._clock = clock
        self._guard = threading.Lock()

    @contextmanager
    def for_case(self, case_id: str) -> Iterator[None]:
        """Each call made inside, on this thread, is for her case: it counts against her case's limit too."""
        token = _CASE.set(case_id)
        try:
            yield
        finally:
            _CASE.reset(token)

    def charge(self, service: str, paise: int) -> None:
        case_id = _CASE.get()
        with self._guard:
            spent = self.spent_today()
            if spent + paise > self._cap:
                LOG.warning("Sarvam call refused: the daily spend cap is reached",
                            extra={"service": service, "spent_paise": spent, "cap_paise": self._cap})
                raise BudgetReached(service, DAY_LIMIT)
            if case_id and self._case_cap is not None:
                on_case = self._ledger.spent_on_case(case_id)
                if on_case + paise > self._case_cap:
                    LOG.warning("Sarvam call refused: the case's spend limit is reached",
                                extra={"service": service, "spent_paise": on_case, "limit_paise": self._case_cap})
                    raise BudgetReached(service, CASE_LIMIT)
            self._ledger.charge(service, paise, case_id)

    def spent_today(self) -> int:
        return self._ledger.spent_since(start_of_indian_day(self._clock()))


class GuardedVoice:
    """Speech to text, text to speech and translation, each call charged to the guard first, once Sarvam's
    client has said it would take it."""

    def __init__(self, voice: Voice, guard: SpendGuard) -> None:
        self._voice = voice
        self._guard = guard

    def transcribe(self, audio: Media) -> Transcript:
        self._voice.check_audio(audio)
        self._guard.charge("sarvam_stt", STT_PAISE_PER_CALL)
        return self._voice.transcribe(audio)

    def speak(self, text: str, language: str) -> Media:
        self._voice.check_speech(text, language)
        self._guard.charge("sarvam_tts", _per_characters(text, TTS_PAISE_PER_1000_CHARACTERS))
        return self._voice.speak(text, language)

    def translate(self, text: str, source: str, target: str) -> str:
        self._voice.check_translation(text, source, target)
        if source != target:  # the same language needs no call, so it costs nothing
            self._guard.charge("sarvam_translate", _per_characters(text, TRANSLATE_PAISE_PER_1000_CHARACTERS))
        return self._voice.translate(text, source, target)


class ReadCharge:
    """Given to the label reader (adapters/label_reader_sarvam.py), which calls it just before it sends each
    Document AI job for her photos: the job is charged to the guard, a page a photo, or refused. A read whose first
    job gives a usable result is charged once; until 15 Dec every read was charged for two jobs up front."""

    def __init__(self, guard: SpendGuard) -> None:
        self._guard = guard

    def __call__(self, pages: int) -> None:
        self._guard.charge(DOC_AI_SERVICE, pages * DOC_AI_PAISE_PER_PAGE)


def _per_characters(text: str, paise_per_1000: int) -> int:
    return math.ceil(len(text) * paise_per_1000 / 1000)

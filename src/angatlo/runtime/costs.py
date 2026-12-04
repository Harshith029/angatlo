"""What a case cost and how long it took, from what the bot keeps: the usage table (SqliteMeter), and her
case's steps (SqliteAudit) while she still has a case.

Each service a case used is priced at the spend guard's rates (runtime/spend.py), and every figure errs
high, so it reads "at most":
- a voice note is priced at 25 paise, Sarvam's price for the longest one it takes (30 s);
- a label read is priced for every job it may take, though the second runs only when the first fails;
- a message's translation and voice are counted even when the phrase cache served them for free
  (runtime/phrases.py);
- each service's line is rounded up to the paisa.
The spend guard's own ledger cannot say which case a call was for; this can.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, Decimal
from types import MappingProxyType

from angatlo.runtime.spend import (
    DOC_AI_PAISE_PER_PAGE,
    STT_PAISE_PER_CALL,
    TRANSLATE_PAISE_PER_1000_CHARACTERS,
    TTS_PAISE_PER_1000_CHARACTERS,
)

Usage = Mapping[tuple[str, str], float]  # (service, unit): how much, as SqliteMeter adds it up
Step = tuple[str, str, str]  # (UTC time, kind, name), as SqliteAudit keeps it
PHOTOS = ("label_reader", "photos")
VOICE_NOTES = ("sarvam_stt", "calls")
TRANSLATED = ("sarvam_translate", "characters")
SPOKEN = ("sarvam_tts", "characters")
PAISA = Decimal("0.01")
SENT = "say"  # the audit's kind for a message that reached her
LABEL_READY, LISTING_PASSES, SUBMITTED = "label_ready", "listing_passes", "submitted"  # the messages that mark
# her corrected label, her listing passing the check, and her test listing saved (agent/messages.py)
USAGE_LABELS = MappingProxyType({
    PHOTOS: "Label photos read",
    VOICE_NOTES: "Voice notes heard",
    TRANSLATED: "Characters translated",
    SPOKEN: "Characters spoken",
})
_PAISE_PER_UNIT = MappingProxyType({  # a label photo's price depends on the jobs a read may take
    VOICE_NOTES: Decimal(STT_PAISE_PER_CALL),
    TRANSLATED: Decimal(TRANSLATE_PAISE_PER_1000_CHARACTERS) / 1000,
    SPOKEN: Decimal(TTS_PAISE_PER_1000_CHARACTERS) / 1000,
})


def price_of(key: tuple[str, str], quantity: float, read_jobs: int) -> Decimal | None:
    """At most what this much of one service cost, in rupees rounded up to the paisa; None for a service
    with no price here."""
    if key == PHOTOS:
        paise = Decimal(DOC_AI_PAISE_PER_PAGE * read_jobs)
    elif key in _PAISE_PER_UNIT:
        paise = _PAISE_PER_UNIT[key]
    else:
        return None
    return (paise * Decimal(str(quantity)) / 100).quantize(PAISA, rounding=ROUND_CEILING)


def priced(usage: Usage, read_jobs: int) -> Decimal:
    """At most what a case cost, in rupees: its services' lines added up. A service with no price adds
    nothing, and unpriced() names it."""
    lines = (price_of(key, quantity, read_jobs) for key, quantity in usage.items())
    return sum((line for line in lines if line is not None), Decimal("0.00"))


def unpriced(usage: Usage) -> list[tuple[str, str]]:
    """The services used that have no price here, so a new one is shown, never counted as free."""
    return [key for key in usage if key != PHOTOS and key not in _PAISE_PER_UNIT]


def time_to(steps: Sequence[Step], message: str) -> timedelta | None:
    """From her case's first step to the first time `message` reached her; None if it never has."""
    if not steps:
        return None
    for at, kind, name in steps:
        if kind == SENT and name == message:
            return datetime.fromisoformat(at) - datetime.fromisoformat(steps[0][0])
    return None


def took(steps: Sequence[Step], message: str) -> str:
    """How long `message` took to reach her, in words, or "not yet"."""
    taken = time_to(steps, message)
    return duration_words(taken) if taken is not None else "not yet"


def quantity_words(quantity: float) -> str:
    """A count as a helper reads it: "4,000", or "2.50" for a part of one."""
    return f"{quantity:,.0f}" if float(quantity).is_integer() else f"{quantity:,.2f}"


def duration_words(delta: timedelta) -> str:
    """A time as a helper reads it: "45 s", "42 min 30 s", "26 h 5 min"."""
    seconds = int(delta.total_seconds())
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    if hours:
        return f"{hours} h {minutes} min" if minutes else f"{hours} h"
    if minutes:
        return f"{minutes} min {seconds} s" if seconds else f"{minutes} min"
    return f"{seconds} s"

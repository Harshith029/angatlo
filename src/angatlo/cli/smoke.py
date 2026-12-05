"""The live smoke test: one real call to each paid Sarvam service the bot uses, through its own spend guard.

    python -m angatlo.cli.smoke [--db PATH]

Run it before each live session (the user tests, the finale), once `python -m angatlo.cli.check` passes.
Four checks, each printed as it ends, with how long it took:
1. translate an English sentence into Telugu, as each of the bot's messages to a Telugu maker is;
2. speak Telugu, in the channel's format: mp3 for the web chat, Ogg Opus for WhatsApp;
3. hear that voice back (speech to text), as her voice notes are heard;
4. read a test label drawn here, with known lines, as her label photos are read (Document AI).
The test label is drawn anew each run, with the time on it, so Document AI reads it afresh instead of
returning an earlier job (the reader's idempotency key comes from the photo). It names no maker and
carries no FSSAI logo: the logo is only ever the official file.

It costs about Rs 2.40, most of it Document AI, charged for both jobs a read may take. Every call is
charged to the bot's own ledger, in its database (--db, by default the one the bot uses), so the day's cap
(SARVAM_DAILY_RUPEES) holds for the bot and this test together; once it is reached, the checks fail
without calling Sarvam.

WhatsApp is not called. In web mode it is off; in WhatsApp mode only a message from a phone shows that
Meta delivers the bot's replies (cli/check.py says why). The key is never printed. Exit 0 when every
check passes, 1 when one does not or nothing could be sent.
"""
from __future__ import annotations

import argparse
import io
import logging
import re
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import TypeVar

import httpx
from PIL import Image, ImageDraw, ImageFont

from angatlo.adapters.label_reader import ReadingError
from angatlo.adapters.label_reader_sarvam import ATTEMPTS, SarvamLabelReader, SarvamReaderConfig
from angatlo.adapters.sarvam import SarvamClient
from angatlo.agent.india_time import INDIA
from angatlo.agent.messages import FIRST_MESSAGES
from angatlo.languages import script_language
from angatlo.models import LabelReading
from angatlo.runtime.ports import Media, ServiceError
from angatlo.runtime.spend import GuardedReader, GuardedVoice, SpendGuard
from angatlo.runtime.sqlite_store import Database, SqliteSpend, default_path
from angatlo.settings import ConfigError, Settings

ENGLISH, TELUGU = "en-IN", "te-IN"
TO_TRANSLATE = "Your new label is ready to print."
TO_SPEAK = FIRST_MESSAGES[TELUGU]  # what a Telugu maker's first message says
FSSAI_NUMBER = "20123456789012"  # the tests' own number, in the 14-digit form FSSAI gives
NET_QUANTITY = "200 g"
# NET_QUANTITY read as its own number, spaced or not, in any case: "Net Wt. 200g" is right, "1200 g" is not
NET_QUANTITY_READ = re.compile(r"(?<![\d,])" + r"\s*".join(map(re.escape, NET_QUANTITY.split())), re.IGNORECASE)
LABEL_SIZE = (1300, 1200)  # pixels, as large and clear as a good phone photo
MARGIN, LINE_HEIGHT, TEXT_SIZE = 60, 100, 44
OK, FAILED, SKIPPED = "ok", "FAILED", "skipped"
CHECKS = ("Translate into Telugu", "Speak Telugu", "Hear it back", "Read a test label")
AUDIO_KINDS = {"audio/mpeg": "an mp3", "audio/ogg": "an Ogg Opus voice note"}
NOTHING_SENT = "Nothing was sent."
WEB_NOTE = "WhatsApp is off in web mode, so it was not called. Open the web chat on a phone to check the page."
WHATSAPP_NOTE = ("WhatsApp was not called. Send the bot one message from a phone: Meta can hold back its replies in "
                 "ways no check can see (python -m angatlo.cli.check checks Meta's keys).")
CAP_ADVICE = ("The day's Sarvam cap is reached, so those checks sent nothing. It starts again at midnight, India "
              "time; to raise it, set SARVAM_DAILY_RUPEES in .env and restart the bot.")

T = TypeVar("T")
Clock = Callable[[], datetime]
Outcome = tuple[bool, str, T]  # passed, what was seen, and what a later check needs


@dataclass(frozen=True)
class Check:
    name: str
    status: str  # OK, FAILED or SKIPPED
    detail: str
    seconds: float = 0.0


def utc_now() -> datetime:
    return datetime.now(UTC)


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None,
         http: httpx.Client | None = None, now: Clock = utc_now) -> int:
    """`env` and `http` stand in for .env and Sarvam in tests; without them the real ones are used."""
    args = _parser().parse_args(argv)
    try:
        settings = Settings.from_env(env)
    except ConfigError as error:
        return _fail(f"{error}. {NOTHING_SENT}")
    except OSError as error:
        return _fail(f"The .env file could not be read ({type(error).__name__}). {NOTHING_SENT}")
    try:
        database = Database(args.db or default_path())
    except ServiceError as error:
        return _fail(f"The bot's database did not open ({error}). {NOTHING_SENT}")
    try:
        return _smoke(settings, database, http, now)
    finally:
        database.close()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m angatlo.cli.smoke",
                                     description="One real call to each paid Sarvam service the bot uses.")
    parser.add_argument("--db", type=Path, help="the bot's database, for its spend ledger (default: the bot's own)")
    return parser


def _smoke(settings: Settings, database: Database, http: httpx.Client | None, now: Clock) -> int:
    guard = SpendGuard(SqliteSpend(database, clock=now), settings.sarvam_daily_rupees, clock=now)
    try:
        before = guard.spent_today()
    except ServiceError as error:
        return _fail(f"The bot's spend ledger could not be read ({error}). {NOTHING_SENT}")
    print(f"Angatlo's smoke test, in {settings.channel} mode: one real call to each paid Sarvam service, "
          "about Rs 2.40.")
    sarvam = SarvamClient(settings.sarvam(), http=http)
    reader = SarvamLabelReader(SarvamReaderConfig(settings.sarvam_api_key), http=http)
    try:
        checks = run_checks(GuardedVoice(sarvam, guard), GuardedReader(reader, guard, jobs_per_read=ATTEMPTS),
                            drawn_at=now())
    finally:
        sarvam.close()
        reader.close()
    print(WHATSAPP_NOTE if settings.channel == "whatsapp" else WEB_NOTE)
    after = guard.spent_today()
    print(f"Sarvam spend today: {_rupees(after)} of Rs {settings.sarvam_daily_rupees}; "
          f"this test: {_rupees(after - before)} at most.")
    if any("spend cap" in check.detail for check in checks):
        print(CAP_ADVICE)
    failed = sum(check.status != OK for check in checks)
    if failed:
        print(f"{failed} of {len(checks)} checks did not pass.")
        return 1
    print(f"All {len(checks)} checks passed.")
    return 0


def run_checks(voice: GuardedVoice, reader: GuardedReader, drawn_at: datetime) -> tuple[Check, ...]:
    """The four checks in turn, each printed as it ends. Hearing needs the voice that speaking made."""
    translated, _ = _timed(CHECKS[0], partial(_translate, voice))
    print(_line(translated))
    spoken, audio = _timed(CHECKS[1], partial(_speak, voice))
    print(_line(spoken))
    if audio is None:
        heard = Check(CHECKS[2], SKIPPED, "there is no voice to hear")
    else:
        heard, _ = _timed(CHECKS[2], partial(_hear, voice, audio))
    print(_line(heard))
    read, _ = _timed(CHECKS[3], partial(_read, reader, drawn_at))
    print(_line(read))
    return translated, spoken, heard, read


def _timed(name: str, action: Callable[[], Outcome[T]]) -> tuple[Check, T | None]:
    """The check's outcome and how long it took. Only a service's own failures are caught: any other
    error is a fault in this code, and stops the test."""
    started = time.monotonic()
    try:
        passed, detail, value = action()
    except (ServiceError, ReadingError) as error:
        return Check(name, FAILED, f"{type(error).__name__}: {error}", time.monotonic() - started), None
    return Check(name, OK if passed else FAILED, detail, time.monotonic() - started), value if passed else None


def _translate(voice: GuardedVoice) -> Outcome[None]:
    telugu = voice.translate(TO_TRANSLATE, ENGLISH, TELUGU)
    letters = sum(not char.isspace() for char in telugu)
    if script_language(telugu) != TELUGU:
        return False, f"the reply is not in Telugu script ({letters} letters)", None
    return True, f"{letters} letters in Telugu script", None


def _speak(voice: GuardedVoice) -> Outcome[Media]:
    audio = voice.speak(TO_SPEAK, TELUGU)
    kind = AUDIO_KINDS.get(audio.mime_type, audio.mime_type)
    return bool(audio.data), f"{kind} of {max(1, round(len(audio.data) / 1024))} KB", audio


def _hear(voice: GuardedVoice, audio: Media) -> Outcome[None]:
    heard = voice.transcribe(audio)
    words = " ".join(heard.english.split())
    if not words:
        return False, "nothing was heard", None
    if heard.language != TELUGU:
        return False, f"heard as {heard.language or 'no language'}, not Telugu: {words!r}", None
    return True, f"heard as Telugu: {words!r}", None


def _read(reader: GuardedReader, drawn_at: datetime) -> Outcome[None]:
    wrong = misread(reader.read([drawn_label(drawn_at)]))
    if wrong:
        return False, "; ".join(wrong), None
    return True, "the FSSAI number and net quantity were read right", None


def misread(reading: LabelReading) -> list[str]:
    """What the reader got wrong of the two lines checked: the FSSAI number, read exactly, and the net quantity
    (NET_QUANTITY_READ)."""
    wrong = []
    if "".join(reading.fssai_number.split()) != FSSAI_NUMBER:
        wrong.append(f"FSSAI number read as {reading.fssai_number!r}, not {FSSAI_NUMBER!r}")
    if not NET_QUANTITY_READ.search(reading.net_quantity):
        wrong.append(f"net quantity read as {reading.net_quantity!r}, not {NET_QUANTITY!r}")
    return wrong


def drawn_label(drawn_at: datetime) -> Media:
    """The test label as a PNG photo: black print on white."""
    picture = Image.new("RGB", LABEL_SIZE, "white")
    pen = ImageDraw.Draw(picture)
    font = ImageFont.load_default(size=TEXT_SIZE)
    for row, line in enumerate(label_lines(drawn_at)):
        pen.text((MARGIN, MARGIN + row * LINE_HEIGHT), line, fill="black", font=font)
    out = io.BytesIO()
    picture.save(out, "PNG")
    return Media("", "image/png", out.getvalue())


def label_lines(drawn_at: datetime) -> tuple[str, ...]:
    return (
        "TEST LABEL - not a real product",
        f"Drawn {drawn_at.astimezone(INDIA):%d %b %Y, %H:%M:%S} for Angatlo's smoke test",
        "Sambar Powder",
        "Ingredients: Coriander, Red chilli, Toor dal",
        f"Net Quantity: {NET_QUANTITY}",
        "MRP Rs 90.00 (incl. of all taxes)",
        f"FSSAI Lic. No. {FSSAI_NUMBER}",
        "Batch No. SMOKE-1",
        "Packed on: 01/12/2026",
        "Best before 4 months from packing",
        "Store in a cool, dry place",
    )


def _line(check: Check) -> str:
    took = "" if check.status == SKIPPED else f"{check.seconds:.1f} s"
    return f"{check.status:<8}{check.name:<23}{took:>8}  {check.detail}"


def _rupees(paise: int) -> str:
    return f"Rs {Decimal(paise) / 100:.2f}"


def _fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


if __name__ == "__main__":
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")  # what was heard or read may be in any script
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")  # the clients' warnings show
    sys.exit(main())

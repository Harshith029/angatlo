"""A fake for every port, for the tests and the offline simulator.

Each fake can be scripted to fail, so the failure paths are tested as carefully as the happy path.
The in-memory stores (cases, inbox, handoffs, timers, audit, meter) lock around their state, so the
real server can run several makers at once on them until the SQLite stores land.
"""
from __future__ import annotations

import itertools
import threading
from collections import Counter, deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime

from angatlo.agent.policy import DEFAULT_POLICY, Policy
from angatlo.agent.state import Case
from angatlo.models import LabelReading, Product
from angatlo.runtime.answers import RuleAnswerParser
from angatlo.runtime.engine import Runtime, Services
from angatlo.runtime.ports import (
    ConflictError,
    ListingChecker,
    Media,
    OutgoingButton,
    PermanentError,
    PhotoQuality,
    Transcript,
)


class FakeMessenger:
    def __init__(self) -> None:
        self.outbox: list[tuple[str, str, str, tuple[str, ...]]] = []  # (to, kind, text or mime, button ids)
        self.fail_sends_with: Exception | None = None
        self.fail_media_with: Exception | None = None  # only files fail; her texts still go out
        self.media: dict[str, Media] = {}  # files she "sent", for tests that need real bytes (a real photo check)
        self.sent_media: list[tuple[str, Media]] = []  # files sent to her, bytes and all
        self.unreachable: set[str] = set()  # makers on the channel that is off, as WhatsApp's are in web mode

    def reaches(self, maker_id: str) -> bool:
        return maker_id not in self.unreachable

    def _record(self, to: str, kind: str, content: str, buttons: tuple[str, ...] = ()) -> str:
        if self.fail_sends_with is not None:
            raise self.fail_sends_with
        self.outbox.append((to, kind, content, buttons))
        return f"out.{len(self.outbox)}"

    def send_text(self, to: str, text: str) -> str:
        return self._record(to, "text", text)

    def send_buttons(self, to: str, body: str, buttons: Sequence[OutgoingButton]) -> str:
        return self._record(to, "buttons", body, tuple(b.id for b in buttons))

    def send_media(self, to: str, media: Media, caption: str = "") -> str:
        if self.fail_media_with is not None:
            raise self.fail_media_with
        sent = self._record(to, "media", media.mime_type)
        self.sent_media.append((to, media))
        return sent

    def fetch_media(self, media_id: str) -> Media:
        return self.media.get(media_id) or Media(media_id, "application/octet-stream", media_id.encode())

    def last_buttons(self, to: str) -> list[str]:
        return list(next(b for t, kind, _, b in reversed(self.outbox) if t == to and kind == "buttons"))

    def texts(self, to: str) -> list[str]:
        return [content for t, kind, content, _ in self.outbox if t == to and kind in ("text", "buttons")]

    def media_kinds(self, to: str) -> list[str]:
        return [content for t, kind, content, _ in self.outbox if t == to and kind == "media"]


class FakeSpeechToText:
    def __init__(self) -> None:
        self._heard: dict[str, Transcript] = {}

    def will_hear(self, media_id: str, transcript: Transcript) -> None:
        self._heard[media_id] = transcript

    def transcribe(self, audio: Media) -> Transcript:
        if audio.media_id not in self._heard:
            raise PermanentError("no transcript scripted for this voice note")
        return self._heard[audio.media_id]


class FakeTextToSpeech:
    def __init__(self) -> None:
        self.languages: set[str] = set()
        self._ids = itertools.count(1)

    def speak(self, text: str, language: str) -> Media:
        self.languages.add(language)
        return Media(f"tts-{next(self._ids)}", "audio/ogg")


class IdentityTranslator:
    def translate(self, text: str, source: str, target: str) -> str:
        return text


class RecordingTranslator:
    """Gives the text back unchanged, unless a test scripted its English; records every call, so a test can
    show what was sent to translation and when."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._english: dict[str, str] = {}
        self.calls: list[tuple[str, str, str]] = []  # (text, source, target)

    def will_translate(self, text: str, english: str) -> None:
        with self._lock:
            self._english[text] = english

    def translate(self, text: str, source: str, target: str) -> str:
        with self._lock:
            self.calls.append((text, source, target))
            return self._english.get(text, text) if target.startswith("en") else text


class FakePhotoQuality:
    def __init__(self) -> None:
        self._problems: dict[str, str] = {}

    def mark(self, media_id: str, problem: str) -> None:
        self._problems[media_id] = problem

    def problem(self, photo: Media) -> str:
        return self._problems.get(photo.media_id, "")


class ScriptedLabelReader:
    def __init__(self) -> None:
        self._script: deque[LabelReading | Exception] = deque()
        self.calls: list[tuple[str, ...]] = []

    def will_return(self, *results: LabelReading | Exception) -> None:
        """Replace the script: each read takes the next result, raising it if it is an error."""
        self._script = deque(results)

    def read(self, photos: Sequence[Media]) -> LabelReading:
        self.calls.append(tuple(photo.media_id for photo in photos))
        if not self._script:
            raise PermanentError("no label reading scripted")
        result = self._script.popleft()
        if isinstance(result, Exception):
            raise result
        return result


class FakeRenderer:
    def __init__(self) -> None:
        self.rendered = 0
        self.fail_with: Exception | None = None

    def render(self, maker_id: str, reading: LabelReading, product: Product, label_hash: str) -> tuple[Media, Media]:
        if self.fail_with is not None:
            raise self.fail_with
        self.rendered += 1
        return Media(f"png-{self.rendered}", "image/png"), Media(f"pdf-{self.rendered}", "application/pdf")

    def load(self, maker_id: str, media_id: str) -> Media:
        return Media(media_id, "image/png" if media_id.startswith("png-") else "application/pdf")


class FakeListingChecker:
    def __init__(self) -> None:
        self._script: deque[tuple[str, ...] | Exception] = deque()

    def will_return(self, *results: tuple[str, ...] | Exception) -> None:
        self._script = deque(results)

    def check(self, maker_id: str, listing: Mapping[str, str]) -> tuple[str, ...]:
        result = self._script.popleft() if self._script else ()
        if isinstance(result, Exception):
            raise result
        return result


class FakeSubmitter:
    """Idempotent like a real seller app: the same key always gets the same reference."""

    def __init__(self) -> None:
        self._references: dict[str, str] = {}
        self.fail_with: Exception | None = None

    def submit(self, maker_id: str, idempotency_key: str, listing: Mapping[str, str]) -> str:
        if self.fail_with is not None:
            raise self.fail_with
        return self._references.setdefault(idempotency_key, f"SANDBOX-{len(self._references) + 1}")


class InMemoryCaseStore:
    def __init__(self) -> None:
        self._cases: dict[str, Case] = {}
        self._guard = threading.Lock()

    def load(self, maker_id: str) -> Case | None:
        with self._guard:
            return self._cases.get(maker_id)

    def save(self, case: Case, expected_version: int) -> Case:
        with self._guard:
            current = self._cases.get(case.maker_id)
            if (current.version if current else 0) != expected_version:
                raise ConflictError(case.case_id)
            saved = replace(case, version=expected_version + 1)
            self._cases[case.maker_id] = saved
            return saved

    def purge(self, maker_id: str) -> None:
        with self._guard:
            self._cases.pop(maker_id, None)


class InMemoryInbox:
    def __init__(self) -> None:
        self._seen: set[str] = set()
        self._guard = threading.Lock()

    def accept(self, message_id: str) -> bool:
        with self._guard:
            if message_id in self._seen:
                return False
            self._seen.add(message_id)
            return True

    def release(self, message_id: str) -> None:
        with self._guard:
            self._seen.discard(message_id)


class RecordingHandoffs:
    """Every call, in order, also one that the real queue (SqliteHandoffs) takes as a task already open."""

    def __init__(self) -> None:
        self.opened: list[tuple[str, str, dict[str, str]]] = []
        self.fail_with: Exception | None = None
        self._guard = threading.Lock()

    def open(self, case_id: str, kind: str, detail: Mapping[str, str], again: bool = False) -> None:
        if self.fail_with is not None:
            raise self.fail_with
        with self._guard:
            self.opened.append((case_id, kind, dict(detail)))

    def purge(self, case_id: str) -> None:
        with self._guard:
            self.opened = [entry for entry in self.opened if entry[0] != case_id]


class ManualTimers:
    """Records timers; tests fire them by hand with Runtime.fire_timer."""

    def __init__(self) -> None:
        self.scheduled: list[tuple[str, str, int]] = []
        self.fail_with: Exception | None = None
        self._guard = threading.Lock()

    def schedule(self, maker_id: str, name: str, seconds: int) -> None:
        if self.fail_with is not None:
            raise self.fail_with
        with self._guard:
            self.scheduled.append((maker_id, name, seconds))


class RecordingAudit:
    def __init__(self) -> None:
        self.rows: list[tuple[str, str, str]] = []
        self._guard = threading.Lock()

    def record(self, case_id: str, kind: str, name: str) -> None:
        with self._guard:
            self.rows.append((case_id, kind, name))

    def purge(self, case_id: str) -> None:
        with self._guard:
            self.rows = [row for row in self.rows if row[0] != case_id]

    def said(self, case_id: str) -> list[str]:
        return [name for case, kind, name in self.rows if case == case_id and kind == "say"]


class RecordingMeter:
    def __init__(self) -> None:
        self._totals: Counter[tuple[str, str]] = Counter()
        self._guard = threading.Lock()

    def record(self, case_id: str, service: str, unit: str, quantity: float) -> None:
        with self._guard:
            self._totals[(service, unit)] += quantity

    def total(self, service: str, unit: str) -> float:
        return self._totals[(service, unit)]


class RecordingSpending:
    """The CaseSpending port: the case each turn's paid calls are for, while it runs (`current`), and each case
    opened, in order (`entered`)."""

    def __init__(self) -> None:
        self.current = ""
        self.entered: list[str] = []

    @contextmanager
    def for_case(self, case_id: str) -> Iterator[None]:
        before, self.current = self.current, case_id
        self.entered.append(case_id)
        try:
            yield
        finally:
            self.current = before


class RecordingBatches:
    """Her batch log, as a list: (maker, case, batch, packed on, shelf life days, label hash), one entry a batch."""

    def __init__(self) -> None:
        self.kept: list[tuple[str, str, str, str, int, str]] = []
        self.fail_with: Exception | None = None
        self._guard = threading.Lock()

    def record(self, maker_id: str, case_id: str, batch: str, packed_on: str, shelf_life_days: int,
               label_hash: str) -> None:
        if self.fail_with is not None:
            raise self.fail_with
        entry = (maker_id, case_id, batch, packed_on, shelf_life_days, label_hash)
        with self._guard:  # labelled again: the same entry, in its place, with the latest
            if any((kept[0], kept[2]) == (maker_id, batch) for kept in self.kept):
                self.kept = [entry if (kept[0], kept[2]) == (maker_id, batch) else kept for kept in self.kept]
            else:
                self.kept = [*self.kept, entry]


class FakeWorld:
    """Every fake wired into a Runtime, with handles for tests to script and inspect."""

    def __init__(self, clock: Callable[[], datetime], checker: ListingChecker | None = None,
                 policy: Policy = DEFAULT_POLICY, photo_quality: PhotoQuality | None = None) -> None:
        self.messenger, self.stt, self.tts = FakeMessenger(), FakeSpeechToText(), FakeTextToSpeech()
        self.translator = RecordingTranslator()
        self.photo_quality, self.reader, self.renderer = FakePhotoQuality(), ScriptedLabelReader(), FakeRenderer()
        self.checker, self.submitter = checker or FakeListingChecker(), FakeSubmitter()
        self.store, self.inbox, self.handoffs = InMemoryCaseStore(), InMemoryInbox(), RecordingHandoffs()
        self.timers, self.audit, self.meter = ManualTimers(), RecordingAudit(), RecordingMeter()
        self.batches, self.spending = RecordingBatches(), RecordingSpending()
        case_ids = itertools.count(1)
        services = Services(
            messenger=self.messenger, stt=self.stt, tts=self.tts, translator=self.translator,
            photo_quality=photo_quality or self.photo_quality, reader=self.reader, parser=RuleAnswerParser(),
            renderer=self.renderer,
            checker=self.checker, submitter=self.submitter, store=self.store, inbox=self.inbox,
            handoffs=self.handoffs, timers=self.timers, audit=self.audit, meter=self.meter, batches=self.batches,
            spending=self.spending,
        )
        self.runtime = Runtime(services, clock=clock, policy=policy, new_case_id=lambda: f"case-{next(case_ids)}")

    def case(self, maker_id: str) -> Case:
        found = self.store.load(maker_id)
        if found is None:
            raise KeyError(maker_id)
        return found

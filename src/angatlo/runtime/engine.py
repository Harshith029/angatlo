"""Runs the decision core against the outside world.

For each message from her (WhatsApp or the web chat): claim it in the inbox (repeats are dropped), turn
it into a core event (speech to text, the photo gate, the answer parser), call `step()`, carry out the
commands through the ports, feed their results back as events, and save the case with optimistic locking.

Failure rules: an outside service failing never loses her message. A send that fails is logged
and audited as failed; anything unexpected releases the inbox claim so the message can be
retried, then propagates. Logs carry ids and error types only, never what she said. A maker the
channel in use cannot reach (Messenger.reaches) is sent nothing, and nothing is spent on her.
"""
from __future__ import annotations

import logging
import os
import threading
import traceback
import uuid
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from types import MappingProxyType

from angatlo.agent.core import FIRST_CONTACT, step
from angatlo.agent.events import (
    BatchNotSaved,
    ButtonIn,
    Command,
    Event,
    HelperResolved,
    Intent,
    LabelNotSent,
    LabelRead,
    NewChat,
    OpenHandoff,
    PhotoIn,
    Purge,
    ReadFailed,
    ReadLabel,
    RecordBatch,
    Rendered,
    RenderFailed,
    RenderLabel,
    Say,
    SendLabel,
    StartTimer,
    SubmitFailed,
    SubmitListing,
    Submitted,
    TextIn,
    TimerFired,
    Validated,
    ValidateListing,
    ValidatorDown,
)
from angatlo.agent.india_time import india_date
from angatlo.agent.policy import DEFAULT_POLICY, Policy
from angatlo.agent.questions import QUESTIONS
from angatlo.agent.state import Case, Stage
from angatlo.languages import asked_language, script_language
from angatlo.runtime.answers import NEW_CHAT_COMMAND, START_COMMAND
from angatlo.runtime.compose import ENGLISH, compose, is_english
from angatlo.runtime.ports import (
    AnswerParser,
    AuditLog,
    BatchLog,
    CaseStore,
    HandoffQueue,
    Inbound,
    InboundKind,
    Inbox,
    LabelReader,
    LabelRenderer,
    ListingChecker,
    ListingSubmitter,
    Messenger,
    Meter,
    PermanentError,
    PhotoQuality,
    ServiceError,
    SpeechToText,
    TemporaryError,
    TextToSpeech,
    Timers,
    Translator,
    WEB_MAKER,
)

LOG = logging.getLogger(__name__)
MAX_EVENTS_PER_TURN = 25  # a loop guard; a real turn needs fewer than ten
BEFORE_CONSENT = (*FIRST_CONTACT, Stage.CONSENT)  # she has not agreed: not yet asked, being asked, or said no
VALIDATOR_ERROR = "validator_error"  # the validator refused the request itself; a helper looks


@dataclass(frozen=True)
class Services:
    messenger: Messenger
    stt: SpeechToText
    tts: TextToSpeech
    translator: Translator
    photo_quality: PhotoQuality
    reader: LabelReader
    parser: AnswerParser
    renderer: LabelRenderer
    checker: ListingChecker
    submitter: ListingSubmitter
    store: CaseStore
    inbox: Inbox
    handoffs: HandoffQueue
    timers: Timers
    audit: AuditLog
    meter: Meter
    batches: BatchLog


class Runtime:
    def __init__(self, services: Services, clock: Callable[[], datetime], policy: Policy = DEFAULT_POLICY,
                 new_case_id: Callable[[], str] = lambda: uuid.uuid4().hex[:12]) -> None:
        self._s = services
        self._clock = clock
        self._policy = policy
        self._new_case_id = new_case_id
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._held: set[str] = set()  # claims a failure here could not let go (_let_go), until her message runs again
        self._held_guard = threading.Lock()

    # ---------- entry points ----------

    def handle(self, inbound: Inbound) -> None:
        """One WhatsApp message from her. Safe to call twice with the same message."""
        if not self._claim(inbound.message_id):
            LOG.info("duplicate message dropped", extra={"kind": inbound.kind.value})
            return
        try:
            with self._lock(inbound.maker_id):
                self._handle_claimed(inbound)
        except Exception as error:
            LOG.error("message failed", extra={"kind": inbound.kind.value, "error": type(error).__name__,
                                               "where": _where(error)})
            self._let_go(inbound.message_id)  # so the server's retry runs it again
            raise  # the real failure, not one from letting go: the server decides on it

    def fire_timer(self, maker_id: str, name: str) -> None:
        self._external(maker_id, TimerFired(name))

    def give_up(self, inbound: Inbound) -> None:
        """Her message failed and will not run again: ask her to send it again, so it is never lost unseen.
        If even that cannot reach her, a café helper is asked to contact her. The handoff carries her
        WhatsApp id, because a maker whose first message failed has no saved case to find her by."""
        with self._lock(inbound.maker_id):
            case = self._s.store.load(inbound.maker_id) or Case(case_id=self._new_case_id(), maker_id=inbound.maker_id)
            if not self._say(case, Say("try_again"), audit=True):
                detail = {"kind": inbound.kind.value, "maker_id": inbound.maker_id}
                self._quietly("handoff", lambda: self._s.handoffs.open(case.case_id, "message_lost", detail))

    def resolve_handoff(self, maker_id: str, kind: str, facts: Mapping[str, str]) -> None:
        """A café helper finished a handoff, with any facts they checked or entered."""
        self._external(maker_id, HelperResolved(kind, MappingProxyType(dict(facts))))

    # ---------- the loop ----------

    def _claim(self, message_id: str) -> bool:
        """Her message claimed, to run now: False when it ran before (a repeat). One whose failure here could not let
        go of its claim (_let_go) is claimed all the same: that claim is this run's own, from the try that failed.
        Once claimed, it is no longer kept in mind, even if the inbox claimed it afresh: letting go may have worked
        despite its error, and a claim kept in mind after her message ran would let a repeat of it run again."""
        claimed = self._s.inbox.accept(message_id)  # first: if this fails, the claim is still kept in mind
        with self._held_guard:
            held = message_id in self._held
            self._held.discard(message_id)
        return claimed or held

    def _let_go(self, message_id: str) -> None:
        """Her failed message's claim let go, so the server's retry claims it again. One that cannot be let go (SQLite
        busy) is kept in mind instead, so the retry still runs her message rather than dropping it as a repeat. Only
        until the bot stops: a start lets go of the claims of all the messages the intake journal still keeps
        (SqliteIntake.unfinished), and one it no longer keeps was handled or given up."""
        try:
            self._s.inbox.release(message_id)
        except ServiceError as error:
            with self._held_guard:
                self._held.add(message_id)
            LOG.error("a failed message's claim could not be let go", extra={"error": type(error).__name__})

    def _handle_claimed(self, inbound: Inbound) -> None:
        case = self._s.store.load(inbound.maker_id) or Case(case_id=self._new_case_id(), maker_id=inbound.maker_id)
        try:
            case, event = self._to_event(case, inbound)
        except TemporaryError:
            raise  # a passing failure (Sarvam busy): the server runs her message again, then asks her to resend it
        except ServiceError as error:
            LOG.warning("could not read message", extra={"kind": inbound.kind.value, "error": type(error).__name__})
            self._say(case, Say("not_understood"), audit=True)
            return
        self._run(case, event)

    def _external(self, maker_id: str, event: Event) -> None:
        with self._lock(maker_id):
            case = self._s.store.load(maker_id)
            if case is None:
                LOG.warning("event for an unknown case dropped", extra={"event": type(event).__name__})
                return
            self._run(case, event)

    def _run(self, case: Case, first: Event) -> None:
        expected_version = case.version
        events: deque[Event] = deque([first])
        handled, purged = 0, False
        closing = first.kind if isinstance(first, HelperResolved) else ""  # the kind of task a helper is closing now
        while events:
            handled += 1
            if handled > MAX_EVENTS_PER_TURN:
                raise RuntimeError("event loop guard tripped; the core and runtime disagree")
            event = events.popleft()
            before = case
            result = step(case, event, self._clock(), self._policy)
            case = result.case
            if not purged:
                self._s.audit.record(case.case_id, "event", type(event).__name__)
            for command in result.commands:
                if isinstance(command, Purge):
                    self._purge(case)
                    purged = True
                    continue
                follow_up = self._execute(case, command, audit=not purged, closing=closing)
                if follow_up is not None:
                    events.append(follow_up)
                if isinstance(follow_up, BatchNotSaved):  # the first command of her approval: nothing else has gone out
                    case = before  # so neither her approval nor a helper task of the step after it counts
                if isinstance(follow_up, BatchNotSaved | LabelNotSent):
                    break  # the core answers this next: nothing after it (the next question, the approve button) is said
        if purged:
            LOG.info("case deleted", extra={"event": type(first).__name__})
            return
        self._s.store.save(case, expected_version)
        LOG.info("case moved", extra={"event": type(first).__name__, "stage": case.stage.value})

    def _purge(self, case: Case) -> None:
        self._s.store.purge(case.maker_id)
        self._s.handoffs.purge(case.case_id)
        self._s.audit.purge(case.case_id)

    def _lock(self, maker_id: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(maker_id, threading.Lock())

    # ---------- inbound messages to core events ----------

    def _to_event(self, case: Case, inbound: Inbound) -> tuple[Case, Event]:
        if inbound.kind == InboundKind.BUTTON:
            return case, ButtonIn(inbound.button_id)
        if inbound.kind == InboundKind.IMAGE:
            photo = self._s.messenger.fetch_media(inbound.media_id)
            return case, PhotoIn(inbound.media_id, self._s.photo_quality.problem(photo))
        if inbound.kind == InboundKind.AUDIO:
            if case.stage in BEFORE_CONSENT:  # no voice leaves the phone before she agrees
                return case, TextIn(text="")
            transcript = self._s.stt.transcribe(self._s.messenger.fetch_media(inbound.media_id))
            self._meter_her_words(case, "sarvam_stt", "calls", 1)
            case = replace(case, language=transcript.language or case.language)
            return case, self._text_event(case, transcript.english or transcript.text)
        return self._typed(case, inbound.text)

    def _typed(self, case: Case, text: str) -> tuple[Case, Event]:
        """Her typed words. Her language follows the script she writes in (languages.py). Once she has agreed
        to start, words in an Indian script are read in English through Sarvam, as her voice notes are;
        before that, none of her words leave this laptop."""
        if text.strip() == NEW_CHAT_COMMAND and case.maker_id.startswith(WEB_MAKER):
            return case, NewChat()  # her page has asked her; WhatsApp has none to ask with, so it stays plain words there
        chosen = asked_language(text)
        if chosen:  # the same step again, in the language she picked
            return replace(case, language=chosen), self._text_event(case, START_COMMAND)
        written = script_language(text, now=case.language)
        if not written:
            return case, self._text_event(case, text)
        case = replace(case, language=written)
        if case.stage in BEFORE_CONSENT:
            return case, self._text_event(case, text)
        return case, self._text_event(case, text, self._english(case, text, written))

    def _english(self, case: Case, text: str, language: str) -> str:
        """Her words in English, or "" when they could not be translated: they are then read as typed, and
        the words the bot knows in her language (yes, no, delete...) still work."""
        try:
            english = self._s.translator.translate(text, language, ENGLISH)
        except ServiceError as error:
            LOG.warning("her words were not translated", extra={"error": type(error).__name__})
            return ""
        self._meter_her_words(case, "sarvam_translate", "characters", len(text))
        return english

    def _meter_her_words(self, case: Case, service: str, unit: str, quantity: float) -> None:
        """Sarvam's work on her words, counted once it has answered. A meter that fails is logged, and her turn goes
        on: her words are in hand, and running her message again for a passing failure would pay Sarvam for them a
        second time (CodeRabbit on #9)."""
        self._quietly("meter", lambda: self._s.meter.record(case.case_id, service, unit, quantity))

    def _text_event(self, case: Case, text: str, english: str = "") -> TextIn:
        question = QUESTIONS.get(case.pending) if case.pending else None
        read = english or text
        answer = self._s.parser.parse(read, question, india_date(self._clock()))  # her "today" is India's
        intent = self._s.parser.intent(text)
        if intent == Intent.ANSWER and english:
            intent = self._s.parser.intent(english)
        confirms = None
        if case.proposed is not None:  # "Is that correct?" awaits her: a plain yes or no works as its button
            confirms = self._s.parser.confirmation(read)
            if confirms is None and english:  # an odd translation: her own words ("ಹೌದು") may still say it
                confirms = self._s.parser.confirmation(text)
        return TextIn(text=read, answer=answer, intent=intent, confirms=confirms)

    # ---------- commands to the outside world ----------

    def _execute(self, case: Case, command: Command, audit: bool, closing: str) -> Event | None:
        if isinstance(command, Say):
            self._say(case, command, audit)
        elif isinstance(command, SendLabel):
            return self._send_label(case, command)
        elif isinstance(command, ReadLabel):
            return self._read(case, command)
        elif isinstance(command, RenderLabel):
            return self._render(case, command)
        elif isinstance(command, ValidateListing):
            return self._validate(case, command)
        elif isinstance(command, SubmitListing):
            return self._submit(case, command)
        elif isinstance(command, OpenHandoff):
            self._required("handoff", lambda: self._s.handoffs.open(case.case_id, command.kind, command.detail,
                                                                    again=command.kind == closing))
        elif isinstance(command, StartTimer):
            self._required("timer", lambda: self._s.timers.schedule(case.maker_id, command.name, command.seconds))
        elif isinstance(command, RecordBatch):
            return self._record_batch(case, command)
        else:
            raise TypeError(f"no runtime handler for {type(command).__name__}")
        return None

    @staticmethod
    def _required(what: str, action: Callable[[], object]) -> None:
        """Run an outside call her case cannot do without (a helper task, a timer that moves her on). A failure
        stops the turn before her case is saved, so the same message runs again whole (BUG-04)."""
        try:
            action()
        except ServiceError as error:
            LOG.error("required outside call failed", extra={"call": what, "error": type(error).__name__})
            raise

    @staticmethod
    def _quietly(what: str, action: Callable[[], object]) -> bool:
        """Run an outside call; log a service failure instead of losing the turn."""
        try:
            action()
        except ServiceError as error:
            LOG.error("outside call failed", extra={"call": what, "error": type(error).__name__})
            return False
        return True

    def _say(self, case: Case, say: Say, audit: bool) -> bool:
        """Send one message to her, as a voice note too in her language; True if the text went out. A maker this
        channel cannot reach (a WhatsApp maker while the web chat runs) is sent nothing, so nothing is spent on
        her, not even a translation; her timeline notes each message she did not get."""
        if not self._s.messenger.reaches(case.maker_id):
            LOG.info("message not sent: this channel does not reach her", extra={"reply": say.message})
            if audit:
                self._s.audit.record(case.case_id, "say_unreachable", say.message)
            return False
        composed = compose(say, case.language, self._s.translator, web=case.maker_id.startswith(WEB_MAKER))
        if composed.translated_characters:  # paid for whether or not the message then goes out
            self._s.meter.record(case.case_id, "sarvam_translate", "characters", composed.translated_characters)
        if composed.buttons:
            sent = self._quietly("send", lambda: self._s.messenger.send_buttons(case.maker_id, composed.body,
                                                                               composed.buttons))
        else:
            sent = self._quietly("send", lambda: self._s.messenger.send_text(case.maker_id, composed.body))
        if sent and not is_english(case.language):
            self._quietly("voice", lambda: self._speak(case, composed.body))
        if audit:
            self._s.audit.record(case.case_id, "say" if sent else "say_failed", say.message)
        return sent

    def _speak(self, case: Case, text: str) -> None:
        """Her language is known from a voice note, so the reply also goes out as a voice note."""
        voice = self._s.tts.speak(text, case.language)
        self._s.meter.record(case.case_id, "sarvam_tts", "characters", len(text))
        self._s.messenger.send_media(case.maker_id, voice)

    def _send_label(self, case: Case, command: SendLabel) -> Event | None:
        """The picture, then the sheet to print: each loaded from where her label was kept and uploaded. A maker
        this channel cannot reach gets neither; both stay kept with her label. A file that fails to reach her is
        LabelNotSent: she cannot approve a label she has not seen (BUG-02)."""
        if not self._s.messenger.reaches(case.maker_id):
            LOG.info("label not sent: this channel does not reach her")
            return None
        failed = [not self._quietly("send_label", lambda m=media_id: self._s.messenger.send_media(
            case.maker_id, self._s.renderer.load(case.maker_id, m))) for media_id in (command.png_id, command.pdf_id)]
        return LabelNotSent("send_failed") if any(failed) else None

    def _record_batch(self, case: Case, command: RecordBatch) -> Event | None:
        """Her batch log is a record she relies on: her approval is not final until it is kept (BUG-03)."""
        kept = self._quietly("batch", lambda: self._s.batches.record(
            case.maker_id, case.case_id, command.batch, command.packed_on, command.shelf_life_days,
            command.label_hash))
        return None if kept else BatchNotSaved("record_failed")

    def _read(self, case: Case, command: ReadLabel) -> Event:
        """Her label, read from her photos; on a failure the core reads again once, then hands it to a helper.
        A read is metered before it runs, as the spend guard charges it then: one that fails may still be paid
        for, and the figures err high (runtime/costs.py). Photos that could not be fetched reached no one."""
        try:
            photos = [self._s.messenger.fetch_media(m) for m in command.photo_ids]
        except ServiceError as error:
            return _read_failed(error, len(command.photo_ids))
        self._s.meter.record(case.case_id, "label_reader", "photos", len(photos))
        try:
            return LabelRead(self._s.reader.read(photos))
        except ServiceError as error:
            return _read_failed(error, len(photos))

    def _render(self, case: Case, command: RenderLabel) -> Event:
        try:
            png, pdf = self._s.renderer.render(case.maker_id, command.reading, command.product, command.label_hash)
        except ServiceError as error:  # the core hands her label to a café helper
            LOG.warning("label render failed", extra={"error": type(error).__name__})
            return RenderFailed(type(error).__name__)
        return Rendered(command.label_hash, png.media_id, pdf.media_id)

    def _validate(self, case: Case, command: ValidateListing) -> Event:
        try:
            return Validated(self._s.checker.check(case.maker_id, command.listing))
        except PermanentError:
            return Validated((VALIDATOR_ERROR,))  # retrying will not help; the core hands it to a helper
        except ServiceError as error:
            return ValidatorDown(type(error).__name__)

    def _submit(self, case: Case, command: SubmitListing) -> Event:
        try:
            return Submitted(self._s.submitter.submit(case.maker_id, command.idempotency_key, command.listing))
        except ServiceError as error:  # the core hands her listing to a café helper
            LOG.warning("listing submit failed", extra={"error": type(error).__name__})
            return SubmitFailed(type(error).__name__)


def _read_failed(error: ServiceError, photos: int) -> ReadFailed:
    LOG.warning("label read failed", extra={"error": type(error).__name__, "photos": photos})
    return ReadFailed(type(error).__name__)


def _where(error: BaseException) -> str:
    """The last frames an error passed through, as file:line, without its message (which could quote her)."""
    frames = traceback.extract_tb(error.__traceback__)[-5:]
    return " > ".join(f"{os.path.basename(frame.filename)}:{frame.lineno}" for frame in frames)

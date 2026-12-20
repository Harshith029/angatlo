"""The demo helper: a stand-in for the café helper on a public demo (ADR 0005). On only with ANGATLO_DEMO_HELPER=on.

A judge has no café helper to answer, so any task that waits for a person would hold her chat for good. A few seconds
after one opens, this closes it the way the helper console does, and tells her plainly that the step is simulated and
that what it fills in is a sample:
- verify_fssai: her number is marked as checked (the facts the console's form sends). The check that follows a
  registration, of the number it filled in, is closed without a second note: the registration's note covers it.
- register_fssai: she is "registered" with the made-up number of the demo's example label.
- nutrition_report and book_lab: sample values per 100 g, as a lab report would give them.
- shelf_life_test: a sample lab test of 180 days.
- label_change: her label as it is, so nothing on it changes.
- listing_error: a made-up demo shop in Mysuru is saved, with an example.com email, then her listing is checked again.
- fssai_licence, unreadable_label and maker_asked: marked done, as a helper does after talking to her; an unreadable
  label means she is asked for new photos.
- couldnt_understand: closed with no answer, so she is asked again: nobody answers for her.
A task that reports a failure (render_failed, label_delivery, message_lost) waits for a person, as always: closing
it would only fail again. So does a label that still fails its checks after her answers (resolve:...), but she is
told once how to start again, since no person will come.

A task a person closed meanwhile is left alone, and an older task with a newer one of its kind waiting is closed
without telling her case, as the console does. A task is checked with its newest details: one task of a kind stays
open for her case, with what she said last (SqliteHandoffs.open). A failure is logged with its error type and tried
again after a wait, so it never strands her; the note is said once per task. Nothing here is a real FoSCoS check,
registration, lab report or shop.
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping
from datetime import date, datetime
from functools import partial
from types import MappingProxyType
from typing import Protocol

from angatlo.agent.events import Say
from angatlo.agent.india_time import india_date
from angatlo.agent.planner import CHECKED_NUMBER, NOT_DIGITS, VERIFY_FSSAI
from angatlo.agent.state import Case
from angatlo.console_forms import current_answers, form_for, read_form, read_shop
from angatlo.runtime.compose import compose
from angatlo.runtime.ports import Messenger, ServiceError, Translator
from angatlo.runtime.sqlite_store import Handoff, SqliteAudit, SqliteCaseStore, SqliteHandoffs, SqliteMeter, SqliteShops

LOG = logging.getLogger(__name__)
NOTE = "demo_helper_note"
DELAY_SECONDS = 6.0  # a person takes a moment
RETRY_SECONDS = 30.0
EVERY_SECONDS = 2.0
# A made-up shop. The form cannot do without a phone, so it is a landline number in an exchange that is not used.
DEMO_SHOP = MappingProxyType({
    "shop_name": "Demo Home Foods", "street": "1 Demo Road", "locality": "Demo Area", "city": "Mysuru",
    "state": "Karnataka", "pin_code": "570001", "std_code": "0821", "gps": "12.295810,76.639381",
    "phone": "08210000000", "email": "demo@example.com", "days": "1-7", "opens_at": "09:00", "closes_at": "19:00",
    "photo_url": "https://example.com/demo-shop.jpg", "care_name": "Demo care", "care_email": "demo@example.com",
    "ean": "",
})
FSSAI_FOUND = MappingProxyType({"fssai_verified": "yes"})
SAMPLE_FSSAI = "20123456789012"  # the made-up number on the demo's example label
SAMPLE_NUTRITION = MappingProxyType({  # per 100 g; the energy is what the protein, carbohydrate and fat give
    "energy": "217", "protein": "2", "carbohydrate": "14", "total_sugars": "4", "total_fat": "17"})
# What a helper's form sends for each kind of task, typed for her on a public demo.
DEMO_ANSWERS = MappingProxyType({
    "verify_fssai": FSSAI_FOUND,
    "register_fssai": MappingProxyType({"fssai_number": SAMPLE_FSSAI}),
    "nutrition_report": SAMPLE_NUTRITION,
    "book_lab": SAMPLE_NUTRITION,
    "shelf_life_test": MappingProxyType({"shelf_life_basis": "lab", "shelf_life_days": "180"}),
    "fssai_licence": MappingProxyType({}),
    "unreadable_label": MappingProxyType({}),
    "maker_asked": MappingProxyType({}),
})
COULDNT_UNDERSTAND = "couldnt_understand"  # closed with no answer, so she is asked again: nobody answers for her
LABEL_CHANGE = "label_change"  # her label as it is: a form that saves only changes saves nothing
LISTING_ERROR = "listing_error"  # the made-up shop is saved first
KINDS = (*DEMO_ANSWERS, COULDNT_UNDERSTAND, LABEL_CHANGE, LISTING_ERROR)
STILL_FAILS = "resolve:"  # closing it would open it again at once: she is told how to start again instead
STUCK_NOTE = "demo_helper_stuck"


def sample_facts(kind: str, detail: Mapping[str, str], case: Case, today: date) -> dict[str, str]:
    """What the helper console's form sends for her task, filled in with the demo's samples (DEMO_ANSWERS).
    A listing error's form has no fields: the demo shop is saved before (DemoHelper)."""
    if kind == COULDNT_UNDERSTAND:
        return {}
    form = form_for(kind, detail, web=True)
    current = current_answers(form, case)
    if kind == LABEL_CHANGE:  # a line the reader left out is an empty line, as on the console's page
        submitted: Mapping[str, str] = {name: value or "" for name, value in current.items()}
    else:
        submitted = DEMO_ANSWERS.get(kind, MappingProxyType({}))
    facts, problems = read_form(form, submitted, today, current)
    if problems:
        raise ValueError(f"the demo answer is not accepted ({len(problems)} problems)")
    return facts


def already_checked(task: Handoff, case: Case) -> bool:
    """A FoSCoS check of the number her case already shows as checked: the number a registration just filled in,
    which the chat sends for its usual check (planner._open_fssai_check). The registration's note said the step is
    simulated; saying it again 8 seconds later, under her next question, only repeated it (live, 20 Dec)."""
    if task.kind != VERIFY_FSSAI:
        return False
    number = NOT_DIGITS.sub("", task.detail.get("number", ""))
    return bool(number) and case.fact("fssai_verified") == "yes" and case.fact(CHECKED_NUMBER) == number


class Queue(Protocol):
    def submit(self, key: str, task: Callable[[], None]) -> bool: ...


class Runtime(Protocol):
    def resolve_handoff(self, maker_id: str, kind: str, facts: Mapping[str, str]) -> None: ...


class DemoNote:
    """Says the note to her, in her language, through her chat as every fixed message goes (runtime/compose.py)."""

    def __init__(self, messenger: Messenger, translator: Translator, meter: SqliteMeter) -> None:
        self._messenger, self._translator, self._meter = messenger, translator, meter

    def __call__(self, case: Case, key: str = NOTE) -> None:
        if not self._messenger.reaches(case.maker_id):
            return
        composed = compose(Say(key), case.language, self._translator, web=True)
        if composed.translated_characters:
            self._meter.record(case.case_id, "sarvam_translate", "characters", composed.translated_characters)
        self._messenger.send_text(case.maker_id, composed.body)


class DemoHelper:
    """Watches the open tasks from a background thread (start/stop), or once by hand (run_once)."""

    def __init__(self, handoffs: SqliteHandoffs, cases: SqliteCaseStore, shops: SqliteShops, runtime: Runtime,
                 queue: Queue, audit: SqliteAudit, note: Callable[[Case, str], None], now: Callable[[], datetime],
                 clock: Callable[[], float] = time.monotonic, delay: float = DELAY_SECONDS,
                 retry: float = RETRY_SECONDS, every: float = EVERY_SECONDS) -> None:
        self._handoffs, self._cases, self._shops, self._runtime = handoffs, cases, shops, runtime
        self._queue, self._audit, self._note, self._now, self._clock = queue, audit, note, now, clock
        self._delay, self._retry, self._every = delay, retry, every
        self._due: dict[int, float] = {}  # task id -> when it may be closed
        self._queued: set[int] = set()
        self._noted: set[int] = set()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="angatlo-demo-helper", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()

    def _loop(self) -> None:
        while not self._stop.wait(self._every):
            try:
                self.run_once()
            except Exception as error:  # never stop watching
                LOG.error("demo helper could not look at the tasks", extra={"error": type(error).__name__})

    def run_once(self) -> None:
        """Queue each waiting task of the kinds it closes that is old enough, in her own queue."""
        now = self._clock()
        waiting = [task for task in self._handoffs.waiting() if task.kind in KINDS or task.kind.startswith(STILL_FAILS)]
        with self._lock:
            ids = {task.id for task in waiting}
            for gone in (set(self._due) | self._noted) - ids:
                self._due.pop(gone, None)
                self._noted.discard(gone)
            for task in waiting:
                self._due.setdefault(task.id, now + self._delay)
            ready = [task for task in waiting if self._due[task.id] <= now and task.id not in self._queued]
            self._queued.update(task.id for task in ready)
        for task in ready:
            try:
                self._hand_over(task)
            except Exception as error:  # this task is tried again later; the others go on
                LOG.error("demo helper could not queue a task", extra={"kind": task.kind, "error": type(error).__name__})
                self._release(task.id, self._retry)

    def _hand_over(self, task: Handoff) -> None:
        """Puts one ready task in her queue, or releases it: it is never left marked as queued."""
        case = self._cases.find(task.case_id)
        if case is None:  # nobody to tell: a person looks at it
            self._release(task.id, 0.0, keep_due=True)
            return
        if not self._queue.submit(case.maker_id, partial(self._close, task, case.maker_id)):
            self._release(task.id, self._retry)

    def _release(self, task_id: int, wait: float, keep_due: bool = False) -> None:
        with self._lock:
            self._queued.discard(task_id)
            if not keep_due:
                self._due[task_id] = self._clock() + wait
            else:
                self._due[task_id] = float("inf")

    def _close(self, task: Handoff, maker_id: str) -> None:
        """In her queue. Whatever happens, the task is released: a failure is logged and tried again later."""
        wait, left_for_a_person = 0.0, False
        try:
            left_for_a_person = self._close_for(task, maker_id)
        except Exception as error:
            wait = self._retry
            LOG.error("demo helper could not close a task", extra={"kind": task.kind, "error": type(error).__name__})
        finally:
            self._release(task.id, wait, keep_due=left_for_a_person)

    def _close_for(self, task: Handoff, maker_id: str) -> bool:
        """Closes her task, or tells her once how to start again; True when it is left for a person."""
        current = self._handoffs.get(task.id)
        if current is None or current.resolved_at or (current.case_id, current.kind) != (task.case_id, task.kind):
            return False
        covered = self._handoffs.open_ids(task.case_id, task.kind)
        if any(row_id > task.id for row_id in covered):  # a newer task of its kind waits: this one is out of date
            self._handoffs.close([row_id for row_id in covered if row_id <= task.id])
            return False
        case = self._cases.find(task.case_id)
        if case is None:
            return False
        if task.kind.startswith(STILL_FAILS):
            self._tell(task.id, case, STUCK_NOTE)
            return True
        facts = self._facts(current, case)  # its newest details: she may have given another number since
        if facts is None:
            return False
        if not already_checked(current, case):
            self._tell(task.id, case)
        self._runtime.resolve_handoff(maker_id, task.kind, facts)
        if self._handoffs.close(covered):
            self._record(task)
        return False

    def _facts(self, task: Handoff, case: Case) -> dict[str, str] | None:
        if task.kind == LISTING_ERROR:
            profile, problems = read_shop(DEMO_SHOP, self._now())
            if profile is None:
                raise ValueError(f"the demo shop is not accepted ({len(problems)} problems)")
            if not self._shops.save(case.maker_id, case.case_id, profile):
                return None  # her case was deleted meanwhile
        return sample_facts(task.kind, task.detail, case, india_date(self._now()))

    def _tell(self, task_id: int, case: Case, key: str = NOTE) -> None:
        """The note, once per task; a failure to say it is logged and never holds her back."""
        with self._lock:
            if task_id in self._noted:
                return
            self._noted.add(task_id)
        try:
            self._note(case, key)
        except (ServiceError, OSError) as error:
            LOG.warning("demo helper's note not sent", extra={"error": type(error).__name__})

    def _record(self, task: Handoff) -> None:
        try:
            self._audit.record(task.case_id, "helper", f"closed:{task.kind}")
        except ServiceError as error:
            LOG.warning("a demo task was not written to the timeline", extra={"error": type(error).__name__})

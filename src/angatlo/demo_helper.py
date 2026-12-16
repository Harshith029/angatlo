"""The demo helper: a stand-in for the café helper on a public demo (ADR 0005). On only with ANGATLO_DEMO_HELPER=on.

A judge has no café helper to answer, so three kinds of task would hold her chat for good. A few seconds after one
opens, this closes it the way the helper console does, and tells her plainly that the step is simulated:
- verify_fssai: her number is marked as checked (the facts the console's form sends).
- listing_error: a made-up demo shop in Mysuru is saved, with an example.com email, then her listing is checked again.
- unreadable_label, when an AI spending limit stopped the read (runtime/spend.py), which no person can lift on the
  demo: past the day's budget she is told it starts again at midnight India time (or, if midnight has passed since
  her photos were refused, that it has started again), and her chat asks for her photos again; past her chat's own
  limit she is told to start a new chat, and this one waits.
Every other kind of task waits for a person, as always, and so does a label the AI could not read. A task of a maker
this chat cannot reach, such as a WhatsApp maker's from an earlier run on the same database, is left for her own
channel, as her timers are.

A task a person closed meanwhile is left alone, and an older task with a newer one of its kind waiting is closed
without telling her case, as the console does. A task is checked with its newest details: one task of a kind stays
open for her case, with what she said last (SqliteHandoffs.open). A failure is logged with its error type and tried again after a
wait, so it never strands her. Each note is said once per task, once it has gone out. A note that fails holds nothing
back, except the note on her chat's own limit: it alone tells her why her chat waits, so her task stays open until it
is said. The note's translation is paid from her chat's own limit. Nothing here is a real FoSCoS check or a real shop.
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
from angatlo.agent.state import Case
from angatlo.console_forms import current_answers, form_for, read_form, read_shop
from angatlo.runtime.compose import compose
from angatlo.runtime.ports import CASE_LIMIT, DAY_LIMIT, CaseSpending, Messenger, ServiceError, Translator
from angatlo.runtime.sqlite_store import Handoff, SqliteAudit, SqliteCaseStore, SqliteHandoffs, SqliteMeter, SqliteShops

LOG = logging.getLogger(__name__)
NOTE = "demo_helper_note"
KINDS = ("verify_fssai", "listing_error")
UNREADABLE = "unreadable_label"
BUDGET_NOTES = MappingProxyType({DAY_LIMIT: "demo_budget_day", CASE_LIMIT: "demo_budget_case"})  # by the limit
NEW_DAY_NOTE = "demo_budget_new_day"  # the day's budget refused her photos before midnight India time, and has reset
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


class Queue(Protocol):
    def submit(self, key: str, task: Callable[[], None]) -> bool: ...


class Runtime(Protocol):
    def resolve_handoff(self, maker_id: str, kind: str, facts: Mapping[str, str]) -> None: ...


def spending_limit(task: Handoff) -> str:
    """The spending limit that sent her label to a helper (DAY_LIMIT or CASE_LIMIT), or "" for any other task."""
    limit = task.detail.get("budget", "") if task.kind == UNREADABLE else ""
    return limit if limit in BUDGET_NOTES else ""


def _closes(task: Handoff) -> bool:
    return task.kind in KINDS or bool(spending_limit(task))


def _india_day(stamp: str) -> date | None:
    """The India date of a task's time, or None for a time it cannot read."""
    try:
        return india_date(datetime.fromisoformat(stamp))
    except ValueError:
        return None


class NoteNotSent(Exception):
    """Her chat's limit note did not go out. Nothing else tells her why her chat waits, so her task stays open."""


class DemoNote:
    """Says a note to her, in her language, through her chat as every fixed message goes (runtime/compose.py). A
    translation not kept yet is paid from her chat's own AI limit, as the bot's replies to her are: past that
    limit she gets the English."""

    def __init__(self, messenger: Messenger, translator: Translator, meter: SqliteMeter,
                 spending: CaseSpending) -> None:
        self._messenger, self._translator, self._meter = messenger, translator, meter
        self._spending = spending

    def __call__(self, case: Case, message: str = NOTE) -> None:
        if not self._messenger.reaches(case.maker_id):
            return
        with self._spending.for_case(case.case_id):
            composed = compose(Say(message), case.language, self._translator, web=True)
        if composed.translated_characters:
            self._meter.record(case.case_id, "sarvam_translate", "characters", composed.translated_characters)
        self._messenger.send_text(case.maker_id, composed.body)


class DemoHelper:
    """Watches the open tasks from a background thread (start/stop), or once by hand (run_once)."""

    def __init__(self, handoffs: SqliteHandoffs, cases: SqliteCaseStore, shops: SqliteShops, runtime: Runtime,
                 queue: Queue, audit: SqliteAudit, note: Callable[[Case, str], None], now: Callable[[], datetime],
                 reaches: Callable[[str], bool], clock: Callable[[], float] = time.monotonic,
                 delay: float = DELAY_SECONDS, retry: float = RETRY_SECONDS, every: float = EVERY_SECONDS) -> None:
        self._handoffs, self._cases, self._shops, self._runtime = handoffs, cases, shops, runtime
        self._queue, self._audit, self._note, self._now, self._clock = queue, audit, note, now, clock
        self._reaches = reaches  # her chat's: a maker it cannot reach is left for her own channel
        self._delay, self._retry, self._every = delay, retry, every
        self._due: dict[int, float] = {}  # task id -> when it may be closed
        self._queued: set[int] = set()
        self._noted: set[tuple[int, str]] = set()  # (task id, note) said: each note once per task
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
        waiting = [task for task in self._handoffs.waiting() if _closes(task)]
        with self._lock:
            ids = {task.id for task in waiting}
            for gone in set(self._due) - ids:
                self._due.pop(gone, None)
            self._noted = {said for said in self._noted if said[0] in ids}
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
        if case is None or not self._reaches(case.maker_id):  # nobody to tell here: a person, or her own channel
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
        wait = 0.0
        try:
            self._close_for(task, maker_id)
        except Exception as error:
            wait = self._retry
            LOG.error("demo helper could not close a task", extra={"kind": task.kind, "error": type(error).__name__})
        finally:
            self._release(task.id, wait)

    def _close_for(self, task: Handoff, maker_id: str) -> None:
        current = self._handoffs.get(task.id)
        if current is None or current.resolved_at or (current.case_id, current.kind) != (task.case_id, task.kind):
            return
        covered = self._handoffs.open_ids(task.case_id, task.kind)
        if any(row_id > task.id for row_id in covered):  # a newer task of its kind waits: this one is out of date
            self._handoffs.close([row_id for row_id in covered if row_id <= task.id])
            return
        case = self._cases.find(task.case_id)
        if case is None:
            return
        limit = spending_limit(current)
        if limit == CASE_LIMIT:  # this chat may spend no more, so new photos would go unread too: her chat waits
            if not self._tell(task.id, case, BUDGET_NOTES[limit]):
                raise NoteNotSent("her chat's limit note was not sent")  # tried again after the wait
            if self._handoffs.close(covered):
                self._record(task)
            return
        facts = self._facts(current, case)  # its newest details: she may have given another number since
        if facts is None:
            return
        self._tell(task.id, case, self._note_for(current, limit))
        self._runtime.resolve_handoff(maker_id, task.kind, facts)
        if self._handoffs.close(covered):
            self._record(task)

    def _note_for(self, task: Handoff, limit: str) -> str:
        """The note for a task it closes and answers. A read the day's budget refused on an earlier India day is not
        told to wait for midnight: the budget has started again since (code review, 15 Dec). A budget task is opened
        when her photos are refused, as her chat reads no photos while a helper's task waits for her."""
        opened = _india_day(task.opened_at)
        if limit == DAY_LIMIT and opened is not None and opened < india_date(self._now()):
            return NEW_DAY_NOTE
        return BUDGET_NOTES.get(limit, NOTE)

    def _facts(self, task: Handoff, case: Case) -> dict[str, str] | None:
        form = form_for(task.kind, task.detail, web=True)
        if task.kind == "listing_error":
            profile, problems = read_shop(DEMO_SHOP, self._now())
            if profile is None:
                raise ValueError(f"the demo shop is not accepted ({len(problems)} problems)")
            if not self._shops.save(case.maker_id, case.case_id, profile):
                return None  # her case was deleted meanwhile
            submitted: Mapping[str, str] = {}
        elif task.kind == "verify_fssai":
            submitted = FSSAI_FOUND
        else:  # her label: the console's form for it is only "mark this done", which asks her for new photos
            submitted = {}
        facts, problems = read_form(form, submitted, india_date(self._now()), current_answers(form, case))
        if problems:
            raise ValueError(f"the demo answer is not accepted ({len(problems)} problems)")
        return facts

    def _tell(self, task_id: int, case: Case, message: str) -> bool:
        """Says each note once per task, and whether it has gone out: a task tried again whose note has changed
        since, such as after midnight, says the new one. A note that fails is logged, and said again if her task is
        tried again; only her chat's limit note holds her task back for it (_close_for)."""
        said = (task_id, message)
        with self._lock:
            if said in self._noted:
                return True
        try:
            self._note(case, message)
        except (ServiceError, OSError) as error:
            LOG.warning("demo helper's note not sent", extra={"error": type(error).__name__})
            return False
        with self._lock:
            self._noted.add(said)
        return True

    def _record(self, task: Handoff) -> None:
        try:
            self._audit.record(task.case_id, "helper", f"closed:{task.kind}")
        except ServiceError as error:
            LOG.warning("a demo task was not written to the timeline", extra={"error": type(error).__name__})

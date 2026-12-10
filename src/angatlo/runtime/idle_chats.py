"""Web chats left idle for 30 days are deleted (ADR 0004, decision 11).

- Who: a web chat maker (her id starts "web:") with nothing new for 30 days: no line in her chat from her, the bot or
  a helper, no file, and no change to her case or her shop profile. Reading her chat writes nothing, so it does not
  count, but a message her page sends again does, as its line's time moves on (adapters/webchat.py). It counts even
  if the bot then turns the message away (too busy, or another message under the same id), as her page is in use:
  one the bot was too busy for stays in her page, marked not sent, for her to send again. Her cookie lasts 30 days
  from her last visit too, so most of these chats could no longer be opened anyway.
- Never: a WhatsApp maker. Her chat lives on WhatsApp, and her case waits for WhatsApp to come back. Nor a web maker
  with a message kept in the intake journal that is still to run (the last run took it but did not finish it): it runs
  at the next start in web mode, and only after that can her chat be idle. A kept message that did run, but whose row
  the bot could not then clear (the log says so), does not keep her chat: its row goes with her.
- What goes: all that "Delete my data" deletes. That is her case, her chat and its files, her shop profile, her
  labels, her batch log, her test listings, her waiting timers, and her case's helper tasks and timeline, with a task
  that asked a helper to reach her before any case of hers was saved. What her case cost stays in the usage table,
  with nothing of hers in it.
- When: as the bot starts, then once a day. Each delete waits in her own queue, behind anything of hers already
  there, and checks again as it deletes, in one step, so a line she wrote meanwhile keeps everything. If she comes
  back after the delete, she starts a new chat.
- One after another: each delete is queued once the one before it has run, so the clean-up holds one of the bot's
  workers at most, and a maker's message waits behind one delete at most. Queued all at once, a run's deletes could
  hold every worker (CodeRabbit on #9).
- A run deletes 100 chats at most; the rest wait for the next day, so a backlog of more than 100 takes more than a
  day to clear. A delete that fails is logged and tried again the next day. Once the bot stops, no more deletes are
  queued, and the rest wait for the next start.
- Each delete erases the older copies of her rows from the database files (Database.erase_deleted), waiting at most
  a quarter of a second for a reader or writer, and never for another erase: one already running goes once more for
  her. One that did not finish is tried again by the next delete, and at the start of the next run. A run starts with
  an erase only then, or as the bot starts (the last stop may have left older copies): with none to finish, a reader
  could keep it waiting, and the console would warn of rows left behind when none were.
- The logs hold counts and error types only: never her id, her words or her files.
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from functools import partial

from angatlo.intake import Worker
from angatlo.runtime.ports import ServiceError
from angatlo.runtime.sqlite_store import SqliteCaseStore, utc_now

LOG = logging.getLogger(__name__)
IDLE_DAYS = 30  # as long as her cookie lasts (adapters/webchat.py)
EVERY_SECONDS = 24 * 60 * 60.0
CHATS_PER_RUN = 100  # a day's deletes at most; the rest wait for the next day


class IdleChatCleanup:
    """Deletes the web chats left idle for IDLE_DAYS: as the bot starts, then every EVERY_SECONDS, from a background
    thread (start/stop), or once by hand (run)."""

    def __init__(self, cases: SqliteCaseStore, queue: Worker, clock: Callable[[], datetime] = utc_now,
                 idle: timedelta = timedelta(days=IDLE_DAYS), every: float = EVERY_SECONDS,
                 per_run: int = CHATS_PER_RUN) -> None:
        self._cases = cases
        self._queue = queue
        self._clock = clock
        self._idle = idle
        self._every = every
        self._per_run = per_run
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._first_run = True  # it erases in any case: the last stop may have left older copies behind (run)

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="angatlo-idle-chats", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop now, without waiting for the next day's run. Deletes already queued still run as the queue closes."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join()

    def run(self) -> int:
        """Finish erasing what earlier deletes left, then delete each web chat idle long enough, the longest idle
        first, one after another; the number found. The first run erases in any case; after that, a run erases only
        while an erase has not finished (unerased_since). With none to finish, a reader that kept it waiting would make
        the console warn of deleted rows left on disk when none were (CodeRabbit on #9)."""
        if self._first_run or self._cases.unerased_since() is not None:
            self._first_run = False
            self._cases.erase_deleted()
        before = self._clock() - self._idle
        idle = self._cases.idle_web_makers(before, self._per_run)
        if idle:
            LOG.info("idle web chats to delete", extra={"count": len(idle)})
            self._queue_next(iter(idle), before)
        return len(idle)

    def _queue_next(self, makers: Iterator[str], before: datetime) -> None:
        """Queue the next delete, if any, unless the clean-up was stopped."""
        maker_id = next(makers, None)
        if maker_id is None or self._stop.is_set():
            return
        if not self._queue.submit(maker_id, partial(self._delete, maker_id, before, makers)):
            LOG.warning("idle web chats wait for the next run: too much work is waiting")

    def _delete(self, maker_id: str, before: datetime, makers: Iterator[str]) -> None:
        try:
            deleted = self._cases.purge_if_idle(maker_id, before)
        except ServiceError as error:  # left in place; the next day's run tries again
            LOG.error("an idle web chat was not deleted", extra={"error": type(error).__name__})
        else:
            LOG.info("idle web chat deleted" if deleted else "idle web chat kept: she came back")
        finally:  # even after a failure, so one chat cannot hold up the rest
            self._queue_next(makers, before)

    def _loop(self) -> None:
        while True:
            try:
                self.run()
            except Exception as error:  # a failed run must not end the thread; the next day's run tries again
                LOG.error("idle web chat check failed", extra={"error": type(error).__name__})
            if self._stop.wait(self._every):
                return

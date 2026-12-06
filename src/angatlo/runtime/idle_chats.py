"""Web chats left idle for 30 days are deleted (ADR 0004, decision 11).

- Who: a web chat maker (her id starts "web:") with nothing new for 30 days: no line in her chat from her, the bot or
  a helper, no file, and no change to her case or her shop profile. Reading her chat writes nothing, so it does not
  count, but a message her page sends again does, as its line's time moves on (adapters/webchat.py). Her cookie lasts
  30 days from her last visit too, so most of these chats could no longer be opened anyway.
- Never: a WhatsApp maker. Her chat lives on WhatsApp, and her case waits for WhatsApp to come back. Nor a web maker
  with a message still kept in the intake journal (the last run took it but did not finish it): it runs at the next
  start in web mode, and only after that can her chat be idle.
- What goes: all that "Delete my data" deletes. That is her case, her chat and its files, her shop profile, her
  labels, her batch log, her test listings, her waiting timers, and her case's helper tasks and timeline, with a task
  that asked a helper to reach her before any case of hers was saved. What her case cost stays in the usage table,
  with nothing of hers in it.
- When: as the bot starts, then once a day. Each delete waits in her own queue, behind anything of hers already
  there, and checks again as it deletes, in one step, so a line she wrote meanwhile keeps everything. If she comes
  back after the delete, she starts a new chat.
- A run queues 100 deletes at most; the rest wait for the next day, so a backlog of more than 100 takes more than a
  day to clear. A delete that fails is logged and tried again the next day.
- Each delete erases the older copies of her rows from the database files (Database.erase_deleted), waiting at most
  a quarter of a second for a reader or writer. One the database was too busy for is tried again by the next delete,
  and at the start of the next run.
- The logs hold counts and error types only: never her id, her words or her files.
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial

from angatlo.intake import Worker
from angatlo.runtime.ports import ServiceError
from angatlo.runtime.sqlite_store import SqliteCaseStore, utc_now

LOG = logging.getLogger(__name__)
IDLE_DAYS = 30  # as long as her cookie lasts (adapters/webchat.py)
EVERY_SECONDS = 24 * 60 * 60.0
CHATS_PER_RUN = 100  # a small share of the queue's places, so makers' messages always find room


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
        """Finish erasing what earlier deletes left, then queue a delete for each web chat idle long enough, the
        longest idle first; the number queued."""
        self._cases.erase_deleted()
        before, queued = self._clock() - self._idle, 0
        for maker_id in self._cases.idle_web_makers(before, self._per_run):
            if not self._queue.submit(maker_id, partial(self._delete, maker_id, before)):
                LOG.warning("idle web chats wait for the next run: too much work is waiting")
                break
            queued += 1
        if queued:
            LOG.info("idle web chats queued for deleting", extra={"count": queued})
        return queued

    def _delete(self, maker_id: str, before: datetime) -> None:
        try:
            deleted = self._cases.purge_if_idle(maker_id, before)
        except ServiceError as error:  # left in place; the next day's run tries again
            LOG.error("an idle web chat was not deleted", extra={"error": type(error).__name__})
            return
        LOG.info("idle web chat deleted" if deleted else "idle web chat kept: she came back")

    def _loop(self) -> None:
        while True:
            try:
                self.run()
            except Exception as error:  # a failed run must not end the thread; the next day's run tries again
                LOG.error("idle web chat check failed", extra={"error": type(error).__name__})
            if self._stop.wait(self._every):
                return

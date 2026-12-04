"""Timers that fire: the Timers port on SQLite, and the scheduler thread that runs them.

- schedule() writes or replaces a timer's due time, so each new photo restarts the 8 s wait and three
  photos in a row are read together, once.
- The scheduler looks for due timers every half second and sends each, as runtime.fire_timer, into
  the same per-maker queue as her messages, so a timer never races one of her messages.
- A timer is removed once it has fired, and only if nothing set it again meanwhile. A timer that
  failed for a passing reason (the database was busy) fires again after a pause of 1 s, then 2 s,
  4 s and so on up to a minute; one that failed for any other reason would fail the same way again,
  so it is dropped and logged.
- A timer still queued or running is not sent again, however long the label reading takes.
- Timers that came due while the bot was stopped fire at the next start. A timer that fires twice,
  after a crash say, is harmless: the core drops a timer that comes after she has moved on.
- Only the timers of makers the channel in use reaches fire (Messenger.reaches). While the web chat
  runs, a WhatsApp maker's timers are kept, unfired, until WhatsApp is back: firing one would spend
  on a reply she cannot get.
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from functools import partial

from angatlo.intake import Worker
from angatlo.runtime.ports import ServiceError, TemporaryError
from angatlo.runtime.sqlite_store import Database

LOG = logging.getLogger(__name__)
CHECK_SECONDS = 0.5
DUE_PER_READ = 100  # due timers read at a time; a check reads on while each read comes back full
RETRY_FIRST_SECONDS, RETRY_LONGEST_SECONDS = 1.0, 60.0


@dataclass(frozen=True)
class DueTimer:
    maker_id: str = field(repr=False)
    name: str
    due_at: float


class SqliteTimers:
    """The Timers port. Times are wall-clock seconds, so they keep their meaning across a restart."""

    def __init__(self, database: Database, clock: Callable[[], float] = time.time) -> None:
        self._db = database
        self._clock = clock

    def schedule(self, maker_id: str, name: str, seconds: int) -> None:
        self._db.change("INSERT INTO timers (maker_id, name, due_at) VALUES (?, ?, ?) "
                        "ON CONFLICT (maker_id, name) DO UPDATE SET due_at = excluded.due_at",
                        (maker_id, name, self._clock() + seconds))

    def due(self, limit: int = DUE_PER_READ, after: DueTimer | None = None) -> list[DueTimer]:
        """Timers due now, the earliest first, `limit` at most; with `after`, the ones that come after it, so
        a caller can read on a page at a time."""
        query, values = "SELECT maker_id, name, due_at FROM timers WHERE due_at <= ?", [self._clock()]
        if after is not None:
            query += " AND (due_at, maker_id, name) > (?, ?, ?)"
            values += [after.due_at, after.maker_id, after.name]
        rows = self._db.rows(f"{query} ORDER BY due_at, maker_id, name LIMIT ?", (*values, limit))
        return [DueTimer(maker_id, name, due_at) for maker_id, name, due_at in rows]

    def count_due(self, reaches: Callable[[str], bool] | None = None) -> int:
        """The timers due now and not yet fired, for the helper console's health bar. With `reaches`, only those
        of the makers it says the channel in use reaches: the other channel's are kept, not run, so they never
        fire and would only make the count look stuck."""
        rows = self._db.rows("SELECT maker_id, COUNT(*) FROM timers WHERE due_at <= ? GROUP BY maker_id",
                             (self._clock(),))
        return sum(int(due) for maker_id, due in rows if reaches is None or reaches(maker_id))

    def remove(self, timer: DueTimer) -> None:
        """Remove a timer that has fired, unless it was set again for a new time meanwhile."""
        self._db.change("DELETE FROM timers WHERE maker_id = ? AND name = ? AND due_at = ?",
                        (timer.maker_id, timer.name, timer.due_at))


class TimerScheduler:
    """Sends due timers into the per-maker queue, from a background thread (start/stop) or by hand (tick)."""

    def __init__(self, timers: SqliteTimers, queue: Worker, fire: Callable[[str, str], None],
                 interval: float = CHECK_SECONDS, clock: Callable[[], float] = time.monotonic,
                 reaches: Callable[[str], bool] = lambda maker_id: True) -> None:
        self._timers = timers
        self._queue = queue
        self._fire = fire
        self._reaches = reaches  # the channel in use (Messenger.reaches): other makers' timers wait for theirs
        self._interval = interval
        self._clock = clock  # for pauses after a failure, which need no meaning across a restart
        self._in_flight: set[tuple[str, str]] = set()
        self._failures: dict[tuple[str, str], int] = {}
        self._not_before: dict[tuple[str, str], float] = {}
        self._guard = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="angatlo-timers", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop checking. Timers already queued still run when the queue is closed."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join()

    def tick(self) -> int:
        """Send every due timer that is not already queued or running; the number sent. Timers of makers the
        channel in use cannot reach are passed over and kept, so switching back to their channel fires them."""
        sent, now = 0, self._clock()
        for timer in self._reachable_due():
            key = (timer.maker_id, timer.name)
            with self._guard:
                if key in self._in_flight or now < self._not_before.get(key, now):
                    continue
                self._in_flight.add(key)
            if not self._queue.submit(timer.maker_id, partial(self._run, timer)):
                with self._guard:
                    self._in_flight.discard(key)
                LOG.warning("timers deferred: too much work is waiting")
                break
            sent += 1
        return sent

    def _reachable_due(self) -> Iterator[DueTimer]:
        """The due timers of makers this channel reaches, read a page at a time, so however many others came
        due first, they never hide these."""
        last: DueTimer | None = None
        while True:
            page = self._timers.due(DUE_PER_READ, after=last)
            yield from (timer for timer in page if self._reaches(timer.maker_id))
            if len(page) < DUE_PER_READ:
                return
            last = page[-1]

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self.tick()
            except Exception as error:  # a failed check must not end the thread; the next one tries again
                LOG.error("timer check failed", extra={"error": type(error).__name__})

    def _run(self, timer: DueTimer) -> None:
        key, done = (timer.maker_id, timer.name), True
        try:
            self._fire(timer.maker_id, timer.name)
        except TemporaryError as error:
            done = False  # left in place, so a later check sends it again
            LOG.warning("timer failed for now and will fire again",
                        extra={"timer": timer.name, "error": type(error).__name__})
        except Exception as error:  # it would fail the same way again
            LOG.error("timer failed", extra={"timer": timer.name, "error": type(error).__name__})
        try:
            if done:
                self._timers.remove(timer)
        except ServiceError as error:  # it fires once more, and the core drops it: she has moved on
            LOG.warning("a fired timer could not be removed", extra={"timer": timer.name,
                                                                     "error": type(error).__name__})
        finally:
            with self._guard:
                self._in_flight.discard(key)
                self._pause_after(key, failed=not done)

    def _pause_after(self, key: tuple[str, str], failed: bool) -> None:
        """Hold back a timer that failed for now: 1 s, then twice as long each time, up to a minute.
        Call it holding the guard."""
        if not failed:
            self._failures.pop(key, None)
            self._not_before.pop(key, None)
            return
        failures = self._failures.get(key, 0) + 1
        self._failures[key] = failures
        self._not_before[key] = self._clock() + min(RETRY_FIRST_SECONDS * 2 ** (failures - 1), RETRY_LONGEST_SECONDS)

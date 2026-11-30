"""How incoming messages are admitted and run.

RateLimit caps each maker's messages, so one number cannot run up the AI bill. KeyedWorker runs a
maker's messages one at a time, in the order they came, while other makers are served alongside;
when too much is waiting it refuses new work, and the webhook asks Meta to deliver again later.
Every port the runtime touches must therefore be safe to call from several threads at once.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Protocol

LOG = logging.getLogger(__name__)
MAX_TRACKED_MAKERS = 10_000  # past this, makers idle for a whole window are forgotten


class RateLimit:
    """At most `limit` messages per maker in any `window` seconds (a sliding window)."""

    def __init__(self, limit: int = 20, window: float = 60.0, clock: Callable[[], float] = time.monotonic) -> None:
        self._limit = limit
        self._window = window
        self._clock = clock
        self._recent: dict[str, deque[float]] = {}
        self._guard = threading.Lock()

    def allow(self, maker_id: str) -> bool:
        now = self._clock()
        with self._guard:
            recent = self._recent.setdefault(maker_id, deque())
            while recent and now - recent[0] >= self._window:
                recent.popleft()
            if len(recent) >= self._limit:
                return False
            recent.append(now)
            if len(self._recent) > MAX_TRACKED_MAKERS:
                self._forget_idle(now)
            return True

    def refund(self, maker_id: str) -> None:
        """Give back the last message counted for her, when it was not taken after all."""
        with self._guard:
            recent = self._recent.get(maker_id)
            if recent:
                recent.pop()
            if not recent:  # no empty entries: the cleanup reads each maker's newest time
                self._recent.pop(maker_id, None)

    def _forget_idle(self, now: float) -> None:
        idle = [maker for maker, times in self._recent.items() if not times or now - times[-1] >= self._window]
        for maker in idle:
            del self._recent[maker]


class RecentIds:
    """The ids of the messages already taken, so a batch Meta delivers again after a 503 is neither run
    nor counted twice. It keeps the newest `limit` ids."""

    def __init__(self, limit: int = 50_000) -> None:
        self._limit = limit
        self._order: deque[str] = deque()
        self._ids: set[str] = set()
        self._guard = threading.Lock()

    def seen(self, message_id: str) -> bool:
        with self._guard:
            return message_id in self._ids

    def add(self, message_id: str) -> None:
        with self._guard:
            if message_id in self._ids:
                return
            self._ids.add(message_id)
            self._order.append(message_id)
            if len(self._order) > self._limit:
                self._ids.discard(self._order.popleft())


class Worker(Protocol):
    def submit(self, key: str, task: Callable[[], None]) -> bool: ...  # False when the task was not taken


class KeyedWorker:
    """Runs tasks with the same key one at a time, in order, and tasks with different keys in parallel."""

    def __init__(self, workers: int = 4, max_pending: int = 500) -> None:
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="angatlo-worker")
        self._max_pending = max_pending
        self._queues: dict[str, deque[Callable[[], None]]] = {}  # a key is here while its tasks run
        self._pending = 0
        self._closed = False
        self._guard = threading.Lock()

    def submit(self, key: str, task: Callable[[], None]) -> bool:
        """Queue `task` behind the earlier tasks for `key`; False when too much waits or the worker is closed."""
        with self._guard:
            if self._closed or self._pending >= self._max_pending:
                return False
            queue = self._queues.get(key)
            if queue is not None:  # this key's tasks are running; the running one takes this next
                queue.append(task)
                self._pending += 1
                return True
            try:
                self._pool.submit(self._drain, key)
            except RuntimeError:  # the interpreter is shutting down
                return False
            self._queues[key] = deque([task])
            self._pending += 1
            return True

    def close(self) -> None:
        """Stop taking work, then wait for everything already queued to finish."""
        with self._guard:
            self._closed = True
        self._pool.shutdown(wait=True)

    def _drain(self, key: str) -> None:
        while True:
            with self._guard:
                queue = self._queues[key]
                if not queue:
                    del self._queues[key]
                    return
                task = queue.popleft()
            try:
                task()
            except Exception as error:  # a failing task must never strand the tasks queued behind it
                LOG.error("queued task failed", extra={"error": type(error).__name__})
            finally:
                with self._guard:
                    self._pending -= 1

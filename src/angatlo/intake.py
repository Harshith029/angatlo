"""How incoming messages are admitted and run.

RateLimit caps each maker's messages, so one number cannot run up the AI bill; Budget caps what one network
address may send the web chat in a window: its uploaded bytes, and what its messages may cost on Sarvam.
KeyedWorker runs a maker's messages one at a time, in the
order they came, while other makers are served alongside; when too much is waiting it refuses new work,
and the webhook asks Meta to deliver again later (the web chat's page sends it again itself).
Every port the runtime touches must therefore be safe to call from several threads at once.

Admission and read_capped are shared by the two ways in, Meta's webhook (server.py) and the web chat
(webchat.py), so both admit a message by the same steps.
"""
from __future__ import annotations

import asyncio
import itertools
import logging
import threading
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Protocol

from angatlo.runtime.ports import Inbound

if TYPE_CHECKING:
    from starlette.requests import Request

LOG = logging.getLogger(__name__)
MAX_TRACKED_MAKERS = 10_000  # past this, makers (or addresses) idle for a whole window are forgotten


class Admission(Enum):
    """What became of a message at the door (server.create_app's admit)."""
    TAKEN = "taken"  # kept and queued: it will run
    REPEAT = "repeat"  # already queued or done in this run: skipped
    LIMITED = "limited"  # its sender is over the rate limit: dropped
    BUSY = "busy"  # no room, or it could not be kept: not taken, so it must be sent again


Admit = Callable[[Inbound], Awaitable[Admission]]


class SlowBody(Exception):
    """A request's body had not all come by its deadline."""


async def read_capped(request: Request, limit: int, seconds: float) -> bytes | None:
    """The raw body, or None as soon as it is known to pass `limit` bytes: a declared length over it is
    refused before any of the body is read, and a body sent with no length is cut off at the limit.

    SlowBody if it has not all come within `seconds`: the server sets no deadline of its own on a body, so a
    sender trickling one in would hold its connection and its upload's place for as long as it liked."""
    declared = request.headers.get("content-length", "")
    if declared.isascii() and declared.isdigit() and (len(declared) > 18 or int(declared) > limit):
        return None
    chunks: list[bytes] = []
    size = 0
    try:
        async with asyncio.timeout(seconds):
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    return None
                chunks.append(chunk)
    except TimeoutError:
        raise SlowBody(f"the body had not all come after {seconds:g} s") from None
    return b"".join(chunks)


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


@dataclass(frozen=True)
class Taken:
    """One amount taken from a Budget, so exactly that one can be given back."""
    key: str
    serial: int


class Budget:
    """At most `limit` units per key in any `window` seconds (a sliding window): the bytes one network
    address uploads to the web chat, or the paise its messages may cost. An amount that does not fit takes
    nothing from the budget."""

    def __init__(self, limit: int, window: float, clock: Callable[[], float] = time.monotonic) -> None:
        self._limit = limit
        self._window = window
        self._clock = clock
        self._recent: dict[str, deque[tuple[float, int, int]]] = {}  # (when, amount, serial), oldest first
        self._serials = itertools.count()
        self._guard = threading.Lock()

    def take(self, key: str, size: int) -> Taken | None:
        """What was taken, or None when it does not fit."""
        now = self._clock()
        with self._guard:
            recent = self._recent.get(key, deque())
            while recent and now - recent[0][0] >= self._window:
                recent.popleft()
            if sum(amount for _, amount, _ in recent) + size > self._limit:
                return None
            taken = Taken(key, next(self._serials))
            recent.append((now, size, taken.serial))
            self._recent[key] = recent
            if len(self._recent) > MAX_TRACKED_MAKERS:
                self._forget_idle(now)
            return taken

    def give_back(self, taken: Taken) -> None:
        """Give back what one take took: a message that was not taken after all. Never another request's
        amount, even one of the same size (CodeRabbit, 5 Dec); nothing, if its window has passed already."""
        with self._guard:
            recent = self._recent.get(taken.key)
            if not recent:
                return
            kept = deque(entry for entry in recent if entry[2] != taken.serial)
            if kept:
                self._recent[taken.key] = kept
            else:  # no empty entries: the cleanup reads each key's newest time
                del self._recent[taken.key]

    def _forget_idle(self, now: float) -> None:
        idle = [key for key, taken in self._recent.items() if not taken or now - taken[-1][0] >= self._window]
        for key in idle:
            del self._recent[key]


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


class OneAtATime:
    """One turn at a time for each key, among the coroutines of one event loop: the deliveries of one message
    take turns through the intake, so the second sees what the first did. A key's lock is dropped once nobody
    holds it or waits for it, so they never pile up."""

    def __init__(self) -> None:
        self._locks: dict[str, tuple[asyncio.Lock, int]] = {}  # each key's lock, and how many hold or wait for it

    @asynccontextmanager
    async def turn(self, key: str) -> AsyncIterator[None]:
        held = self._locks.get(key)
        lock, users = held if held is not None else (asyncio.Lock(), 0)
        self._locks[key] = (lock, users + 1)
        try:
            async with lock:
                yield
        finally:
            lock, users = self._locks[key]
            if users == 1:
                del self._locks[key]
            else:
                self._locks[key] = (lock, users - 1)

    def __len__(self) -> int:
        return len(self._locks)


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

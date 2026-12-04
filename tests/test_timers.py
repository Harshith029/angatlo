"""Timers that fire: stored in SQLite, sent into her own queue, kept across a restart."""
import logging
import threading
from collections.abc import Callable

import pytest

from angatlo.agent.state import Case
from angatlo.intake import KeyedWorker
from angatlo.runtime.ports import WEB_MAKER, PermanentError, TemporaryError
from angatlo.runtime.sqlite_store import Database, SqliteCaseStore
from angatlo.runtime.timers import DUE_PER_READ, SqliteTimers, TimerScheduler

MAKER, OTHER = "919800000001", "919800000002"
WEB = f"{WEB_MAKER}0123456789abcdef01234567"


class Clock:
    def __init__(self, now: float = 1_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class InlineQueue:
    """Runs each task at once, as a quiet worker would; can be made busy, or run a hook before the task."""

    def __init__(self) -> None:
        self.keys: list[str] = []
        self.busy = False
        self.before: Callable[[], None] | None = None

    def submit(self, key: str, task: Callable[[], None]) -> bool:
        if self.busy:
            return False
        self.keys.append(key)
        if self.before is not None:
            self.before()
        task()
        return True


@pytest.fixture
def database(tmp_path):
    opened = Database(tmp_path / "angatlo.db")
    yield opened
    opened.close()


def scheduler_for(timers: SqliteTimers, queue, fired: list[tuple[str, str]] | None = None, fire=None) -> TimerScheduler:
    record = fire or (lambda maker, name: fired.append((maker, name)))
    return TimerScheduler(timers, queue, fire=record)


def test_three_photos_in_a_row_give_one_firing_eight_seconds_after_the_last(database):
    clock, fired = Clock(), []
    timers = SqliteTimers(database, clock=clock)
    scheduler = scheduler_for(timers, InlineQueue(), fired)
    for gap in (0, 2, 2):
        clock.now += gap
        timers.schedule(MAKER, "photos_settled", 8)
    clock.now += 7.5  # 7.5 s after the last photo
    assert scheduler.tick() == 0
    clock.now += 0.5
    assert scheduler.tick() == 1
    assert scheduler.tick() == 0
    assert fired == [(MAKER, "photos_settled")]


def test_each_maker_has_her_own_timers(database):
    clock, fired = Clock(), []
    timers = SqliteTimers(database, clock=clock)
    timers.schedule(MAKER, "photos_settled", 8)
    timers.schedule(OTHER, "photos_settled", 8)
    timers.schedule(MAKER, "validate_retry", 60)
    clock.now += 8
    queue = InlineQueue()
    scheduler_for(timers, queue, fired).tick()
    assert sorted(fired) == [(MAKER, "photos_settled"), (OTHER, "photos_settled")]
    assert sorted(queue.keys) == [MAKER, OTHER]  # each joins her own queue, behind her own messages


def test_a_timer_waits_in_her_queue_behind_her_earlier_message(database):
    clock, order, gate = Clock(), [], threading.Event()
    timers = SqliteTimers(database, clock=clock)
    worker = KeyedWorker(workers=2)
    worker.submit(MAKER, lambda: (gate.wait(5), order.append("her photo")))
    timers.schedule(MAKER, "photos_settled", 0)
    scheduler_for(timers, worker, fire=lambda maker, name: order.append(name)).tick()
    gate.set()
    worker.close()
    assert order == ["her photo", "photos_settled"]


def test_a_timer_set_again_while_it_fires_is_kept_for_its_new_time(database):
    clock, fired = Clock(), []
    timers = SqliteTimers(database, clock=clock)
    timers.schedule(MAKER, "photos_settled", 8)
    clock.now += 8
    queue = InlineQueue()
    queue.before = lambda: timers.schedule(MAKER, "photos_settled", 8)  # a photo came in as it fired
    scheduler = scheduler_for(timers, queue, fired)
    scheduler.tick()
    queue.before = None
    clock.now += 8
    scheduler.tick()
    assert fired == [(MAKER, "photos_settled")] * 2


def test_a_busy_queue_keeps_the_timer_for_the_next_check(database):
    clock, fired = Clock(), []
    timers = SqliteTimers(database, clock=clock)
    timers.schedule(MAKER, "photos_settled", 8)
    clock.now += 8
    queue = InlineQueue()
    queue.busy = True
    scheduler = scheduler_for(timers, queue, fired)
    assert scheduler.tick() == 0
    queue.busy = False
    assert scheduler.tick() == 1
    assert fired == [(MAKER, "photos_settled")]


def test_a_passing_failure_fires_the_timer_again_after_a_pause_and_any_other_does_not(database, caplog):
    clock, pause = Clock(), Clock(0.0)  # the database's wall clock, and the scheduler's own for pauses
    timers = SqliteTimers(database, clock=clock)
    timers.schedule(MAKER, "photos_settled", 0)
    timers.schedule(OTHER, "photos_settled", 0)
    failures = {MAKER: [TemporaryError("SQLite: SQLITE_BUSY")], OTHER: [PermanentError("broken")]}
    fired = []

    def fire(maker: str, name: str) -> None:
        if failures[maker]:
            raise failures[maker].pop()
        fired.append(maker)

    scheduler = TimerScheduler(timers, InlineQueue(), fire=fire, clock=pause)
    with caplog.at_level(logging.WARNING):
        scheduler.tick()
        assert scheduler.tick() == 0  # not again at once, while the database may still be busy
        pause.now += 1.0
        assert scheduler.tick() == 1
    assert fired == [MAKER]  # her timer fired once the database was free; the broken one was dropped
    assert [getattr(record, "error", "") for record in caplog.records] == ["TemporaryError", "PermanentError"]


def test_a_timer_that_keeps_failing_waits_longer_each_time(database):
    clock, pause, attempts = Clock(), Clock(0.0), []
    timers = SqliteTimers(database, clock=clock)
    timers.schedule(MAKER, "photos_settled", 0)

    def fire(maker: str, name: str) -> None:
        attempts.append(pause.now)
        if len(attempts) < 4:
            raise TemporaryError("SQLite: SQLITE_BUSY")

    scheduler = TimerScheduler(timers, InlineQueue(), fire=fire, clock=pause)
    for _ in range(40):
        scheduler.tick()
        pause.now += 0.5
    assert attempts == [0.0, 1.0, 3.0, 7.0]  # 1, 2, then 4 s apart, and done once it fired


def test_a_timer_still_running_is_not_sent_again(database):
    clock, started, finish = Clock(), threading.Event(), threading.Event()
    timers = SqliteTimers(database, clock=clock)
    timers.schedule(MAKER, "photos_settled", 0)
    worker = KeyedWorker(workers=2)
    runs = []

    def slow(maker: str, name: str) -> None:
        runs.append(name)
        started.set()
        finish.wait(5)

    scheduler = scheduler_for(timers, worker, fire=slow)
    scheduler.tick()
    assert started.wait(5)
    assert scheduler.tick() == 0  # the Sarvam read can take a minute; it must not start twice
    finish.set()
    worker.close()
    assert runs == ["photos_settled"]


def test_timers_that_came_due_while_the_bot_was_stopped_fire_at_the_next_start(tmp_path):
    clock, fired = Clock(), []
    first = Database(tmp_path / "angatlo.db")
    SqliteTimers(first, clock=clock).schedule(MAKER, "photos_settled", 8)
    first.close()
    clock.now += 3_600
    again = Database(tmp_path / "angatlo.db")
    scheduler_for(SqliteTimers(again, clock=clock), InlineQueue(), fired).tick()
    assert fired == [(MAKER, "photos_settled")]
    again.close()


def test_deleting_her_case_drops_her_timers(database):
    clock, fired = Clock(), []
    timers = SqliteTimers(database, clock=clock)
    SqliteCaseStore(database).save(Case("c1", MAKER), 0)
    timers.schedule(MAKER, "photos_settled", 8)
    timers.schedule(OTHER, "photos_settled", 8)
    SqliteCaseStore(database).purge(MAKER)
    clock.now += 8
    scheduler_for(timers, InlineQueue(), fired).tick()
    assert fired == [(OTHER, "photos_settled")]


def on_the_web(maker_id: str) -> bool:
    return maker_id.startswith(WEB_MAKER)


def test_timers_of_makers_this_channel_cannot_reach_wait_for_the_channel_that_can(database):
    """While the web chat runs, a WhatsApp maker's timer neither fires (it would spend on a reply she never
    gets) nor goes: switching back to WhatsApp fires it."""
    clock, fired = Clock(), []
    timers = SqliteTimers(database, clock=clock)
    timers.schedule(MAKER, "photos_settled", 8)
    timers.schedule(WEB, "photos_settled", 8)
    clock.now += 8
    record = lambda maker, name: fired.append((maker, name))  # noqa: E731
    web = TimerScheduler(timers, InlineQueue(), fire=record, reaches=on_the_web)
    assert (web.tick(), web.tick()) == (1, 0)
    assert fired == [(WEB, "photos_settled")]
    TimerScheduler(timers, InlineQueue(), fire=record, reaches=lambda maker: not on_the_web(maker)).tick()
    assert fired == [(WEB, "photos_settled"), (MAKER, "photos_settled")]
    assert timers.due() == []


def test_more_waiting_timers_than_one_read_takes_never_hide_this_channels(database):
    """However many other-channel timers came due first, a page at a time reaches past them."""
    clock, fired = Clock(), []
    timers = SqliteTimers(database, clock=clock)
    for number in range(DUE_PER_READ + 1):
        timers.schedule(f"9198{number:08d}", "photos_settled", 1)
    clock.now += 2
    timers.schedule(WEB, "photos_settled", 0)  # due after every one of them
    record = lambda maker, name: fired.append((maker, name))  # noqa: E731
    assert TimerScheduler(timers, InlineQueue(), fire=record, reaches=on_the_web).tick() == 1
    assert fired == [(WEB, "photos_settled")]
    assert len(timers.due(limit=1_000)) == DUE_PER_READ + 1  # theirs all wait


def test_the_scheduler_thread_fires_due_timers_and_stops_cleanly(database):
    fired = threading.Event()
    timers = SqliteTimers(database)
    worker = KeyedWorker(workers=1)
    scheduler = TimerScheduler(timers, worker, fire=lambda maker, name: fired.set(), interval=0.01)
    scheduler.start()
    timers.schedule(MAKER, "photos_settled", 0)
    assert fired.wait(5)
    scheduler.stop()
    worker.close()
    assert not scheduler.running


def test_the_number_of_timers_due_is_counted_for_the_console(database):
    clock = Clock()
    timers = SqliteTimers(database, clock=clock)
    timers.schedule(MAKER, "photos_settled", 0)
    timers.schedule(OTHER, "photos_settled", 60)
    assert timers.count_due() == 1


def test_only_the_due_timers_of_makers_the_channel_reaches_are_counted(database):
    timers = SqliteTimers(database, clock=Clock())
    timers.schedule(MAKER, "photos_settled", 0)  # a WhatsApp maker's, kept while the web chat runs
    timers.schedule(WEB, "photos_settled", 0)
    timers.schedule(WEB, "label_reminder", 0)
    assert timers.count_due() == 3
    assert timers.count_due(reaches=lambda maker: maker.startswith(WEB_MAKER)) == 2

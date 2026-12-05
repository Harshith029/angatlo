"""Admitting and running incoming messages: the per-maker rate limit, the budgets per network address and the
per-maker worker queues."""
import asyncio
import threading

import pytest

from angatlo.intake import Budget, KeyedWorker, OneAtATime, RateLimit, RecentIds, SlowBody, read_capped
from angatlo.runtime.ports import TemporaryError

WAIT = 5.0  # seconds; generous so a slow CI machine never fails these, while a real hang still ends


class TwoParts:
    """A request whose body comes in two parts, with a pause between them."""

    def __init__(self, pause: float) -> None:
        self.headers: dict[str, str] = {}
        self._pause = pause

    async def stream(self):
        yield b"first part, "
        await asyncio.sleep(self._pause)
        yield b"second part"


def test_a_body_that_has_not_all_come_by_its_deadline_is_refused():
    with pytest.raises(SlowBody):
        asyncio.run(read_capped(TwoParts(pause=WAIT), limit=1000, seconds=0.05))


def test_a_body_that_comes_in_time_is_read_whole():
    assert asyncio.run(read_capped(TwoParts(pause=0), limit=1000, seconds=WAIT)) == b"first part, second part"


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_a_maker_gets_her_limit_per_window_and_no_more():
    clock = Clock()
    limit = RateLimit(limit=2, window=60, clock=clock)
    assert [limit.allow("a"), limit.allow("a"), limit.allow("a")] == [True, True, False]
    assert limit.allow("b")  # other makers are not affected


def test_the_window_slides():
    clock = Clock()
    limit = RateLimit(limit=1, window=60, clock=clock)
    assert limit.allow("a")
    clock.now = 59.9
    assert not limit.allow("a")
    clock.now = 60.0
    assert limit.allow("a")


def test_idle_makers_are_forgotten_once_many_are_tracked(monkeypatch):
    monkeypatch.setattr("angatlo.intake.MAX_TRACKED_MAKERS", 2)
    clock = Clock()
    limit = RateLimit(limit=1, window=60, clock=clock)
    limit.allow("a")
    limit.allow("b")
    clock.now = 120.0
    limit.allow("c")  # three tracked: a and b have been idle for a whole window
    assert limit.allow("a")  # a was forgotten, so she starts afresh


def test_a_refund_gives_back_the_last_message_counted():
    limit = RateLimit(limit=1, clock=lambda: 0.0)
    assert limit.allow("m1")
    limit.refund("m1")
    assert limit.allow("m1") and not limit.allow("m1")
    limit.refund("someone never seen")  # nothing to give back, and no error


def test_refunding_her_only_message_leaves_no_empty_entry_to_trip_the_cleanup(monkeypatch):
    monkeypatch.setattr("angatlo.intake.MAX_TRACKED_MAKERS", 2)
    limit = RateLimit(limit=1, window=60, clock=Clock())
    limit.allow("a")
    limit.refund("a")
    limit.allow("b")
    assert limit.allow("c")  # the cleanup of idle makers runs here and must not crash


def test_uploads_stop_at_the_byte_budget_until_the_window_slides():
    clock = Clock()
    budget = Budget(limit=100, window=3600, clock=clock)
    assert budget.take("a", 60) and budget.take("a", 40)
    assert not budget.take("a", 1)  # this hour's 100 bytes are used
    assert budget.take("b", 100)  # another address has its own budget
    clock.now = 3599.9
    assert not budget.take("a", 1)
    clock.now = 3600.0
    assert budget.take("a", 100)


def test_a_file_bigger_than_what_is_left_takes_nothing():
    budget = Budget(limit=100, window=60, clock=Clock())
    assert budget.take("a", 30)
    assert not budget.take("a", 71) and not budget.take("a", 1000)
    assert budget.take("a", 70)  # the refused ones used up nothing


def test_an_amount_given_back_can_be_taken_again():
    """A message refused by a later check, or one the bot did not take, gives back what it took."""
    budget = Budget(limit=100, window=60, clock=Clock())
    sixty = budget.take("a", 60)
    assert sixty is not None and budget.take("a", 40) is not None
    budget.give_back(sixty)
    assert budget.take("a", 60) is not None and budget.take("a", 1) is None
    budget.give_back(sixty)  # given back already: nothing changes
    assert budget.take("a", 1) is None


def test_giving_back_returns_what_that_request_took_and_never_a_later_ones():
    """CodeRabbit, 5 Dec: give_back took the newest entry of the same size. A at 0 s and B at 1 s took 5 each, and
    giving back A's freed B's instead, so the address's hour ran out a second early, again and again."""
    clock = Clock()
    budget = Budget(limit=10, window=60, clock=clock)
    first = budget.take("a", 5)
    clock.now = 1.0
    assert budget.take("a", 5) is not None
    clock.now = 2.0
    budget.give_back(first)
    clock.now = 60.5  # A's would have run out by now; B's runs until 61 s
    assert budget.take("a", 5) is not None and budget.take("a", 1) is None


def test_what_ran_out_before_it_was_given_back_changes_nothing():
    clock = Clock()
    budget = Budget(limit=10, window=60, clock=clock)
    old = budget.take("a", 10)
    clock.now = 61.0
    assert budget.take("a", 10) is not None
    budget.give_back(old)  # its hour is over: the new one is still counted
    assert budget.take("a", 1) is None


def test_idle_addresses_are_forgotten_once_many_are_tracked(monkeypatch):
    monkeypatch.setattr("angatlo.intake.MAX_TRACKED_MAKERS", 2)
    clock = Clock()
    budget = Budget(limit=10, window=60, clock=clock)
    budget.take("a", 10)
    budget.take("b", 10)
    clock.now = 120.0
    budget.take("c", 10)  # three tracked: a and b have been idle for a whole window
    assert budget.take("a", 10)


def test_recent_ids_remember_the_newest_and_forget_the_oldest():
    recent = RecentIds(limit=2)
    for message_id in ("a", "b", "b", "c"):
        recent.add(message_id)
    assert [recent.seen(message_id) for message_id in ("a", "b", "c")] == [False, True, True]


def test_one_message_is_admitted_by_one_delivery_at_a_time_and_others_do_not_wait():
    turns, order = OneAtATime(), []

    async def deliver(message_id: str, name: str, stay: asyncio.Event) -> None:
        async with turns.turn(message_id):
            order.append(f"{name} in")
            await stay.wait()
            order.append(f"{name} out")

    async def run() -> None:
        held, free = asyncio.Event(), asyncio.Event()
        free.set()
        first = asyncio.create_task(deliver("m1", "first", held))
        second = asyncio.create_task(deliver("m1", "second", free))
        await asyncio.create_task(deliver("m2", "other", free))  # another message never waits for m1
        assert order == ["first in", "other in", "other out"]  # the second delivery of m1 waits its turn
        held.set()
        await asyncio.wait_for(asyncio.gather(first, second), WAIT)

    asyncio.run(run())
    assert order == ["first in", "other in", "other out", "first out", "second in", "second out"]
    assert len(turns) == 0  # nothing is left behind once every turn has ended


def test_a_turn_that_ends_in_an_error_leaves_nothing_behind():
    turns = OneAtATime()

    async def fail() -> None:
        async with turns.turn("m1"):
            raise TemporaryError("the journal could not be written")

    with pytest.raises(TemporaryError):
        asyncio.run(fail())
    assert len(turns) == 0


def test_one_makers_messages_run_in_the_order_they_came():
    worker, ran, gate = KeyedWorker(workers=4), [], threading.Event()
    worker.submit("a", lambda: (gate.wait(WAIT), ran.append(1)))
    for n in (2, 3, 4):
        worker.submit("a", lambda n=n: ran.append(n))
    gate.set()
    worker.close()
    assert ran == [1, 2, 3, 4]


def test_a_slow_maker_does_not_hold_up_another():
    worker, gate, other_ran = KeyedWorker(workers=2), threading.Event(), threading.Event()
    worker.submit("slow", lambda: gate.wait(WAIT))
    worker.submit("quick", other_ran.set)
    assert other_ran.wait(WAIT)  # ran while the slow maker's message was still waiting on the gate
    gate.set()
    worker.close()


def test_new_work_is_refused_when_too_much_is_waiting():
    worker, gate = KeyedWorker(workers=1, max_pending=2), threading.Event()
    assert worker.submit("a", lambda: gate.wait(WAIT))
    assert worker.submit("b", lambda: None)
    assert not worker.submit("c", lambda: None)
    gate.set()
    worker.close()


def test_a_failing_task_does_not_strand_the_ones_behind_it(caplog):
    worker, ran = KeyedWorker(workers=1), []

    def boom() -> None:
        raise RuntimeError("boom")

    worker.submit("a", boom)
    worker.submit("a", lambda: ran.append("next"))
    worker.close()
    assert ran == ["next"] and "queued task failed" in caplog.text


def test_a_closed_worker_takes_no_more_work():
    worker = KeyedWorker(workers=1)
    worker.close()
    assert not worker.submit("a", lambda: None)


def test_a_worker_whose_threads_are_gone_refuses_work_instead_of_crashing():
    worker = KeyedWorker(workers=1)
    worker._pool.shutdown()  # what interpreter shutdown does underneath, before close() is ever called
    assert not worker.submit("a", lambda: None)
    assert not worker.submit("a", lambda: None)  # nothing half-registered was left behind by the first try

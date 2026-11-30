"""Admitting and running incoming messages: the per-maker rate limit and the per-maker worker queues."""
import threading

from angatlo.intake import KeyedWorker, RateLimit, RecentIds

WAIT = 5.0  # seconds; generous so a slow CI machine never fails these, while a real hang still ends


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


def test_recent_ids_remember_the_newest_and_forget_the_oldest():
    recent = RecentIds(limit=2)
    for message_id in ("a", "b", "b", "c"):
        recent.add(message_id)
    assert [recent.seen(message_id) for message_id in ("a", "b", "c")] == [False, True, True]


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

"""The demo helper: on a public demo it closes the two café-helper tasks a judge would wait on, the way a person
would, and says plainly that the step is simulated. Real stores, a fake runtime and a fake voice."""
import time
from datetime import UTC, datetime, timedelta

import pytest

from angatlo.agent.messages import MESSAGES
from angatlo.agent.planner import CHECKED_NUMBER
from angatlo.agent.state import Case
from angatlo.console_forms import SHOP_FIELDS, read_shop
from angatlo.demo_helper import BUDGET_NOTES, DEMO_SHOP, NOTE, DemoHelper, DemoNote
from angatlo.runtime.fakes import RecordingSpending
from angatlo.runtime.ports import NoCaseSpending, TemporaryError
from angatlo.runtime.sqlite_store import Database, SqliteAudit, SqliteCaseStore, SqliteHandoffs, SqliteShops

NOW = datetime(2026, 12, 14, 6, 30, tzinfo=UTC)
MAKER, CASE = "web:0123456789abcdef01234567", "case-1"


class RunNow:
    def submit(self, key, task):
        task()
        return True


class Later:
    """Her queue, run by hand: a close waits until run() is called."""

    def __init__(self):
        self.waiting = []

    def submit(self, key, task):
        self.waiting.append(task)
        return True

    def run(self):
        waiting, self.waiting = self.waiting, []
        for task in waiting:
            task()


class FakeRuntime:
    def __init__(self, handoffs):
        self.handoffs = handoffs
        self.resolved = []
        self.fail = 0

    def resolve_handoff(self, maker_id, kind, facts):
        if self.fail:
            self.fail -= 1
            raise RuntimeError("down")
        self.resolved.append((maker_id, kind, dict(facts)))


class FlakyCases:
    """Her case store, whose next reads fail: a database that is busy for a moment."""

    def __init__(self, cases, fail):
        self.cases, self.fail = cases, fail

    def find(self, case_id):
        if self.fail:
            self.fail -= 1
            raise TemporaryError("the database is busy")
        return self.cases.find(case_id)


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class FlakyNote:
    """The note, whose first tries fail: her chat was busy for a moment."""

    def __init__(self, fail):
        self.fail, self.said = fail, []

    def __call__(self, case, message):
        if self.fail:
            self.fail -= 1
            raise TemporaryError("chat busy")
        self.said.append((case.maker_id, message))


@pytest.fixture
def world(tmp_path):
    database = Database(tmp_path / "angatlo.db")
    cases = SqliteCaseStore(database)
    cases.save(Case(CASE, MAKER), 0)
    handoffs = SqliteHandoffs(database, lambda: NOW)
    told: list[str] = []
    runtime = FakeRuntime(handoffs)
    clock = Clock()
    shops = SqliteShops(database, lambda: NOW)
    audit = SqliteAudit(database, lambda: NOW)

    def make(delay=5.0, retry=30.0, every=2.0, queue=None, store=None, now=lambda: NOW, reaches=lambda maker: True):
        return DemoHelper(handoffs=handoffs, cases=store or cases, shops=shops, runtime=runtime, queue=queue or RunNow(),
                          audit=audit, note=lambda case, message: told.append(
                              case.maker_id if message == NOTE else (case.maker_id, message)),
                          clock=clock, now=now, reaches=reaches,
                          delay=delay, retry=retry, every=every)

    yield type("World", (), dict(handoffs=handoffs, shops=shops, runtime=runtime, told=told, clock=clock,
                                 make=staticmethod(make), audit=audit, database=database, cases=cases))
    database.close()


def test_the_demo_shop_passes_the_console_forms_own_checks():
    shop, problems = read_shop(DEMO_SHOP, NOW)
    assert problems == [] and shop is not None
    assert set(DEMO_SHOP) >= {field.name for field in SHOP_FIELDS if field.name != "ean"}
    assert DEMO_SHOP["email"].endswith("@example.com") and DEMO_SHOP["care_email"].endswith("@example.com")
    assert DEMO_SHOP["city"] == "Mysuru" and DEMO_SHOP["state"] == "Karnataka"


def test_a_fssai_check_is_marked_checked_after_the_delay_in_the_consoles_facts(world):
    world.handoffs.open(CASE, "verify_fssai", {"number": "12345678901234"})
    helper = world.make()
    helper.run_once()
    assert world.runtime.resolved == []  # not yet: a person takes a moment
    world.clock.now += 6
    helper.run_once()
    assert world.runtime.resolved == [(MAKER, "verify_fssai", {"fssai_verified": "yes", CHECKED_NUMBER: "12345678901234"})]
    assert world.handoffs.waiting() == []
    assert world.told == [MAKER]
    assert ("helper", "closed:verify_fssai") in [(kind, name) for _, kind, name in world.audit.timeline(CASE)]


def test_a_listing_error_gets_a_made_up_shop_in_mysuru_and_closes(world):
    world.handoffs.open(CASE, "listing_error", {"problems": "no shop"})
    helper = world.make()
    helper.run_once()
    world.clock.now += 6
    helper.run_once()
    shop = world.shops.get(MAKER).shop
    assert (shop.address.city, shop.address.state, shop.email) == ("Mysuru", "Karnataka", "demo@example.com")
    assert world.runtime.resolved == [(MAKER, "listing_error", {})]
    assert world.handoffs.waiting() == [] and world.told == [MAKER]


def test_other_kinds_of_task_wait_for_a_person(world):
    for kind in ("maker_asked", "register_fssai", "fssai_licence", "message_lost", "unreadable_label"):
        world.handoffs.open(CASE, kind, {"photos": "2"} if kind == "unreadable_label" else {})
    helper = world.make()
    helper.run_once()
    world.clock.now += 600
    helper.run_once()
    assert world.runtime.resolved == [] and len(world.handoffs.waiting()) == 5 and world.told == []


def test_a_label_the_days_ai_budget_left_unread_asks_her_to_send_it_again_after_midnight(world):
    """No café helper reads labels on the demo: without this, a judge whose photos came after the day's AI budget
    ran out would wait for good, told only that a helper would help."""
    world.handoffs.open(CASE, "unreadable_label", {"photos": "2", "budget": "day"})
    helper = world.make()
    helper.run_once()
    world.clock.now += 6
    helper.run_once()
    assert world.told == [(MAKER, "demo_budget_day")]
    assert world.runtime.resolved == [(MAKER, "unreadable_label", {})]  # her chat asks for her photos again
    assert world.handoffs.waiting() == []


@pytest.mark.parametrize(("closed_after", "note"), [(5, "demo_budget_day"), (8, "demo_budget_new_day")])
def test_she_is_told_to_wait_for_midnight_only_while_it_is_still_ahead(world, closed_after, note):
    """A read the day's budget refused at 23:59:54 India time may be closed after midnight, when the budget has
    started again: then she is not told to wait for midnight, only that she can send her photos now (code review,
    15 Dec)."""
    refused = datetime(2026, 12, 14, 18, 29, 54, tzinfo=UTC)  # 23:59:54 India time
    SqliteHandoffs(world.database, lambda: refused).open(CASE, "unreadable_label", {"photos": "2", "budget": "day"})
    helper = world.make(now=lambda: refused + timedelta(seconds=closed_after))
    helper.run_once()
    world.clock.now += 6
    helper.run_once()
    assert world.told == [(MAKER, note)]
    assert world.runtime.resolved == [(MAKER, "unreadable_label", {})]  # her chat asks for her photos again
    assert world.handoffs.waiting() == []


def test_a_note_that_changed_since_an_earlier_try_is_said_too(world):
    """Said before midnight and tried again after it, as closing her task failed, her task's note is now that the
    budget has started again: a note is said once per task and message, so the newer one goes out (code review,
    15 Dec)."""
    refused = datetime(2026, 12, 14, 18, 29, 54, tzinfo=UTC)  # 23:59:54 India time
    SqliteHandoffs(world.database, lambda: refused).open(CASE, "unreadable_label", {"photos": "2", "budget": "day"})
    moment = [refused + timedelta(seconds=5)]
    world.runtime.fail = 1
    helper = world.make(retry=30, now=lambda: moment[0])
    helper.run_once()
    world.clock.now += 6
    helper.run_once()  # 23:59:59: the note is said, and closing her task fails
    assert world.told == [(MAKER, "demo_budget_day")] and len(world.handoffs.waiting()) == 1
    moment[0] = refused + timedelta(seconds=40)  # 00:00:34 India time
    world.clock.now += 30
    helper.run_once()
    assert world.told == [(MAKER, "demo_budget_day"), (MAKER, "demo_budget_new_day")]
    assert world.runtime.resolved == [(MAKER, "unreadable_label", {})] and world.handoffs.waiting() == []


def test_a_task_of_a_maker_this_chat_cannot_reach_is_left_for_her_own_channel(world):
    """A WhatsApp maker's task, from an earlier run on this database, is not closed by the web demo: no note could
    reach her, and her chat would wait with no word (code review, 15 Dec)."""
    world.handoffs.open(CASE, "unreadable_label", {"photos": "2", "budget": "case"})
    world.handoffs.open(CASE, "verify_fssai", {"number": "12345678901234"})
    helper = world.make(reaches=lambda maker: False)
    helper.run_once()
    world.clock.now += 6
    helper.run_once()
    world.clock.now += 60
    helper.run_once()
    assert world.told == [] and world.runtime.resolved == [] and len(world.handoffs.waiting()) == 2


def test_a_day_budget_task_whose_time_cannot_be_read_is_taken_as_todays(world):
    world.handoffs.open(CASE, "unreadable_label", {"photos": "2", "budget": "day"})
    with world.database.transaction() as connection:
        connection.execute("UPDATE handoffs SET opened_at = 'not a time'")
    helper = world.make()
    helper.run_once()
    world.clock.now += 6
    helper.run_once()
    assert world.told == [(MAKER, "demo_budget_day")] and world.handoffs.waiting() == []


def test_a_label_her_chats_ai_limit_left_unread_tells_her_to_start_a_new_chat(world):
    world.handoffs.open(CASE, "unreadable_label", {"photos": "2", "budget": "case"})
    helper = world.make()
    helper.run_once()
    world.clock.now += 6
    helper.run_once()
    assert world.told == [(MAKER, "demo_budget_case")]
    assert world.runtime.resolved == []  # this chat could not read new photos either: it waits, and she starts anew
    assert world.handoffs.waiting() == []
    assert ("helper", "closed:unreadable_label") in [(kind, name) for _, kind, name in world.audit.timeline(CASE)]


def test_her_chats_limit_note_that_cannot_be_sent_keeps_her_task_open_until_it_is_said(world, caplog):
    """Only this note tells her why her chat waits, so her task is never closed without it: a failure to send it
    is logged, and it is tried again after the wait (code review, 15 Dec)."""
    world.handoffs.open(CASE, "unreadable_label", {"photos": "2", "budget": "case"})
    helper = world.make(retry=30)
    helper._note = note = FlakyNote(fail=1)
    helper.run_once()
    world.clock.now += 6
    with caplog.at_level("WARNING"):
        helper.run_once()
    assert note.said == [] and len(world.handoffs.waiting()) == 1
    assert "note not sent" in caplog.text
    world.clock.now += 10
    helper.run_once()  # still inside the retry wait
    assert note.said == []
    world.clock.now += 30
    helper.run_once()
    assert note.said == [(MAKER, "demo_budget_case")] and world.handoffs.waiting() == []
    assert world.runtime.resolved == []


def test_each_budget_note_is_a_message_in_the_catalogue():
    assert set(BUDGET_NOTES) == {"day", "case"}
    assert "midnight India time" in MESSAGES[BUDGET_NOTES["day"]]
    assert "Start a new chat" in MESSAGES[BUDGET_NOTES["case"]]
    assert "started again" in MESSAGES["demo_budget_new_day"] and "midnight" not in MESSAGES["demo_budget_new_day"]


def test_a_task_a_person_closed_meanwhile_is_left_alone(world):
    world.handoffs.open(CASE, "verify_fssai", {"number": "12345678901234"})
    helper = world.make()
    helper.run_once()
    world.handoffs.close([row.id for row in world.handoffs.waiting()])
    world.clock.now += 6
    helper.run_once()
    assert world.runtime.resolved == [] and world.told == []


def test_an_older_task_is_closed_without_telling_her_case_when_a_newer_one_waits(world):
    world.handoffs.open(CASE, "verify_fssai", {"number": "12345678901234"})
    helper = world.make()
    helper.run_once()
    world.handoffs.open(CASE, "verify_fssai", {"number": "22222222222222"}, again=True)  # a second task, not the same
    world.clock.now += 6
    helper.run_once()  # the older one is superseded, the newer one is not yet old enough
    assert world.runtime.resolved == [] and len(world.handoffs.waiting()) == 1
    world.clock.now += 6
    helper.run_once()
    assert [r[2][CHECKED_NUMBER] for r in world.runtime.resolved] == ["22222222222222"]


def test_her_task_is_checked_with_the_newest_number_she_gave_before_its_turn_came(world):
    world.handoffs.open(CASE, "verify_fssai", {"number": "12345678901234"})
    queue = Later()
    helper = world.make(queue=queue)
    helper.run_once()
    world.clock.now += 6
    helper.run_once()  # queued in her queue, as she sends another number
    world.handoffs.open(CASE, "verify_fssai", {"number": "22222222222222"})  # the same task, newer details
    queue.run()
    assert [r[2][CHECKED_NUMBER] for r in world.runtime.resolved] == ["22222222222222"]
    assert world.handoffs.waiting() == [] and world.told == [MAKER]


def test_a_failure_is_logged_and_tried_again_later_without_telling_her_twice(world, caplog):
    world.handoffs.open(CASE, "verify_fssai", {"number": "12345678901234"})
    world.runtime.fail = 1
    helper = world.make(retry=30)
    helper.run_once()
    world.clock.now += 6
    with caplog.at_level("ERROR"):
        helper.run_once()
    assert "demo helper could not close a task" in caplog.text
    assert [record.error for record in caplog.records] == ["RuntimeError"]
    assert len(world.handoffs.waiting()) == 1 and world.told == [MAKER]
    world.clock.now += 10
    helper.run_once()  # still inside the retry wait
    assert world.runtime.resolved == []
    world.clock.now += 30
    helper.run_once()
    assert len(world.runtime.resolved) == 1 and world.handoffs.waiting() == []
    assert world.told == [MAKER]  # the note was said once


def test_a_task_whose_case_is_gone_is_left_for_a_person(world):
    world.handoffs.open("case-unknown", "listing_error", {})
    helper = world.make()
    helper.run_once()
    world.clock.now += 6
    helper.run_once()
    assert world.runtime.resolved == [] and len(world.handoffs.waiting()) == 1


def test_the_loop_on_its_thread_closes_a_task_and_survives_a_failed_look(world, monkeypatch, caplog):
    world.handoffs.open(CASE, "verify_fssai", {"number": "12345678901234"})
    helper = world.make(delay=0, every=0.01)
    calls = {"n": 0}
    real = helper.run_once

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("database busy")
        real()

    monkeypatch.setattr(helper, "run_once", flaky)
    helper.start()
    for _ in range(300):
        if world.runtime.resolved:
            break
        time.sleep(0.01)
    helper.stop()
    assert len(world.runtime.resolved) == 1
    assert "demo helper could not look at the tasks" in caplog.text


def test_a_full_queue_means_trying_again_later(world):
    world.handoffs.open(CASE, "verify_fssai", {"number": "12345678901234"})
    helper = world.make(retry=30)
    helper._queue = type("Full", (), {"submit": staticmethod(lambda key, task: False)})
    helper.run_once()
    world.clock.now += 6
    helper.run_once()
    assert world.runtime.resolved == []
    helper._queue = RunNow()
    world.clock.now += 31
    helper.run_once()
    assert len(world.runtime.resolved) == 1


def test_a_failed_read_of_her_case_leaves_her_task_to_be_tried_again_and_the_others_go_on(world):
    """The database is busy for a moment while her case is read: her task is tried again later, and the task queued
    with it is closed now. Neither waits for ever (CodeRabbit on #16)."""
    world.cases.save(Case("case-2", "web:fedcba9876543210fedcba98"), 0)
    world.handoffs.open(CASE, "verify_fssai", {"number": "12345678901234"})
    world.handoffs.open("case-2", "verify_fssai", {"number": "22345678901234"})
    helper = world.make(store=FlakyCases(world.cases, fail=1))
    helper.run_once()
    world.clock.now += 6
    helper.run_once()  # her case cannot be read this time
    assert [maker for maker, _, _ in world.runtime.resolved] == ["web:fedcba9876543210fedcba98"]
    world.clock.now += 31
    helper.run_once()
    assert [maker for maker, _, _ in world.runtime.resolved] == ["web:fedcba9876543210fedcba98", MAKER]
    assert world.handoffs.waiting() == []


def test_a_note_that_cannot_be_sent_never_holds_her_back(world, caplog):
    world.handoffs.open(CASE, "verify_fssai", {"number": "12345678901234"})
    helper = world.make()

    def broken(case, message):
        raise TemporaryError("chat busy")

    helper._note = broken
    helper.run_once()
    world.clock.now += 6
    helper.run_once()
    assert len(world.runtime.resolved) == 1 and "note not sent" in caplog.text


def test_a_note_that_was_not_sent_is_said_when_her_task_is_tried_again(world):
    """A note counts as said only once it has gone out, so a task tried again tries its unsent note again too."""
    world.handoffs.open(CASE, "verify_fssai", {"number": "12345678901234"})
    world.runtime.fail = 1
    helper = world.make(retry=30)
    helper._note = note = FlakyNote(fail=1)
    helper.run_once()
    world.clock.now += 6
    helper.run_once()  # her note fails, and so does closing her task
    assert note.said == [] and len(world.handoffs.waiting()) == 1
    world.clock.now += 30
    helper.run_once()
    assert note.said == [(MAKER, NOTE)]
    assert len(world.runtime.resolved) == 1 and world.handoffs.waiting() == []


def test_a_deleted_case_leaves_no_shop_and_no_answer(world):
    world.handoffs.open(CASE, "listing_error", {})
    helper = world.make()
    helper.run_once()
    world.clock.now += 6
    helper._shops = type("Gone", (), {"save": staticmethod(lambda *a: False)})
    helper.run_once()
    assert world.runtime.resolved == [] and world.told == [] and len(world.handoffs.waiting()) == 1


class Chat:
    def __init__(self, reaches=True):
        self.sent, self._reaches = [], reaches

    def reaches(self, maker):
        return self._reaches

    def send_text(self, to, text):
        self.sent.append((to, text))


class Translator:
    def translate(self, text, source, target):
        return f"[{target}] {text}"


class Meter:
    def __init__(self):
        self.rows = []

    def record(self, *row):
        self.rows.append(row)


def test_the_note_is_said_in_her_language_and_plain_in_english():
    chat, meter = Chat(), Meter()
    say = DemoNote(chat, Translator(), meter, NoCaseSpending())
    say(Case("c1", MAKER, language="kn"))
    say(Case("c2", MAKER, language="en"))
    assert chat.sent[0][1].startswith("[kn] In this demo, the") and "simulated" in chat.sent[0][1]
    assert chat.sent[1][1] == "In this demo, the café helper's step is simulated."
    assert [row[:3] for row in meter.rows] == [("c1", "sarvam_translate", "characters")]
    assert NOTE == "demo_helper_note"


def test_the_note_is_paid_for_from_her_chats_own_ai_limit():
    """A translation not kept yet counts against her chat's own limit, as the bot's replies to her do, so past it
    she gets the English (runtime/compose.py) and the day's budget pays nothing more for her chat (code review,
    15 Dec)."""
    spending, chat, paid_for = RecordingSpending(), Chat(), []

    class Paid:
        def translate(self, text, source, target):
            paid_for.append(spending.current)
            return f"[{target}] {text}"

    DemoNote(chat, Paid(), Meter(), spending)(Case("c1", MAKER, language="kn"))
    assert paid_for == ["c1"] and spending.current == ""
    assert chat.sent[0][1].startswith("[kn] In this demo")


def test_a_budget_note_is_said_like_the_note():
    chat = Chat()
    DemoNote(chat, Translator(), Meter(), NoCaseSpending())(Case("c1", MAKER, language="en"), BUDGET_NOTES["day"])
    assert chat.sent[0][1] == MESSAGES["demo_budget_day"]


def test_a_maker_the_chat_cannot_reach_is_told_nothing():
    chat, spending = Chat(reaches=False), RecordingSpending()
    DemoNote(chat, Translator(), Meter(), spending)(Case("c1", MAKER, language="kn"))
    assert chat.sent == [] and spending.entered == []

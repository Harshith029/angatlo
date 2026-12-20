"""The demo helper: on a public demo it closes the café-helper tasks a judge would wait on, the way a person
would, and says plainly that the step is simulated. Real stores, a fake runtime and a fake voice."""
import time
from datetime import UTC, datetime

import pytest

from angatlo.agent.planner import CHECKED_NUMBER
from angatlo.agent.state import Case, Source, with_fact
from angatlo.console_forms import SHOP_FIELDS, read_shop
from angatlo.demo_helper import DEMO_SHOP, NOTE, SAMPLE_FSSAI, STUCK_NOTE, DemoHelper, DemoNote
from angatlo.runtime.ports import TemporaryError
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

    def make(delay=5.0, retry=30.0, every=2.0, queue=None, store=None):
        return DemoHelper(handoffs=handoffs, cases=store or cases, shops=shops, runtime=runtime, queue=queue or RunNow(),
                          audit=audit, note=lambda case, key=NOTE: told.append(case.maker_id if key == NOTE else (case.maker_id, key)), clock=clock, now=lambda: NOW,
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


def registered(world) -> None:
    """Her case as the real chat saves it once the demo registered her (the fake runtime only records the facts)."""
    case = world.cases.find(CASE)
    for name, value in (("fssai_number", SAMPLE_FSSAI), ("fssai_verified", "yes"), (CHECKED_NUMBER, SAMPLE_FSSAI)):
        case = with_fact(case, name, value, Source.HELPER)
    world.cases.save(case, case.version)


def test_the_check_of_the_number_a_registration_filled_in_is_closed_without_a_second_note(world):
    """Live, 20 Dec: after 'I don't have one' the note came twice, 8 seconds apart, the second under her next
    question. Closing the registration with the sample number sends that number for its usual FoSCoS check
    (planner._open_fssai_check), which the demo helper closes too; the registration's note already said it."""
    world.handoffs.open(CASE, "register_fssai", {"number": ""})
    helper = world.make()
    helper.run_once()
    world.clock.now += 6
    helper.run_once()
    registered(world)
    world.handoffs.open(CASE, "verify_fssai", {"number": SAMPLE_FSSAI})  # what the chat opens next
    helper.run_once()
    world.clock.now += 6
    helper.run_once()
    assert [kind for _, kind, _ in world.runtime.resolved] == ["register_fssai", "verify_fssai"]
    assert world.handoffs.waiting() == [] and world.told == [MAKER]


def test_a_number_she_gives_after_the_registration_is_a_new_check_with_its_own_note(world):
    registered(world)
    world.handoffs.open(CASE, "verify_fssai", {"number": "12345678901234"})
    helper = world.make()
    helper.run_once()
    world.clock.now += 6
    helper.run_once()
    assert len(world.runtime.resolved) == 1 and world.told == [MAKER]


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


def test_a_failure_or_a_label_that_still_fails_waits_for_a_person(world):
    for kind in ("render_failed", "label_delivery", "message_lost"):
        world.handoffs.open(CASE, kind, {})
    helper = world.make()
    helper.run_once()
    world.clock.now += 600
    helper.run_once()
    assert world.runtime.resolved == [] and len(world.handoffs.waiting()) == 3 and world.told == []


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

    def broken(case, key=NOTE):
        raise TemporaryError("chat busy")

    helper._note = broken
    helper.run_once()
    world.clock.now += 6
    helper.run_once()
    assert len(world.runtime.resolved) == 1 and "note not sent" in caplog.text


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
    say = DemoNote(chat, Translator(), meter)
    say(Case("c1", MAKER, language="kn"))
    say(Case("c2", MAKER, language="en"))
    assert chat.sent[0][1].startswith("[kn] In this demo, the") and "simulated" in chat.sent[0][1]
    assert chat.sent[1][1] == "In this demo, the café helper's step is simulated. Anything it fills in is a sample."
    assert [row[:3] for row in meter.rows] == [("c1", "sarvam_translate", "characters")]
    assert NOTE == "demo_helper_note"


def test_a_maker_the_chat_cannot_reach_is_told_nothing():
    chat = Chat(reaches=False)
    DemoNote(chat, Translator(), Meter())(Case("c1", MAKER, language="kn"))
    assert chat.sent == []


@pytest.mark.parametrize(("kind", "facts"), [
    ("register_fssai", {"fssai_number": SAMPLE_FSSAI, "fssai_verified": "yes", CHECKED_NUMBER: SAMPLE_FSSAI}),
    ("shelf_life_test", {"shelf_life_basis": "lab", "shelf_life_days": "180"}),
    ("fssai_licence", {}),
    ("unreadable_label", {}),
    ("maker_asked", {}),
    ("couldnt_understand", {}),  # no answer: she is asked again
    ("label_change", {}),  # her label as it is: nothing changes
])
def test_each_task_a_judge_can_reach_is_closed_with_a_sample_after_the_delay(world, kind, facts):
    world.handoffs.open(CASE, kind, {"question": "q_unit_cost"} if kind == "couldnt_understand" else {})
    helper = world.make()
    helper.run_once()
    assert world.runtime.resolved == []  # not yet: a person takes a moment
    world.clock.now += 6
    helper.run_once()
    assert world.runtime.resolved == [(MAKER, kind, facts)]
    assert world.handoffs.waiting() == [] and world.told == [MAKER]
    assert ("helper", f"closed:{kind}") in [(who, name) for _, who, name in world.audit.timeline(CASE)]


@pytest.mark.parametrize("kind", ["nutrition_report", "book_lab"])
def test_both_answers_to_the_nutrition_question_get_sample_values_per_100_g(world, kind):
    world.handoffs.open(CASE, kind, {})
    helper = world.make()
    helper.run_once()
    world.clock.now += 6
    helper.run_once()
    [(maker, closed, facts)] = world.runtime.resolved
    assert (maker, closed) == (MAKER, kind)
    assert facts == {"nutrition": "Per 100 g: Energy=217 kcal; Protein=2 g; Carbohydrate=14 g; Total sugars=4 g; "
                                  "Total fat=17 g"}



def test_a_label_that_still_fails_is_left_for_a_person_and_she_is_told_once_how_to_start_again(world):
    world.handoffs.open(CASE, "resolve:net_quantity", {})
    helper = world.make()
    helper.run_once()
    assert world.told == []  # not yet: a person takes a moment
    world.clock.now += 6
    helper.run_once()
    world.clock.now += 600
    helper.run_once()
    assert world.runtime.resolved == [] and len(world.handoffs.waiting()) == 1  # closing it would open it again
    assert world.told == [(MAKER, STUCK_NOTE)]

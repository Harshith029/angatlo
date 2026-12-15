"""The helper console: the tasks waiting for a person, closing them, and the guards that keep it local."""
import re
import sqlite3
from datetime import timedelta
from decimal import Decimal
from types import MappingProxyType

import httpx
import pytest
from fastapi.testclient import TestClient
from test_console_forms import SHOP_FORM
from test_costs import USAGE
from test_runtime import MAKER, NOW, finish_demo, make_world, run_demo
from test_server import SETTINGS
from test_sqlite_store import T0, raw_sql, sqlite_runtime, ticking

from angatlo.agent.state import Case, Fact, Source, Stage
from angatlo.console import CHANGED, MAX_FORM_BYTES, Console, ConsoleServer, create_console
from angatlo.runtime.costs import priced
from angatlo.runtime.listing import InHouseListingChecker
from angatlo.runtime.ports import TemporaryError
from angatlo.runtime.shops import TEST_SEARCH
from angatlo.runtime.spend import SpendGuard
from angatlo.runtime.sqlite_store import (
    Database,
    SqliteAudit,
    SqliteBatches,
    SqliteCaseStore,
    SqliteHandoffs,
    SqliteIntake,
    SqliteMeter,
    SqliteShops,
    SqliteSpend,
)
from angatlo.runtime.timers import SqliteTimers
from angatlo.server import create_app

PORT = 8001
HOME = f"http://127.0.0.1:{PORT}"
WEB_ID = "web:abcdef0123456789abcdef01"


class RunNow:
    def __init__(self) -> None:
        self.keys: list[str] = []
        self.busy = False

    def submit(self, key, task):
        if self.busy:
            return False
        self.keys.append(key)
        task()
        return True


class Later:
    """A queue that keeps the tasks it takes until a test runs them, as a busy worker would."""

    def __init__(self) -> None:
        self.tasks: list = []

    def submit(self, key, task):
        self.tasks.append(task)
        return True

    def run_all(self) -> None:
        while self.tasks:
            self.tasks.pop(0)()


class Counting:
    """Counts the closes that reach the runtime; can be made to fail like a WhatsApp outage."""

    def __init__(self, runtime, fail_with: Exception | None = None) -> None:
        self.runtime, self.fail_with, self.calls = runtime, fail_with, 0

    def resolve_handoff(self, maker_id, kind, facts):
        self.calls += 1
        if self.fail_with is not None:
            raise self.fail_with
        self.runtime.resolve_handoff(maker_id, kind, facts)


class Desk:
    """The console on a SQLite database, beside the fake outside world's runtime."""

    def __init__(self, database: Database, queue=None, runtime=None, wait_seconds: float = 5.0, chat=None) -> None:
        """`chat` is the bot's web chat, in web mode (test_console_web.py); without one it is WhatsApp mode."""
        self.database, self.world, self.queue, self.chat = database, make_world(), queue or RunNow(), chat
        self.world.runtime = sqlite_runtime(self.world, database)
        self.cases, self.handoffs, self.audit = SqliteCaseStore(database), SqliteHandoffs(database), SqliteAudit(database)
        self.spend = SqliteSpend(database, clock=lambda: NOW)
        self.shops = SqliteShops(database, clock=lambda: NOW)
        console = Console(handoffs=self.handoffs, cases=self.cases, audit=self.audit,
                          meter=SqliteMeter(database), read_jobs=2, batches=SqliteBatches(database),
                          intake=SqliteIntake(database), timers=SqliteTimers(database),
                          guard=SpendGuard(self.spend, Decimal("25"), clock=lambda: NOW),
                          runtime=runtime or self.world.runtime, queue=self.queue, daily_rupees=Decimal("25"),
                          shops=self.shops, checker=InHouseListingChecker(self.shops.get, TEST_SEARCH, lambda: NOW),
                          clock=lambda: NOW, close_wait_seconds=wait_seconds, chat=chat)
        self.client = TestClient(create_console(console, PORT), base_url=HOME)

    def open_task(self) -> int:
        [task] = self.handoffs.waiting()
        return task.id

    def form(self, task_id: int) -> dict:
        """The hidden fields of a task's form: the secret, and the case and kind it was opened for."""
        page = self.client.get(f"/handoffs/{task_id}").text
        return dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)">', page))

    def shop_hidden(self, task_id: int) -> dict:
        page = self.client.get(f"/handoffs/{task_id}/shop").text
        return dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)">', page))

    def save_shop(self, task_id: int, fields: dict, hidden: dict | None = None, headers: dict | None = None):
        form = (self.shop_hidden(task_id) if hidden is None else hidden) | fields
        return self.client.post(f"/handoffs/{task_id}/shop", data=form, headers=headers or {}, follow_redirects=False)

    def close(self, task_id: int, fields: dict, hidden: dict | None = None, headers: dict | None = None):
        form = (self.form(task_id) if hidden is None else hidden) | fields
        return self.client.post(f"/handoffs/{task_id}/resolve", data=form, headers=headers or {},
                                follow_redirects=False)


@pytest.fixture
def desk(tmp_path):
    database = Database(tmp_path / "angatlo.db")
    yield Desk(database)
    database.close()


@pytest.fixture
def waiting(desk):
    """Her demo conversation, waiting for the helper's FSSAI check."""
    run_demo(desk.world)
    assert desk.cases.load(MAKER).stage == Stage.WAITING
    return desk


def test_the_list_shows_what_waits_with_her_number_masked(waiting):
    page = waiting.client.get("/")
    assert page.status_code == 200
    assert "Checking your FSSAI number" in page.text and "0001" in page.text
    assert MAKER not in page.text  # the full number shows only on the task itself


def test_a_task_shows_her_case_her_number_and_the_form(waiting):
    page = waiting.client.get(f"/handoffs/{waiting.open_task()}")
    assert page.status_code == 200
    assert MAKER in page.text and "20123456789012" in page.text and "foscos.fssai.gov.in" in page.text
    assert 'value="yes"' in page.text and 'value="no"' in page.text


def test_closing_the_fssai_check_moves_her_case_on_in_her_own_queue(waiting):
    task_id = waiting.open_task()
    closed = waiting.close(task_id, {"fssai_verified": "yes"})
    assert closed.status_code == 303 and closed.headers["location"] == f"/?closed={task_id}"
    case = waiting.cases.load(MAKER)
    assert case.stage == Stage.LABEL_REVIEW and case.fact("fssai_verified") == "yes"
    assert waiting.queue.keys == [MAKER]
    assert waiting.handoffs.waiting() == []
    assert "Closed. Her case has moved on." in waiting.client.get(f"/?closed={task_id}").text


def test_a_second_click_changes_nothing(waiting):
    task_id = waiting.open_task()
    hidden = waiting.form(task_id)  # the page of a closed task has no form left to take it from
    waiting.close(task_id, {"fssai_verified": "yes"}, hidden=hidden)
    before = waiting.cases.load(MAKER)
    again = waiting.close(task_id, {"fssai_verified": "yes"}, hidden=hidden)
    assert again.status_code == 303 and "already=1" in again.headers["location"]
    assert waiting.cases.load(MAKER) == before


@pytest.mark.parametrize(("secret", "headers"), [
    ("", {}), ("wrong", {}), (None, {"Origin": "https://evil.example"}), (None, {"Sec-Fetch-Site": "cross-site"}),
    (None, {"Origin": "null"}), (None, {"Origin": "null", "Sec-Fetch-Site": "cross-site"}),
    (None, {"Sec-Fetch-Site": "same-site"}),
    (None, {"Origin": "https://evil.example", "Sec-Fetch-Site": "same-origin"}),
], ids=["no-secret", "wrong-secret", "another-origin", "cross-site-fetch", "hidden-origin-alone",
        "hidden-origin-cross-site", "another-port-on-this-laptop", "another-origin-claiming-same-origin"])
def test_a_form_that_did_not_come_from_the_console_is_refused(waiting, secret, headers):
    task_id = waiting.open_task()
    hidden = waiting.form(task_id) | ({} if secret is None else {"secret": secret})
    refused = waiting.close(task_id, {"fssai_verified": "yes"}, hidden=hidden, headers=headers)
    assert refused.status_code == 403
    assert waiting.cases.load(MAKER).stage == Stage.WAITING and len(waiting.handoffs.waiting()) == 1


def test_the_consoles_own_form_is_taken_when_the_browser_hides_its_origin(waiting):
    """Live test, 1 Dec: Chrome sent "Origin: null" with the console's own form, as browsers do when a
    page's referrer policy is "no-referrer", and the console refused itself. Sec-Fetch-Site, which only
    the browser can set, still said the form came from this console's page."""
    task_id = waiting.open_task()
    closed = waiting.close(task_id, {"fssai_verified": "yes"},
                           headers={"Origin": "null", "Sec-Fetch-Site": "same-origin"})
    assert closed.status_code == 303 and waiting.handoffs.waiting() == []


def test_a_request_naming_another_host_is_refused(waiting):
    rebound = TestClient(waiting.client.app, base_url=f"http://evil.example:{PORT}")
    assert rebound.get("/").status_code == 400


def test_bad_input_comes_back_with_its_problem_and_closes_nothing(waiting):
    task_id = waiting.open_task()
    page = waiting.close(task_id, {"fssai_verified": "maybe"})
    assert page.status_code == 400 and "please pick one" in page.text
    assert len(waiting.handoffs.waiting()) == 1


def test_a_correction_form_starts_with_her_answer_and_mentions_no_buttons(desk):
    """Live test, 1 Dec: the additives form said "or press None", which a web form has no button for, and
    started empty, so the helper had to type her whole answer again."""
    desk.cases.save(Case("c1", MAKER, stage=Stage.WAITING, open_handoffs=frozenset({"resolve:additives"}),
                         facts=MappingProxyType({"additives": Fact("preservative INS 211", Source.MAKER)})), 0)
    desk.handoffs.open("c1", "resolve:additives", {"item": "additives"})
    page = desk.client.get(f"/handoffs/{desk.open_task()}").text
    assert "press None" not in page and 'value="preservative INS 211"' in page


def test_a_choice_she_already_made_starts_selected(desk):
    desk.cases.save(Case("c1", MAKER, stage=Stage.WAITING, open_handoffs=frozenset({"resolve:veg_mark"}),
                         facts=MappingProxyType({"veg_mark": Fact("veg", Source.MAKER)})), 0)
    desk.handoffs.open("c1", "resolve:veg_mark", {"item": "veg_mark"})
    page = desk.client.get(f"/handoffs/{desk.open_task()}").text
    assert re.search(r'value="veg"\s+checked', page) and not re.search(r'value="non-veg"\s+checked', page)


SAMBAR_LINES = {"food_name": "Sambar Podi", "ingredients": "Coriander, Red chilli, Toor dal, Chana dal, Cumin, Asafoetida",
                "allergen_line": "", "maker_address": "Savitri Home Masala, 7-3 Arundelpet 4th Line, Guntur 522002"}


def test_a_label_change_opens_with_her_label_and_her_case_takes_only_the_changed_line(desk):
    """Live test, 2 Dec: "Change" let the helper edit only the allergen line, so a misread ingredient stayed."""
    phone = run_demo(desk.world)
    desk.close(desk.open_task(), {"fssai_verified": "yes"})
    first = desk.cases.load(MAKER).label_hash
    phone.tap("CHANGE:label")
    task_id = desk.open_task()
    page = desk.client.get(f"/handoffs/{task_id}").text
    assert '<textarea name="ingredients"' in page and SAMBAR_LINES["ingredients"] in page
    fixed = {**SAMBAR_LINES, "ingredients": SAMBAR_LINES["ingredients"] + ", Curry leaves"}
    assert desk.close(task_id, fixed).status_code == 303
    case = desk.cases.load(MAKER)
    assert case.stage == Stage.LABEL_REVIEW and case.label_hash != first  # drawn again, for her to approve
    assert {name for name, fact in case.facts.items() if fact.source == Source.HELPER} == {
        "fssai_verified", "fssai_checked", "ingredients"}  # the check saves the number it checked
    phone.tap(phone.last_buttons()[0])
    assert desk.cases.load(MAKER).pending == "q_unit_cost"


def test_a_task_links_to_her_shop_profile(waiting):
    task_id = waiting.open_task()
    assert f'href="/handoffs/{task_id}/shop"' in waiting.client.get(f"/handoffs/{task_id}").text


def test_her_shop_profile_is_saved_and_shown_again(waiting):
    task_id = waiting.open_task()
    saved = waiting.save_shop(task_id, SHOP_FORM)
    assert saved.status_code == 303 and saved.headers["location"] == f"/handoffs/{task_id}/shop?saved=1"
    assert waiting.shops.get(MAKER).shop.name == SHOP_FORM["shop_name"]
    page = waiting.client.get(saved.headers["location"]).text
    assert "Saved." in page and 'value="Lakshmi Home Foods (test)"' in page and 'value="16.306652,80.436540"' in page


def test_a_shop_form_with_a_mistake_comes_back_and_saves_nothing(waiting):
    task_id = waiting.open_task()
    page = waiting.save_shop(task_id, {**SHOP_FORM, "pin_code": "52200"})
    assert page.status_code == 400 and "PIN" in page.text and waiting.shops.get(MAKER) is None
    assert 'value="52200"' in page.text  # what the helper typed stays, to be corrected


@pytest.mark.parametrize(("secret", "headers"), [("wrong", {}), (None, {"Sec-Fetch-Site": "cross-site"})],
                         ids=["wrong-secret", "cross-site"])
def test_a_shop_form_not_from_the_console_is_refused(waiting, secret, headers):
    task_id = waiting.open_task()
    hidden = waiting.shop_hidden(task_id) | ({} if secret is None else {"secret": secret})
    refused = waiting.save_shop(task_id, SHOP_FORM, hidden=hidden, headers=headers)
    assert refused.status_code == 403 and waiting.shops.get(MAKER) is None


def test_with_her_shop_on_file_her_listing_check_passes(desk):
    """Step 2's aim, through the console: the check stops asking for her shop and passes her listing."""
    finish_demo(desk.world, run_demo(desk.world))
    desk.handoffs.open(desk.cases.load(MAKER).case_id, "listing_error", {"errors": "seller_profile"})
    [task_id] = [task.id for task in desk.handoffs.waiting() if task.kind == "listing_error"]
    assert "still finds: her shop profile" in desk.client.get(f"/handoffs/{task_id}/shop").text
    desk.save_shop(task_id, SHOP_FORM)
    assert "Her listing passes the check." in desk.client.get(f"/handoffs/{task_id}/shop").text


def test_a_damaged_shop_profile_can_be_typed_again_and_saved_over(waiting):
    """Review, 1 Dec: a saved profile that no longer read back gave the helper an error page and no form."""
    task_id = waiting.open_task()
    waiting.save_shop(task_id, SHOP_FORM)
    raw_sql(waiting.database.path, "UPDATE shops SET body = '{\"v\": 1}'")
    page = waiting.client.get(f"/handoffs/{task_id}/shop")
    assert page.status_code == 200 and "could not be read" in page.text
    assert waiting.save_shop(task_id, SHOP_FORM).status_code == 303
    assert waiting.shops.get(MAKER).shop.name == SHOP_FORM["shop_name"]


def test_a_busy_database_never_gives_her_shop_a_new_ondc_id(waiting, monkeypatch):
    """Review, 1 Dec: a save while her saved profile could not be read for a moment gave her shop a new id."""
    task_id = waiting.open_task()
    waiting.save_shop(task_id, SHOP_FORM)
    kept_id, hidden = waiting.shops.get(MAKER).shop.provider_id, waiting.shop_hidden(task_id)

    def busy(maker):
        raise TemporaryError("SQLite: SQLITE_BUSY")

    monkeypatch.setattr(waiting.shops, "get", busy)
    page = waiting.save_shop(task_id, {**SHOP_FORM, "shop_name": "Lakshmi Foods"}, hidden=hidden)
    assert page.status_code == 503 and "nothing was saved" in page.text
    assert 'value="Lakshmi Foods"' in page.text  # what the helper typed stays, to save again
    monkeypatch.undo()
    assert (waiting.shops.get(MAKER).shop.provider_id, waiting.shops.get(MAKER).shop.name) == (
        kept_id, SHOP_FORM["shop_name"])


@pytest.mark.parametrize("writes_again", [False, True], ids=["case-gone", "new-case-started"])
def test_a_shop_save_that_meets_her_delete_halfway_saves_nothing(waiting, monkeypatch, writes_again):
    """Review, 1 Dec: a save that read her task before she deleted her case wrote her profile back after it,
    even once she had written again and so had a new case."""
    task_id = waiting.open_task()
    hidden, reading = waiting.shop_hidden(task_id), waiting.shops.get

    def deleted_meanwhile(maker):
        waiting.cases.purge(MAKER)  # her "delete my data" lands while the helper's save is under way
        if writes_again:
            waiting.cases.save(Case("her-new-case", MAKER), 0)
        return reading(maker)

    monkeypatch.setattr(waiting.shops, "get", deleted_meanwhile)
    page = waiting.save_shop(task_id, SHOP_FORM, hidden=hidden)
    monkeypatch.undo()
    assert page.status_code == 409 and "not saved" in page.text
    assert waiting.shops.get(MAKER) is None


def test_a_shop_form_opened_before_her_task_number_went_to_another_maker_saves_nothing(desk):
    """CodeRabbit on #9 (the same gap as its note on "Write to her"): the shop form sent only the task's number.
    Once her case was deleted, another maker's new task could take that number before the helper pressed Save, and
    her shop was saved as his. The form now carries the case and kind it was opened for, as the close form does."""
    other = "919800000002"
    desk.cases.save(Case("c1", MAKER, stage=Stage.WAITING, open_handoffs=frozenset({"verify_fssai"})), 0)
    desk.handoffs.open("c1", "verify_fssai", {"number": "20123456789012"})
    task_id = desk.open_task()
    hidden = desk.shop_hidden(task_id)
    desk.cases.purge(MAKER)
    desk.cases.save(Case("c2", other, stage=Stage.WAITING, open_handoffs=frozenset({"verify_fssai"})), 0)
    desk.handoffs.open("c2", "verify_fssai", {"number": "20999999999999"})
    assert desk.handoffs.get(task_id).case_id == "c2"  # her task's number now names his task
    page = desk.save_shop(task_id, SHOP_FORM, hidden=hidden)
    assert page.status_code == 409 and "changed after the page was opened" in page.text
    assert desk.shops.get(other) is None


def test_a_shop_form_in_long_telugu_is_never_refused_as_too_large(waiting):
    """Review, 1 Dec: each Telugu letter takes nine bytes in a posted form, past the task forms' size cap."""
    long_telugu = {name: "అ" * 290 for name in ("shop_name", "street", "locality", "city", "state", "care_name")}
    assert waiting.save_shop(waiting.open_task(), {**SHOP_FORM, **long_telugu}).status_code != 413


def test_her_shop_name_is_shown_as_text_never_run(waiting):
    task_id = waiting.open_task()
    waiting.save_shop(task_id, {**SHOP_FORM, "shop_name": "<b>Lakshmi</b> Foods"})
    page = waiting.client.get(f"/handoffs/{task_id}/shop").text
    assert "<b>Lakshmi</b>" not in page and "&lt;b&gt;Lakshmi&lt;/b&gt;" in page


def test_her_words_are_shown_as_text_never_run(desk):
    sneaky = "<script>alert(1)</script>"
    desk.cases.save(Case("c1", MAKER, stage=Stage.WAITING, open_handoffs=frozenset({"maker_asked"}),
                         facts=MappingProxyType({"food_name": Fact(sneaky, Source.MAKER)})), 0)
    desk.handoffs.open("c1", "maker_asked", {"note": sneaky})
    page = desk.client.get(f"/handoffs/{desk.open_task()}").text
    assert sneaky not in page and "&lt;script&gt;alert(1)&lt;/script&gt;" in page


def test_an_unknown_task_is_not_found(desk):
    assert desk.client.get("/handoffs/99").status_code == 404
    assert desk.client.post("/handoffs/99/resolve", data={"secret": "x"}).status_code in (403, 404)


def test_a_lost_first_message_with_no_case_is_marked_done(desk):
    desk.handoffs.open("case-x", "message_lost", {"kind": "text", "maker_id": MAKER})
    task_id = desk.open_task()
    assert MAKER in desk.client.get(f"/handoffs/{task_id}").text  # whom to call
    assert desk.close(task_id, {}).status_code == 303
    assert desk.handoffs.waiting() == [] and desk.queue.keys == []


def test_when_her_queue_is_full_the_task_stays_open(waiting):
    task_id = waiting.open_task()
    hidden = waiting.form(task_id)
    waiting.queue.busy = True
    busy = waiting.close(task_id, {"fssai_verified": "yes"}, hidden=hidden)
    assert busy.status_code == 503 and len(waiting.handoffs.waiting()) == 1


def test_the_top_bar_shows_todays_spend_and_waiting_work(desk):
    desk.spend.charge("sarvam_doc_ai", 150)
    page = desk.client.get("/").text
    assert "₹1.50 of ₹25" in page and "Nothing is waiting" in page
    assert "not yet erased" not in page


def test_the_top_bar_shows_deleted_rows_waiting_to_be_erased_until_an_erase_finishes(tmp_path):
    """CodeRabbit on #9: a delete whose erase did not finish looked like one that did. The top bar now says since
    when deleted rows have waited to be erased, until an erase finishes (TEAM-SETUP section 10 says what to do)."""
    database = Database(tmp_path / "angatlo.db", clock=lambda: T0)
    desk = Desk(database)
    reader = sqlite3.connect(database.path, isolation_level=None)
    try:
        desk.cases.save(Case("c1", MAKER), 0)
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM cases").fetchall()  # an older snapshot holds the erase back
        desk.cases.purge(MAKER)
        assert "Deleted rows not yet erased, since 3 Dec, 09:30" in desk.client.get("/").text
        reader.execute("COMMIT")
        assert desk.cases.erase_deleted()
        assert "not yet erased" not in desk.client.get("/").text
    finally:
        reader.close()
        database.close()


@pytest.mark.parametrize("path", ["/", "/handoffs/1"])
def test_the_public_server_has_no_console_pages(path):
    public = TestClient(create_app(SETTINGS, make_world().runtime))
    assert public.get(path).status_code == 404
    assert public.post("/handoffs/1/resolve").status_code in (404, 405)


def test_the_console_runs_on_its_own_local_listener_and_stops(desk):
    server = ConsoleServer(desk.client.app, port=0)  # any free port, on 127.0.0.1 only
    server.start()
    try:
        assert server.address[0] == "127.0.0.1"
        assert httpx.get(f"http://127.0.0.1:{server.address[1]}/health", timeout=5).json() == {"status": "ok"}
    finally:
        server.stop()
    assert not server.running


def test_pages_cannot_be_framed_by_another_site_or_kept_in_the_cache(desk):
    """A site that framed the console could trick a click on "Mark done"."""
    headers = desk.client.get("/").headers
    assert headers["x-frame-options"] == "DENY" and "frame-ancestors 'none'" in headers["content-security-policy"]
    assert headers["cache-control"] == "no-store" and headers["x-content-type-options"] == "nosniff"


def test_pages_name_the_console_on_its_own_forms_and_to_no_other_site(desk):
    """Under "same-origin" a browser sends the console's address as the Origin of its own forms, which an
    older browser without Sec-Fetch-Site needs, and sends nothing to the sites it links to, like FoSCoS."""
    assert desk.client.get("/").headers["referrer-policy"] == "same-origin"


def test_a_close_that_fails_says_so_and_the_task_stays_open(tmp_path):
    database = Database(tmp_path / "angatlo.db")
    try:
        desk = Desk(database, runtime=Counting(None, fail_with=RuntimeError("WhatsApp down")))
        run_demo(desk.world)
        task_id = desk.open_task()
        page = desk.close(task_id, {"fssai_verified": "yes"})
        assert page.status_code == 502 and "could not be closed (RuntimeError)" in page.text
        assert len(desk.handoffs.waiting()) == 1
    finally:
        database.close()


def test_a_close_still_running_says_so_instead_of_claiming_it_is_done(tmp_path):
    database = Database(tmp_path / "angatlo.db")
    try:
        later = Later()
        desk = Desk(database, queue=later, wait_seconds=0.05)
        run_demo(desk.world)
        task_id = desk.open_task()
        sent = desk.close(task_id, {"fssai_verified": "yes"})
        assert sent.headers["location"] == f"/?sent={task_id}"
        sent_page = desk.client.get(f"/?sent={task_id}").text
        assert "still being handled" in sent_page
        assert "may not be used" in sent_page  # it may change meanwhile, and then it stays open (CodeRabbit on #17)
        assert "send your answer again" in sent_page
        later.run_all()
        assert desk.handoffs.waiting() == []
    finally:
        database.close()


class Changing:
    """A queue in which something else changes her task just before the helper's answer runs."""

    def __init__(self) -> None:
        self.change = lambda: None

    def submit(self, key, task):
        self.change()
        task()
        return True


NEW_NUMBER = {"number": "22345678901234"}


def test_a_task_that_changes_while_its_answer_waits_in_her_queue_is_left_open(tmp_path):
    """CodeRabbit's re-check of #16: the old answer did not verify her new number, but it closed the task that asks
    about it, so nobody would have checked it."""
    database = Database(tmp_path / "angatlo.db")
    try:
        later, recording = Later(), Recording()
        desk = Desk(database, queue=later, wait_seconds=0.05)
        run_demo(desk.world)
        task_id = desk.open_task()
        desk.world.runtime.resolve_handoff = recording.resolve_handoff
        desk.close(task_id, {"fssai_verified": "yes"})
        desk.handoffs.open(desk.cases.load(MAKER).case_id, "verify_fssai", NEW_NUMBER)
        later.run_all()
        assert recording.kinds == []  # her case is not told the old answer
        [task] = desk.handoffs.waiting()
        assert (task.id, dict(task.detail)) == (task_id, NEW_NUMBER)
    finally:
        database.close()


def test_the_helper_sees_the_new_details_of_a_task_that_changed_as_the_answer_ran(tmp_path):
    database = Database(tmp_path / "angatlo.db")
    try:
        changing = Changing()
        desk = Desk(database, queue=changing)
        run_demo(desk.world)
        case_id = desk.cases.load(MAKER).case_id
        changing.change = lambda: desk.handoffs.open(case_id, "verify_fssai", NEW_NUMBER)
        page = desk.close(desk.open_task(), {"fssai_verified": "yes"})
        assert page.status_code == 409 and CHANGED in page.text and NEW_NUMBER["number"] in page.text
        assert len(desk.handoffs.waiting()) == 1
    finally:
        database.close()


def test_two_quick_clicks_close_the_task_once(tmp_path):
    database = Database(tmp_path / "angatlo.db")
    try:
        later = Later()
        desk = Desk(database, queue=later, wait_seconds=0.01)
        run_demo(desk.world)
        calls, original = [], desk.world.runtime.resolve_handoff
        desk.world.runtime.resolve_handoff = lambda *args: (calls.append(args), original(*args))
        task_id = desk.open_task()
        hidden = desk.form(task_id)
        desk.close(task_id, {"fssai_verified": "yes"}, hidden=hidden)
        desk.close(task_id, {"fssai_verified": "yes"}, hidden=hidden)  # before the first has run
        later.run_all()
        assert len(calls) == 1
        assert [name for kind, name in SqliteAudit(database).rows(desk.cases.load(MAKER).case_id)
                if kind == "helper"] == ["closed:verify_fssai"]
    finally:
        database.close()


def test_a_task_with_facts_is_not_closed_when_her_case_is_gone(desk):
    desk.handoffs.open("case-gone", "register_fssai", {"number": "20123456789012"})
    task_id = desk.open_task()
    page = desk.close(task_id, {"fssai_number": "20123456789099"})
    assert page.status_code == 409 and len(desk.handoffs.waiting()) == 1


def test_an_oversized_form_is_refused_before_it_is_read(waiting):
    task_id = waiting.open_task()
    page = waiting.close(task_id, {"fssai_verified": "yes", "padding": "x" * (MAX_FORM_BYTES + 1)})
    assert page.status_code == 413 and len(waiting.handoffs.waiting()) == 1


def test_the_bot_will_not_run_without_its_console(desk):
    import socket
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        server = ConsoleServer(desk.client.app, port=taken.getsockname()[1])
        with pytest.raises(RuntimeError, match="could not start"):
            server.start()
        assert not server.running


class Reopening:
    """A runtime whose case fails its listing check again while the helper's close runs, as with no shop
    profile yet: the case opens a new listing_error task before the old one is marked closed."""

    def __init__(self, handoffs: SqliteHandoffs) -> None:
        self.handoffs = handoffs

    def resolve_handoff(self, maker_id, kind, facts):
        self.handoffs.open("c1", kind, {"errors": "seller_profile"}, again=True)  # as the engine does


def test_closing_a_task_leaves_open_the_new_one_her_case_opened_meanwhile(tmp_path):
    database = Database(tmp_path / "angatlo.db")
    try:
        desk = Desk(database, runtime=Reopening(SqliteHandoffs(database)))
        desk.cases.save(Case("c1", MAKER, stage=Stage.WAITING, open_handoffs=frozenset({"listing_error"})), 0)
        desk.handoffs.open("c1", "listing_error", {"errors": "seller_profile"})
        old = desk.open_task()
        assert desk.close(old, {}).status_code == 303
        [new] = desk.handoffs.waiting()
        assert new.id != old and new.kind == "listing_error"  # the helper still sees the new failure
    finally:
        database.close()


@pytest.mark.parametrize("failure", [TemporaryError("SQLite: SQLITE_BUSY"), RuntimeError("a bug in the audit")],
                         ids=["database-busy", "anything-else"])
def test_a_close_whose_audit_note_fails_is_still_reported_closed(waiting, monkeypatch, failure):
    def broken(case_id, kind, name):
        raise failure

    monkeypatch.setattr(waiting.audit, "record", broken)
    task_id = waiting.open_task()
    closed = waiting.close(task_id, {"fssai_verified": "yes"})
    assert closed.status_code == 303 and closed.headers["location"] == f"/?closed={task_id}"
    assert waiting.handoffs.waiting() == []


def test_when_her_case_moved_on_but_the_task_was_not_marked_closed_the_page_says_so(waiting, monkeypatch):
    def broken(ids):
        raise TemporaryError("SQLite: SQLITE_BUSY")

    monkeypatch.setattr(waiting.handoffs, "close", broken)
    task_id = waiting.open_task()
    page = waiting.close(task_id, {"fssai_verified": "yes"})
    assert page.status_code == 502 and "Her case was updated" in page.text and "Nothing was saved" not in page.text
    assert waiting.cases.load(MAKER).stage == Stage.LABEL_REVIEW
    monkeypatch.undo()
    retried = waiting.close(task_id, {"fssai_verified": "yes"})  # trying again only closes the task
    assert retried.status_code == 303 and waiting.handoffs.waiting() == []


def test_a_form_for_a_task_that_changed_is_refused(waiting):
    task_id = waiting.open_task()
    hidden = waiting.form(task_id) | {"case": "another-case"}
    page = waiting.close(task_id, {"fssai_verified": "yes"}, hidden=hidden)
    assert page.status_code == 409 and len(waiting.handoffs.waiting()) == 1


def test_a_form_for_a_number_that_changed_after_the_page_opened_is_refused(waiting):
    """The helper checked one number, but her task now asks about another under the same task number. The answer
    must not be saved as the new number checked (CodeRabbit on #16); a fresh page closes it."""
    task_id = waiting.open_task()
    hidden = waiting.form(task_id)
    waiting.handoffs.open(waiting.cases.load(MAKER).case_id, "verify_fssai", {"number": "22345678901234"})
    assert [task.id for task in waiting.handoffs.waiting()] == [task_id]  # the same task, with new details
    page = waiting.close(task_id, {"fssai_verified": "yes"}, hidden=hidden)
    assert page.status_code == 409 and CHANGED in page.text and len(waiting.handoffs.waiting()) == 1
    assert waiting.close(task_id, {"fssai_verified": "yes"}).status_code == 303
    assert task_id not in [task.id for task in waiting.handoffs.waiting()]  # her own number gets a check of its own


class Bunching:
    """Holds the first close it is given; the second arrives before it ran, then both run in order, as when
    a helper clicks twice while the bot is busy with her messages."""

    def __init__(self) -> None:
        self.held = None

    def submit(self, key, task):
        if self.held is None:
            self.held = task
            return True
        self.held()
        task()
        return True


class Recording:
    """A runtime that only notes which kinds of task reached her case."""

    def __init__(self) -> None:
        self.kinds: list[str] = []

    def resolve_handoff(self, maker_id, kind, facts):
        self.kinds.append(kind)


def test_a_second_click_queued_behind_the_first_gets_its_answer_at_once(tmp_path):
    database = Database(tmp_path / "angatlo.db")
    try:
        desk = Desk(database, queue=Bunching(), wait_seconds=1.0)
        run_demo(desk.world)
        task_id = desk.open_task()
        hidden = desk.form(task_id)
        first = desk.close(task_id, {"fssai_verified": "yes"}, hidden=hidden)  # held: still being handled
        assert first.headers["location"] == f"/?sent={task_id}"
        second = desk.close(task_id, {"fssai_verified": "yes"}, hidden=hidden)  # runs both: the first closes it
        assert second.headers["location"] == f"/?closed={task_id}"  # answered at once, not after the wait
        assert desk.handoffs.waiting() == []
    finally:
        database.close()


def test_an_out_of_date_task_never_answers_a_newer_one_of_its_kind(tmp_path):
    database = Database(tmp_path / "angatlo.db")
    try:
        recording = Recording()
        desk = Desk(database, runtime=recording)
        desk.cases.save(Case("c1", MAKER, stage=Stage.WAITING, open_handoffs=frozenset({"listing_error"})), 0)
        desk.handoffs.open("c1", "listing_error", {"errors": "seller_profile"})
        desk.handoffs.open("c1", "listing_error", {"errors": "seller_profile"}, again=True)  # while a close ran
        older, newer = (task.id for task in desk.handoffs.waiting())
        stale = desk.close(older, {})
        assert stale.headers["location"] == f"/?superseded={older}"
        assert recording.kinds == []  # her case was not told anything from the old page
        assert [task.id for task in desk.handoffs.waiting()] == [newer]
        assert "out of date" in desk.client.get(f"/?superseded={older}").text
        assert desk.close(newer, {}).headers["location"] == f"/?closed={newer}"
        assert recording.kinds == ["listing_error"] and desk.handoffs.waiting() == []
    finally:
        database.close()


def test_a_trace_prices_what_her_case_used_and_times_her_label_and_listing(desk):
    desk.cases.save(Case("c9f3a1", WEB_ID, stage=Stage.ASKING, language="kn-IN"), expected_version=0)
    audit = SqliteAudit(desk.database, clock=ticking(T0, T0 + timedelta(minutes=20),
                                                     T0 + timedelta(minutes=42, seconds=30)))
    audit.record("c9f3a1", "event", "TextIn")
    audit.record("c9f3a1", "say", "label_ready")
    audit.record("c9f3a1", "say", "listing_passes")
    meter = SqliteMeter(desk.database)
    for (service, unit), quantity in USAGE.items():
        meter.record("c9f3a1", service, unit, quantity)
    page = desk.client.get("/trace/c9f3a1")
    assert page.status_code == 200
    assert "₹25.75" in page.text and "₹8.00" in page.text and "4,000" in page.text  # the case, a line, a count
    assert "<td>20 min</td>" in page.text and "<td>42 min 30 s</td>" in page.text
    assert "Web chat …ef01" in page.text and "kn-IN" in page.text and WEB_ID not in page.text
    assert "3 Dec, 09:30" in page.text  # her first step, on India's clock


def test_a_whole_demo_case_shows_on_its_trace_and_in_the_list_of_cases(desk):
    phone = run_demo(desk.world)
    finish_demo(desk.world, phone)
    case = desk.cases.load(MAKER)
    usage = SqliteMeter(desk.database).for_case(case.case_id)
    assert usage  # her photos were read and her voice notes heard
    trace = desk.client.get(f"/trace/{case.case_id}").text
    assert f"₹{priced(usage, read_jobs=2)}" in trace
    for message in ("label_ready", "listing_passes", "submitted", "freshness"):
        assert message in trace
    assert re.search(r"A passing listing</th><td>\d+ s</td>", trace)
    # her batch: packed 1 Dec with 120 days' shelf life, sold by her until its use-by date, online until 36 days before
    assert "<td>SP-261203-1530</td><td>01/12/2026</td><td>120 days</td><td>31/03/2027</td><td>23/02/2027</td>" in trace
    assert f"WhatsApp …{MAKER[-4:]}" in trace and MAKER not in trace  # judges may see it: never her number
    listed = desk.client.get("/cases").text
    assert f'href="/trace/{case.case_id}"' in listed and f"₹{priced(usage, read_jobs=2)}" in listed
    assert f"WhatsApp …{MAKER[-4:]}" in listed and MAKER not in listed


def test_her_tasks_page_links_to_her_cases_trace(desk):
    run_demo(desk.world)
    page = desk.client.get(f"/handoffs/{desk.open_task()}").text
    assert f'href="/trace/{desk.cases.load(MAKER).case_id}"' in page


def test_a_deleted_cases_trace_keeps_only_what_it_used(desk):
    SqliteMeter(desk.database).record("c0ffee", "sarvam_stt", "calls", 2)
    page = desk.client.get("/trace/c0ffee")
    assert page.status_code == 200
    assert "₹0.50" in page.text and "deleted" in page.text


@pytest.mark.parametrize("case_id", ["nosuchcase", "x" * 65, "c1.json"])
def test_a_trace_for_no_such_case_is_not_found(desk, case_id):
    assert desk.client.get(f"/trace/{case_id}").status_code == 404


def test_a_case_with_no_approved_label_says_it_has_no_batch_yet(desk):
    desk.cases.save(Case("c9f3a1", WEB_ID, stage=Stage.ASKING), expected_version=0)
    assert "No batch yet" in desk.client.get("/trace/c9f3a1").text


def test_the_list_of_cases_says_when_there_are_none(desk):
    page = desk.client.get("/cases")
    assert page.status_code == 200 and "No cases yet" in page.text

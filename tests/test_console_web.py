"""The helper console in web mode: who each task is for, her chat on her task's page, and "Write to her",
which puts a helper's words in her chat through her own queue, because a web maker has no number to call.
A maker on the channel that is off is marked: nothing reaches her in this mode."""
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from types import MappingProxyType

import pytest
from test_console import Desk, Later
from test_runtime import MAKER, NOW

from angatlo.adapters.webchat import FILE, HELPER, TAP, TEXT, WebChat
from angatlo.agent.state import Case, Fact, Source, Stage
from angatlo.runtime.ports import WEB_MAKER, Media, OutgoingButton
from angatlo.runtime.sqlite_store import Database
from angatlo.runtime.timers import SqliteTimers

HER = f"{WEB_MAKER}0123456789abcdef0123a1b2"  # a web maker's id, as the chat's routes make it
HIM = f"{WEB_MAKER}fedcba9876543210fedcc3d4"  # another web maker
OUT_OF_REACH = "so nothing reaches her now"  # her task's page, for a maker on the channel that is off


@pytest.fixture
def database(tmp_path):
    opened = Database(tmp_path / "angatlo.db")
    yield opened
    opened.close()


def web_desk(database: Database, **options) -> Desk:
    """The console in web mode, beside the bot's web chat on the same database."""
    return Desk(database, chat=WebChat(database, clock=lambda: NOW), **options)


def her_task(desk: Desk, maker: str = HER) -> int:
    """Her case, waiting for a helper to check her FSSAI number."""
    desk.cases.save(Case("c1", maker, stage=Stage.WAITING, open_handoffs=frozenset({"verify_fssai"}),
                         facts=MappingProxyType({"fssai_number": Fact("20123456789012", Source.MAKER)})), 0)
    desk.handoffs.open("c1", "verify_fssai", {"number": "20123456789012"})
    return desk.open_task()


def write(desk: Desk, task_id: int, text: str, secret: str | None = None, headers: dict | None = None):
    """A helper's "Write to her": the hidden fields as her task's page has them, then her words."""
    form = desk.form(task_id) | ({} if secret is None else {"secret": secret}) | {"text": text}
    return desk.client.post(f"/handoffs/{task_id}/write", data=form, headers=headers or {}, follow_redirects=False)


def test_the_top_bar_counts_only_the_timers_of_makers_the_web_chat_reaches(database):
    desk = web_desk(database)
    timers = SqliteTimers(database)
    timers.schedule(MAKER, "photos_settled", -60)  # a WhatsApp maker's: kept, not run, while the web chat runs
    timers.schedule(HER, "photos_settled", -60)
    assert "Timers due: 1" in desk.client.get("/").text


def test_a_web_maker_shows_as_web_chat_and_the_last_four_of_her_id(database):
    desk = web_desk(database)
    task_id = her_task(desk)
    listed, page = desk.client.get("/").text, desk.client.get(f"/handoffs/{task_id}").text
    assert "Web chat …a1b2" in listed and "Web chat …a1b2" in page
    assert HER not in listed and HER not in page  # her id is a hash: of no use to a helper


def test_her_task_shows_the_last_20_lines_of_her_chat_oldest_first(database):
    desk = web_desk(database)
    task_id = her_task(desk)
    for number in range(22):
        desk.chat.send_text(HER, f"line {number}")
    desk.chat.add_line(HER, "web-1", TAP, "Yes, start")
    desk.chat.add_line(HER, "web-2", FILE, upload=Media("", "image/jpeg", b"\xff\xd8\xff a label photo"))
    desk.chat.send_buttons(HER, "Is everything right?", [OutgoingButton("approve", "Yes, approve"),
                                                         OutgoingButton("change", "Change")])
    page = desk.client.get(f"/handoffs/{task_id}").text
    assert re.findall(r"\bline (\d+)", page) == [str(number) for number in range(5, 22)]  # 17, and 3 more below
    assert "tapped “Yes, start”" in page and "[photo]" in page
    assert "Is everything right? [Yes, approve | Change]" in page


def test_her_words_in_her_chat_are_shown_as_text_never_run(database):
    desk = web_desk(database)
    task_id = her_task(desk)
    desk.chat.add_line(HER, "web-1", TEXT, "<script>alert(1)</script>")
    page = desk.client.get(f"/handoffs/{task_id}").text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page and "<script>alert" not in page


def test_writing_to_her_puts_the_helpers_words_in_her_chat_through_her_queue(database):
    desk = web_desk(database)
    task_id = her_task(desk)
    sent = write(desk, task_id, "  Namaste! I am checking your FSSAI number now.  ")
    assert sent.status_code == 303 and sent.headers["location"] == f"/handoffs/{task_id}?written=1"
    [line] = desk.chat.lines(HER).lines
    assert (line.side, line.kind, line.text) == (HELPER, TEXT, "Namaste! I am checking your FSSAI number now.")
    assert desk.queue.keys == [HER]  # behind whatever the bot is still sending her
    page = desk.client.get(sent.headers["location"]).text
    assert "Your message is in her chat." in page and "wrote to her" in page  # a step in her timeline too
    assert len(desk.handoffs.waiting()) == 1  # writing to her closes nothing


@pytest.mark.parametrize(("secret", "headers"), [
    ("wrong", {}), (None, {"Origin": "https://evil.example"}), (None, {"Sec-Fetch-Site": "cross-site"}),
], ids=["wrong-secret", "another-origin", "cross-site-fetch"])
def test_a_message_that_did_not_come_from_the_console_is_refused(database, secret, headers):
    desk = web_desk(database)
    task_id = her_task(desk)
    assert write(desk, task_id, "Namaste!", secret=secret, headers=headers).status_code == 403
    assert desk.chat.lines(HER).lines == ()


@pytest.mark.parametrize(("text", "problem"), [("   ", "Type a message first."), ("x" * 1001, "at most 1000 letters")],
                         ids=["empty", "too-long"])
def test_an_empty_or_overlong_message_comes_back_with_its_problem(database, text, problem):
    desk = web_desk(database)
    task_id = her_task(desk)
    page = write(desk, task_id, text)
    assert page.status_code == 400 and problem in page.text and desk.chat.lines(HER).lines == ()


def test_when_her_queue_is_full_nothing_is_written_and_her_words_stay_in_the_box(database):
    desk = web_desk(database)
    task_id = her_task(desk)
    form = desk.form(task_id) | {"text": "Checking now"}
    desk.queue.busy = True
    page = desk.client.post(f"/handoffs/{task_id}/write", data=form, follow_redirects=False)
    assert page.status_code == 503 and "The bot is busy" in page.text and ">Checking now</textarea>" in page.text
    assert desk.chat.lines(HER).lines == ()


class HerDeleteFirst:
    """Her queue with the idle clean-up's delete of her chat already ahead of whatever comes next."""

    def __init__(self) -> None:
        self.delete: Callable[[], object] = lambda: None

    def submit(self, key: str, task: Callable[[], None]) -> bool:
        self.delete()
        task()
        return True


def test_words_queued_behind_her_idle_delete_never_land_in_her_deleted_chat(database):
    """CodeRabbit on #9: the idle clean-up's delete can be ahead of a helper's words in her queue, and the words were
    written anyway, so her deleted chat came back holding them. In her queue they now check her task is still there."""
    desk = web_desk(database, queue=HerDeleteFirst())
    task_id = her_task(desk)
    desk.queue.delete = lambda: desk.cases.purge_if_idle(HER, datetime.now(UTC) + timedelta(minutes=1))
    page = write(desk, task_id, "Checking now")
    assert page.status_code == 404 and "Nothing was sent" in page.text
    assert desk.chat.lines(HER).lines == () and desk.audit.rows("c1") == []


def test_words_queued_behind_her_delete_check_her_task_is_still_hers_not_a_new_one_with_its_number(database):
    """CodeRabbit on #9: SQLite gives a new row the highest number plus one, so once her task (the highest) was
    deleted, another maker's new task took its number while her words waited. The words found a task under that
    number and started her deleted chat again. They now check that it is still her task: the same case and kind."""
    desk = web_desk(database, queue=HerDeleteFirst())
    task_id = her_task(desk)

    def her_delete_then_another_makers_task() -> None:
        desk.cases.purge_if_idle(HER, datetime.now(UTC) + timedelta(minutes=1))
        desk.cases.save(Case("c2", MAKER, stage=Stage.WAITING, open_handoffs=frozenset({"verify_fssai"})), 0)
        desk.handoffs.open("c2", "verify_fssai", {"number": "20999999999999"})

    desk.queue.delete = her_delete_then_another_makers_task
    page = write(desk, task_id, "Checking now")
    assert desk.handoffs.get(task_id).case_id == "c2"  # her task's number now names the other maker's task
    assert page.status_code == 404 and "Nothing was sent" in page.text
    assert desk.chat.lines(HER).lines == () and desk.audit.rows("c1") == [] and desk.audit.rows("c2") == []


def test_words_from_a_page_opened_before_her_task_number_went_to_another_maker_are_never_sent(database):
    """CodeRabbit on #9: the "Write to her" form sent only the task's number. Once her chat was deleted, another
    maker's new task could take that number before the helper pressed Send, and the words went to his chat, as they
    matched his task. The form now carries the case and kind it was opened for, as the close form does."""
    desk = web_desk(database)
    task_id = her_task(desk)
    form = desk.form(task_id) | {"text": "Your FSSAI number checks out"}
    desk.cases.purge(HER)
    desk.cases.save(Case("c2", HIM, stage=Stage.WAITING, open_handoffs=frozenset({"verify_fssai"})), 0)
    desk.handoffs.open("c2", "verify_fssai", {"number": "20999999999999"})
    assert desk.handoffs.get(task_id).case_id == "c2"  # her task's number now names his task
    page = desk.client.post(f"/handoffs/{task_id}/write", data=form, follow_redirects=False)
    assert page.status_code == 409 and "changed after the page was opened" in page.text
    assert "Your FSSAI number checks out" not in page.text  # not kept in the box, for him, by a second click
    assert desk.chat.lines(HIM).lines == () and desk.audit.rows("c2") == []


def test_a_message_still_waiting_in_her_queue_says_so_then_lands(database):
    desk = web_desk(database, queue=Later(), wait_seconds=0.05)
    task_id = her_task(desk)
    sent = write(desk, task_id, "Checking now")
    assert sent.status_code == 303 and sent.headers["location"] == f"/handoffs/{task_id}?queued=1"
    assert "once the bot has finished" in desk.client.get(sent.headers["location"]).text
    assert desk.chat.lines(HER).lines == ()
    desk.queue.run_all()
    assert [line.text for line in desk.chat.lines(HER).lines] == ["Checking now"]


def test_in_web_mode_a_whatsapp_maker_is_out_of_reach_and_gets_no_box(database):
    desk = web_desk(database)
    task_id = her_task(desk, maker=MAKER)
    page = desk.client.get(f"/handoffs/{task_id}").text
    assert OUT_OF_REACH in page and "/write" not in page and MAKER in page  # her number stays, to call her
    assert "nothing reaches her now" in desk.client.get("/").text
    assert write(desk, task_id, "Namaste!").status_code == 409


def test_in_whatsapp_mode_a_web_maker_is_out_of_reach_and_gets_no_box(database):
    desk = Desk(database)  # no web chat: WhatsApp mode
    task_id = her_task(desk)
    page = desk.client.get(f"/handoffs/{task_id}").text
    assert OUT_OF_REACH in page and "/write" not in page and "Web chat …a1b2" in page
    assert write(desk, task_id, "Namaste!").status_code == 409


def test_in_whatsapp_mode_a_whatsapp_makers_task_is_as_before(database):
    desk = Desk(database)
    task_id = her_task(desk, maker=MAKER)
    page, listed = desk.client.get(f"/handoffs/{task_id}").text, desk.client.get("/").text
    assert MAKER in page and OUT_OF_REACH not in page and "/write" not in page and "Her chat" not in page
    assert "nothing reaches her now" not in listed


def test_the_top_bar_shows_how_full_the_web_files_are_in_web_mode_only(database):
    desk = web_desk(database)
    desk.chat.send_media(HER, Media("", "image/png", b"x" * (3 * 1024**2 // 2)))
    assert "Web chat files: 1.5 MB of 2 GB" in desk.client.get("/").text
    assert "Web chat files" not in Desk(database).client.get("/").text


def test_a_web_makers_label_change_task_says_to_write_to_her_not_to_call_her(database):
    """Live run, 4 Dec: her task said "Call her, ask what is wrong", but a web chat maker has no number."""
    desk = web_desk(database)
    desk.cases.save(Case("c1", HER, stage=Stage.WAITING, open_handoffs=frozenset({"label_change"})), 0)
    desk.handoffs.open("c1", "label_change", {"label_hash": "abc123"})
    page = desk.client.get(f"/handoffs/{desk.open_task()}").text
    assert "Call her" not in page and "Ask her what is wrong in the" in page

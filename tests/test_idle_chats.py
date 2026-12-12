"""Web chats left idle for 30 days are deleted whole, as "Delete my data" deletes them (runtime/idle_chats.py):
never a WhatsApp maker's, never one with anything new in the last 30 days, and never one she comes back to while
its delete waits in her queue."""
import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone

import pytest
from test_runtime import make_world
from test_shops import SAVED
from test_sqlite_store import sqlite_runtime

from angatlo.adapters.webchat import FILE, TEXT, WebChat
from angatlo.agent.state import Case
from angatlo.runtime.idle_chats import IDLE_DAYS, IdleChatCleanup
from angatlo.runtime.ports import WEB_MAKER, Inbound, InboundKind, Media, TemporaryError
from angatlo.runtime.sqlite_store import (
    Database,
    KeptLabel,
    SqliteAudit,
    SqliteBatches,
    SqliteCaseStore,
    SqliteHandoffs,
    SqliteInbox,
    SqliteIntake,
    SqliteLabels,
    SqliteMeter,
    SqliteShops,
)
from angatlo.runtime.timers import SqliteTimers

NOW = datetime(2027, 1, 10, 6, 0, tzinfo=UTC)
CUTOFF = NOW - timedelta(days=IDLE_DAYS)
LONG_AGO = CUTOFF - timedelta(minutes=1)  # idle a minute longer than 30 days
LATELY = CUTOFF + timedelta(days=1)  # 29 days ago
SAVITRI = f"{WEB_MAKER}0123456789abcdef01234567"
LAKSHMI = f"{WEB_MAKER}89abcdef0123456701234567"
WHATSAPP = "919800000001"
PHOTO = Media("", "image/jpeg", b"\xff\xd8\xff\xe0 a label photo")
HER_TABLES = ("cases", "timers", "shops", "labels", "batches", "web_lines", "web_media")
FULL = {"cases": 1, "timers": 1, "shops": 1, "labels": 1, "batches": 1, "web_lines": 2, "web_media": 1,
        "handoffs": 1, "audit": 1, "usage": 1}
GONE = dict.fromkeys(FULL, 0) | {"usage": 1}  # what her case cost stays, with nothing of hers in it


@pytest.fixture
def database(tmp_path):
    opened = Database(tmp_path / "angatlo.db")
    yield opened
    opened.close()


def at(moment: datetime) -> Callable[[], datetime]:
    return lambda: moment


def her_chat(database: Database, maker_id: str, case_id: str, when: datetime) -> None:
    """A maker's chat and all else kept for her, last touched at `when`: her photo and a reply (web makers only), her
    case, a timer, her shop profile, a label, a batch, a helper task, her case's timeline and what it cost."""
    if maker_id.startswith(WEB_MAKER):
        chat = WebChat(database, clock=at(when))
        chat.add_line(maker_id, f"web-{case_id}", FILE, upload=PHOTO)
        chat.send_text(maker_id, "Thank you. Reading your label now.")
    SqliteCaseStore(database, clock=at(when)).save(Case(case_id, maker_id), 0)
    SqliteTimers(database, clock=lambda: when.timestamp()).schedule(maker_id, "photos_settled", 8)
    assert SqliteShops(database, clock=at(when)).save(maker_id, case_id, SAVED)
    assert SqliteLabels(database, clock=at(when)).save(maker_id, "hash-1", KeptLabel(b"png", b"pdf"))
    SqliteBatches(database, clock=at(when)).record(maker_id, case_id, "B-1", "2026-12-01", 180, "hash-1")
    SqliteHandoffs(database, clock=at(when)).open(case_id, "verify_fssai", {"number": "20123456789012"})
    SqliteAudit(database, clock=at(when)).record(case_id, "event", "PhotoIn")
    SqliteMeter(database, clock=at(when)).record(case_id, "label_reader", "photos", 1)


def kept_for(database: Database, maker_id: str, case_id: str) -> dict[str, int]:
    """How many rows each table keeps for her: by her id, or by her case's id."""
    counts = {table: database.rows(f"SELECT COUNT(*) FROM {table} WHERE maker_id = ?", (maker_id,))[0][0]
              for table in HER_TABLES}
    for table in ("handoffs", "audit", "usage"):
        counts[table] = database.rows(f"SELECT COUNT(*) FROM {table} WHERE case_id = ?", (case_id,))[0][0]
    return counts


# ---------- the store: which chats are idle, and deleting one ----------

def test_a_web_chat_idle_for_30_days_goes_whole_as_delete_my_data_would(database):
    her_chat(database, SAVITRI, "c1", LONG_AGO)
    her_chat(database, LAKSHMI, "c2", LATELY)
    cases = SqliteCaseStore(database)
    assert cases.idle_web_makers(CUTOFF, limit=10) == [SAVITRI]
    assert cases.purge_if_idle(SAVITRI, CUTOFF)
    assert kept_for(database, SAVITRI, "c1") == GONE
    assert kept_for(database, LAKSHMI, "c2") == FULL
    assert cases.idle_web_makers(CUTOFF, limit=10) == []


def _delete_my_data(cases: SqliteCaseStore) -> bool:
    cases.purge(SAVITRI)
    return True


def _idle(cases: SqliteCaseStore) -> bool:
    return cases.purge_if_idle(SAVITRI, CUTOFF)


@pytest.mark.parametrize("delete", [_delete_my_data, _idle], ids=["delete my data", "idle for 30 days"])
def test_a_helper_task_opened_before_her_case_was_saved_goes_with_her(database, delete):
    """CodeRabbit on #9: her first message was lost, and "send it again" could not reach her either, so a café helper
    was asked to contact her (Runtime.give_up): a task with her id in it, under a case id that no saved case has. A
    delete found her tasks only through her saved case, so this one stayed behind with her id. Another maker's task
    like it stays, as it names her and not the maker deleted (CodeRabbit's next review)."""
    world = make_world()
    world.runtime = sqlite_runtime(world, database)
    WebChat(database, clock=at(LONG_AGO)).add_line(SAVITRI, "web-1", TEXT, "hi")
    world.messenger.fail_sends_with = TemporaryError("web chat: database busy")
    world.runtime.give_up(Inbound("web-1", SAVITRI, InboundKind.TEXT, text="hi"))
    world.runtime.give_up(Inbound("web-2", LAKSHMI, InboundKind.TEXT, text="hi"))  # Lakshmi's message was lost too
    lost = {task.detail["maker_id"]: task for task in SqliteHandoffs(database).waiting()}
    assert {maker: task.kind for maker, task in lost.items()} == {SAVITRI: "message_lost", LAKSHMI: "message_lost"}
    assert SqliteCaseStore(database).load(SAVITRI) is None  # no case of hers was saved

    def kept_under_the_case_of(maker_id: str) -> list[int]:  # the task, and the timeline of the reply that failed
        return [database.rows(f"SELECT COUNT(*) FROM {table} WHERE case_id = ?", (lost[maker_id].case_id,))[0][0]
                for table in ("handoffs", "audit")]

    assert kept_under_the_case_of(SAVITRI) == kept_under_the_case_of(LAKSHMI) == [1, 1]
    her_chat(database, LAKSHMI, "c2", LONG_AGO)  # idle too, but not deleted here
    assert delete(SqliteCaseStore(database))
    assert kept_under_the_case_of(SAVITRI) == [0, 0]
    assert kept_under_the_case_of(LAKSHMI) == [1, 1]
    assert kept_for(database, LAKSHMI, "c2") == FULL


def _reply(database: Database) -> None:
    WebChat(database, clock=at(LATELY)).send_text(SAVITRI, "Your label is ready.")


def _helper(database: Database) -> None:
    WebChat(database, clock=at(LATELY)).send_from_helper(SAVITRI, "I checked your FSSAI number.")


def _file(database: Database) -> None:
    database.change("UPDATE web_media SET kept_at = ? WHERE maker_id = ?", (LATELY.isoformat(), SAVITRI))


def _case(database: Database) -> None:
    cases = SqliteCaseStore(database, clock=at(LATELY))
    case = cases.load(SAVITRI)
    cases.save(case, case.version)


def _shop(database: Database) -> None:
    assert SqliteShops(database, clock=at(LATELY)).save(SAVITRI, "c1", SAVED)  # a café helper saved her shop


def _sent_again(database: Database) -> None:
    """CodeRabbit on #9: her first try stopped after her line was written, before her message was kept in the intake
    journal. Her page sent it again much later: the line was found and nothing was written, so her chat still looked
    idle, and the clean-up could delete it, file and all, before her message was kept and ran."""
    assert not WebChat(database, clock=at(LATELY)).add_line(SAVITRI, "web-c1", FILE, upload=PHOTO).new


@pytest.mark.parametrize("touch", [_reply, _helper, _file, _case, _shop, _sent_again],
                         ids=["a reply", "a helper's words", "a file", "her case", "her shop profile",
                              "her message sent again"])
def test_anything_new_in_the_last_30_days_keeps_her_chat(database, touch):
    her_chat(database, SAVITRI, "c1", LONG_AGO)
    touch(database)
    before = kept_for(database, SAVITRI, "c1")
    cases = SqliteCaseStore(database)
    assert cases.idle_web_makers(CUTOFF, limit=10) == []
    assert not cases.purge_if_idle(SAVITRI, CUTOFF)
    assert kept_for(database, SAVITRI, "c1") == before


def test_whatsapp_makers_are_never_listed_or_deleted_for_being_idle(database):
    """Their chats live on WhatsApp, and their cases wait for it to come back (ADR 0004)."""
    her_chat(database, WHATSAPP, "c1", LONG_AGO - timedelta(days=60))
    SqliteCaseStore(database, clock=at(LONG_AGO)).save(Case("c2", "WEB:0123456789abcdef01234567"), 0)  # not "web:"
    cases = SqliteCaseStore(database)
    assert cases.idle_web_makers(CUTOFF, limit=10) == []
    with pytest.raises(ValueError):
        cases.purge_if_idle(WHATSAPP, CUTOFF)
    assert kept_for(database, WHATSAPP, "c1") == FULL | {"web_lines": 0, "web_media": 0}


def test_the_longest_idle_chats_come_first_and_no_more_than_asked(database):
    makers = [f"{WEB_MAKER}{n:024d}" for n in range(3)]
    for days, maker in zip((3, 1, 2), makers, strict=True):
        WebChat(database, clock=at(CUTOFF - timedelta(days=days))).send_text(maker, "Namaste")
    assert SqliteCaseStore(database).idle_web_makers(CUTOFF, limit=2) == [makers[0], makers[2]]


def test_a_chat_left_with_only_its_goodbye_goes_too(database):
    """Delete my data leaves her the goodbye in her chat (adapters/webchat.py); 30 days on, that goes too."""
    her_chat(database, SAVITRI, "c1", LONG_AGO)
    cases = SqliteCaseStore(database)
    cases.purge(SAVITRI)
    WebChat(database, clock=at(LONG_AGO)).send_text(SAVITRI, "Your data is deleted. Goodbye.")
    assert cases.idle_web_makers(CUTOFF, limit=10) == [SAVITRI]
    assert cases.purge_if_idle(SAVITRI, CUTOFF)
    assert WebChat(database).lines(SAVITRI).first is None


def test_times_are_compared_as_moments_not_as_text(database):
    """A chat line keeps microseconds and the time zone it was written in, and the cutoff has milliseconds."""
    india = timezone(timedelta(hours=5, minutes=30))
    WebChat(database, clock=at((CUTOFF - timedelta(hours=1)).astimezone(india))).send_text(SAVITRI, "older")
    WebChat(database, clock=at(CUTOFF + timedelta(milliseconds=5))).send_text(LAKSHMI, "just newer")
    assert SqliteCaseStore(database).idle_web_makers(CUTOFF, limit=10) == [SAVITRI]


def test_a_chat_with_a_message_still_kept_for_her_is_not_idle(database):
    """CodeRabbit on #9: a message of hers that the last run took but did not finish stays in the intake journal, and a
    start in WhatsApp mode leaves it there. Deleting her chat under it would let it start her a new case later, from
    words 30 days old, with its photo gone. Her chat waits until the message has been handled."""
    her_chat(database, SAVITRI, "c1", LONG_AGO)
    her_chat(database, LAKSHMI, "c2", LONG_AGO)
    intake = SqliteIntake(database, clock=at(LONG_AGO))
    assert intake.add(Inbound("web-kept", SAVITRI, InboundKind.TEXT, text="Is my label ready?"))
    cases = SqliteCaseStore(database)
    assert cases.idle_web_makers(CUTOFF, limit=10) == [LAKSHMI]
    assert not cases.purge_if_idle(SAVITRI, CUTOFF)
    assert kept_for(database, SAVITRI, "c1") == FULL
    intake.done("web-kept")  # handled at last
    assert cases.idle_web_makers(CUTOFF, limit=10) == [SAVITRI, LAKSHMI]


def test_a_kept_message_that_already_ran_does_not_keep_her_chat_and_goes_with_her(database):
    """CodeRabbit on #9: a message that ran, but whose row the bot could not then clear from the intake journal
    (server.forget logs it), kept her chat from the clean-up until the next start, however long the bot ran. Its inbox
    claim shows it ran, so it waits for nothing: her chat can be idle, and its row goes with her, so a restart cannot
    run it again into a new case. A message still to run has no claim, and keeps its maker's chat as before."""
    her_chat(database, SAVITRI, "c1", LONG_AGO)
    her_chat(database, LAKSHMI, "c2", LONG_AGO)
    intake = SqliteIntake(database, clock=at(LONG_AGO))
    assert intake.add(Inbound("web-ran", SAVITRI, InboundKind.TEXT, text="Is my label ready?"))
    assert intake.add(Inbound("web-waits", LAKSHMI, InboundKind.TEXT, text="Namaste"))
    assert SqliteInbox(database).accept("web-ran")  # it ran; then clearing its row failed
    cases = SqliteCaseStore(database)
    assert cases.idle_web_makers(CUTOFF, limit=10) == [SAVITRI]
    assert cases.purge_if_idle(SAVITRI, CUTOFF)
    assert kept_for(database, SAVITRI, "c1") == GONE
    assert database.rows("SELECT message_id FROM intake") == [("web-waits",)]  # hers went with her
    assert not cases.purge_if_idle(LAKSHMI, CUTOFF)


def test_after_a_restart_a_kept_message_that_ran_is_to_run_again_and_keeps_her_chat(database):
    """A start lets go of the claims of all kept messages, so each runs again, first, in web mode (the bot cannot tell
    one that ran from one cut off by a crash). Until it has, her chat is not idle."""
    her_chat(database, SAVITRI, "c1", LONG_AGO)
    intake = SqliteIntake(database, clock=at(LONG_AGO))
    assert intake.add(Inbound("web-ran", SAVITRI, InboundKind.TEXT, text="Is my label ready?"))
    assert SqliteInbox(database).accept("web-ran")
    assert [inbound.message_id for inbound in intake.unfinished()] == ["web-ran"]  # the next start
    cases = SqliteCaseStore(database)
    assert cases.idle_web_makers(CUTOFF, limit=10) == []
    assert not cases.purge_if_idle(SAVITRI, CUTOFF)


def test_a_damaged_kept_message_does_not_stop_the_clean_up(database):
    her_chat(database, SAVITRI, "c1", LONG_AGO)
    database.change("INSERT INTO intake (message_id, body, received_at) VALUES ('web-x', 'not json', '2026-12-01')")
    cases = SqliteCaseStore(database)
    assert cases.idle_web_makers(CUTOFF, limit=10) == [SAVITRI]
    assert cases.purge_if_idle(SAVITRI, CUTOFF)


def test_a_line_she_writes_after_her_chat_was_listed_keeps_everything(database):
    her_chat(database, SAVITRI, "c1", LONG_AGO)
    cases = SqliteCaseStore(database)
    assert cases.idle_web_makers(CUTOFF, limit=10) == [SAVITRI]
    WebChat(database, clock=at(NOW)).add_line(SAVITRI, "web-back", TEXT, "hello again")
    assert not cases.purge_if_idle(SAVITRI, CUTOFF)
    assert kept_for(database, SAVITRI, "c1") == FULL | {"web_lines": 3}


# ---------- the clean-up: when it runs, and through her queue ----------

class Queue:
    """Her queue as the bot's (intake.KeyedWorker): each task waits until it is run, and with `room` tasks waiting it
    refuses more."""

    def __init__(self, room: int = 100) -> None:
        self.tasks: list[tuple[str, Callable[[], None]]] = []  # every task queued, in order
        self.room = room
        self._ran = 0

    def submit(self, key: str, task: Callable[[], None]) -> bool:
        if len(self.tasks) - self._ran >= self.room:
            return False
        self.tasks.append((key, task))
        return True

    def run_next(self) -> None:
        _, task = self.tasks[self._ran]
        self._ran += 1
        task()

    def run_all(self) -> None:
        """Every task, with any that those queue as they run."""
        while self._ran < len(self.tasks):
            self.run_next()


def test_each_idle_chat_is_deleted_from_her_own_queue(database):
    """Behind anything of hers already there, such as a message the last run left."""
    her_chat(database, SAVITRI, "c1", LONG_AGO)
    her_chat(database, LAKSHMI, "c2", LATELY)
    queue = Queue()
    assert IdleChatCleanup(SqliteCaseStore(database), queue, clock=at(NOW)).run() == 1
    assert [key for key, _ in queue.tasks] == [SAVITRI]
    assert kept_for(database, SAVITRI, "c1") == FULL  # nothing goes before her turn comes
    queue.run_all()
    assert kept_for(database, SAVITRI, "c1") == GONE
    assert kept_for(database, LAKSHMI, "c2") == FULL


def test_she_comes_back_while_her_delete_waits_in_her_queue_and_keeps_her_chat(database):
    her_chat(database, SAVITRI, "c1", LONG_AGO)
    queue = Queue()
    IdleChatCleanup(SqliteCaseStore(database), queue, clock=at(NOW)).run()
    WebChat(database, clock=at(NOW)).add_line(SAVITRI, "web-back", TEXT, "hello again")
    queue.run_all()
    assert kept_for(database, SAVITRI, "c1") == FULL | {"web_lines": 3}


def test_each_run_first_finishes_erasing_what_an_earlier_delete_left_in_the_wal(tmp_path):
    """CodeRabbit on #9: a delete that met a busy database leaves older copies of her chat in the -wal file. Each run,
    as the bot starts and then once a day, finishes the job, even with no chat to delete."""
    path = tmp_path / "angatlo.db"
    database = Database(path, busy_seconds=0.05)
    reader = sqlite3.connect(path, isolation_level=None)
    try:
        WebChat(database, clock=at(LONG_AGO)).send_text(SAVITRI, "Gongura pickle by Lakshmi")
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM web_lines").fetchall()  # its snapshot keeps the checkpoint waiting
        assert SqliteCaseStore(database).purge_if_idle(SAVITRI, CUTOFF)
        reader.execute("COMMIT")
        wal = path.with_name(f"{path.name}-wal")
        assert b"Gongura" in wal.read_bytes()
        assert IdleChatCleanup(SqliteCaseStore(database), Queue(), clock=at(NOW)).run() == 0
        assert b"Gongura" not in path.read_bytes() and (not wal.exists() or b"Gongura" not in wal.read_bytes())
    finally:
        reader.close()
        database.close()


def test_after_the_first_a_run_erases_only_while_an_earlier_erase_is_unfinished(tmp_path, caplog):
    """CodeRabbit on #9: each day's run began with an erase, even with no delete waiting for one. A reader, such as a
    backup, could keep it from finishing, and the console then warned of deleted rows left on disk when nothing had
    been deleted. The first run still erases, as the last stop may have left older copies; after that, a run erases
    only while an erase has not finished."""
    path = tmp_path / "angatlo.db"
    database = Database(path, busy_seconds=0.05)
    reader = sqlite3.connect(path, isolation_level=None)
    wal = path.with_name(f"{path.name}-wal")
    try:
        cases = SqliteCaseStore(database)
        cleanup = IdleChatCleanup(cases, Queue(), clock=at(NOW))
        cleanup.run()  # as the bot starts
        WebChat(database, clock=at(LONG_AGO)).send_text(SAVITRI, "Gongura pickle by Lakshmi")
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM web_lines").fetchall()  # its snapshot would keep an erase waiting
        cleanup.run()  # nothing deleted since the last erase: none runs, so none can fail
        assert cases.unerased_since() is None
        assert "not yet erased" not in caplog.text
        assert cases.purge_if_idle(SAVITRI, CUTOFF)  # this delete's erase waits for the reader in vain
        assert cases.unerased_since() is not None
        reader.execute("COMMIT")
        cleanup.run()  # an erase is unfinished, so this run finishes it
        assert cases.unerased_since() is None
        assert b"Gongura" not in path.read_bytes() and (not wal.exists() or b"Gongura" not in wal.read_bytes())
    finally:
        reader.close()
        database.close()


def idle_makers(database: Database, count: int) -> list[str]:
    """`count` web chats idle long enough, the longest idle first."""
    makers = [f"{WEB_MAKER}{n:024d}" for n in range(count)]
    for maker in makers:
        WebChat(database, clock=at(LONG_AGO)).send_text(maker, "Namaste")
    return makers


def test_a_runs_deletes_wait_in_the_queue_one_at_a_time(database):
    """CodeRabbit on #9: a run queued all its deletes at once, up to 100, and each waits its turn to erase, as one
    erase runs at a time. So they could hold all four of the bot's workers, and a message, a timer or a helper's work
    queued after them waited behind them all. Now each delete is queued once the one before it has run: the clean-up
    holds one worker at most, and other work waits behind one delete at most."""
    makers, queue = idle_makers(database, 3), Queue()
    assert IdleChatCleanup(SqliteCaseStore(database), queue, clock=at(NOW)).run() == 3
    for done in range(3):
        assert [key for key, _ in queue.tasks] == makers[:done + 1]  # the next comes once this one has run
        queue.run_next()
    assert [key for key, _ in queue.tasks] == makers
    assert SqliteCaseStore(database).idle_web_makers(CUTOFF, limit=10) == []


def test_once_stopped_a_run_queues_no_more_deletes(database):
    """The delete already in the queue still runs as the bot stops; the rest wait for the next start."""
    makers, queue = idle_makers(database, 2), Queue()
    cleanup = IdleChatCleanup(SqliteCaseStore(database), queue, clock=at(NOW))
    cleanup.run()
    cleanup.stop()
    queue.run_all()
    assert [key for key, _ in queue.tasks] == makers[:1]
    assert SqliteCaseStore(database).idle_web_makers(CUTOFF, limit=10) == makers[1:]


def test_a_run_deletes_only_its_share_and_a_full_queue_ends_it(database, caplog):
    makers, queue = idle_makers(database, 4), Queue()
    cases = SqliteCaseStore(database)
    assert IdleChatCleanup(cases, queue, clock=at(NOW), per_run=3).run() == 3
    queue.run_all()
    assert cases.idle_web_makers(CUTOFF, limit=10) == makers[3:]  # the rest go the next day
    full = Queue(room=1)
    assert full.submit(WHATSAPP, lambda: None)  # a maker's message waits already
    assert IdleChatCleanup(cases, full, clock=at(NOW)).run() == 1
    assert [key for key, _ in full.tasks] == [WHATSAPP]  # her delete waits for the next run
    assert "too much work is waiting" in caplog.text


def test_a_failed_delete_is_logged_by_its_type_and_left_for_the_next_run(database, caplog):
    class Busy(SqliteCaseStore):
        def purge_if_idle(self, maker_id: str, before: datetime) -> bool:
            raise TemporaryError("SQLite: SQLITE_BUSY")

    her_chat(database, SAVITRI, "c1", LONG_AGO)
    queue = Queue()
    IdleChatCleanup(Busy(database), queue, clock=at(NOW)).run()
    queue.run_all()  # it does not raise: the next run tries again
    [failed] = [record for record in caplog.records if record.getMessage() == "an idle web chat was not deleted"]
    assert failed.error == "TemporaryError"
    assert kept_for(database, SAVITRI, "c1") == FULL


class Counting(SqliteCaseStore):
    """The store, counting the clean-up's runs; the first `failures` of them fail."""

    def __init__(self, database: Database, runs_wanted: int, failures: int = 0) -> None:
        super().__init__(database)
        self.runs: list[datetime] = []
        self.done = threading.Event()
        self._wanted, self._failures = runs_wanted, failures

    def idle_web_makers(self, before: datetime, limit: int) -> list[str]:
        self.runs.append(before)
        if len(self.runs) >= self._wanted:
            self.done.set()
        if len(self.runs) <= self._failures:
            raise TemporaryError("SQLite: SQLITE_BUSY")
        return super().idle_web_makers(before, limit)


def test_it_runs_as_the_bot_starts_then_after_each_pause_until_stopped(database):
    store = Counting(database, runs_wanted=2)
    cleanup = IdleChatCleanup(store, Queue(), clock=at(NOW), every=0.01)
    cleanup.start()
    try:
        assert store.done.wait(5)
    finally:
        cleanup.stop()
    assert store.runs[:2] == [CUTOFF, CUTOFF]


def test_stopping_does_not_wait_for_the_next_days_run(database):
    store = Counting(database, runs_wanted=1)
    cleanup = IdleChatCleanup(store, Queue(), clock=at(NOW))  # once a day
    cleanup.start()
    assert store.done.wait(5)  # the first run comes as the bot starts
    started = time.monotonic()
    cleanup.stop()
    assert time.monotonic() - started < 2
    assert len(store.runs) == 1


def test_a_failed_run_does_not_end_the_thread(database, caplog):
    store = Counting(database, runs_wanted=2, failures=1)
    cleanup = IdleChatCleanup(store, Queue(), clock=at(NOW), every=0.01)
    cleanup.start()
    try:
        assert store.done.wait(5)
    finally:
        cleanup.stop()
    [failed] = [record for record in caplog.records if record.getMessage() == "idle web chat check failed"]
    assert failed.error == "TemporaryError"


def test_its_logs_hold_counts_never_her_id(database, caplog):
    caplog.set_level(logging.INFO)
    her_chat(database, SAVITRI, "c1", LONG_AGO)
    queue = Queue()
    IdleChatCleanup(SqliteCaseStore(database), queue, clock=at(NOW)).run()
    queue.run_all()
    assert [record.getMessage() for record in caplog.records if record.name == "angatlo.runtime.idle_chats"] == [
        "idle web chats to delete", "idle web chat deleted"]
    secret_part = SAVITRI.removeprefix(WEB_MAKER)
    assert not [record for record in caplog.records if secret_part in f"{record.getMessage()} {vars(record)}"]

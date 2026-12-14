"""The SQLite stores: each keeps its port's promise, across threads and across a restart."""
import gc
import sqlite3
import threading
import time
import warnings
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from test_runtime import CHECKED, MAKER, NOW, finish_demo, make_world, run_demo

from angatlo.agent.state import Case, Source, Stage, with_fact
from angatlo.runtime.answers import RuleAnswerParser
from angatlo.runtime.engine import Runtime, Services
from angatlo.runtime.fakes import FakeWorld, IdentityTranslator
from angatlo.runtime.ports import WEB_MAKER, ConflictError, Inbound, InboundKind, PermanentError, TemporaryError
from angatlo.runtime.sqlite_store import (
    CaseUsage,
    Database,
    KeptBatch,
    SqliteAudit,
    SqliteBatches,
    SqliteCaseStore,
    SqliteHandoffs,
    SqliteInbox,
    SqliteIntake,
    SqliteMeter,
    SqliteRetiredKeys,
    SqliteSpend,
    default_path,
)

T0 = datetime(2026, 12, 3, 4, 0, tzinfo=UTC)


@pytest.fixture
def path(tmp_path):
    return tmp_path / "angatlo.db"


@pytest.fixture
def database(path):
    opened = Database(path)
    yield opened
    opened.close()


def raw_sql(path, sql: str) -> None:
    """Change the file behind the stores' backs, as damage or another program would."""
    connection = sqlite3.connect(path)
    try:
        connection.execute(sql)
        connection.commit()
    finally:
        connection.close()


def no_resource_warnings(caught) -> bool:
    return not [warning for warning in caught if issubclass(warning.category, ResourceWarning)]


def ticking(*moments: datetime):
    times = iter(moments)
    return lambda: next(times)


def test_a_saved_case_loads_back_with_its_version_counted_up(database):
    store = SqliteCaseStore(database)
    saved = store.save(Case("c1", MAKER, stage=Stage.CONSENT), expected_version=0)
    assert saved.version == 1
    assert store.load(MAKER) == saved
    assert store.load("919800000002") is None


def test_a_save_over_newer_work_is_refused_and_changes_nothing(database):
    store = SqliteCaseStore(database)
    first = store.save(Case("c1", MAKER), 0)
    newer = store.save(replace(first, stage=Stage.CONSENT), first.version)
    with pytest.raises(ConflictError):
        store.save(replace(first, stage=Stage.PHOTOS), first.version)
    with pytest.raises(ConflictError):
        store.save(Case("c2", MAKER), 0)  # a second new case for her would hide the first
    assert store.load(MAKER) == newer


def test_two_workers_saving_the_same_case_cannot_both_win(database):
    store = SqliteCaseStore(database)
    first = store.save(Case("c1", MAKER), 0)
    start, outcomes = threading.Barrier(2), []

    def save(stage: Stage) -> None:
        start.wait()
        try:
            store.save(replace(first, stage=stage), first.version)
            outcomes.append("saved")
        except ConflictError:
            outcomes.append("conflict")

    workers = [threading.Thread(target=save, args=(stage,)) for stage in (Stage.CONSENT, Stage.PHOTOS)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    assert sorted(outcomes) == ["conflict", "saved"]
    assert store.load(MAKER).version == 2


def test_purging_her_case_leaves_other_makers_alone(database):
    store = SqliteCaseStore(database)
    store.save(Case("c1", MAKER), 0)
    other = store.save(Case("c2", "919800000002"), 0)
    store.purge(MAKER)
    assert store.load(MAKER) is None
    assert store.load("919800000002") == other
    assert store.save(Case("c3", MAKER), 0).version == 1  # she can start again


def files_holding(path, words: bytes) -> list[str]:
    """Which of the database's files hold these bytes, as anyone who copies them could read them."""
    return [kept.name for kept in (path, path.with_name(f"{path.name}-wal")) if kept.exists() and words in kept.read_bytes()]


def her_case(store: SqliteCaseStore, maker: str = MAKER) -> None:
    store.save(with_fact(Case("c1", maker), "food_name", "Gongura pickle by Lakshmi", Source.MAKER), 0)


def test_a_purged_case_leaves_none_of_her_words_in_the_database_files(database, path):
    """Security review, 6 Dec: SQLite only marks a deleted row's space as free, so her words stayed in the
    file until something else was written over them. CodeRabbit on #9: in WAL mode her older copies stay in the
    -wal file, and the zeroed page reaches the database file only at a checkpoint, so the purge itself checkpoints."""
    store = SqliteCaseStore(database)
    her_case(store)
    assert files_holding(path, b"Gongura")  # in the -wal file, as on the live bot
    store.purge(MAKER)
    assert files_holding(path, b"Gongura") == []


def test_an_idle_web_chat_deleted_leaves_none_of_her_words_in_the_database_files(database, path):
    maker = f"{WEB_MAKER}0123456789abcdef01234567"
    store = SqliteCaseStore(database, clock=lambda: T0 - timedelta(days=40))
    her_case(store, maker)
    assert store.purge_if_idle(maker, T0 - timedelta(days=30))
    assert files_holding(path, b"Gongura") == []


def test_a_purged_helper_task_leaves_none_of_her_number_in_the_database_files(database, path):
    handoffs = SqliteHandoffs(database)
    handoffs.open("c1", "verify_fssai", {"number": "20123456789012"})
    handoffs.purge("c1")
    assert files_holding(path, b"20123456789012") == []


def test_a_purge_too_busy_to_erase_still_deletes_and_the_next_erase_finishes(path, caplog):
    """A reader holding an older snapshot keeps the checkpoint from finishing. Her case is gone all the same, the
    warning says nothing of hers, and the next erase (the idle clean-up's run each day) finishes the job."""
    database = Database(path, busy_seconds=0.05)
    reader = sqlite3.connect(path, isolation_level=None)
    try:
        store = SqliteCaseStore(database)
        her_case(store)
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM cases").fetchall()  # its snapshot still has her case
        store.purge(MAKER)
        assert store.load(MAKER) is None
        assert files_holding(path, b"Gongura")
        [warning] = [record for record in caplog.records if "not yet erased" in record.getMessage()]
        assert MAKER not in f"{warning.getMessage()} {vars(warning)}"
        reader.execute("COMMIT")
        assert store.erase_deleted()
        assert files_holding(path, b"Gongura") == []
    finally:
        reader.close()
        database.close()


def test_an_erase_waits_only_briefly_and_writes_after_it_still_wait_their_full_time(path):
    """CodeRabbit on #9: a waiting TRUNCATE checkpoint holds back every writer, and it waited the full busy time (5 s)
    in her queue. It now waits a moment only; her older copies can wait for the next erase. The busy time it
    shortened is put back, so a write after it still waits out another writer instead of failing."""
    database = Database(path)
    reader = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    release = threading.Timer(0.6, reader.execute, ("COMMIT",))
    try:
        store = SqliteCaseStore(database)
        her_case(store)
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM cases").fetchall()  # an older snapshot holds the checkpoint back
        started = time.monotonic()
        store.purge(MAKER)
        assert time.monotonic() - started < 2
        reader.execute("COMMIT")
        reader.execute("BEGIN IMMEDIATE")  # another writer, for a moment
        release.start()
        store.save(Case("c2", "919800000002"), 0)  # waits for it, as every write does
    finally:
        release.cancel()
        if release.ident is not None:  # started
            release.join()
        reader.close()
        database.close()


def test_an_erase_that_did_not_finish_is_kept_apart_from_the_delete_until_one_does(path, caplog):
    """CodeRabbit on #9: her delete stands even when its erase did not finish, so the two must not look alike. The
    database keeps when an erase first failed, until one finishes, for the console's top bar; an erase still failing
    a day later is an error in the log, not a warning."""
    moments = iter([T0, T0 + timedelta(hours=1), T0 + timedelta(days=1, minutes=1)])
    database = Database(path, busy_seconds=0.05, clock=lambda: next(moments))
    reader = sqlite3.connect(path, isolation_level=None)
    try:
        store = SqliteCaseStore(database)
        her_case(store)
        assert store.unerased_since() is None
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM cases").fetchall()  # an older snapshot holds every erase back
        store.purge(MAKER)
        assert store.load(MAKER) is None and store.unerased_since() == T0
        assert not store.erase_deleted() and not store.erase_deleted()
        assert store.unerased_since() == T0  # since the first that failed
        logged = [(record.levelname, record.getMessage(), record.reason) for record in caplog.records
                  if "erased from the database" in record.getMessage()]
        assert logged == [("WARNING", NOT_YET, "busy"), ("WARNING", NOT_YET, "busy"), ("ERROR", STILL_NOT, "busy")]
        reader.execute("COMMIT")
        assert store.erase_deleted() and store.unerased_since() is None
    finally:
        reader.close()
        database.close()


NOT_YET = "deleted rows not yet erased from the database files"
STILL_NOT = "deleted rows still not erased from the database files after a day"  # the reason says why


class SlowToSayErased(Database):
    """Holds the first erase that finishes just before it says so, until the test lets it go on."""

    def __init__(self, path) -> None:
        super().__init__(path, busy_seconds=0.05)
        self.finished, self.go_on = threading.Event(), threading.Event()

    def _erased(self) -> None:
        if not self.finished.is_set():
            self.finished.set()
            self.go_on.wait(5)
        super()._erased()


def test_an_erase_that_finished_first_never_hides_a_later_one_that_did_not(path):
    """CodeRabbit on #9: an erase that had finished could say so after a later erase failed, and so clear the
    failure the console's top bar was showing. Each erase now says how it went before the next one starts."""
    database = SlowToSayErased(path)
    store = SqliteCaseStore(database)
    reader = sqlite3.connect(path, isolation_level=None)
    first = threading.Thread(target=database.erase_deleted)
    second = threading.Thread(target=store.purge, args=(MAKER,))
    try:
        her_case(store)
        first.start()
        assert database.finished.wait(5)  # the first erase has finished, and not yet said so
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM cases").fetchall()  # an older snapshot holds the next erase back
        second.start()  # her delete, then an erase that cannot finish
        second.join(1)
        database.go_on.set()
        first.join(5)
        second.join(5)
        assert store.load(MAKER) is None and store.unerased_since() is not None
    finally:
        database.go_on.set()
        for thread in (first, second):
            if thread.ident is not None:
                thread.join(5)
        reader.close()
        database.close()


def test_an_erase_never_waits_for_another_and_the_one_running_goes_again_for_it(path):
    """CodeRabbit on #9: "Delete my data" erases in her queue, and an erase waited for the one running, so makers
    deleting at once could hold every worker, each waiting its turn. An erase that finds one running now leaves at
    once, and the running one goes once more when it ends, so a delete made meanwhile is still erased."""
    database = SlowToSayErased(path)
    store = SqliteCaseStore(database)
    other = "919800000002"
    first = threading.Thread(target=database.erase_deleted)
    second = threading.Thread(target=store.purge, args=(other,))
    try:
        her_case(store)
        store.save(with_fact(Case("c2", other), "food_name", "Avakaya pickle by Savitri", Source.MAKER), 0)
        first.start()
        assert database.finished.wait(5)  # the first erase has finished, and not yet said so
        second.start()  # another maker's delete, after the first erase
        second.join(1)
        assert not second.is_alive()  # her delete did not wait for the first erase
        assert store.load(other) is None and files_holding(path, b"Avakaya")  # erasing her is the first erase's next round
        database.go_on.set()
        first.join(5)
        assert files_holding(path, b"Avakaya") == [] and database.unerased_since() is None
        assert store.load(MAKER) is not None
    finally:
        database.go_on.set()
        for thread in (first, second):
            if thread.ident is not None:
                thread.join(5)
        database.close()


class FailsOnceUnexpectedly(Database):
    """Its first erase meets an error no one expected, or is stopped (Ctrl+C, say)."""

    def __init__(self, path, error: BaseException) -> None:
        super().__init__(path, busy_seconds=0.05)
        self.error: BaseException | None = error

    def _checkpoint(self) -> str | None:
        if self.error is not None:
            error, self.error = self.error, None
            raise error
        return super()._checkpoint()


class Stopped(BaseException):
    """What Ctrl+C or the program's exit raises: not an error, so it goes on up."""


def test_an_erase_that_meets_an_unexpected_error_leaves_her_delete_standing_and_says_so(path, caplog):
    """CodeRabbit on #9: an error no one expected in the erase went on up to "Delete my data" after her rows were
    gone, so her delete took the path of a failed message (asking her to send it again), and the console's top bar
    showed nothing. It is now one more reason an erase did not finish: her delete stands, the log and the top bar say
    so, and the next erase finishes the job."""
    database = FailsOnceUnexpectedly(path, RuntimeError("unexpected"))
    try:
        store = SqliteCaseStore(database)
        her_case(store)
        store.purge(MAKER)  # nothing goes up to her delete
        assert store.load(MAKER) is None and store.unerased_since() is not None
        [warning] = [record for record in caplog.records if "not yet erased" in record.getMessage()]
        assert warning.reason == "RuntimeError" and MAKER not in f"{warning.getMessage()} {vars(warning)}"
        assert store.erase_deleted() and store.unerased_since() is None
        assert files_holding(path, b"Gongura") == []
    finally:
        database.close()


def test_an_erase_that_is_stopped_lets_the_next_one_run(path):
    """Stopped midway (Ctrl+C, say), the erase goes on up and ends all the same, so the next erase runs its own round
    instead of leaving the work to one that is no longer running."""
    database = FailsOnceUnexpectedly(path, Stopped())
    try:
        with pytest.raises(Stopped):
            database.erase_deleted()
        assert database.erase_deleted()
    finally:
        database.close()


class WatchedDatabase(Database):
    """Notes, at each erase, how many rows of her case's tasks and timeline were still there."""

    def __init__(self, path, case_id: str) -> None:
        super().__init__(path)
        self.case_id, self.erases = case_id, []

    def erase_deleted(self) -> bool:
        [(left,)] = self.rows("SELECT (SELECT COUNT(*) FROM handoffs WHERE case_id = ?) + "
                              "(SELECT COUNT(*) FROM audit WHERE case_id = ?)", (self.case_id, self.case_id))
        self.erases.append(left)
        return super().erase_deleted()


def test_delete_my_data_takes_her_tasks_and_timeline_with_her_case_then_erases_once(path):
    """CodeRabbit on #9: "Delete my data" erased after her case, while her tasks and timeline were still there, then
    again after her tasks. A crash during the first wait left those rows with no case to find them by. Her case, tasks
    and timeline now go in one step, then one erase follows; the engine's own deletes of her tasks and timeline find
    nothing left. Another maker's are untouched."""
    database = WatchedDatabase(path, "c1")
    try:
        store, handoffs, audit = SqliteCaseStore(database), SqliteHandoffs(database), SqliteAudit(database)
        her_case(store)
        store.save(Case("c2", "919800000002"), 0)
        for case_id in ("c1", "c2"):
            handoffs.open(case_id, "verify_fssai", {"number": "20123456789012"})
            audit.record(case_id, "event", "PhotoIn")
        store.purge(MAKER)
        assert [task.case_id for task in handoffs.waiting()] == ["c2"] and audit.rows("c1") == []
        handoffs.purge("c1")  # the engine's next steps (Runtime._purge)
        audit.purge("c1")
        assert database.erases == [0]
        assert audit.rows("c2") == [("event", "PhotoIn")]
    finally:
        database.close()


def test_a_damaged_case_is_a_permanent_error_not_a_crash(database, path):
    SqliteCaseStore(database).save(Case("c1", MAKER), 0)
    raw_sql(path, "UPDATE cases SET body = '{}'")
    with pytest.raises(PermanentError, match="does not read back"):
        SqliteCaseStore(database).load(MAKER)


def test_a_message_is_claimed_once_until_released_and_claims_survive_a_restart(path):
    first = Database(path)
    inbox = SqliteInbox(first)
    assert inbox.accept("wamid.1")
    assert not inbox.accept("wamid.1")
    inbox.release("wamid.1")
    assert inbox.accept("wamid.1")
    first.close()
    again = Database(path)
    assert not SqliteInbox(again).accept("wamid.1")
    again.close()


def test_a_message_taken_but_not_finished_runs_again_after_a_restart(path):
    first = Database(path)
    intake, inbox = SqliteIntake(first), SqliteInbox(first)
    hi = Inbound("wamid.1", MAKER, InboundKind.TEXT, text="హాయ్ hi")
    tap = Inbound("wamid.2", MAKER, InboundKind.BUTTON, button_id="G0:yes:v1")
    finished = Inbound("wamid.3", MAKER, InboundKind.IMAGE, media_id="m3")
    assert all(intake.add(inbound) for inbound in (hi, tap, finished))
    assert not intake.add(hi)  # Meta delivered it again: it is already queued
    assert inbox.accept("wamid.1") and inbox.accept("wamid.3")  # wamid.1 was running when the power went
    intake.done("wamid.3")
    first.close()
    again = Database(path)
    assert SqliteIntake(again).unfinished() == [hi, tap]
    assert SqliteInbox(again).accept("wamid.1")  # its claim was released, so it runs again
    assert not SqliteInbox(again).accept("wamid.3")  # finished, so still a repeat
    again.close()


def test_a_new_chat_already_made_is_not_made_again_after_a_restart(path):
    """CodeRabbit on #17: "/new" was carried out, but its journal row could not be removed. Run again at the next
    start, it would delete the chat she began since. So the step that deletes her chat takes the row away too."""
    first = Database(path)
    made, hi, asked_again, theirs = (Inbound(f"web.{number}", maker, InboundKind.TEXT, text=text) for number, maker, text in (
        (1, "web:a1", "/new"), (2, "web:a1", "hi"), (3, "web:a1", "/new"), (4, "web:b2", "/new")))
    intake = SqliteIntake(first)
    assert all([intake.add(inbound) for inbound in (made, hi, asked_again, theirs)])
    SqliteCaseStore(first).purge("web:a1")  # the first "/new" ran, and the bot stopped before its row was removed
    first.close()
    again = Database(path)
    assert SqliteIntake(again).unfinished() == [hi, asked_again, theirs]
    again.close()


def test_a_new_chat_not_made_yet_is_made_after_a_restart(path):
    """CodeRabbit's re-check of #17: "hi" began her case after "/new" was taken in, and the bot stopped before it
    ran "/new". The case is newer than "/new", and still the one that "/new" is to delete."""
    first = Database(path)
    hi = Inbound("web.1", "web:a1", InboundKind.TEXT, text="hi")
    new_chat = Inbound("web.2", "web:a1", InboundKind.TEXT, text="/new")
    intake = SqliteIntake(first, clock=lambda: NOW)
    assert intake.add(hi) and intake.add(new_chat)
    SqliteCaseStore(first).save(Case("c2", "web:a1"), 0)
    SqliteAudit(first, clock=lambda: NOW + timedelta(minutes=1)).record("c2", "event", "TextIn")
    intake.done("web.1")
    first.close()
    again = Database(path)
    assert SqliteIntake(again).unfinished() == [new_chat]
    again.close()


def test_a_damaged_intake_row_is_dropped_instead_of_blocking_every_start(database, path):
    intake = SqliteIntake(database)
    intake.add(Inbound("wamid.1", MAKER, InboundKind.TEXT, text="hi"))
    intake.add(Inbound("wamid.2", MAKER, InboundKind.TEXT, text="ok"))
    raw_sql(path, "UPDATE intake SET body = '{\"kind\": \"dance\"}' WHERE message_id = 'wamid.1'")
    assert [inbound.message_id for inbound in intake.unfinished()] == ["wamid.2"]
    assert [inbound.message_id for inbound in intake.unfinished()] == ["wamid.2"]


def test_a_kept_message_is_replaced_in_its_place_and_never_kept_again_once_cleared(database):
    """CodeRabbit on #8, 5 Dec: the journal kept a message's first delivery while the server queued a later one. A
    web chat photo sent again after its first try was taken back is a new file, so a restart ran a file that was
    gone. The server now replaces it once the later one is queued. In its place, so a restart still runs her
    messages in the order she sent them (CodeRabbit's re-check of fcb96a4)."""
    intake = SqliteIntake(database)
    first = Inbound("web-1", MAKER, InboundKind.IMAGE, media_id="taken-back")
    newer = Inbound("web-2", MAKER, InboundKind.TEXT, text="hi")
    sent_again = Inbound("web-1", MAKER, InboundKind.IMAGE, media_id="sent-again")
    assert intake.add(first) and intake.add(newer)
    assert not intake.add(sent_again) and intake.unfinished() == [first, newer]  # adding it again changes nothing
    intake.replace(sent_again)
    assert intake.unfinished() == [sent_again, newer]  # in its place, ahead of the one she sent after it
    intake.done("web-1")
    intake.replace(sent_again)  # handled meanwhile
    assert intake.unfinished() == [newer]


def test_handoffs_wait_for_a_helper_and_purging_a_case_removes_only_its_own(database):
    handoffs = SqliteHandoffs(database, clock=lambda: T0)
    handoffs.open("c1", "verify_fssai", {"fssai_number": "20123456789012"})
    handoffs.open("c2", "message_lost", {"kind": "text", "maker_id": MAKER})
    handoffs.purge("c1")
    [left] = handoffs.waiting()
    assert (left.case_id, left.kind, dict(left.detail)) == ("c2", "message_lost", {"kind": "text", "maker_id": MAKER})
    assert left.opened_at.startswith("2026-12-03T04:00")
    assert MAKER not in repr(left)


def test_the_audit_keeps_names_per_case_and_purging_one_case_keeps_the_others(database):
    audit = SqliteAudit(database)
    audit.record("c1", "event", "TextIn")
    audit.record("c1", "say", "welcome_consent")
    audit.record("c2", "say", "ask_photos")
    assert audit.rows("c1") == [("event", "TextIn"), ("say", "welcome_consent")]
    audit.purge("c1")
    assert audit.rows("c1") == []
    assert audit.rows("c2") == [("say", "ask_photos")]


def test_usage_adds_up_by_service_and_unit_from_a_given_time(database):
    meter = SqliteMeter(database, clock=ticking(T0, T0 + timedelta(hours=1), T0 + timedelta(hours=2)))
    meter.record("c1", "sarvam_stt", "calls", 1)
    meter.record("c2", "sarvam_stt", "calls", 1)
    meter.record("c1", "label_reader", "photos", 2)
    assert meter.totals(since=T0 + timedelta(minutes=30)) == {("sarvam_stt", "calls"): 1.0,
                                                               ("label_reader", "photos"): 2.0}


def test_a_cases_steps_come_back_in_full_oldest_first(database):
    audit = SqliteAudit(database, clock=ticking(T0, T0 + timedelta(minutes=1), T0 + timedelta(minutes=2)))
    audit.record("c1", "event", "TextIn")
    audit.record("c2", "say", "guide")
    audit.record("c1", "say", "welcome_consent")
    assert audit.steps("c1") == [("2026-12-03T04:00:00.000+00:00", "event", "TextIn"),
                                 ("2026-12-03T04:02:00.000+00:00", "say", "welcome_consent")]
    assert audit.steps("c3") == []


def test_the_meter_adds_up_one_cases_usage(database):
    meter = SqliteMeter(database)
    meter.record("c1", "sarvam_stt", "calls", 1)
    meter.record("c2", "sarvam_stt", "calls", 1)
    meter.record("c1", "sarvam_stt", "calls", 1)
    meter.record("c1", "sarvam_tts", "characters", 120)
    assert meter.for_case("c1") == {("sarvam_stt", "calls"): 2.0, ("sarvam_tts", "characters"): 120.0}
    assert meter.for_case("c3") == {}


def test_the_meter_lists_each_cases_usage_by_its_first_use_and_keeps_it_after_her_case_goes(database):
    hours = [T0 + timedelta(hours=n) for n in (2, 0, 1, 3)]
    meter = SqliteMeter(database, clock=ticking(*hours))
    cases = SqliteCaseStore(database)
    cases.save(Case("c1", MAKER), expected_version=0)
    meter.record("c2", "sarvam_stt", "calls", 1)
    meter.record("c1", "label_reader", "photos", 2)
    meter.record("c1", "sarvam_stt", "calls", 1)
    meter.record("c2", "sarvam_stt", "calls", 1)
    cases.purge(MAKER)
    assert cases.load(MAKER) is None  # her case is gone; what it used stays, with nothing of hers in it
    first = CaseUsage("c1", "2026-12-03T04:00:00.000+00:00", {("label_reader", "photos"): 2.0,
                                                              ("sarvam_stt", "calls"): 1.0})
    second = CaseUsage("c2", "2026-12-03T06:00:00.000+00:00", {("sarvam_stt", "calls"): 2.0})
    assert meter.by_case() == [first, second]
    assert meter.by_case(since=T0 + timedelta(minutes=30)) == [second]  # a case is counted whole, or not at all


def test_recent_cases_come_newest_first_and_a_damaged_one_is_left_out(database):
    store = SqliteCaseStore(database, clock=ticking(T0, T0 + timedelta(hours=1), T0 + timedelta(hours=2)))
    older = store.save(Case("c1", "919800000001", stage=Stage.CONSENT), expected_version=0)
    newer = store.save(Case("c2", "919800000002", stage=Stage.ASKING), expected_version=0)
    store.save(Case("c3", "919800000003"), expected_version=0)
    database.change("UPDATE cases SET body = 'not a case' WHERE case_id = 'c3'")
    assert store.recent(limit=5) == [newer, older]
    assert store.recent(limit=2) == [newer]  # the limit counts the rows read, the damaged one too


def test_the_spend_ledger_adds_up_paise_from_a_given_time(database):
    spend = SqliteSpend(database, clock=ticking(T0, T0 + timedelta(hours=1), T0 + timedelta(hours=2)))
    spend.charge("sarvam_stt", 25)
    spend.charge("sarvam_tts", 90)
    spend.charge("sarvam_doc_ai", 600)
    assert spend.spent_since(T0 + timedelta(minutes=30)) == 690
    assert spend.spent_since(T0 + timedelta(hours=3)) == 0


def test_retired_keys_survive_a_restart(path):
    first = Database(path)
    keys = SqliteRetiredKeys(first)
    keys.add("k1")
    keys.add("k1")
    keys.add("k2")
    first.close()
    again = Database(path)
    assert sorted(SqliteRetiredKeys(again).load()) == ["k1", "k2"]
    again.close()


def test_a_version_1_database_is_upgraded_in_place_and_keeps_her_case(path):
    """The live database of 1 Dec is version 1: it gains the shops table and keeps every case."""
    first = Database(path)
    saved = SqliteCaseStore(first, clock=lambda: NOW).save(Case(case_id="c1", maker_id=MAKER, stage=Stage.PHOTOS), 0)
    first.close()
    raw_sql(path, "DROP TABLE shops")
    raw_sql(path, "UPDATE schema_version SET version = 1")
    upgraded = Database(path)
    try:
        assert upgraded.rows("SELECT version FROM schema_version") == [(2,)]
        assert upgraded.rows("SELECT COUNT(*) FROM shops") == [(0,)]
        assert SqliteCaseStore(upgraded, clock=lambda: NOW).load(MAKER) == saved
    finally:
        upgraded.close()


def test_a_database_from_another_version_is_refused_and_left_unlocked(path):
    Database(path).close()
    raw_sql(path, "UPDATE schema_version SET version = 99")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with pytest.raises(PermanentError, match="another version"):
            Database(path)
        gc.collect()
    assert no_resource_warnings(caught)
    path.unlink()  # on Windows, a connection left open would hold the file


def test_a_missing_table_is_a_bug_to_fix_not_a_failure_to_retry(database, path):
    raw_sql(path, "DROP TABLE audit")
    with pytest.raises(PermanentError, match="SQLITE_ERROR"):
        SqliteAudit(database).record("c1", "event", "TextIn")


def test_connections_of_finished_threads_are_closed_not_left_open(database):
    def use() -> None:
        SqliteAudit(database).record("c1", "event", "TextIn")

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        for _ in range(3):
            worker = threading.Thread(target=use)
            worker.start()
            worker.join()
        assert database.open_connections() == 1  # only this thread's
        gc.collect()
    assert no_resource_warnings(caught)


def test_a_thread_that_comes_after_close_gets_no_connection(database):
    database.close()
    errors = []

    def use() -> None:
        try:
            SqliteAudit(database).record("c1", "event", "TextIn")
        except PermanentError as error:
            errors.append(str(error))

    worker = threading.Thread(target=use)
    worker.start()
    worker.join()
    assert errors == ["SQLite: the database is closed"] and database.open_connections() == 0


def test_a_locked_database_is_a_passing_failure_and_a_closed_one_is_not(path):
    database = Database(path, busy_seconds=0.05)
    blocker = sqlite3.connect(path, isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")
    with pytest.raises(TemporaryError, match="SQLITE_BUSY"):
        SqliteAudit(database).record("c1", "event", "TextIn")
    blocker.execute("ROLLBACK")
    blocker.close()
    SqliteAudit(database).record("c1", "event", "TextIn")
    database.close()
    with pytest.raises(PermanentError, match="closed"):
        SqliteAudit(database).record("c1", "event", "TextIn")


def test_the_database_lives_outside_onedrive(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert default_path() == tmp_path / "Angatlo" / "angatlo.db"


def sqlite_runtime(world: FakeWorld, database: Database) -> Runtime:
    """The fake outside world, with every store on SQLite."""
    services = Services(messenger=world.messenger, stt=world.stt, tts=world.tts, translator=IdentityTranslator(),
                        photo_quality=world.photo_quality, reader=world.reader, parser=RuleAnswerParser(),
                        renderer=world.renderer, checker=world.checker, submitter=world.submitter,
                        store=SqliteCaseStore(database), inbox=SqliteInbox(database),
                        handoffs=SqliteHandoffs(database), timers=world.timers, audit=SqliteAudit(database),
                        meter=SqliteMeter(database), batches=SqliteBatches(database))
    return Runtime(services, clock=lambda: NOW)


def test_the_demo_conversation_runs_on_sqlite_and_survives_a_restart_halfway(path):
    world, first = make_world(), Database(path)
    world.runtime = sqlite_runtime(world, first)
    phone = run_demo(world)
    first.close()
    again = Database(path)
    world.runtime = sqlite_runtime(world, again)
    finish_demo(world, phone)
    case = SqliteCaseStore(again).load(MAKER)
    said = [name for kind, name in SqliteAudit(again).rows(case.case_id) if kind == "say"]
    assert (case.stage, case.submission_ref) == (Stage.SUBMITTED, "SANDBOX-1")
    assert said[:4] == ["guide", "welcome_consent", "ask_photos", "photo_problem"]
    assert said[-2:] == ["submitted", "freshness"]
    assert [kept.batch for kept in SqliteBatches(again).for_case(case.case_id)] == ["SP-261203-1530"]
    assert [handoff.kind for handoff in SqliteHandoffs(again).waiting()] == ["verify_fssai"]
    assert SqliteMeter(again).totals(since=datetime(2000, 1, 1, tzinfo=UTC))[("sarvam_stt", "calls")] == 3
    again.close()


def test_her_batch_log_keeps_each_batch_once_with_its_latest_approved_dates(database):
    SqliteCaseStore(database).save(Case("c1", MAKER, stage=Stage.LABEL_REVIEW), 0)
    batches = SqliteBatches(database, clock=ticking(T0, T0 + timedelta(hours=1), T0 + timedelta(hours=2)))
    batches.record(MAKER, "c1", "SP-261201-1", "2026-12-01", 120, "hash-a")
    batches.record(MAKER, "c1", "SP-261201-1", "2026-12-02", 90, "hash-b")  # approved again after a change
    batches.record(MAKER, "c1", "SP-261210-1", "2026-12-10", 120, "hash-c")
    assert batches.for_case("c1") == [
        KeptBatch("SP-261201-1", "2026-12-02", 90, "hash-b", "2026-12-03T05:00:00.000+00:00"),
        KeptBatch("SP-261210-1", "2026-12-10", 120, "hash-c", "2026-12-03T06:00:00.000+00:00")]
    assert batches.for_case("c2") == []


def test_no_batch_is_kept_without_her_case_and_deleting_her_case_deletes_her_batches(database):
    store, batches = SqliteCaseStore(database), SqliteBatches(database, clock=lambda: T0)
    batches.record(MAKER, "c1", "SP-261201-1", "2026-12-01", 120, "hash-a")  # no case of hers yet
    assert batches.for_case("c1") == []
    store.save(Case("c1", MAKER, stage=Stage.LABEL_REVIEW), 0)
    batches.record(MAKER, "c1", "SP-261201-1", "2026-12-01", 120, "hash-a")
    store.purge(MAKER)
    assert batches.for_case("c1") == []


def test_a_damaged_batch_row_is_left_out_not_guessed_at(database, path):
    SqliteCaseStore(database).save(Case("c1", MAKER, stage=Stage.LABEL_REVIEW), 0)
    batches = SqliteBatches(database, clock=lambda: T0)
    batches.record(MAKER, "c1", "SP-261201-1", "2026-12-01", 120, "hash-a")
    batches.record(MAKER, "c1", "SP-261202-1", "2026-12-02", 120, "hash-b")
    raw_sql(path, "UPDATE batches SET packed_on = 'soon' WHERE batch = 'SP-261201-1'")
    assert [kept.batch for kept in batches.for_case("c1")] == ["SP-261202-1"]


def test_a_task_opened_again_while_it_is_open_stays_one_task_with_the_newest_details(database):
    handoffs = SqliteHandoffs(database, clock=ticking(T0, T0 + timedelta(hours=1), T0 + timedelta(hours=2)))
    handoffs.open("c1", "verify_fssai", {"number": "20123456789012"})
    [first] = handoffs.waiting()
    handoffs.open("c1", "verify_fssai", {"number": "20999999999999"})
    [task] = handoffs.waiting()
    assert (task.id, task.opened_at, task.detail["number"]) == (first.id, first.opened_at, "20999999999999")
    handoffs.close([task.id])
    handoffs.open("c1", "verify_fssai", {"number": "20123456789012"})  # a closed task never stands in for a new one
    assert [left.id for left in handoffs.waiting()] != [task.id] and len(handoffs.waiting()) == 1


def test_a_message_run_again_after_its_turn_failed_opens_no_second_helper_task(path, monkeypatch):
    """Review, 14 Dec: her task was already written when her case could not be saved, so the retry opened it twice."""
    world, database = make_world(), Database(path)
    world.runtime = sqlite_runtime(world, database)
    run_demo(world)
    save, failures = SqliteCaseStore.save, [TemporaryError("disk busy")]

    def fails_once(self, case, expected_version):
        if failures:
            raise failures.pop()
        return save(self, case, expected_version)
    monkeypatch.setattr(SqliteCaseStore, "save", fails_once)
    asks = Inbound(message_id="wamid.again", maker_id=MAKER, kind=InboundKind.TEXT, text="helper")
    with pytest.raises(TemporaryError):
        world.runtime.handle(asks)
    world.runtime.handle(asks)
    case = SqliteCaseStore(database).load(MAKER)
    kinds = [task.kind for task in SqliteHandoffs(database).waiting()]
    assert kinds.count("maker_asked") == 1 and set(kinds) == case.open_handoffs
    database.close()


def test_a_task_that_closing_it_opens_again_is_a_new_task(path):
    """Her label fails twice: the second failure comes while the helper closes the first, so it needs its own task, or
    she would wait for nobody."""
    world, database = make_world(), Database(path)
    world.runtime = sqlite_runtime(world, database)
    run_demo(world)
    world.renderer.fail_with = TemporaryError("browser crashed")
    world.runtime.resolve_handoff(MAKER, "verify_fssai", CHECKED)
    handoffs, case_id = SqliteHandoffs(database), SqliteCaseStore(database).load(MAKER).case_id
    first = handoffs.open_ids(case_id, "render_failed")
    world.runtime.resolve_handoff(MAKER, "render_failed", {})  # as the console does: the case first, then the row
    assert handoffs.close(first) == 1
    [second] = handoffs.open_ids(case_id, "render_failed")
    assert second > first[0] and SqliteCaseStore(database).load(MAKER).open_handoffs == {"render_failed"}
    database.close()


def test_two_lost_messages_of_one_maker_are_one_helper_task(path):
    world, database = make_world(), Database(path)
    world.runtime = sqlite_runtime(world, database)
    run_demo(world)
    world.messenger.fail_sends_with = TemporaryError("whatsapp 503")  # not even "please send it again" reaches her
    for number in (1, 2):
        world.runtime.give_up(Inbound(message_id=f"wamid.lost{number}", maker_id=MAKER, kind=InboundKind.TEXT, text="hi"))
    assert [task.kind for task in SqliteHandoffs(database).waiting()].count("message_lost") == 1
    database.close()


def test_a_helper_closes_the_rows_that_were_open_and_never_one_opened_later(database):
    handoffs = SqliteHandoffs(database, clock=lambda: T0)
    handoffs.open("c1", "listing_error", {"errors": "seller_profile"})
    handoffs.open("c1", "maker_asked", {})
    handoffs.open("c2", "listing_error", {"errors": "seller_profile"})
    covered = handoffs.open_ids("c1", "listing_error")
    handoffs.open("c1", "listing_error", {"errors": "seller_profile"}, again=True)  # the check failed again meanwhile
    assert handoffs.close(covered) == 1
    assert handoffs.close(covered) == 0  # a second click changes nothing
    assert handoffs.close([]) == 0
    assert sorted((task.case_id, task.kind) for task in handoffs.waiting()) == [
        ("c1", "listing_error"), ("c1", "maker_asked"), ("c2", "listing_error")]


def test_a_task_is_found_by_its_number_open_or_closed(database):
    handoffs = SqliteHandoffs(database, clock=ticking(T0, T0 + timedelta(hours=1)))
    handoffs.open("c1", "verify_fssai", {"number": "20123456789012"})
    [task] = handoffs.waiting()
    assert handoffs.get(task.id) == task and task.resolved_at == ""
    handoffs.close([task.id])
    assert handoffs.get(task.id).resolved_at.startswith("2026-12-03T05:00")
    assert handoffs.get(task.id + 100) is None


def test_a_case_is_found_by_its_case_id(database):
    store = SqliteCaseStore(database)
    saved = store.save(Case("c1", MAKER, stage=Stage.WAITING), 0)
    assert store.find("c1") == saved
    assert store.find("c9") is None


def test_the_timeline_shows_a_cases_latest_steps_in_order(database):
    audit = SqliteAudit(database, clock=ticking(*(T0 + timedelta(minutes=minute) for minute in range(5))))
    for name in ("TextIn", "welcome_consent", "ButtonIn", "ask_photos", "PhotoIn"):
        audit.record("c1", "event" if name[0].isupper() else "say", name)
    assert [name for _, _, name in audit.timeline("c1", limit=3)] == ["ButtonIn", "ask_photos", "PhotoIn"]


def test_the_journal_counts_the_messages_still_being_handled(database):
    intake = SqliteIntake(database)
    intake.add(Inbound("wamid.1", MAKER, InboundKind.TEXT, text="hi"))
    intake.add(Inbound("wamid.2", MAKER, InboundKind.TEXT, text="ok"))
    intake.done("wamid.1")
    assert intake.count() == 1

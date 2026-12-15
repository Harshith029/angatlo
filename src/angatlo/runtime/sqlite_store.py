"""Angatlo's storage: one SQLite file for cases, the inbox, the intake journal, the audit log, usage,
the spend ledger, handoffs, timers, shop profiles, her drawn labels and batch log, the test seller app's
listings, the label reader's retired job keys, the kept fixed messages in each language and the web chat.

- The file lives outside OneDrive, whose syncing locks a busy file: %LOCALAPPDATA%\\Angatlo\\angatlo.db.
- WAL mode, so reading never blocks writing. Every thread has its own connection, and a write waits
  up to 5 s for another to finish.
- synchronous=FULL: Meta is told "ok" only once a message is on disk, so even a power cut after that
  does not lose it.
- Each store keeps its port's promise (runtime/ports.py) and raises only the ports' errors: a locked or
  failing database is a TemporaryError, anything else a PermanentError.
- Her messages themselves are kept only in the intake journal, until each has been handled. Her case
  keeps the facts drawn from them.

Close the database only after the workers have stopped: a connection is closed under any thread still
using it.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Any

from angatlo.agent.india_time import india_date
from angatlo.agent.state import Case
from angatlo.catalogue import SellerApp
from angatlo.runtime.answers import NEW_CHAT_COMMAND
from angatlo.runtime.case_codec import CodecError, decode_case, encode_case
from angatlo.runtime.listing import SellerProfile
from angatlo.runtime.ports import (
    WEB_MAKER,
    ConflictError,
    Inbound,
    InboundKind,
    Media,
    PermanentError,
    TemporaryError,
)
from angatlo.runtime.shops import TEST_SELLER_APP, decode_profile, encode_profile
from angatlo.runtime.strict_json import as_mapping, as_text

LOG = logging.getLogger(__name__)
SCHEMA_VERSION = 2  # 2 added the shops table on 1 Dec; a version 1 file is upgraded in place at start
BUSY_SECONDS = 5.0
# How long an erase (Database.erase_deleted) waits for a reader or writer to finish. A waiting TRUNCATE checkpoint
# holds back every other writer, so it waits only a moment: older copies can wait for the next erase, makers cannot.
ERASE_WAIT_SECONDS = 0.25
ERASE_OVERDUE = timedelta(days=1)  # an erase still failing this long after the first failure is an error
KEPT_LABELS = 3  # her latest drawn labels; an older one is never sent again
SCHEMA = (  # statements, not a script: executescript would commit halfway through the transaction
    "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)",
    """CREATE TABLE IF NOT EXISTS cases (
        maker_id TEXT PRIMARY KEY, case_id TEXT NOT NULL UNIQUE, version INTEGER NOT NULL, body TEXT NOT NULL,
        updated_at TEXT NOT NULL)""",
    "CREATE TABLE IF NOT EXISTS inbox (message_id TEXT PRIMARY KEY, claimed_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS intake (message_id TEXT PRIMARY KEY, body TEXT NOT NULL, received_at TEXT NOT NULL)",
    """CREATE TABLE IF NOT EXISTS audit (
        id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL, at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS audit_by_case ON audit (case_id)",
    """CREATE TABLE IF NOT EXISTS usage (
        id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, service TEXT NOT NULL, unit TEXT NOT NULL,
        quantity REAL NOT NULL, at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS usage_by_time ON usage (at)",
    "CREATE INDEX IF NOT EXISTS usage_by_case ON usage (case_id)",  # a new index needs no new version
    """CREATE TABLE IF NOT EXISTS spend (
        id INTEGER PRIMARY KEY, service TEXT NOT NULL, paise INTEGER NOT NULL, at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS spend_by_time ON spend (at)",
    # Each case's share of the spend (15 Dec). A new table that an older Angatlo leaves alone needs no new version.
    """CREATE TABLE IF NOT EXISTS case_spend (
        id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, paise INTEGER NOT NULL, at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS case_spend_by_case ON case_spend (case_id)",
    """CREATE TABLE IF NOT EXISTS handoffs (
        id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL,
        opened_at TEXT NOT NULL, resolved_at TEXT)""",
    "CREATE INDEX IF NOT EXISTS handoffs_by_case ON handoffs (case_id)",
    """CREATE TABLE IF NOT EXISTS timers (
        maker_id TEXT NOT NULL, name TEXT NOT NULL, due_at REAL NOT NULL, PRIMARY KEY (maker_id, name))""",
    "CREATE TABLE IF NOT EXISTS retired_keys (key TEXT PRIMARY KEY)",
    "CREATE TABLE IF NOT EXISTS shops (maker_id TEXT PRIMARY KEY, body TEXT NOT NULL, updated_at TEXT NOT NULL)",
    # The test seller app's listings. New tables only, so no new version: an older copy simply ignores them.
    """CREATE TABLE IF NOT EXISTS submissions (
        idempotency_key TEXT PRIMARY KEY, reference TEXT NOT NULL UNIQUE, maker_id TEXT NOT NULL,
        listing TEXT NOT NULL, on_search TEXT NOT NULL, submitted_at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS submissions_by_maker ON submissions (maker_id)",
    "CREATE TABLE IF NOT EXISTS submission_days (day TEXT PRIMARY KEY, last INTEGER NOT NULL)",
    # Her drawn labels (new tables only, so still version 2): the picture she is sent and the sheet she prints.
    """CREATE TABLE IF NOT EXISTS labels (
        maker_id TEXT NOT NULL, label_hash TEXT NOT NULL, png BLOB NOT NULL, pdf BLOB NOT NULL,
        draft INTEGER NOT NULL, version INTEGER NOT NULL, made_at TEXT NOT NULL, PRIMARY KEY (maker_id, label_hash))""",
    # Fixed messages in each language, and their voice notes (runtime/phrases.py). Nothing of hers is in them, so
    # they are kept for every maker and not deleted with her case. New tables only, so still version 2.
    """CREATE TABLE IF NOT EXISTS phrase_translations (
        english_sha TEXT NOT NULL, language TEXT NOT NULL, translated TEXT NOT NULL, translated_sha TEXT NOT NULL,
        kept_at TEXT NOT NULL, PRIMARY KEY (english_sha, language))""",
    "CREATE INDEX IF NOT EXISTS phrase_translations_by_text ON phrase_translations (translated_sha, language)",
    """CREATE TABLE IF NOT EXISTS phrase_voices (
        text_sha TEXT NOT NULL, language TEXT NOT NULL, voice TEXT NOT NULL, mime_type TEXT NOT NULL,
        audio BLOB NOT NULL, kept_at TEXT NOT NULL, PRIMARY KEY (text_sha, language, voice))""",
    # The team's corrections of them, from its language review (cli/phrases.py). New table only, so still version 2.
    """CREATE TABLE IF NOT EXISTS phrase_corrections (
        english_sha TEXT NOT NULL, language TEXT NOT NULL, corrected TEXT NOT NULL CHECK (corrected <> ''),
        corrected_sha TEXT NOT NULL, set_at TEXT NOT NULL, PRIMARY KEY (english_sha, language))""",
    "CREATE INDEX IF NOT EXISTS phrase_corrections_by_text ON phrase_corrections (corrected_sha, language)",
    # The web chat (adapters/webchat.py): her chat, both sides, and its files; deleted with her case. New tables
    # only, so still version 2. AUTOINCREMENT, so a line id is never used twice, even after a delete.
    """CREATE TABLE IF NOT EXISTS web_lines (
        id INTEGER PRIMARY KEY AUTOINCREMENT, maker_id TEXT NOT NULL, message_id TEXT, side TEXT NOT NULL,
        kind TEXT NOT NULL, body TEXT NOT NULL, buttons TEXT NOT NULL, media_id TEXT NOT NULL,
        written_at TEXT NOT NULL, UNIQUE (maker_id, message_id))""",
    "CREATE INDEX IF NOT EXISTS web_lines_by_maker ON web_lines (maker_id, id)",
    """CREATE TABLE IF NOT EXISTS web_media (
        media_id TEXT PRIMARY KEY, maker_id TEXT NOT NULL, side TEXT NOT NULL, mime_type TEXT NOT NULL,
        size INTEGER NOT NULL, data BLOB NOT NULL, kept_at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS web_media_by_maker ON web_media (maker_id, side)",
    # Her batch log (SqliteBatches): each batch she labelled, once, with the dates on the label she last approved for
    # it; deleted with her case. New tables only, so still version 2.
    """CREATE TABLE IF NOT EXISTS batches (
        maker_id TEXT NOT NULL, case_id TEXT NOT NULL, batch TEXT NOT NULL, packed_on TEXT NOT NULL,
        shelf_life_days INTEGER NOT NULL, label_hash TEXT NOT NULL, approved_at TEXT NOT NULL,
        PRIMARY KEY (maker_id, batch))""",
    "CREATE INDEX IF NOT EXISTS batches_by_case ON batches (case_id)",
)
_INBOUND_TEXTS = ("message_id", "maker_id", "text", "media_id", "button_id")
_PASSING = frozenset({sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_FULL,
                      sqlite3.SQLITE_PROTOCOL})

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


def default_path() -> Path:
    """%LOCALAPPDATA%\\Angatlo\\angatlo.db on Windows; ~/.local/share/Angatlo/angatlo.db elsewhere."""
    base = os.environ.get("LOCALAPPDATA")
    return (Path(base) if base else Path.home() / ".local" / "share") / "Angatlo" / "angatlo.db"


class Database:
    """The SQLite file every store shares, with one connection for each thread that uses it.

    Every connection is closed explicitly: a thread's when the next connection opens after that thread
    has ended, and the rest at close(). None is left to the garbage collector, which would keep the
    file locked on Windows until it ran, and which Python 3.13+ warns about."""

    def __init__(self, path: Path, busy_seconds: float = BUSY_SECONDS, clock: Clock = utc_now) -> None:
        self.path = path
        self._busy_seconds = busy_seconds
        self._clock = clock  # when an erase first failed
        self._local = threading.local()
        self._open: list[tuple[threading.Thread, sqlite3.Connection]] = []
        self._guard = threading.Lock()
        self._closed = False
        self._unerased_since: datetime | None = None
        self._erasing = False  # under _guard: an erase is running, and a call meanwhile only asks it to go again
        self._erase_again = False
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise PermanentError(f"SQLite: cannot make the folder {path.parent} ({type(error).__name__})") from error
        try:
            with _sql_errors():
                self.connection().execute("PRAGMA journal_mode=WAL")  # stays set in the file
            self._create_schema()
        except BaseException:
            self.close()  # a refused start must not leave the file locked
            raise

    def connection(self) -> sqlite3.Connection:
        if self._closed:
            raise PermanentError("SQLite: the database is closed")
        connection = getattr(self._local, "connection", None)
        if connection is not None:
            return connection
        connection = sqlite3.connect(self.path, timeout=self._busy_seconds, isolation_level=None,
                                     check_same_thread=False)
        try:
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute("PRAGMA secure_delete=ON")  # a deleted row is overwritten, so her words leave the file
            with self._guard:
                if self._closed:  # closed while this connection was opening
                    raise PermanentError("SQLite: the database is closed")
                self._close_finished()
                self._open.append((threading.current_thread(), connection))
        except BaseException:
            connection.close()
            raise
        self._local.connection = connection
        return connection

    def open_connections(self) -> int:
        with self._guard:
            self._close_finished()
            return len(self._open)

    def erase_deleted(self) -> bool:
        """Overwrite the older copies deleted rows leave behind (CodeRabbit on #9). secure_delete zeroes a deleted row
        in the page written to the -wal file, but the database file keeps the old page, and the -wal file the older
        copies, until a checkpoint. A TRUNCATE checkpoint copies every page into the database file and empties the
        -wal file. While it waits for a reader or writer it holds back every other writer, so it waits at most
        ERASE_WAIT_SECONDS, then the connection gets its own busy time back.

        One erase runs at a time, and a call while one runs does not wait for it: it asks that erase to go once more
        when it ends, so a delete made meanwhile is still erased. So erases hold one of the bot's workers at most, not
        several each waiting its turn (CodeRabbit on #9), and a delete itself never waits for an erase. Each round says
        how it went before the next starts, so one that finished can never clear a later one's failure (CodeRabbit on
        #9).

        True if the erase finished here. False if it did not: a reader or writer kept it from finishing, it failed (on
        any error, one no one expected too), or the erase already running does it. The delete stands either way, so no
        error goes up to it (CodeRabbit on #9), and the older copies stay in the files until a later erase finishes
        (that next round, the next delete, or the idle clean-up's run each day). Until then unerased_since says since
        when, for the console's top bar, and each failure is logged with nothing of hers: a warning, or an error once
        the first failure is ERASE_OVERDUE old."""
        with self._guard:
            self._erase_again = True
            if self._erasing:
                return False
            self._erasing = True
        erased = False
        try:
            while self._another_round():
                erased = self._round()
        except BaseException:  # stopped (Ctrl+C, say): it ends all the same, so the next call runs its own erase
            with self._guard:
                self._erasing = False
            raise
        return erased

    def _round(self) -> bool:
        """One checkpoint, and how it went said before the next round starts: whether it finished. Any error is one
        more reason it did not: the delete before it stands, so it must not look like a delete that failed, which
        would ask her to send her "Yes, delete" again with nothing of hers left (CodeRabbit on #9)."""
        try:
            failure = self._checkpoint()
        except Exception as error:  # SQLite's own (TemporaryError, PermanentError) or one no one expected
            failure = type(error).__name__
        if failure is None:
            self._erased()
        else:
            self._not_erased(failure)
        return failure is None

    def _another_round(self) -> bool:
        """Whether a call asked for an erase since the last round began. If none did, the erase ends here, in the same
        step, so a call from now on runs its own."""
        with self._guard:
            self._erasing, self._erase_again = self._erase_again, False
            return self._erasing

    def _checkpoint(self) -> str | None:
        """One TRUNCATE checkpoint, with the short wait: None if it finished, "busy" if a reader or writer kept it from
        finishing. SQLite's own errors go up as TemporaryError or PermanentError."""
        with _sql_errors():
            connection = self.connection()
            connection.execute(f"PRAGMA busy_timeout = {round(min(ERASE_WAIT_SECONDS, self._busy_seconds) * 1000)}")
            try:
                [(busy, _, _)] = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
            finally:
                connection.execute(f"PRAGMA busy_timeout = {round(self._busy_seconds * 1000)}")
        return "busy" if busy else None

    def unerased_since(self) -> datetime | None:
        """When an erase first failed, with none finished since: until then deleted rows may still be in the files.
        Kept in memory only; a restart starts clean, as SQLite empties the -wal file when the last connection closes,
        and the idle clean-up's first run erases again."""
        with self._guard:
            return self._unerased_since

    def _erased(self) -> None:
        with self._guard:
            self._unerased_since = None

    def _not_erased(self, reason: str) -> None:
        now = self._clock()
        with self._guard:
            since = self._unerased_since = self._unerased_since or now
        if now - since >= ERASE_OVERDUE:
            LOG.error("deleted rows still not erased from the database files after a day", extra={"reason": reason})
        else:
            LOG.warning("deleted rows not yet erased from the database files", extra={"reason": reason})

    def rows(self, sql: str, parameters: Sequence[object] = ()) -> list[tuple[Any, ...]]:
        with _sql_errors():
            return self.connection().execute(sql, parameters).fetchall()

    def change(self, sql: str, parameters: Sequence[object] = ()) -> int:
        """Run one INSERT, UPDATE or DELETE; the number of rows it changed."""
        with _sql_errors():
            return self.connection().execute(sql, parameters).rowcount

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Statements that happen together or not at all. It takes the write lock at once (IMMEDIATE),
        so two writers wait their turn instead of failing halfway."""
        with _sql_errors():
            connection = self.connection()
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    try:
                        connection.execute("ROLLBACK")
                    except sqlite3.Error as error:  # keep the first error: it says what went wrong
                        LOG.warning("SQLite rollback failed", extra={"error": _code(error)})
                raise

    def close(self) -> None:
        with self._guard:
            self._closed = True
            connections = [connection for _, connection in self._open]
            self._open = []
        for connection in connections:
            connection.close()

    def _close_finished(self) -> None:
        """Close the connections of threads that have ended. Call it holding the guard."""
        alive = []
        for thread, connection in self._open:
            if thread.is_alive():
                alive.append((thread, connection))
            else:
                connection.close()
        self._open = alive

    def _create_schema(self) -> None:
        with self.transaction() as connection:
            for statement in SCHEMA:
                connection.execute(statement)
            found = connection.execute("SELECT version FROM schema_version").fetchall()
            if not found:
                connection.execute("INSERT INTO schema_version (version) VALUES (?)", (SCHEMA_VERSION,))
            elif found == [(1,)]:  # version 1 had no shops table; the statements above have just made it
                connection.execute("UPDATE schema_version SET version = ?", (SCHEMA_VERSION,))
                LOG.info("database upgraded", extra={"from_version": 1, "to_version": SCHEMA_VERSION})
            elif found != [(SCHEMA_VERSION,)]:
                raise PermanentError(f"SQLite: {self.path.name} was made by another version of Angatlo")


class SqliteCaseStore:
    """The CaseStore port. The version check and the write are one statement, so of two workers saving
    the same case only one can win; the other gets ConflictError."""

    def __init__(self, database: Database, clock: Clock = utc_now) -> None:
        self._db = database
        self._clock = clock

    def load(self, maker_id: str) -> Case | None:
        return self._decoded(self._db.rows("SELECT body FROM cases WHERE maker_id = ?", (maker_id,)))

    def find(self, case_id: str) -> Case | None:
        """A case by its own id, as a helper task names it."""
        return self._decoded(self._db.rows("SELECT body FROM cases WHERE case_id = ?", (case_id,)))

    def recent(self, limit: int) -> list[Case]:
        """The cases changed last, newest first, for the console's list. A case that does not read back is
        left out and logged, so one damaged row cannot hide the rest."""
        cases = []
        for (body,) in self._db.rows("SELECT body FROM cases ORDER BY updated_at DESC, rowid DESC LIMIT ?",
                                     (limit,)):
            try:
                cases.append(decode_case(body))
            except CodecError as error:
                LOG.warning("a stored case does not read back", extra={"error": type(error).__name__})
        return cases

    @staticmethod
    def _decoded(found: list[tuple[Any, ...]]) -> Case | None:
        if not found:
            return None
        try:
            return decode_case(found[0][0])
        except CodecError as error:
            raise PermanentError(f"SQLite: a stored case does not read back ({error})") from error

    def save(self, case: Case, expected_version: int) -> Case:
        saved = replace(case, version=expected_version + 1)
        values = (encode_case(saved), saved.version, _stamp(self._clock()))
        if expected_version == 0:
            changed = self._db.change("INSERT INTO cases (body, version, updated_at, maker_id, case_id) "
                                      "VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                                      (*values, case.maker_id, case.case_id))
        else:
            changed = self._db.change("UPDATE cases SET body = ?, version = ?, updated_at = ?, case_id = ? "
                                      "WHERE maker_id = ? AND version = ?",
                                      (*values, case.case_id, case.maker_id, expected_version))
        if changed != 1:
            raise ConflictError(case.case_id)
        return saved

    def purge(self, maker_id: str) -> None:
        """Her case goes, and in the same step all else kept for her: her case's helper tasks and timeline (and a
        task that asked a helper to reach her before any case of hers was saved), her waiting timers, her shop profile (her address, location pin and phone), her drawn labels, her batch log, the
        test listings she approved, and on the web chat her chat and its files. Then, with nothing of hers left, the
        older copies of them are erased, once (CodeRabbit on #9)."""
        with self._db.transaction() as connection:
            _delete_her_rows(connection, maker_id)
            # and the kept "/new" that asked for this, if one did: run again at a restart, it would delete her next chat
            connection.execute(f"DELETE FROM intake WHERE rowid = ({_FIRST_NEW_CHAT_OF})", (maker_id, NEW_CHAT_COMMAND))
        self._db.erase_deleted()

    def erase_deleted(self) -> bool:
        """Database.erase_deleted, for the idle clean-up's runs: as the bot starts, then while an erase is unfinished."""
        return self._db.erase_deleted()

    def unerased_since(self) -> datetime | None:
        """Database.unerased_since, for the console's top bar."""
        return self._db.unerased_since()

    def idle_web_makers(self, before: datetime, limit: int) -> list[str]:
        """The web chat makers with nothing new since `before`: no line in her chat, no file, and no change to her
        case or her shop profile. The longest idle first, `limit` at most. Never a WhatsApp maker, and never one with
        a message kept in the intake journal that is still to run."""
        rows = self._db.rows(f"SELECT maker_id FROM ({_LAST_SEEN}) AS seen WHERE maker_id GLOB ? GROUP BY maker_id "
                             f"HAVING MAX(last) < julianday(?) AND NOT EXISTS ({_WAITING_MESSAGE_OF}seen.maker_id) "
                             "ORDER BY MAX(last), maker_id LIMIT ?", (f"{WEB_MAKER}*", _stamp(before), limit))
        return [maker_id for (maker_id,) in rows]

    def purge_if_idle(self, maker_id: str, before: datetime) -> bool:
        """Delete a web chat maker as "Delete my data" does (purge, with her case's helper tasks and timeline) if she
        still has nothing new since `before` and no message in the intake journal still to run; whether she was
        deleted. A kept message of hers that did run goes with her, so a restart cannot run it again into a new case
        (CodeRabbit on #9). Call it from her queue, where no message of hers runs meanwhile. The check and the delete
        are one step, so a line she writes meanwhile keeps everything. ValueError for a WhatsApp maker."""
        if not maker_id.startswith(WEB_MAKER):
            raise ValueError("only a web chat maker is deleted for being idle")
        with self._db.transaction() as connection:
            [(idle,)] = connection.execute(f"SELECT MAX(last) < julianday(?) AND NOT EXISTS ({_WAITING_MESSAGE_OF}?) "
                                           f"FROM ({_LAST_SEEN}) WHERE maker_id = ?",
                                           (_stamp(before), maker_id, maker_id)).fetchall()
            if not idle:  # something new, a message of hers still to run, or nothing kept for her at all
                return False
            _delete_her_rows(connection, maker_id)
            connection.execute(f"DELETE FROM intake WHERE {_SENT_BY}?", (maker_id,))  # each ran: none is still to run
        self._db.erase_deleted()
        return True


class SqliteInbox:
    """The Inbox port: a message is claimed once, until a failure releases it."""

    def __init__(self, database: Database, clock: Clock = utc_now) -> None:
        self._db = database
        self._clock = clock

    def accept(self, message_id: str) -> bool:
        return self._db.change("INSERT INTO inbox (message_id, claimed_at) VALUES (?, ?) ON CONFLICT DO NOTHING",
                               (message_id, _stamp(self._clock()))) == 1

    def release(self, message_id: str) -> None:
        self._db.change("DELETE FROM inbox WHERE message_id = ?", (message_id,))


class SqliteIntake:
    """The webhook's journal. Each message is stored before Meta is told "ok", and removed once it has
    been handled or given up on, so a crash in between cannot lose it. When the bot gives up on it, she is
    asked to send it again, or a café helper is asked to reach her; if even that fails, the log says so
    (server.run_or_give_up)."""

    def __init__(self, database: Database, clock: Clock = utc_now) -> None:
        self._db = database
        self._clock = clock

    def add(self, inbound: Inbound) -> bool:
        """False when the message is here already, kept by an earlier delivery or an earlier run."""
        return self._db.change("INSERT INTO intake (message_id, body, received_at) VALUES (?, ?, ?) "
                               "ON CONFLICT DO NOTHING",
                               (inbound.message_id, _encode_inbound(inbound), _stamp(self._clock()))) == 1

    def replace(self, inbound: Inbound) -> None:
        """A kept message, kept from now on as this delivery brought it, in its place: the server has just queued this
        one. A web chat photo sent again after its first try was taken back is a new file, and a restart must run that
        one (CodeRabbit on #8, 5 Dec). In its place, so a restart runs her messages in the order she sent them: moved
        behind the others, it could fall behind a message she sent after it (CodeRabbit's re-check of fcb96a4). A
        message no longer kept, as it was handled meanwhile, is not kept again."""
        self._db.change("UPDATE intake SET body = ? WHERE message_id = ?", (_encode_inbound(inbound), inbound.message_id))

    def done(self, message_id: str) -> None:
        self._db.change("DELETE FROM intake WHERE message_id = ?", (message_id,))

    def count(self) -> int:
        """The messages taken and not yet handled."""
        [(waiting,)] = self._db.rows("SELECT COUNT(*) FROM intake")
        return int(waiting)

    def unfinished(self) -> list[Inbound]:
        """The messages taken but not finished before the last stop, in the order they first came.

        Their inbox claims are released, so the runtime runs them again instead of dropping them as
        repeats. Call it only at startup, before any worker runs: a message running now would run twice.
        A row that cannot be read is dropped with a warning, or it would block every start. A "/new" kept here was
        not carried out: the step that deletes her chat for it takes its row away too (SqliteCaseStore.purge)."""
        with self._db.transaction() as connection:
            rows = connection.execute("SELECT message_id, body FROM intake ORDER BY rowid").fetchall()
            connection.execute("DELETE FROM inbox WHERE message_id IN (SELECT message_id FROM intake)")
            found, damaged = [], []
            for message_id, body in rows:
                try:
                    found.append(_decode_inbound(body))
                except (ValueError, KeyError, TypeError):
                    damaged.append((message_id,))
            connection.executemany("DELETE FROM intake WHERE message_id = ?", damaged)
        if damaged:
            LOG.warning("unreadable intake rows dropped", extra={"message_ids": [row[0] for row in damaged]})
        return found


@dataclass(frozen=True)
class Handoff:
    id: int
    case_id: str
    kind: str
    detail: Mapping[str, str] = field(repr=False)  # may name her
    opened_at: str = ""
    resolved_at: str = ""  # empty while it waits for a helper


class SqliteHandoffs:
    """The HandoffQueue port: work waiting for a café helper, and the helper console's list of it."""

    def __init__(self, database: Database, clock: Clock = utc_now) -> None:
        self._db = database
        self._clock = clock

    def open(self, case_id: str, kind: str, detail: Mapping[str, str], again: bool = False) -> None:
        details = json.dumps(dict(detail), ensure_ascii=False, sort_keys=True)
        with self._db.transaction() as connection:
            if not again and connection.execute(
                    "UPDATE handoffs SET detail = ? WHERE case_id = ? AND kind = ? AND resolved_at IS NULL",
                    (details, case_id, kind)).rowcount:
                return
            connection.execute("INSERT INTO handoffs (case_id, kind, detail, opened_at) VALUES (?, ?, ?, ?)",
                               (case_id, kind, details, _stamp(self._clock())))

    def purge(self, case_id: str) -> None:
        """Her case's tasks go, and the older copies of them are erased: a task can hold her number. "Delete my data"
        finds none left here, as her case's purge took them, so it erases only once."""
        if self._db.change("DELETE FROM handoffs WHERE case_id = ?", (case_id,)):
            self._db.erase_deleted()

    def waiting(self) -> list[Handoff]:
        """The open tasks, oldest first."""
        return [_handoff(row) for row in
                self._db.rows(f"SELECT {_HANDOFF_COLUMNS} FROM handoffs WHERE resolved_at IS NULL ORDER BY id")]

    def get(self, handoff_id: int) -> Handoff | None:
        found = self._db.rows(f"SELECT {_HANDOFF_COLUMNS} FROM handoffs WHERE id = ?", (handoff_id,))
        return _handoff(found[0]) if found else None

    def open_ids(self, case_id: str, kind: str) -> list[int]:
        """The open rows of one kind for one case. A helper's close covers exactly these: her case tracks
        each kind once, and any row it opens while the close runs is a new task, left open."""
        return [row_id for (row_id,) in self._db.rows(
            "SELECT id FROM handoffs WHERE case_id = ? AND kind = ? AND resolved_at IS NULL ORDER BY id",
            (case_id, kind))]

    def close(self, ids: Sequence[int]) -> int:
        """Close these rows, those still open; the number closed."""
        if not ids:
            return 0
        marks = ", ".join("?" * len(ids))
        return self._db.change(f"UPDATE handoffs SET resolved_at = ? WHERE id IN ({marks}) AND resolved_at IS NULL",
                               (_stamp(self._clock()), *ids))


class SqliteAudit:
    """The AuditLog port: what happened to each case, by name only, never what she said."""

    def __init__(self, database: Database, clock: Clock = utc_now) -> None:
        self._db = database
        self._clock = clock

    def record(self, case_id: str, kind: str, name: str) -> None:
        self._db.change("INSERT INTO audit (case_id, kind, name, at) VALUES (?, ?, ?, ?)",
                        (case_id, kind, name, _stamp(self._clock())))

    def purge(self, case_id: str) -> None:
        self._db.change("DELETE FROM audit WHERE case_id = ?", (case_id,))

    def rows(self, case_id: str) -> list[tuple[str, str]]:
        return [(kind, name) for kind, name in
                self._db.rows("SELECT kind, name FROM audit WHERE case_id = ? ORDER BY id", (case_id,))]

    def timeline(self, case_id: str, limit: int = 20) -> list[tuple[str, str, str]]:
        """Her case's latest steps, oldest first: (time, kind, name)."""
        latest = self._db.rows("SELECT at, kind, name FROM audit WHERE case_id = ? ORDER BY id DESC LIMIT ?",
                               (case_id, limit))
        return [(at, kind, name) for at, kind, name in reversed(latest)]

    def steps(self, case_id: str) -> list[tuple[str, str, str]]:
        """Every step of her case, oldest first: (time, kind, name)."""
        return [(at, kind, name) for at, kind, name in
                self._db.rows("SELECT at, kind, name FROM audit WHERE case_id = ? ORDER BY id", (case_id,))]


@dataclass(frozen=True)
class CaseUsage:
    """What one case used of each outside service, from the time of its first use."""

    case_id: str
    first_at: str  # the stored UTC time
    usage: Mapping[tuple[str, str], float]  # (service, unit): how much


class SqliteMeter:
    """The Meter port: how much of each outside service each case used. Purging her case leaves these
    rows, which name nothing but a case id that no longer leads anywhere."""

    def __init__(self, database: Database, clock: Clock = utc_now) -> None:
        self._db = database
        self._clock = clock

    def record(self, case_id: str, service: str, unit: str, quantity: float) -> None:
        self._db.change("INSERT INTO usage (case_id, service, unit, quantity, at) VALUES (?, ?, ?, ?, ?)",
                        (case_id, service, unit, quantity, _stamp(self._clock())))

    def totals(self, since: datetime) -> dict[tuple[str, str], float]:
        rows = self._db.rows("SELECT service, unit, SUM(quantity) FROM usage WHERE at >= ? GROUP BY service, unit",
                             (_stamp(since),))
        return {(service, unit): total for service, unit, total in rows}

    def for_case(self, case_id: str) -> dict[tuple[str, str], float]:
        rows = self._db.rows("SELECT service, unit, SUM(quantity) FROM usage WHERE case_id = ? "
                             "GROUP BY service, unit", (case_id,))
        return {(service, unit): total for service, unit, total in rows}

    def by_case(self, since: datetime | None = None) -> list[CaseUsage]:
        """Each case's usage, in the order the cases first used a service. With `since`, only the cases
        whose first use came at or after it, each counted whole."""
        firsts: dict[str, str] = {}
        usage: dict[str, dict[tuple[str, str], float]] = {}
        for case_id, service, unit, total, first_at in self._db.rows(
                "SELECT case_id, service, unit, SUM(quantity), MIN(at) FROM usage GROUP BY case_id, service, unit"):
            firsts[case_id] = min(first_at, firsts.get(case_id, first_at))
            usage.setdefault(case_id, {})[(service, unit)] = total
        start = _stamp(since) if since is not None else ""
        return [CaseUsage(case_id, first_at, usage[case_id])
                for case_id, first_at in sorted(firsts.items(), key=lambda item: (item[1], item[0]))
                if first_at >= start]


class SqliteSpend:
    """The spend guard's ledger: what each paid call it let through was estimated to cost, in paise, and for a call
    made for a case, that case's share. Purging her case leaves its rows, which name nothing but a case id."""

    def __init__(self, database: Database, clock: Clock = utc_now) -> None:
        self._db = database
        self._clock = clock

    def charge(self, service: str, paise: int, case_id: str = "") -> None:
        """One call, and with `case_id` her case's share of it: both kept, or neither."""
        at = _stamp(self._clock())
        with self._db.transaction() as connection:
            connection.execute("INSERT INTO spend (service, paise, at) VALUES (?, ?, ?)", (service, paise, at))
            if case_id:
                connection.execute("INSERT INTO case_spend (case_id, paise, at) VALUES (?, ?, ?)",
                                   (case_id, paise, at))

    def spent_on_case(self, case_id: str) -> int:
        [(total,)] = self._db.rows("SELECT COALESCE(SUM(paise), 0) FROM case_spend WHERE case_id = ?", (case_id,))
        return int(total)

    def spent_since(self, since: datetime) -> int:
        [(total,)] = self._db.rows("SELECT COALESCE(SUM(paise), 0) FROM spend WHERE at >= ?", (_stamp(since),))
        return int(total)


class SqliteShops:
    """Each maker's shop profile, keyed by her maker id: saved by a café helper, read for every listing check.
    Every profile is listed through one seller app, so it comes from here, not from the stored profile."""

    def __init__(self, database: Database, clock: Clock = utc_now, seller_app: SellerApp = TEST_SELLER_APP) -> None:
        self._db = database
        self._clock = clock
        self._seller_app = seller_app

    def get(self, maker_id: str) -> SellerProfile | None:
        rows = self._db.rows("SELECT body FROM shops WHERE maker_id = ?", (maker_id,))
        if not rows:
            return None
        try:
            return decode_profile(rows[0][0], self._seller_app)
        except ValueError as error:
            raise PermanentError(f"SQLite: {error}") from error

    def save(self, maker_id: str, case_id: str, profile: SellerProfile) -> bool:
        """Save her profile for the case the helper's task belongs to; True if it was saved.

        A profile is kept only while that case is still hers: deleting her case deletes it in the same step
        (SqliteCaseStore.purge). The case is checked under the write lock, so a helper's save that began
        before the delete cannot bring her profile back, not even once she has started a new case.

        Her shop keeps the id ONDC first knew it by. It is read under the same lock, so a save built before
        another was stored (two helpers saving her first profile at once) takes the stored id, not its own. A
        stored profile damaged past reading gives no id: then the save's own stands."""
        with self._db.transaction() as connection:
            if not connection.execute("SELECT 1 FROM cases WHERE maker_id = ? AND case_id = ?",
                                      (maker_id, case_id)).fetchall():
                return False
            stored = connection.execute("SELECT body FROM shops WHERE maker_id = ?", (maker_id,)).fetchall()
            kept = self._provider_id(stored[0][0]) if stored else None
            to_store = replace(profile, shop=replace(profile.shop, provider_id=kept)) if kept else profile
            connection.execute("INSERT INTO shops (maker_id, body, updated_at) VALUES (?, ?, ?) ON CONFLICT (maker_id) "
                               "DO UPDATE SET body = excluded.body, updated_at = excluded.updated_at",
                               (maker_id, encode_profile(to_store), _stamp(self._clock())))
        return True

    def _provider_id(self, body: str) -> str | None:
        """The id ONDC knows her stored shop by; None when the stored profile is damaged past reading."""
        try:
            return decode_profile(body, self._seller_app).shop.provider_id
        except ValueError:
            return None


@dataclass(frozen=True)
class KeptLabel:
    png: bytes = field(repr=False)  # the A6 label she is sent
    pdf: bytes = field(repr=False)  # the A4 sheet she prints
    draft: bool = False  # drawn without the official FSSAI logo
    version: int = 0  # the label design it was drawn with (label_template.LABEL_VERSION)


class SqliteLabels:
    """Her drawn labels, by her number and the label's content hash, so a label is drawn once and sent from
    here. Only her latest few are kept. Like her shop profile, a label is kept only while she has a case
    here: deleting her case deletes her labels in the same step (SqliteCaseStore.purge)."""

    def __init__(self, database: Database, clock: Clock = utc_now) -> None:
        self._db = database
        self._clock = clock

    def get(self, maker_id: str, label_hash: str) -> KeptLabel | None:
        found = self._db.rows("SELECT png, pdf, draft, version FROM labels WHERE maker_id = ? AND label_hash = ?",
                              (maker_id, label_hash))
        if not found:
            return None
        png, pdf, draft, version = found[0]
        return KeptLabel(bytes(png), bytes(pdf), bool(draft), int(version))

    def save(self, maker_id: str, label_hash: str, label: KeptLabel) -> bool:
        """Keep her label, replacing an older drawing of the same content, and only her latest few labels;
        False, keeping nothing, without her case."""
        with self._db.transaction() as connection:
            if not connection.execute("SELECT 1 FROM cases WHERE maker_id = ?", (maker_id,)).fetchall():
                return False
            connection.execute(
                "INSERT INTO labels (maker_id, label_hash, png, pdf, draft, version, made_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (maker_id, label_hash) DO UPDATE SET png = excluded.png, "
                "pdf = excluded.pdf, draft = excluded.draft, version = excluded.version, made_at = excluded.made_at",
                (maker_id, label_hash, label.png, label.pdf, int(label.draft), label.version, _stamp(self._clock())))
            connection.execute(
                "DELETE FROM labels WHERE maker_id = ? AND rowid NOT IN (SELECT rowid FROM labels WHERE maker_id = ? "
                "ORDER BY made_at DESC, rowid DESC LIMIT ?)", (maker_id, maker_id, KEPT_LABELS))
        return True


@dataclass(frozen=True)
class KeptBatch:
    batch: str
    packed_on: str  # ISO yyyy-mm-dd, the packing date she gave
    shelf_life_days: int
    label_hash: str  # the label she last approved for it
    approved_at: str  # when she did, as UTC text


class SqliteBatches:
    """The BatchLog port: each batch she labelled, once, with the packing date and shelf life on the label she last
    approved for it. Like her labels, kept only while she has a case here: deleting her case deletes her batches in
    the same step (SqliteCaseStore.purge)."""

    def __init__(self, database: Database, clock: Clock = utc_now) -> None:
        self._db = database
        self._clock = clock

    def record(self, maker_id: str, case_id: str, batch: str, packed_on: str, shelf_life_days: int,
               label_hash: str) -> None:
        with self._db.transaction() as connection:
            if not connection.execute("SELECT 1 FROM cases WHERE maker_id = ?", (maker_id,)).fetchall():
                LOG.info("batch not kept: her case is no longer here")
                return
            connection.execute(
                "INSERT INTO batches (maker_id, case_id, batch, packed_on, shelf_life_days, label_hash, approved_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (maker_id, batch) DO UPDATE SET case_id = excluded.case_id, "
                "packed_on = excluded.packed_on, shelf_life_days = excluded.shelf_life_days, "
                "label_hash = excluded.label_hash, approved_at = excluded.approved_at",
                (maker_id, case_id, batch, packed_on, shelf_life_days, label_hash, _stamp(self._clock())))

    def for_case(self, case_id: str) -> list[KeptBatch]:
        """Her case's batches in the order she first labelled them. A row that does not read back is left out
        and logged, so one damaged row cannot hide the rest."""
        kept = []
        for batch, packed_on, days, label_hash, approved_at in self._db.rows(
                "SELECT batch, packed_on, shelf_life_days, label_hash, approved_at FROM batches WHERE case_id = ? "
                "ORDER BY rowid", (case_id,)):
            if not isinstance(days, int) or not _is_iso_date(packed_on):
                LOG.warning("a kept batch does not read back")
                continue
            kept.append(KeptBatch(str(batch), str(packed_on), days, str(label_hash), str(approved_at)))
        return kept


def _is_iso_date(value: object) -> bool:
    try:
        date.fromisoformat(str(value))
    except ValueError:
        return False
    return True


@dataclass(frozen=True)
class Submission:
    reference: str
    maker_id: str = field(repr=False)
    listing: Mapping[str, str] = field(repr=False)  # exactly what she approved at G3
    on_search: Mapping[str, Any] = field(repr=False)  # the catalogue reply kept for it
    submitted_at: str = ""


class SqliteSubmissions:
    """What the test seller app keeps: each listing she approved at G3, under its idempotency key, with the
    on_search reply built from it. References run through each day in India (TEST-20261203-1 onwards) and are
    never given out twice, even after a maker deletes hers."""

    def __init__(self, database: Database, clock: Clock = utc_now) -> None:
        self._db = database
        self._clock = clock

    def reference_for(self, idempotency_key: str, maker_id: str) -> str | None:
        found = self._db.rows(_KEPT_REFERENCE, (idempotency_key, maker_id))
        return str(found[0][0]) if found else None

    def add(self, idempotency_key: str, maker_id: str, listing: Mapping[str, str],
            on_search: Mapping[str, Any]) -> str:
        """Keep a submission and return its new reference; one kept under this key already keeps its own.

        Like her shop profile, a test listing is kept only while her case is: her case is checked under the
        write lock, and deleting her case deletes her test listings in the same step."""
        try:
            kept_listing = json.dumps(dict(listing), ensure_ascii=False, sort_keys=True)
            kept_reply = json.dumps(dict(on_search), ensure_ascii=False)
        except (TypeError, ValueError) as error:
            raise PermanentError(f"SQLite: the submission cannot be stored ({type(error).__name__})") from error
        now = self._clock()
        day = india_date(now).isoformat()
        with self._db.transaction() as connection:
            found = connection.execute(_KEPT_REFERENCE, (idempotency_key, maker_id)).fetchall()
            if found:
                return str(found[0][0])
            if not connection.execute("SELECT 1 FROM cases WHERE maker_id = ?", (maker_id,)).fetchall():
                raise PermanentError("SQLite: her case is no longer here, so her listing was not kept")
            connection.execute("INSERT INTO submission_days (day, last) VALUES (?, 1) "
                               "ON CONFLICT (day) DO UPDATE SET last = last + 1", (day,))
            [(number,)] = connection.execute("SELECT last FROM submission_days WHERE day = ?", (day,)).fetchall()
            reference = f"TEST-{day.replace('-', '')}-{number}"
            connection.execute(
                "INSERT INTO submissions (idempotency_key, reference, maker_id, listing, on_search, submitted_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (idempotency_key, reference, maker_id, kept_listing, kept_reply, _stamp(now)))
        return reference

    def get(self, reference: str) -> Submission | None:
        found = self._db.rows("SELECT maker_id, listing, on_search, submitted_at FROM submissions WHERE reference = ?",
                              (reference,))
        if not found:
            return None
        maker_id, listing, on_search, submitted_at = found[0]
        try:
            kept = {name: as_text(value) for name, value in as_mapping(json.loads(listing)).items()}
            reply = as_mapping(json.loads(on_search))
        except (TypeError, ValueError, RecursionError) as error:
            raise PermanentError(f"SQLite: a kept submission does not read back ({type(error).__name__})") from error
        return Submission(reference, maker_id, MappingProxyType(kept), MappingProxyType(reply), submitted_at)


class SqliteRetiredKeys:
    """The Sarvam label reader's retired job keys, kept across restarts (label_reader_sarvam.SavedKeys)."""

    def __init__(self, database: Database) -> None:
        self._db = database

    def load(self) -> list[str]:
        return [key for (key,) in self._db.rows("SELECT key FROM retired_keys")]

    def add(self, key: str) -> None:
        self._db.change("INSERT INTO retired_keys (key) VALUES (?) ON CONFLICT DO NOTHING", (key,))


@dataclass(frozen=True)
class Forgotten:
    """What SqlitePhrases.forget dropped."""

    translations: int
    voices: int
    corrections: int


class SqlitePhrases:
    """The phrase cache's store (runtime/phrases.PhraseStore): fixed messages in each language and their voice
    notes, filed under each text's SHA-256. Only catalogue texts reach it, never anything of hers, so it is
    kept for every maker and not deleted with her case. Of two workers keeping the same phrase, the first wins.

    The team's corrections (cli/phrases.py) come before Sarvam's translations, and are spoken and kept as they are."""

    def __init__(self, database: Database, clock: Clock = utc_now) -> None:
        self._db = database
        self._clock = clock

    def translation(self, english: str, language: str) -> str | None:
        """The words the bot sends for this fixed message: the team's correction, else Sarvam's kept translation."""
        [(words,)] = self._db.rows(
            "SELECT COALESCE((SELECT corrected FROM phrase_corrections WHERE english_sha = ?1 AND language = ?2), "
            "(SELECT translated FROM phrase_translations WHERE english_sha = ?1 AND language = ?2))",
            (_sha(english), language))
        return words

    def correction(self, english: str, language: str) -> str | None:
        rows = self._db.rows("SELECT corrected FROM phrase_corrections WHERE english_sha = ? AND language = ?",
                             (_sha(english), language))
        return rows[0][0] if rows else None

    def correct(self, corrections: Iterable[tuple[str, str, str]]) -> None:
        """Keep the team's corrections, each (english, language, corrected words), all together or none. A message
        corrected again takes the newer words."""
        stamp = _stamp(self._clock())
        rows = [(_sha(english), language, words, _sha(words), stamp) for english, language, words in corrections]
        with self._db.transaction() as connection:
            connection.executemany(
                "INSERT INTO phrase_corrections (english_sha, language, corrected, corrected_sha, set_at) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT (english_sha, language) DO UPDATE SET "
                "corrected = excluded.corrected, corrected_sha = excluded.corrected_sha, set_at = excluded.set_at", rows)

    def forget(self, language: str, corrections: bool = False) -> Forgotten:
        """Drop Sarvam's kept translations into a language, so each is asked for again the next time it is sent
        (after Sarvam changes its translation model, say), with the voice notes no longer sent. The team's
        corrections stay, with their voice notes, unless `corrections`."""
        with self._db.transaction() as connection:
            corrected = connection.execute("DELETE FROM phrase_corrections WHERE language = ?",
                                           (language,)).rowcount if corrections else 0
            translated = connection.execute("DELETE FROM phrase_translations WHERE language = ?", (language,)).rowcount
            voices = connection.execute(
                "DELETE FROM phrase_voices WHERE language = ?1 AND text_sha NOT IN "
                "(SELECT corrected_sha FROM phrase_corrections WHERE language = ?1)", (language,)).rowcount
        return Forgotten(translations=translated, voices=voices, corrections=corrected)

    def keep_translation(self, english: str, language: str, translated: str) -> None:
        self._db.change("INSERT INTO phrase_translations (english_sha, language, translated, translated_sha, kept_at) "
                        "VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                        (_sha(english), language, translated, _sha(translated), _stamp(self._clock())))

    def is_translation(self, text: str, language: str) -> bool:
        """True if the text is a kept translation of a fixed message into this language, or the team's correction."""
        return bool(self._db.rows("SELECT 1 FROM phrase_corrections WHERE corrected_sha = ?1 AND language = ?2 "
                                  "UNION ALL SELECT 1 FROM phrase_translations WHERE translated_sha = ?1 "
                                  "AND language = ?2 LIMIT 1", (_sha(text), language)))

    def voice(self, text: str, language: str, voice: str) -> Media | None:
        rows = self._db.rows("SELECT mime_type, audio FROM phrase_voices WHERE text_sha = ? AND language = ? "
                             "AND voice = ?", (_sha(text), language, voice))
        return Media("", rows[0][0], bytes(rows[0][1])) if rows else None

    def keep_voice(self, text: str, language: str, voice: str, audio: Media) -> None:
        """The first voice note kept stays; one kept in another format under this voice (an mp3 kept under opus
        before 5 Dec) is replaced, so it is never sent again."""
        self._db.change("INSERT INTO phrase_voices (text_sha, language, voice, mime_type, audio, kept_at) "
                        "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (text_sha, language, voice) DO UPDATE SET "
                        "mime_type = excluded.mime_type, audio = excluded.audio, kept_at = excluded.kept_at "
                        "WHERE phrase_voices.mime_type <> excluded.mime_type",
                        (_sha(text), language, voice, audio.mime_type, audio.data, _stamp(self._clock())))


@contextmanager
def _sql_errors() -> Iterator[None]:
    """SQLite's own errors as the ports' errors, named by SQLite's error code and never by any value.

    Only a busy, locked, full or failing disk may pass, so only those are worth retrying. Anything else
    (a missing table, a read-only file, a closed database) is a fault to fix, and retrying it would
    only loop."""
    try:
        yield
    except sqlite3.Error as error:
        code = getattr(error, "sqlite_errorcode", None)
        passing = code is not None and code & 0xFF in _PASSING  # an extended code keeps its primary code low
        raise (TemporaryError if passing else PermanentError)(f"SQLite: {_code(error)}") from error


def _code(error: sqlite3.Error) -> str:
    return getattr(error, "sqlite_errorname", "") or type(error).__name__


def _stamp(moment: datetime) -> str:
    """A time as fixed-width UTC text, so times compare correctly as text."""
    return moment.astimezone(UTC).isoformat(timespec="milliseconds")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# All that is kept under her id. "Delete my data" (purge) and the idle web chat clean-up (purge_if_idle) both use this
# one list, so a table added here is deleted by both. Her case's helper tasks and timeline, kept under her case's id
# instead, go in the same step (_HER_CASE_ROWS), and so do those of a task that names her (_CASES_OF_TASKS_NAMING).
_HER_ROWS = (
    "DELETE FROM cases WHERE maker_id = ?",
    "DELETE FROM timers WHERE maker_id = ?",
    "DELETE FROM shops WHERE maker_id = ?",
    "DELETE FROM labels WHERE maker_id = ?",
    "DELETE FROM batches WHERE maker_id = ?",
    "DELETE FROM submissions WHERE maker_id = ?",
    "DELETE FROM web_lines WHERE maker_id = ?",
    "DELETE FROM web_media WHERE maker_id = ?",
)
# When she, or the bot for her, last did anything: a line in her chat (either side), a file, her case or her shop
# profile. Compared with julianday(), as moments: a chat line keeps its clock's time zone and microseconds, while the
# rest are fixed-width UTC (_stamp). Reading her chat writes nothing, so it does not count.
_LAST_SEEN = ("SELECT maker_id, julianday(written_at) AS last FROM web_lines "
              "UNION ALL SELECT maker_id, julianday(kept_at) FROM web_media "
              "UNION ALL SELECT maker_id, julianday(updated_at) FROM cases "
              "UNION ALL SELECT maker_id, julianday(updated_at) FROM shops")
# Who sent a message kept in the intake journal: ends with the maker to match; a damaged row matches no one.
_SENT_BY = "CASE WHEN json_valid(body) THEN json_extract(body, '$.maker_id') END = "
# Her message the intake journal keeps that is still to run: it holds no inbox claim. A message claims its id as it
# runs, and lets the claim go if it fails, to run again; a start lets go of the claims of all kept messages, so each
# runs again (SqliteIntake.unfinished). Deleting her chat under one would let it start a new case for her (CodeRabbit on
# #9), so until it runs her chat is not idle. A kept message that holds its claim ran, but its row could not be cleared
# (server.forget logs it): it waits for nothing, so it does not keep her chat (CodeRabbit on #9).
_WAITING_MESSAGE_OF = ("SELECT 1 FROM intake WHERE NOT EXISTS (SELECT 1 FROM inbox WHERE inbox.message_id = "
                       f"intake.message_id) AND {_SENT_BY}")
# Her first "/new" in the journal. Her messages run one at a time and in order, so it is the one running as her chat is
# deleted for one; a second "/new" behind it has still to run.
_FIRST_NEW_CHAT_OF = (f"SELECT MIN(rowid) FROM intake WHERE {_SENT_BY}? "
                      "AND CASE WHEN json_valid(body) THEN TRIM(json_extract(body, '$.text')) END = ?")


_HER_CASE_ROWS = ("DELETE FROM handoffs WHERE case_id = ?", "DELETE FROM audit WHERE case_id = ?")
# The cases of the helper tasks that name her. When her first message is lost and even "send it again" cannot reach her,
# a café helper is asked to contact her (Runtime.give_up) under a case id that was never saved, so only the task's
# details lead to her (CodeRabbit on #9). Ends with the maker to match; a damaged row matches no one.
_CASES_OF_TASKS_NAMING = ("SELECT case_id FROM handoffs WHERE "
                          "CASE WHEN json_valid(detail) THEN json_extract(detail, '$.maker_id') END = ")


def _delete_her_rows(connection: sqlite3.Connection, maker_id: str) -> None:
    """Everything of hers, in the caller's one transaction: a crash cannot leave her tasks without her case."""
    found = connection.execute(f"SELECT case_id FROM cases WHERE maker_id = ? UNION {_CASES_OF_TASKS_NAMING}?",
                               (maker_id, maker_id)).fetchall()
    for statement in _HER_ROWS:
        connection.execute(statement, (maker_id,))
    for (case_id,) in found:
        for statement in _HER_CASE_ROWS:
            connection.execute(statement, (case_id,))


_HANDOFF_COLUMNS = "id, case_id, kind, detail, opened_at, resolved_at"
# Her own submission under this key: a key is never matched across makers.
_KEPT_REFERENCE = "SELECT reference FROM submissions WHERE idempotency_key = ? AND maker_id = ?"


def _handoff(row: tuple[Any, ...]) -> Handoff:
    row_id, case_id, kind, detail, opened_at, resolved_at = row
    return Handoff(row_id, case_id, kind, MappingProxyType(json.loads(detail)), opened_at, resolved_at or "")


def _encode_inbound(inbound: Inbound) -> str:
    body: dict[str, str] = {name: getattr(inbound, name) for name in _INBOUND_TEXTS}
    return json.dumps(body | {"kind": inbound.kind.value}, ensure_ascii=False)


def _decode_inbound(text: str) -> Inbound:
    body = json.loads(text)
    if not isinstance(body, dict) or not all(isinstance(body.get(name), str) for name in _INBOUND_TEXTS):
        raise TypeError("not a stored message")
    return Inbound(kind=InboundKind(body["kind"]), **{name: body[name] for name in _INBOUND_TEXTS})

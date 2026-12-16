"""Angatlo's bot: every real part wired together and served on this laptop.

Start it from the project folder with `py -3.11 -m angatlo.app`, then open the tunnel (TEAM-SETUP.md).

- Settings come from .env (settings.Settings). The server listens on 127.0.0.1 only (0.0.0.0 in the container, ADR 0005): the Cloudflare
  tunnel is the one way in.
- Cases, messages, timers and the spend ledger live in one SQLite file outside OneDrive, so after a
  restart the bot carries on where it was (runtime/sqlite_store.py).
- What it spends on Sarvam is capped each day (runtime/spend.py, SARVAM_DAILY_RUPEES).
- Logs go to the console and, as JSON lines, to %LOCALAPPDATA%\\Angatlo\\logs\\angatlo.log: ids and error
  types only, never what she said, and no request URLs (Meta's media links carry signatures).
- Her corrected label is drawn by the Microsoft Edge on this laptop (adapters/render.py, ADR 0003) and
  kept with her case (runtime/labels.py). Until the official FSSAI logo is bundled, labels are drafts.
- Her approved listing goes to Angatlo's test seller app on this laptop (runtime/sandbox.py), never to
  ONDC, and she is told plainly that it is a test listing.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import traceback
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from logging.handlers import RotatingFileHandler
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI

from angatlo.adapters.label_reader_sarvam import ATTEMPTS, RetiredKeys, SarvamLabelReader, SarvamReaderConfig
from angatlo.adapters.photo_check import PhotoCheck, resave
from angatlo.adapters.render import EdgeLabelDrawer
from angatlo.adapters.sarvam import SarvamClient
from angatlo.adapters.webchat import WebChat
from angatlo.adapters.whatsapp import WhatsAppClient
from angatlo.console import Console, ConsoleServer, create_console
from angatlo.demo_helper import DemoHelper, DemoNote
from angatlo.intake import KeyedWorker
from angatlo.label_template import logo_bundled
from angatlo.runtime.answers import RuleAnswerParser
from angatlo.runtime.engine import Runtime, Services
from angatlo.runtime.idle_chats import IdleChatCleanup
from angatlo.runtime.labels import LabelMaker
from angatlo.runtime.listing import InHouseListingChecker
from angatlo.runtime.ports import Messenger, ServiceError, Translator
from angatlo.runtime.sandbox import SandboxSubmitter
from angatlo.runtime.shops import TEST_SEARCH
from angatlo.runtime.phrases import KeptPhrases
from angatlo.runtime.spend import GuardedVoice, ReadCharge, SpendGuard
from angatlo.runtime.sqlite_store import (
    Database,
    SqliteAudit,
    SqliteBatches,
    SqliteCaseStore,
    SqliteHandoffs,
    SqliteInbox,
    SqliteIntake,
    SqliteLabels,
    SqliteMeter,
    SqlitePhrases,
    SqliteRetiredKeys,
    SqliteShops,
    SqliteSpend,
    SqliteSubmissions,
    default_path,
    utc_now,
)
from angatlo.runtime.timers import SqliteTimers, TimerScheduler
from angatlo.server import create_app
from angatlo.settings import ConfigError, Settings
from angatlo.webchat import DEFAULT_HOSTS, WebChatSetup, WebLimits, has_agreed, language_of, progress_of

LOG = logging.getLogger("angatlo.app")
HOST = "127.0.0.1"
# Connections served at once; past it, each new request is answered 503. An upload is held whole until it ends
# (5 MB at most, webchat.WebLimits), so slow ones from many addresses can take about 500 MB, not all memory.
MAX_CONNECTIONS = 100
LOG_BYTES, LOG_BACKUPS = 5_000_000, 3
QUIET_LOGGERS = ("httpx", "httpx2", "httpcore")  # request lines carry URLs; Meta's media URLs carry signatures
DRIVER_CLOSED = "Connection closed while reading from the driver"  # Playwright's words when its driver has gone
# Record fields that are not ours to log; uvicorn adds a coloured copy of each message as color_message.
_STANDARD = frozenset(vars(logging.makeLogRecord({}))) | {"message", "asctime", "color_message"}


@dataclass(frozen=True)
class Bot:
    runtime: Runtime
    messenger: Messenger  # the channel in use; its reaches() decides whose timers and leftovers run
    journal: SqliteIntake
    timers: SqliteTimers
    guard: SpendGuard
    handoffs: SqliteHandoffs
    cases: SqliteCaseStore
    audit: SqliteAudit
    meter: SqliteMeter
    batches: SqliteBatches
    shops: SqliteShops
    checker: InHouseListingChecker
    submitter: SandboxSubmitter
    drawer: EdgeLabelDrawer
    renderer: LabelMaker
    closers: tuple[Callable[[], None], ...]
    translator: Translator | None = None  # her messages' translation, kept per language (the demo helper's note)

    def close(self) -> None:
        for close in self.closers:
            close()


def build(settings: Settings, database: Database, http: httpx.Client | None = None,
          clock: Callable[[], datetime] = utc_now) -> Bot:
    """The runtime on the real adapters and the SQLite stores. `http` replaces every outside connection
    (the tests' stand-in for Meta and Sarvam); without it each client opens its own. The channel in
    settings picks the messenger: the web chat, or WhatsApp."""
    messenger, channel_closers = _messenger(settings, database, http, clock)
    sarvam_config = settings.sarvam()
    sarvam = SarvamClient(sarvam_config, http=http)
    guard = SpendGuard(SqliteSpend(database, clock=clock), settings.sarvam_daily_rupees, clock=clock,
                       case_rupees=settings.sarvam_case_rupees)
    reader = SarvamLabelReader(SarvamReaderConfig(settings.sarvam_api_key), http=http,
                               retired=RetiredKeys(SqliteRetiredKeys(database)), before_job=ReadCharge(guard))
    voice = GuardedVoice(sarvam, guard)
    # fixed messages are translated and spoken once per language and voice, then kept (runtime/phrases.py)
    phrases = KeptPhrases(voice, voice, SqlitePhrases(database, clock), voice=sarvam_config.voice_id)
    timers = SqliteTimers(database, clock=lambda: clock().timestamp())
    cases, handoffs, audit = SqliteCaseStore(database, clock), SqliteHandoffs(database, clock), SqliteAudit(database, clock)
    meter, batches = SqliteMeter(database, clock), SqliteBatches(database, clock)
    shops = SqliteShops(database, clock)
    checker = InHouseListingChecker(shops.get, TEST_SEARCH, clock)  # her shop as a café helper saved it
    submitter = SandboxSubmitter(shops.get, SqliteSubmissions(database, clock), TEST_SEARCH, clock)
    drawer = EdgeLabelDrawer(channel=settings.browser_channel)  # Edge starts with the first label, or when the server starts it early
    renderer = LabelMaker(drawer, SqliteLabels(database, clock))
    services = Services(
        messenger=messenger, stt=voice, tts=phrases, translator=phrases, photo_quality=PhotoCheck(),
        reader=reader, parser=RuleAnswerParser(),
        renderer=renderer, checker=checker, submitter=submitter,
        store=cases, inbox=SqliteInbox(database, clock), handoffs=handoffs, timers=timers, audit=audit,
        meter=meter, batches=batches, spending=guard,
    )
    return Bot(runtime=Runtime(services, clock=clock), messenger=messenger, journal=SqliteIntake(database, clock),
               timers=timers,
               guard=guard, handoffs=handoffs, cases=cases, audit=audit, meter=meter, batches=batches, shops=shops,
               checker=checker,
               submitter=submitter, drawer=drawer, renderer=renderer,
               closers=(*channel_closers, sarvam.close, reader.close, drawer.close), translator=phrases)


def _messenger(settings: Settings, database: Database, http: httpx.Client | None,
               clock: Callable[[], datetime]) -> tuple[Messenger, tuple[Callable[[], None], ...]]:
    """The channel in settings, and what to close with it. Only one runs at a time: in web mode no WhatsApp
    client exists, so nothing can reach Meta."""
    if settings.channel == "whatsapp":
        whatsapp = WhatsAppClient(settings.whatsapp(), http=http)
        return whatsapp, (whatsapp.close,)
    return WebChat(database, clock), ()


def console_for(bot: Bot, settings: Settings, queue: KeyedWorker) -> ConsoleServer:
    """The helper console on its own local listener."""
    return ConsoleServer(console_app(bot, settings, queue), settings.console_port)


def console_app(bot: Bot, settings: Settings, queue: KeyedWorker) -> FastAPI:
    """The helper console's pages, reading the bot's stores and closing tasks through her own queue. In web
    mode they also show each web maker's chat, and write to her there."""
    chat = bot.messenger if isinstance(bot.messenger, WebChat) else None
    console = Console(handoffs=bot.handoffs, cases=bot.cases, audit=bot.audit, meter=bot.meter, read_jobs=ATTEMPTS,
                      batches=bot.batches, intake=bot.journal, timers=bot.timers,
                      guard=bot.guard, runtime=bot.runtime, queue=queue, daily_rupees=settings.sarvam_daily_rupees,
                      shops=bot.shops, checker=bot.checker, clock=utc_now, chat=chat)
    return create_console(console, settings.console_port)


def web_chat_for(bot: Bot, settings: Settings) -> WebChatSetup | None:
    """What the chat's routes need, in web mode: her chat, whether she has agreed to start, the photo re-save,
    the step her case is on and its language, and the names the chat may be reached at (ANGATLO_PUBLIC_HOST too, when set). None
    in WhatsApp mode."""
    if not isinstance(bot.messenger, WebChat):
        return None
    hosts = (*DEFAULT_HOSTS, settings.public_host) if settings.public_host else DEFAULT_HOSTS
    limits = WebLimits(spend_paise_per_hour=int(settings.address_rupees_per_hour * 100))
    return WebChatSetup(bot.messenger, agreed=partial(has_agreed, bot.cases), clean_photo=resave,
                        step=partial(progress_of, bot.cases), language=partial(language_of, bot.cases), hosts=hosts,
                        limits=limits, trust_forwarded=settings.trust_forwarded)


def demo_helper_for(bot: Bot, settings: Settings, queue: KeyedWorker) -> DemoHelper | None:
    """The demo helper, on a public demo only (ANGATLO_DEMO_HELPER=on, web mode); None otherwise."""
    if not settings.demo_helper or not isinstance(bot.messenger, WebChat) or bot.translator is None:
        return None
    return DemoHelper(handoffs=bot.handoffs, cases=bot.cases, shops=bot.shops, runtime=bot.runtime, queue=queue,
                      audit=bot.audit, note=DemoNote(bot.messenger, bot.translator, bot.meter, bot.guard),
                      now=utc_now, reaches=bot.messenger.reaches)


class JsonLines(logging.Formatter):
    """One JSON object a line: the time, level, logger and message, with the ids and error types passed
    as `extra`. An exception is logged by its type and the places it passed, never by its message or
    traceback text, which could quote her."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {"time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
                 "level": record.levelname, "logger": record.name, "message": record.getMessage()}
        return json.dumps(entry | _extras(record), ensure_ascii=False, default=str)


class Plain(logging.Formatter):
    """The console's lines: '10:00:01 WARNING angatlo.runtime.engine: message failed (error=TemporaryError)'."""

    def format(self, record: logging.LogRecord) -> str:
        extras = " ".join(f"{key}={value}" for key, value in _extras(record).items())
        when = datetime.fromtimestamp(record.created).strftime("%H:%M:%S")
        return f"{when} {record.levelname} {record.name}: {record.getMessage()}" + (f" ({extras})" if extras else "")


class DriverStopped(logging.Filter):
    """Ctrl+C reaches Playwright's driver (a process of the label drawer's own) as well as the bot, and the driver
    stops first. asyncio then logs "Future exception was never retrieved ... Connection closed while reading from
    the driver" as an ERROR at every stop (live run, 4 Dec), though nothing failed: it is logged as INFO. A label
    that cannot be drawn is still logged by the drawer itself (adapters/render.py)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.ERROR and DRIVER_CLOSED in record.getMessage():
            record.levelno, record.levelname = logging.INFO, logging.getLevelName(logging.INFO)
            record.msg, record.args, record.exc_info = "Playwright's driver stopped with the bot", (), None
        return True


DRIVER_STOPPED = DriverStopped()


def configure_logging(folder: Path) -> Path:
    """Log to the console and to a rotating JSON-lines file in `folder`; the file's path."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "angatlo.log"
    to_file = RotatingFileHandler(path, maxBytes=LOG_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8")
    to_file.setFormatter(JsonLines())
    to_console = logging.StreamHandler()
    to_console.setFormatter(Plain())
    root = logging.getLogger()
    root.handlers[:] = [to_file, to_console]
    root.setLevel(logging.INFO)
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    logging.getLogger("asyncio").addFilter(DRIVER_STOPPED)  # the same filter once, however often this runs
    return path


class AlreadyRunning(Exception):
    """Another Angatlo bot holds the lock on this laptop."""


class InstanceLock:
    """An exclusive lock on a file, held while the bot runs, so that a second bot cannot start beside it.

    A starting bot runs again every message the last run left unfinished, and beside a running bot those
    would include its messages in flight: she would be answered twice. Binding the port would not stop
    it, because the server starts before it binds. The system frees the lock if the bot dies."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._file = path.open("a+b")
        try:
            self._file.seek(0)
            _lock_first_byte(self._file.fileno())
        except OSError as error:
            self._file.close()
            raise AlreadyRunning(path.name) from error

    def close(self) -> None:
        if self._file.closed:
            return
        try:
            self._file.seek(0)
            _unlock_first_byte(self._file.fileno())
        finally:
            self._file.close()


def main(env: Mapping[str, str] | None = None) -> int:
    """Run the bot until Ctrl+C. The exit code is 0 after a clean stop, 2 when it cannot start."""
    try:
        settings = Settings.from_env(env)
    except ConfigError as error:
        print(f"Angatlo cannot start: {error}", file=sys.stderr)
        return 2
    path = default_path()
    try:
        lock = InstanceLock(path.parent / "angatlo.lock")
    except AlreadyRunning:
        print("Angatlo cannot start: it is already running on this laptop. Stop that one first (Ctrl+C in "
              "its window).", file=sys.stderr)
        return 2
    try:
        return _serve(settings, path)
    finally:
        lock.close()


def _serve(settings: Settings, path: Path) -> int:
    log_file = configure_logging(path.parent / "logs")
    try:
        database = Database(path)
    except ServiceError as error:
        LOG.error("Angatlo cannot start: the database did not open", extra={"error": str(error)})
        return 2
    bot = build(settings, database)
    worker = KeyedWorker()
    scheduler = TimerScheduler(bot.timers, worker, fire=bot.runtime.fire_timer, reaches=bot.messenger.reaches)
    cleanup = IdleChatCleanup(bot.cases, worker)  # web chats idle for 30 days: at start, then daily
    demo = demo_helper_for(bot, settings, worker)
    app = create_app(settings, bot.runtime, worker=worker, journal=bot.journal, reaches=bot.messenger.reaches,
                     background=(scheduler, console_for(bot, settings, worker), cleanup, *([demo] if demo else [])),
                     web=web_chat_for(bot, settings))
    bot.drawer.start()  # Edge starts in the background; the log says whether it did
    LOG.info("Angatlo is starting", extra={"channel": settings.channel, "address": f"http://{settings.host}:{settings.port}",
                                           "demo_helper": "on" if demo else "off",
                                           "helper_console": f"http://{HOST}:{settings.console_port}",  # always local
                                           "database": str(path), "log": str(log_file),
                                           "labels": "final" if logo_bundled() else "drafts: no FSSAI logo yet"})
    try:
        uvicorn.run(app, host=settings.host, port=settings.port, access_log=False, log_config=None, server_header=False,
                    limit_concurrency=MAX_CONNECTIONS)
    finally:
        worker.close()  # the scheduler stopped with the server; let queued work finish
        bot.close()
        database.close()
    return 0


def _lock_first_byte(descriptor: int) -> None:
    """Lock the file's first byte without waiting; OSError if another process holds it."""
    if sys.platform == "win32":
        import msvcrt
        msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_first_byte(descriptor: int) -> None:
    if sys.platform == "win32":
        import msvcrt
        msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(descriptor, fcntl.LOCK_UN)


def _extras(record: logging.LogRecord) -> dict[str, object]:
    found: dict[str, object] = {key: value for key, value in vars(record).items() if key not in _STANDARD}
    if record.exc_info and record.exc_info[0] is not None:
        error_type, _, trace = record.exc_info
        found.setdefault("error", error_type.__name__)
        frames = traceback.extract_tb(trace)[-5:]
        found["where"] = " > ".join(f"{os.path.basename(frame.filename)}:{frame.lineno}" for frame in frames)
    return found


if __name__ == "__main__":
    sys.exit(main())

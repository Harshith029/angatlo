"""The café helper's console: the tasks the bot handed to a person, and the forms that close them.

It runs on its own listener, 127.0.0.1 on ANGATLO_CONSOLE_PORT (8001), which the tunnel never
reaches (docs/architecture.md section 11). Websites open in this laptop's browser can still send
requests to 127.0.0.1, so:
- the Host header must name this machine (TrustedHostMiddleware), which defeats DNS rebinding;
- every form carries a secret made at each start, and a POST from another site is refused;
- pages are Jinja2 templates with auto-escaping, because her facts can hold any text.

Closing a task puts runtime.resolve_handoff into her own queue, behind her messages, and only
after that marks the task closed, so a failure leaves it open for another try.

In web mode a maker has no number to call, so her task's page shows her chat's last lines and a
"Write to her" box, whose words go into her chat through her own queue too. A maker on the channel
that is off (WhatsApp's, while the web chat runs) is marked: nothing reaches her in this mode.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Any, Protocol

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.middleware.trustedhost import TrustedHostMiddleware

from angatlo.adapters.webchat import ANGATLO, BUTTONS, FILE, HELPER, HER, TAP, Line, WebChat
from angatlo.agent.draft import day_month_year, listing_facts
from angatlo.agent.india_time import india_clock, india_date
from angatlo.agent.messages import topic
from angatlo.channels import freshness
from angatlo.console_forms import SHOP_FIELDS, current_answers, form_for, read_form, read_shop, shop_answers
from angatlo.intake import Worker
from angatlo.runtime.costs import (
    LABEL_READY,
    LISTING_PASSES,
    SUBMITTED,
    USAGE_LABELS,
    price_of,
    priced,
    quantity_words,
    took,
)
from angatlo.runtime.listing import NO_PROFILE
from angatlo.runtime.ports import WEB_MAKER, ListingChecker, PermanentError, ServiceError, TemporaryError
from angatlo.runtime.spend import SpendGuard
from angatlo.runtime.sqlite_store import (
    Handoff,
    KeptBatch,
    SqliteAudit,
    SqliteBatches,
    SqliteCaseStore,
    SqliteHandoffs,
    SqliteIntake,
    SqliteMeter,
    SqliteShops,
)
from angatlo.runtime.timers import SqliteTimers

LOG = logging.getLogger(__name__)
HOST = "127.0.0.1"
LOCAL_NAMES = ("127.0.0.1", "localhost")
TEMPLATES = Path(__file__).parent / "templates"
SAME_SITE_FETCHES = ("same-origin", "none")  # Sec-Fetch-Site values a form from this console can carry
HIDDEN_ORIGIN = "null"  # the Origin a browser sends when it will not say where a request came from
MAX_FORM_BYTES = 32_000  # the largest, a label change: two lines of 1000 letters, nine bytes a Telugu letter
SHOP_FORM_BYTES = 64_000  # 17 answers, and each Telugu letter takes nine bytes in a posted form
UNREADABLE_SHOP = "Her saved shop profile could not be read. Type it again and save it."
BUSY_SHOP = "The database was busy, so nothing was saved. Save it again in a minute."
NO_CASE_SHOP = "The case for this task is no longer here, so her shop profile was not saved."
CHANGED = "This task changed after the page was opened."  # see _same_task
BUSY = "The bot is busy. Try again in a minute."
CHAT_LINES = 20  # her web chat's last lines, on her task's page
MAX_WRITE_CHARACTERS = 1000  # a helper's message to her, as long as one she may send: she reads it on a phone
EMPTY_MESSAGE = "Type a message first."
LONG_MESSAGE = f"Write at most {MAX_WRITE_CHARACTERS} letters: she reads it on her phone."
OFF_CHANNEL = {  # her task's page, for a maker on the channel that is off
    "whatsapp": "She chats on WhatsApp, which is off while the web chat runs, so nothing reaches her now. "
                "Her case still takes what you save here.",
    "web": "She chats on the web chat, which is off while WhatsApp runs, so nothing reaches her now. "
           "Her case still takes what you save here.",
}
WHO = {HER: "She", ANGATLO: "Angatlo", HELPER: "Helper"}  # who wrote each line of her chat
CASE_ID = re.compile(r"[0-9A-Za-z_-]{1,64}")  # the runtime makes 12 hex characters; nothing else is looked up
CASE_LIST = 50  # the cases page shows the latest this many
TRACE_STEPS = 300  # a case's page shows her latest steps, at most this many
MILESTONES = ((LABEL_READY, "Her corrected label"), (LISTING_PASSES, "A passing listing"),
              (SUBMITTED, "Her test listing saved"))  # (the message that marks it, its words on the page)
HEALTH = ("spent", "cap", "waiting", "timers")  # the top bar, and "files" in web mode
MB, GB = 1024**2, 1024**3
CLOSE_WAIT_SECONDS = 15.0  # closing a task sends her the next message, which takes a few seconds
START_WAIT_SECONDS = 5.0
STOP_WAIT_SECONDS = 10.0
GRACEFUL_STOP_SECONDS = 3  # an open browser tab must not hold up the bot's stop
SECURITY_HEADERS = {
    # No other site may frame these pages (a framed page could be tricked into "Mark done"), no script
    # runs at all, forms post only here, and pages with her number are never cached.
    "Content-Security-Policy": ("default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
                                "frame-ancestors 'none'; base-uri 'none'"),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    # Under "same-origin" a browser names this console as the Origin of its own forms (under "no-referrer"
    # it sends "null", which an older browser's form then fails the Origin check with), and it tells the
    # sites the pages link to, like FoSCoS, nothing about the console.
    "Referrer-Policy": "same-origin",
    "Cache-Control": "no-store",
}


class HelperResolver(Protocol):
    def resolve_handoff(self, maker_id: str, kind: str, facts: Mapping[str, str]) -> None: ...


@dataclass(frozen=True)
class Console:
    """What the console reads and acts on: the bot's own stores, runtime and per-maker queue."""

    handoffs: SqliteHandoffs
    cases: SqliteCaseStore
    audit: SqliteAudit
    meter: SqliteMeter  # what each case used, priced on its page
    read_jobs: int  # the jobs a label read may take, each priced (adapters/label_reader_sarvam.py, ATTEMPTS)
    batches: SqliteBatches  # her batch log, with until when each batch may be sold, on her case's page
    intake: SqliteIntake
    timers: SqliteTimers
    guard: SpendGuard
    runtime: HelperResolver
    queue: Worker
    daily_rupees: Decimal
    shops: SqliteShops
    checker: ListingChecker  # the bot's own listing check, run again to show her listing after a save
    clock: Callable[[], datetime]
    close_wait_seconds: float = CLOSE_WAIT_SECONDS  # also how long "Write to her" waits for her queue
    chat: WebChat | None = None  # the bot's web chat in web mode; None in WhatsApp mode


@dataclass
class _Outcome:
    """How a queued close ended, for the page that is waiting for it."""

    done: threading.Event = field(default_factory=threading.Event)
    error: str = ""  # the error type when it failed
    case_updated: bool = False  # her case took the helper's answer, even if the task was not then marked closed
    superseded: bool = False  # a newer task of the same kind was waiting, so this one closed without an answer
    changed: bool = False  # its details changed while the answer waited, so it stays open, to be checked again
    closed: bool = False  # its rows are closed: whatever fails after that, the close stands
    gone: bool = False  # a delete ahead of it in her queue took her task and chat, so nothing was written


def create_console(console: Console, port: int) -> FastAPI:
    app = FastAPI(title="Angatlo helper console", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(LOCAL_NAMES))
    templates = Jinja2Templates(directory=str(TEMPLATES))  # auto-escaping is on for .html
    secret = secrets.token_urlsafe(32)
    origins = {f"http://{name}:{port}" for name in LOCAL_NAMES}

    @app.middleware("http")
    async def protect(request: Request, call_next: Callable[[Request], Any]) -> Response:
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        return response

    def page(request: Request, name: str, status: int = 200, **context: Any) -> HTMLResponse:
        return templates.TemplateResponse(request, name, context | {"health": _health(console), "secret": secret},
                                          status_code=status)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/", response_class=HTMLResponse)
    def tasks(request: Request, closed: int | None = None, already: int = 0, sent: int | None = None,
              superseded: int | None = None) -> HTMLResponse:
        rows = [_row(console, task) for task in console.handoffs.waiting()]
        return page(request, "tasks.html", tasks=rows, closed=closed, already=already, sent=sent,
                    superseded=superseded)

    @app.get("/cases", response_class=HTMLResponse)
    def cases(request: Request) -> HTMLResponse:
        return page(request, "cases.html", cases=_case_rows(console), limit=CASE_LIST)

    @app.get("/trace/{case_id}", response_class=HTMLResponse)
    def trace(request: Request, case_id: str) -> Response:
        context = _trace_context(console, case_id) if CASE_ID.fullmatch(case_id) else None
        if context is None:
            return PlainTextResponse("No such case.", status_code=404)
        return page(request, "trace.html", **context)

    @app.get("/handoffs/{handoff_id}", response_class=HTMLResponse)
    def task(request: Request, handoff_id: int, written: int = 0, queued: int = 0) -> Response:
        found = console.handoffs.get(handoff_id)
        if found is None:
            return PlainTextResponse("No such task.", status_code=404)
        return page(request, "task.html", written=written, queued=queued, **_task_context(console, found))

    async def guarded_form(request: Request, max_bytes: int = MAX_FORM_BYTES) -> dict[str, str] | Response:
        """The posted form, once it is known to come from this console's own page; else the refusal."""
        if not _same_site(request, origins):  # checked before the body is even read
            return _refused()
        declared = request.headers.get("content-length", "")
        if not declared.isdigit() or int(declared) > max_bytes:
            return PlainTextResponse("The form is too large.", status_code=413)
        submitted = {key: value for key, value in (await request.form()).items() if isinstance(value, str)}
        if not hmac.compare_digest(submitted.get("secret", "").encode(), secret.encode()):
            return _refused()
        return submitted

    @app.post("/handoffs/{handoff_id}/resolve")
    async def resolve(request: Request, handoff_id: int) -> Response:
        submitted = await guarded_form(request)
        if isinstance(submitted, Response):
            return submitted
        return await asyncio.to_thread(close_task, request, handoff_id, submitted)

    @app.post("/handoffs/{handoff_id}/write")
    async def write(request: Request, handoff_id: int) -> Response:
        submitted = await guarded_form(request)
        if isinstance(submitted, Response):
            return submitted
        return await asyncio.to_thread(write_to_her, request, handoff_id, submitted)

    def write_to_her(request: Request, handoff_id: int, submitted: Mapping[str, str]) -> Response:
        found = console.handoffs.get(handoff_id)
        if found is None:
            return PlainTextResponse("No such task.", status_code=404)
        if not _same_task(found, submitted):  # the words leave the box: a second click would send them to him
            return page(request, "task.html", 409, **_task_context(
                console, found, [f"{CHANGED} Nothing was sent: check it again."]))
        maker, text = _maker_of(console, found), submitted.get("text", "").strip()
        chat = console.chat
        if chat is None or not chat.reaches(maker):  # a page from another mode: nothing reaches her now
            return page(request, "task.html", 409, **_task_context(console, found, ["Nothing was sent."]))
        problem = _message_problem(text)
        if problem:
            return page(request, "task.html", 400, **_task_context(console, found, [problem], draft=text))
        outcome = _Outcome()
        write_it = partial(_write, chat, console.handoffs, console.audit, found, maker, text, outcome)
        if not console.queue.submit(maker, write_it):
            return page(request, "task.html", 503, **_task_context(console, found, [BUSY], draft=text))
        if not outcome.done.wait(console.close_wait_seconds):
            return RedirectResponse(f"/handoffs/{handoff_id}?queued=1", status_code=303)
        if outcome.gone:
            return PlainTextResponse("No such task: it was deleted with her chat. Nothing was sent.", status_code=404)
        if outcome.error:
            problem = f"It could not be written ({outcome.error}). Nothing reached her: try again."
            return page(request, "task.html", 502, **_task_context(console, found, [problem], draft=text))
        return RedirectResponse(f"/handoffs/{handoff_id}?written=1", status_code=303)

    @app.get("/handoffs/{handoff_id}/shop", response_class=HTMLResponse)
    def shop(request: Request, handoff_id: int, saved: int = 0) -> Response:
        found = console.handoffs.get(handoff_id)
        maker = _maker_of(console, found) if found else ""
        if found is None or not maker:
            return PlainTextResponse("No such task, or no maker on it.", status_code=404)
        try:
            profile = console.shops.get(maker)
        except ServiceError as error:  # the form still opens, so a helper can type it again and save over it
            LOG.warning("saved shop profile unreadable", extra={"error": type(error).__name__})
            return page(request, "shop.html", **_shop_context(console, found, {}, [UNREADABLE_SHOP]))
        values = shop_answers(profile) if profile else {}
        return page(request, "shop.html", **_shop_context(console, found, values, saved=bool(saved)))

    @app.post("/handoffs/{handoff_id}/shop")
    async def save_shop(request: Request, handoff_id: int) -> Response:
        submitted = await guarded_form(request, SHOP_FORM_BYTES)
        if isinstance(submitted, Response):
            return submitted
        return await asyncio.to_thread(store_shop, request, handoff_id, submitted)

    def store_shop(request: Request, handoff_id: int, submitted: Mapping[str, str]) -> Response:
        found = console.handoffs.get(handoff_id)
        maker = _maker_of(console, found) if found else ""
        if found is None or not maker:
            return PlainTextResponse("No such task, or no maker on it.", status_code=404)
        if not _same_task(found, submitted):  # her shop is not shown again: a second click would save it as his
            return PlainTextResponse(f"{CHANGED} Her shop profile was not saved: open the task again from the list.",
                                     status_code=409)
        try:
            profile, problems = read_shop(submitted, console.clock(), _kept_provider_id(console, maker))
            saved = profile is not None and console.shops.save(maker, found.case_id, profile)
        except TemporaryError as error:  # saving now could give her shop a new ONDC id: save nothing
            LOG.warning("shop profile not saved", extra={"error": type(error).__name__})
            return page(request, "shop.html", 503, **_shop_context(console, found, submitted, [BUSY_SHOP]))
        if profile is None:
            return page(request, "shop.html", 400, **_shop_context(console, found, submitted, problems))
        if not saved:  # her case was deleted while this was being saved, so her profile stays deleted
            return page(request, "shop.html", 409, **_shop_context(console, found, submitted, [NO_CASE_SHOP]))
        LOG.info("shop profile saved", extra={"task": handoff_id})
        return RedirectResponse(f"/handoffs/{handoff_id}/shop?saved=1", status_code=303)

    def close_task(request: Request, handoff_id: int, submitted: Mapping[str, str]) -> Response:
        found = console.handoffs.get(handoff_id)
        if found is None:
            return PlainTextResponse("No such task.", status_code=404)
        if found.resolved_at:
            return RedirectResponse(f"/?closed={handoff_id}&already=1", status_code=303)
        if not _same_task(found, submitted) or submitted.get("detail") != _fingerprint(found.detail):
            return page(request, "task.html", 409, **_task_context(
                console, found, [f"{CHANGED} Check it again, then save."]))
        form = form_for(found.kind, found.detail)
        case = console.cases.find(found.case_id)
        facts, problems = read_form(form, submitted, india_date(console.clock()), current_answers(form, case))
        if problems:
            return page(request, "task.html", 400, **_task_context(console, found, problems, submitted))
        outcome = _Outcome()
        if case is None and form.fields:  # what the helper typed would be lost: keep the task open
            return page(request, "task.html", 409, **_task_context(
                console, found, ["Her case is no longer here, so there is nowhere to save this."], submitted))
        if case is None:  # a first message lost before she had a case: there is nothing to tell
            _apply(console, found, "", facts, outcome)
        elif not console.queue.submit(case.maker_id, partial(_apply, console, found, case.maker_id, facts, outcome)):
            return page(request, "task.html", 503, **_task_context(console, found, [BUSY], submitted))
        if not outcome.done.wait(console.close_wait_seconds):
            return RedirectResponse(f"/?sent={handoff_id}", status_code=303)
        if outcome.error and not outcome.closed:  # an error after the rows closed is logged, not shown as a failure
            problem = (f"Her case was updated, but the task could not be marked closed ({outcome.error}). Try again: "
                       "her case will not take the answer twice." if outcome.case_updated else
                       f"It could not be closed ({outcome.error}). Nothing was saved: try again.")
            return page(request, "task.html", 502, **_task_context(console, found, [problem], submitted))
        if outcome.changed:
            return page(request, "task.html", 409, **_task_context(
                console, console.handoffs.get(handoff_id) or found, [f"{CHANGED} Check it again, then save."]))
        if outcome.superseded:
            return RedirectResponse(f"/?superseded={handoff_id}", status_code=303)
        return RedirectResponse(f"/?closed={handoff_id}", status_code=303)

    return app


def _refused() -> Response:
    LOG.warning("console form refused: it did not come from the console's own page")
    return PlainTextResponse("This form did not come from the console. Reload the page and try again.",
                             status_code=403)


class ConsoleServer:
    """The console's own listener, 127.0.0.1 only, on a thread of its own. It starts and stops with the
    bot's server (server.Background); uvicorn handles no signals off the main thread."""

    def __init__(self, app: FastAPI, port: int) -> None:
        self._port = port
        self._server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=port, access_log=False, log_config=None,
                                                     server_header=False, lifespan="off",
                                                     timeout_graceful_shutdown=GRACEFUL_STOP_SECONDS))
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def address(self) -> tuple[str, int]:
        """Where it listens, once started: the port it was given, or the one picked for port 0."""
        for server in getattr(self._server, "servers", []):
            for listener in server.sockets:
                return listener.getsockname()[:2]
        return HOST, self._port

    def start(self) -> None:
        """Start listening, or raise: a bot without its console would leave every case at its first task."""
        self._thread = threading.Thread(target=self._serve, name="angatlo-console", daemon=True)
        self._thread.start()
        deadline = time.monotonic() + START_WAIT_SECONDS
        while not self._server.started and self._thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.05)
        if not self._server.started:
            self.stop()
            LOG.error("helper console did not start: is its port in use?", extra={"port": self._port})
            raise RuntimeError(f"the helper console could not start on {HOST}:{self._port}; is the port in use? "
                               "Set another ANGATLO_CONSOLE_PORT in .env")
        LOG.info("helper console is ready", extra={"address": "http://%s:%d" % self.address})

    def stop(self) -> None:
        self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=STOP_WAIT_SECONDS)

    def _serve(self) -> None:
        try:
            self._server.run()
        except SystemExit:  # uvicorn exits this way when it cannot listen; start() reports it
            return
        except Exception as error:  # the thread must not end with a traceback on the bot's screen
            LOG.error("helper console stopped", extra={"error": type(error).__name__})


def _apply(console: Console, task: Handoff, maker_id: str, facts: Mapping[str, str], outcome: _Outcome) -> None:
    """In her queue: tell her case, then close the task. Whatever happens, the waiting page hears of it.

    Her case tracks each kind of task once (agent/core.py) and matches an answer by kind. So:
    - the rows closed are the ones of this kind open before her case took the answer; a row it opens
      meanwhile, say a listing check that fails again, is a new task the helper must still see;
    - a task with a newer one of its kind waiting is out of date: it is closed without telling her case
      anything, so an answer from the old page can never settle the new task;
    - a task whose details changed since the helper's page (she gave another number) stays open: the answer was
      about the old ones (CodeRabbit on #16);
    - a task closed meanwhile (a second click) is left alone. A failure leaves it open, to try again; her
      case ignores an answer it already took, so trying again only closes it."""
    try:
        _close(console, task, maker_id, facts, outcome)
    except Exception as error:  # logged here with its kind; the page shows the error type
        outcome.error = type(error).__name__
        LOG.error("a helper task could not be closed", extra={"kind": task.kind, "error": outcome.error})
    finally:
        outcome.done.set()


def _close(console: Console, task: Handoff, maker_id: str, facts: Mapping[str, str], outcome: _Outcome) -> None:
    current = console.handoffs.get(task.id)
    if current is None or current.resolved_at or (current.case_id, current.kind) != (task.case_id, task.kind):
        return
    covered = console.handoffs.open_ids(task.case_id, task.kind)
    if any(row_id > task.id for row_id in covered):
        console.handoffs.close([row_id for row_id in covered if row_id <= task.id])
        outcome.superseded = True
        return
    if _fingerprint(current.detail) != _fingerprint(task.detail):
        outcome.changed = True
        return
    if maker_id:
        console.runtime.resolve_handoff(maker_id, task.kind, facts)
        outcome.case_updated = True
    if not console.handoffs.close(covered):
        return
    outcome.closed = True
    try:
        console.audit.record(task.case_id, "helper", f"closed:{task.kind}")
    except ServiceError as error:  # the task is closed; only its line in her timeline is missing
        LOG.warning("a closed helper task was not written to the timeline", extra={"kind": task.kind,
                                                                                  "error": type(error).__name__})


def _write(chat: WebChat, handoffs: SqliteHandoffs, audit: SqliteAudit, task: Handoff, maker_id: str, text: str,
           outcome: _Outcome) -> None:
    """In her queue, so the helper's words land after whatever the bot is still sending her. Her task is looked up
    again there: a delete ahead of the words in her queue (hers, or the idle clean-up's) took her task and her chat,
    and writing would start her chat again (CodeRabbit on #9). It must still be her task, with the same case and
    kind, as in _close: SQLite can give a deleted task's number to the next task opened, another maker's."""
    try:
        current = handoffs.get(task.id)
        if current is None or (current.case_id, current.kind) != (task.case_id, task.kind):
            outcome.gone = True
            return
        chat.send_from_helper(maker_id, text)
    except Exception as error:  # nothing was written; the page shows the error type
        outcome.error = type(error).__name__
        LOG.error("a helper's message could not be written", extra={"error": outcome.error})
    else:
        try:
            audit.record(task.case_id, "helper", "wrote to her")
        except ServiceError as error:  # her chat has the words; only the step in her timeline is missing
            LOG.warning("a helper's message was not written to the timeline", extra={"error": type(error).__name__})
    finally:
        outcome.done.set()


def _message_problem(text: str) -> str:
    """What is wrong with a helper's message to her, or "" when nothing is."""
    if not text:
        return EMPTY_MESSAGE
    return LONG_MESSAGE if len(text) > MAX_WRITE_CHARACTERS else ""


def _same_site(request: Request, origins: set[str]) -> bool:
    """Whether a form came from this console's own page, by what the browser says about it.

    Sec-Fetch-Site is set by the browser alone, so when it is sent it decides, and Origin must then name
    this console or be hidden: a browser hides it under some referrer policies, which made the console
    refuse its own form in the live test of 1 Dec. An older browser without Sec-Fetch-Site is judged by
    Origin alone, so a hidden one is refused there."""
    origin = request.headers.get("origin")
    fetch = request.headers.get("sec-fetch-site")
    if fetch is None:
        return origin is None or origin in origins
    return fetch in SAME_SITE_FETCHES and (origin is None or origin == HIDDEN_ORIGIN or origin in origins)


def _health(console: Console) -> dict[str, str]:
    """The top bar. In web mode it also shows how full the web chat's files are: uploads stop at the top. While
    deleted rows wait to be erased from the database files, it says since when (TEAM-SETUP section 10)."""
    try:
        health = {"spent": f"₹{console.guard.spent_today() / 100:.2f}", "cap": f"₹{console.daily_rupees}",
                  "waiting": str(console.intake.count()),
                  "timers": str(console.timers.count_due(reaches=partial(_reachable, console)))}
        if console.chat is not None:
            health["files"] = f"{console.chat.stored_bytes() / MB:.1f} MB of {console.chat.max_bytes / GB:g} GB"
        unerased = console.cases.unerased_since()
        if unerased is not None:
            health["unerased"] = india_clock(unerased)
        return health
    except ServiceError as error:
        LOG.warning("console health could not be read", extra={"error": type(error).__name__})
        return dict.fromkeys((*HEALTH, "files") if console.chat is not None else HEALTH, "?")


def _row(console: Console, task: Handoff) -> dict[str, str]:
    case = console.cases.find(task.case_id)
    maker = case.maker_id if case else task.detail.get("maker_id", "")
    reach = " (nothing reaches her now)" if _out_of_reach(console, maker) else ""
    return {"id": str(task.id), "topic": _heading(task.kind), "maker": _masked(maker) + reach,
            "stage": case.stage.value if case else "no case yet", "opened": _local(task.opened_at)}


def _reachable(console: Console, maker_id: str) -> bool:
    """Whether the channel in use can write to her: the web chat in web mode, WhatsApp otherwise, which
    reaches every maker but a web one (ports.WEB_MAKER)."""
    if console.chat is not None:
        return console.chat.reaches(maker_id)
    return not maker_id.startswith(WEB_MAKER)


def _out_of_reach(console: Console, maker_id: str) -> str:
    """Why nothing reaches her in this mode, or "" when the channel in use reaches her (or she is unknown)."""
    if not maker_id or _reachable(console, maker_id):
        return ""
    return OFF_CHANNEL["web" if maker_id.startswith(WEB_MAKER) else "whatsapp"]


def _contact(maker_id: str) -> str:
    """Where she chats: her WhatsApp number, for a helper to call her, or the web chat, where her id is a
    hash of no use to a helper."""
    if not maker_id:
        return "unknown"
    return _masked(maker_id) if maker_id.startswith(WEB_MAKER) else f"WhatsApp, {maker_id}"


def _chat_lines(console: Console, maker_id: str) -> list[dict[str, str]]:
    """Her web chat's last lines, oldest first, in words: her task's page shows none of her files."""
    if console.chat is None or not console.chat.reaches(maker_id):
        return []
    return [{"at": _local(line.written_at), "who": WHO.get(line.side, line.side), "what": _said(line)}
            for line in console.chat.last_lines(maker_id, CHAT_LINES)]


def _said(line: Line) -> str:
    if line.kind == TAP:
        return f"tapped “{line.text}”"
    if line.kind == BUTTONS:
        return f"{line.text} [{' | '.join(button.title for button in line.buttons)}]"
    if line.kind == FILE:
        return f"[{_file_word(line)}] {line.text}".strip()
    return line.text


def _file_word(line: Line) -> str:
    if line.mime_type.startswith("image/"):
        return "photo" if line.side == HER else "picture"
    if line.mime_type.startswith("audio/"):
        return "voice note"
    return "PDF" if line.mime_type == "application/pdf" else "file"


def _kept_provider_id(console: Console, maker: str) -> str | None:
    """The id ONDC knows her shop by, from her saved profile; None when she has none, or it is damaged past
    reading. A busy database is not a damaged profile: that error goes up, so her id is never replaced."""
    try:
        saved = console.shops.get(maker)
    except PermanentError:
        return None
    return saved.shop.provider_id if saved else None


def _same_task(task: Handoff, submitted: Mapping[str, str]) -> bool:
    """Whether a form was opened for this task: the case and kind on the page, not just the number in the link,
    as SQLite can give a deleted task's number to the next task opened, another maker's (CodeRabbit on #9)."""
    return (submitted.get("case"), submitted.get("kind")) == (task.case_id, task.kind)


def _fingerprint(detail: Mapping[str, str]) -> str:
    """A short mark of the details a task's page showed. Her task keeps its number when its details change (a new
    FSSAI number to check), so a form for the old details is refused, not saved against the new ones."""
    shown = json.dumps(dict(detail), ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(shown).hexdigest()[:16]


def _maker_of(console: Console, task: Handoff) -> str:
    case = console.cases.find(task.case_id)
    return case.maker_id if case else task.detail.get("maker_id", "")


def _shop_context(console: Console, task: Handoff, values: Mapping[str, str], problems: list[str] | tuple[str, ...] = (),
                  saved: bool = False) -> dict[str, Any]:
    return {"task": task, "fields": SHOP_FIELDS, "values": dict(values), "problems": problems, "saved": saved,
            "check": _listing_check(console, task)}


def _listing_check(console: Console, task: Handoff) -> str:
    """Her listing through the bot's own check, as it stands now: what a helper's save has changed."""
    case = console.cases.find(task.case_id)
    if case is None:
        return "She has no case yet, so there is no listing to check."
    try:
        found = console.checker.check(case.maker_id, listing_facts(case))
    except ServiceError as error:
        LOG.warning("console listing check failed", extra={"error": type(error).__name__})
        return "Her listing could not be checked just now."
    if not found:
        return "Her listing passes the check."
    words = ["her shop profile" if name == NO_PROFILE else name.replace("_", " ") for name in found]
    return f"Her listing check still finds: {', '.join(dict.fromkeys(words))}."


def _task_context(console: Console, task: Handoff, problems: list[str] | tuple[str, ...] = (),
                  submitted: Mapping[str, str] | None = None, draft: str = "") -> dict[str, Any]:
    """Her task's page. `draft` is a message to her that was not sent, kept in its box."""
    case = console.cases.find(task.case_id)
    maker = case.maker_id if case else task.detail.get("maker_id", "")
    form = form_for(task.kind, task.detail, web=maker.startswith(WEB_MAKER))
    return {
        "task": task, "topic": _heading(task.kind), "form": form, "problems": problems,
        "fingerprint": _fingerprint(task.detail),
        "submitted": dict(submitted) if submitted is not None else current_answers(form, case),
        "maker": maker, "contact": _contact(maker), "out_of_reach": _out_of_reach(console, maker),
        "can_write": console.chat is not None and console.chat.reaches(maker), "draft": draft,
        "write_limit": MAX_WRITE_CHARACTERS, "chat_lines": _chat_lines(console, maker),
        "stage": case.stage.value if case else "no case yet", "language": (case.language if case else "") or "English",
        "detail": [(name, value) for name, value in task.detail.items() if name != "maker_id"],
        "facts": [(name, fact.value, fact.source.value) for name, fact in case.facts.items()] if case else [],
        "timeline": [(_local(at), kind, name) for at, kind, name in console.audit.timeline(task.case_id)],
        "closed_at": _local(task.resolved_at) if task.resolved_at else "",
    }


def _case_rows(console: Console) -> list[dict[str, str]]:
    """The latest cases, newest first, each with what it cost at most."""
    return [{"id": case.case_id, "maker": _who(case.maker_id), "stage": case.stage.value,
             "language": case.language or "English",
             "cost": f"₹{priced(console.meter.for_case(case.case_id), console.read_jobs)}"}
            for case in console.cases.recent(CASE_LIST)]


def _trace_context(console: Console, case_id: str) -> dict[str, Any] | None:
    """Her case's page: every step, what it used and cost at most, and how long her label and her listing
    took. None when nothing is kept under this id. A deleted case keeps only what it used, by its id."""
    case = console.cases.find(case_id)
    steps = console.audit.steps(case_id)
    usage = console.meter.for_case(case_id)
    if case is None and not steps and not usage:
        return None
    shown = steps[-TRACE_STEPS:]
    return {
        "case_id": case_id, "deleted": case is None, "who": _who(case.maker_id) if case else "",
        "stage": case.stage.value if case else "", "language": (case.language if case else "") or "English",
        "first_at": _local(steps[0][0]) if steps else "",
        "milestones": [(words, took(steps, message)) for message, words in MILESTONES],
        "usage": [_usage_row(key, quantity, console.read_jobs) for key, quantity in sorted(usage.items())],
        "total": f"₹{priced(usage, console.read_jobs)}",
        "batches": [_batch_row(kept) for kept in console.batches.for_case(case_id)],
        "steps": [(_local(at), kind, name) for at, kind, name in shown], "hidden": len(steps) - len(shown),
    }


def _batch_row(kept: KeptBatch) -> tuple[str, ...]:
    """A batch's line: its number, packing date and shelf life, until when she may sell it herself (its use-by
    date) and until when online orders of it must reach buyers (channels.py), and when she approved its label."""
    try:
        dates = freshness(date.fromisoformat(kept.packed_on), kept.shelf_life_days)
        use_by, online_by = day_month_year(dates.use_by), day_month_year(dates.online_by)
    except ValueError:
        use_by = online_by = "no date: check her shelf life"
    return (kept.batch, day_month_year(date.fromisoformat(kept.packed_on)), f"{kept.shelf_life_days} days",
            use_by, online_by, _local(kept.approved_at))


def _usage_row(key: tuple[str, str], quantity: float, read_jobs: int) -> tuple[str, str, str]:
    """A service's line: what it is, how much her case used, and its cost at most."""
    price = price_of(key, quantity, read_jobs)
    service, unit = key
    return (USAGE_LABELS.get(key, f"{service} ({unit})"), quantity_words(quantity),
            f"₹{price}" if price is not None else "no price here yet")


def _heading(kind: str) -> str:
    """The task's topic with a capital first letter only, so "FSSAI" stays as it is."""
    words = topic(kind)
    return words[:1].upper() + words[1:]


def _who(maker_id: str) -> str:
    """Her channel and the end of her id: enough to tell makers apart on the list of cases and a case's own
    page, which the team may show to judges, so never her number."""
    return _masked(maker_id) if maker_id.startswith(WEB_MAKER) else f"WhatsApp {_masked(maker_id)}"


def _masked(maker_id: str) -> str:
    """Enough of her id to tell makers apart: its last four characters, and "Web chat" for a web maker."""
    tail = f"…{maker_id[-4:]}" if len(maker_id) > 4 else "…"
    return f"Web chat {tail}" if maker_id.startswith(WEB_MAKER) else tail


def _local(stamp: str) -> str:
    """A stored UTC time as India's clock shows it, such as "1 Dec, 01:05"."""
    try:
        return india_clock(datetime.fromisoformat(stamp))
    except ValueError:
        return stamp

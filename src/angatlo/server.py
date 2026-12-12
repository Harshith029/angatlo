"""The web server: makers' messages in, the runtime's work on background workers.

Only the current channel's routes and /health exist, and there are no API docs, because the tunnel exposes
this server to the internet. /webhook exists in WhatsApp mode only (settings.channel): in web mode Meta's
keys are not set, and a webhook with no app secret would take forged messages. In web mode the chat's page
and routes are served instead (webchat.py, with its own rules for a public link).

Every message, whichever way it came, passes the same steps (admit): a repeat is skipped, then the per-maker
rate limit, the journal and her queue, as the webhook's rules below say. The webhook answers Meta at once:
- a missing or malformed signature header is refused before any of the body is read;
- the raw body (at most 1 MB) must carry Meta's HMAC signature;
- only messages addressed to our own business number are taken;
- each message passes a per-maker rate limit, then joins that maker's queue (intake.KeyedWorker):
  her messages run one at a time in the order they came, other makers' alongside;
- when too much is waiting, the webhook answers 503 and Meta delivers the batch again later. The
  message that found no room is not counted against her limit, and the ones already taken are
  skipped when the batch comes again, so they are neither run nor counted twice;
- with a journal (the SQLite intake), each message is stored before Meta gets its 200 and cleared
  once handled, so a crash in between does not lose it: the next start runs it first, before the
  background work (the timers) starts. A message that cannot be stored gets a 503, so Meta delivers
  it again;
- a message that fails for a passing reason (a service briefly down) runs again, twice at most; if
  it still fails, or fails for any other reason, she is asked to send it again, so it is never lost
  unseen. Until the outbox lands, a message that failed after a reply went out may repeat that reply.

Run uvicorn with --no-access-log: Meta's handshake puts the verify token in the query string.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from functools import partial
from typing import Protocol

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse, Response

from angatlo.adapters.whatsapp import failed_deliveries, parse_webhook, valid_signature, verify_subscription
from angatlo.intake import (
    Admission,
    Admit,
    KeyedWorker,
    OneAtATime,
    RateLimit,
    RecentIds,
    SlowBody,
    Worker,
    read_capped,
)
from angatlo.runtime.ports import Inbound, ServiceError, TemporaryError
from angatlo.settings import Settings
from angatlo.webchat import WebChatSetup, add_web_chat

LOG = logging.getLogger(__name__)
MAX_WEBHOOK_BYTES = 1_000_000  # Meta's webhook calls are a few kilobytes
WEBHOOK_SECONDS = 20.0  # for one of them to come in whole: generous for a few kilobytes
RETRY_PAUSES = (2.0, 8.0)  # seconds before each further run of a message that failed for a passing reason
RERUNS_AT_ONCE = 1  # messages that may wait to run again at one time: each holds a worker while it waits
_SIGNATURE_HEADER = re.compile(r"sha256=[0-9a-f]{64}")


class MessageHandler(Protocol):
    def handle(self, inbound: Inbound) -> None: ...

    def give_up(self, inbound: Inbound) -> None: ...


class Journal(Protocol):
    """Where each message is kept from the webhook's "ok" until it has been handled (runtime/sqlite_store.SqliteIntake)."""

    def add(self, inbound: Inbound) -> bool: ...  # False when it is kept already (an earlier run kept it)

    def replace(self, inbound: Inbound) -> None: ...  # kept as the delivery just queued brought it, in its place

    def done(self, message_id: str) -> None: ...

    def unfinished(self) -> list[Inbound]: ...  # what the last run left; only called at startup


class Background(Protocol):
    """Work that runs beside the webhook, such as the timer scheduler."""

    def start(self) -> None: ...

    def stop(self) -> None: ...


class _Forgetful:
    """No journal: messages live only in memory (the tests, and the server before the SQLite store)."""

    def add(self, inbound: Inbound) -> bool:
        return True

    def replace(self, inbound: Inbound) -> None:
        return None

    def done(self, message_id: str) -> None:
        return None

    def unfinished(self) -> list[Inbound]:
        return []


def create_app(settings: Settings, runtime: MessageHandler, worker: Worker | None = None,
               limiter: RateLimit | None = None, sleep: Callable[[float], None] = time.sleep,
               journal: Journal | None = None, background: Sequence[Background] = (),
               reaches: Callable[[str], bool] = lambda maker_id: True, web: WebChatSetup | None = None) -> FastAPI:
    """The server for the channel in settings. `reaches` is that channel's Messenger.reaches: at the start,
    messages the last run left from makers it cannot reach stay kept for their own channel. `web` serves the
    chat's page and routes, in web mode only."""
    if web is not None and settings.channel != "web":
        raise ValueError("the web chat runs in web mode only (ANGATLO_CHANNEL=web)")
    own_worker = KeyedWorker() if worker is None else None
    queue: Worker = own_worker if own_worker is not None else worker  # type: ignore[assignment]
    per_maker = limiter if limiter is not None else RateLimit()
    keep: Journal = journal if journal is not None else _Forgetful()
    taken = RecentIds()
    turns = OneAtATime()  # the deliveries of one message go through admit one at a time
    reruns = threading.BoundedSemaphore(RERUNS_AT_ONCE)  # the messages waiting to run again (run_with_reruns)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        resume()
        started: list[Background] = []
        try:
            for job in background:
                job.start()
                started.append(job)
        except BaseException:  # a job that could not start: stop the ones that did, so none outlives the server
            for job in reversed(started):
                await asyncio.to_thread(job.stop)
            raise
        yield
        for job in reversed(started):
            await asyncio.to_thread(job.stop)
        if own_worker is not None:
            await asyncio.to_thread(own_worker.close)  # finish the queued messages before exiting

    app = FastAPI(title="Angatlo", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    def resume() -> None:
        """Queue again the messages the last run took but did not finish, before anything new. Any that
        find no room stay kept: they run if they are sent again, or else at the next start. Those from
        makers this channel cannot reach (WhatsApp's, while the web chat runs) stay kept too, and run
        once their channel is back: no reply could reach them now."""
        unfinished = keep.unfinished()
        left = [inbound for inbound in unfinished if reaches(inbound.maker_id)]
        if len(left) < len(unfinished):
            LOG.info("unfinished messages kept for the other channel", extra={"count": len(unfinished) - len(left)})
        for inbound in left:
            if not queue.submit(inbound.maker_id, partial(handle_safely, inbound)):
                LOG.warning("unfinished messages wait: too much work is waiting")
                break
            taken.add(inbound.message_id)
        if left:
            LOG.info("unfinished messages queued again", extra={"count": len(left)})

    def handle_safely(inbound: Inbound) -> None:
        try:
            run_or_give_up(inbound)
        finally:
            forget(inbound.message_id)

    def forget(message_id: str) -> None:
        try:
            keep.done(message_id)
        except Exception as error:  # it stays kept, so it runs at the next start
            LOG.error("a message could not be cleared from the journal", extra={"error": type(error).__name__})

    def renew(inbound: Inbound) -> None:
        """A message kept before, kept from now on as the delivery just queued brought it, in its place: a web chat
        photo sent again after its first try was taken back is a new file, and a restart runs her messages in the
        order she sent them. Only once it is queued, so a delivery that is refused never changes what is kept."""
        try:
            keep.replace(inbound)
        except Exception as error:  # it stays kept as the earlier delivery brought it
            LOG.error("a kept message could not be renewed in the journal", extra={"error": type(error).__name__})

    def run_or_give_up(inbound: Inbound) -> None:
        """Run her message, again after a passing failure, and tell her if it cannot be done."""
        failure = run_with_reruns(inbound)
        if failure is None:
            return
        LOG.error("background message failed", extra={"error": type(failure).__name__})
        try:
            runtime.give_up(inbound)
        except Exception as error:  # even telling her failed: the log above is all that is left
            LOG.error("could not ask her to send it again", extra={"error": type(error).__name__})

    def run_with_reruns(inbound: Inbound) -> Exception | None:
        """Her message run, and run again after each of RETRY_PAUSES while it fails for a passing reason: None once
        it ran, else its last failure. The runtime lets go of its inbox claim on any failure, or keeps in mind one it
        could not let go, so a message can run again. Only a TemporaryError is worth it: any other failure would happen
        the same way again.

        A message waiting to run again holds its worker, so only RERUNS_AT_ONCE wait at a time. While one does,
        another is given up at once, and she is asked to send it again. So a long Sarvam outage cannot hold every
        worker: other makers' messages, timers and helpers still run (CodeRabbit on #9)."""
        waiting = False
        try:
            for pause in RETRY_PAUSES:
                failure = run_once(inbound)
                if not isinstance(failure, TemporaryError):
                    return failure
                waiting = waiting or reruns.acquire(blocking=False)
                if not waiting:
                    LOG.warning("background message not run again: another is waiting to run again",
                                extra={"error": type(failure).__name__})
                    return failure
                LOG.warning("background message will run again", extra={"error": type(failure).__name__})
                sleep(pause)
            return run_once(inbound)
        finally:
            if waiting:
                reruns.release()

    def run_once(inbound: Inbound) -> Exception | None:
        try:
            runtime.handle(inbound)
        except Exception as error:  # the runtime logged the details and lets the message run again
            return error
        return None

    async def admit(inbound: Inbound) -> Admission:
        """One message through the intake's steps, the same for every channel. The deliveries of one message take
        turns, so the second sees what the first did: queued (a repeat), or refused (it is tried again)."""
        async with turns.turn(inbound.message_id):
            return await admit_now(inbound)

    async def admit_now(inbound: Inbound) -> Admission:
        """The intake's steps for one delivery, while no other delivery of its message is being admitted."""
        if taken.seen(inbound.message_id):
            return Admission.REPEAT  # sent again after a 503 or a dropped connection: queued or done already
        if not per_maker.allow(inbound.maker_id):
            LOG.warning("message dropped: its sender is over the rate limit", extra={"kind": inbound.kind.value})
            return Admission.LIMITED
        try:  # in a thread: the write waits for the disk, and the server must keep answering meanwhile
            written = await asyncio.to_thread(keep.add, inbound)
        except ServiceError as error:
            per_maker.refund(inbound.maker_id)
            LOG.error("message deferred: it could not be stored", extra={"error": type(error).__name__})
            return Admission.BUSY
        # Kept or not, it is not known to be queued in this run (`taken` would have said so), so queue it now. Kept
        # already (not `written`): by an earlier run whose work found no room at the start, or so long ago that
        # `taken` has forgotten it. A second run of it does nothing (the runtime's inbox claims each message once).
        if not queue.submit(inbound.maker_id, partial(handle_safely, inbound)):
            if written:  # not taken after all: it is sent again. One kept before may hold queued work: it stays
                await asyncio.to_thread(forget, inbound.message_id)
            per_maker.refund(inbound.maker_id)  # it was not taken, so it must not count against her
            LOG.warning("message deferred: too much work is waiting")
            return Admission.BUSY
        taken.add(inbound.message_id)
        if not written:  # kept as an earlier delivery brought it: from now on, as this one, the one queued
            await asyncio.to_thread(renew, inbound)
        return Admission.TAKEN

    if settings.channel == "whatsapp":
        _add_webhook(app, settings, admit)
    elif web is not None:
        add_web_chat(app, web, admit)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


def _add_webhook(app: FastAPI, settings: Settings, admit: Admit) -> None:
    """Meta's handshake and Meta's webhook, for WhatsApp mode."""

    @app.get("/webhook")
    def verify(request: Request) -> Response:
        challenge = verify_subscription(request.query_params, settings.verify_token)
        if challenge is None:
            return PlainTextResponse("forbidden", status_code=403)
        return PlainTextResponse(challenge)

    @app.post("/webhook")
    async def receive(request: Request) -> Response:
        signature = request.headers.get("x-hub-signature-256", "")
        if not _SIGNATURE_HEADER.fullmatch(signature):
            return _bad_signature()
        try:
            body = await read_capped(request, MAX_WEBHOOK_BYTES, WEBHOOK_SECONDS)
        except SlowBody:
            return PlainTextResponse("too slow", status_code=408)
        if body is None:
            return PlainTextResponse("too large", status_code=413)
        if not valid_signature(body, signature, settings.app_secret):
            return _bad_signature()
        try:
            payload = json.loads(body)
        except (ValueError, RecursionError):
            return PlainTextResponse("bad json", status_code=400)
        for failure in failed_deliveries(payload, settings.phone_number_id):
            LOG.warning("WhatsApp could not deliver a reply",
                        extra={"code": failure.code, "title": failure.title, "details": failure.details})
        for inbound in parse_webhook(payload, settings.phone_number_id):
            if await admit(inbound) is Admission.BUSY:
                return PlainTextResponse("busy", status_code=503)  # Meta delivers the batch again later
        return PlainTextResponse("ok")


def _bad_signature() -> Response:
    LOG.warning("webhook refused: bad or missing signature")
    return PlainTextResponse("bad signature", status_code=401)

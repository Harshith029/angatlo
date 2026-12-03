"""The web server: WhatsApp's webhook in, the runtime's work on background workers.

Only /webhook and /health exist, and there are no API docs, because the tunnel exposes this server
to the internet. The webhook answers Meta at once:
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
import time
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from functools import partial
from typing import Protocol

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse, Response

from angatlo.adapters.whatsapp import failed_deliveries, parse_webhook, valid_signature, verify_subscription
from angatlo.intake import KeyedWorker, RateLimit, RecentIds, Worker
from angatlo.runtime.ports import Inbound, ServiceError, TemporaryError
from angatlo.settings import Settings

LOG = logging.getLogger(__name__)
MAX_WEBHOOK_BYTES = 1_000_000  # Meta's webhook calls are a few kilobytes
RETRY_PAUSES = (2.0, 8.0)  # seconds before each further run of a message that failed for a passing reason
_SIGNATURE_HEADER = re.compile(r"sha256=[0-9a-f]{64}")


class MessageHandler(Protocol):
    def handle(self, inbound: Inbound) -> None: ...

    def give_up(self, inbound: Inbound) -> None: ...


class Journal(Protocol):
    """Where each message is kept from the webhook's "ok" until it has been handled (runtime/sqlite_store.SqliteIntake)."""

    def add(self, inbound: Inbound) -> bool: ...  # False when it is kept already (an earlier run kept it)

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

    def done(self, message_id: str) -> None:
        return None

    def unfinished(self) -> list[Inbound]:
        return []


def create_app(settings: Settings, runtime: MessageHandler, worker: Worker | None = None,
               limiter: RateLimit | None = None, sleep: Callable[[float], None] = time.sleep,
               journal: Journal | None = None, background: Sequence[Background] = ()) -> FastAPI:
    own_worker = KeyedWorker() if worker is None else None
    queue: Worker = own_worker if own_worker is not None else worker  # type: ignore[assignment]
    admit = limiter if limiter is not None else RateLimit()
    keep: Journal = journal if journal is not None else _Forgetful()
    taken = RecentIds()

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
        find no room stay kept: they run if Meta delivers them again, or else at the next start."""
        left = keep.unfinished()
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

    def run_or_give_up(inbound: Inbound) -> None:
        """Run her message, again after a passing failure, and tell her if it cannot be done.

        The runtime releases its inbox claim on any failure, so a message can run again. Only a
        TemporaryError is worth it: any other failure would happen the same way again."""
        failure: Exception | None = None
        for pause in (*RETRY_PAUSES, None):
            try:
                runtime.handle(inbound)
                return
            except TemporaryError as error:
                failure = error
                if pause is None:
                    break
                LOG.warning("background message will run again", extra={"error": type(error).__name__})
                sleep(pause)
            except Exception as error:  # the runtime logged the details and released the message
                failure = error
                break
        LOG.error("background message failed", extra={"error": type(failure).__name__})
        try:
            runtime.give_up(inbound)
        except Exception as error:  # even telling her failed: the log above is all that is left
            LOG.error("could not ask her to send it again", extra={"error": type(error).__name__})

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
        body = await _read_capped(request, MAX_WEBHOOK_BYTES)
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
            if taken.seen(inbound.message_id):
                continue  # Meta delivered this batch again after a 503; this one is already queued or done
            if not admit.allow(inbound.maker_id):
                LOG.warning("message dropped: its sender is over the rate limit", extra={"kind": inbound.kind.value})
                continue
            try:  # in a thread: the write waits for the disk, and the server must keep answering meanwhile
                await asyncio.to_thread(keep.add, inbound)  # False only for a message an earlier run kept
            except ServiceError as error:
                admit.refund(inbound.maker_id)
                LOG.error("webhook deferred: the message could not be stored", extra={"error": type(error).__name__})
                return PlainTextResponse("busy", status_code=503)
            # Kept or not, it is not queued in this run (`taken` would have said so), so queue it now.
            if not queue.submit(inbound.maker_id, partial(handle_safely, inbound)):
                await asyncio.to_thread(forget, inbound.message_id)  # not taken after all: Meta delivers it again
                admit.refund(inbound.maker_id)  # it was not taken, so it must not count against her
                LOG.warning("webhook deferred: too much work is waiting")
                return PlainTextResponse("busy", status_code=503)  # Meta delivers the batch again later
            taken.add(inbound.message_id)
        return PlainTextResponse("ok")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


def _bad_signature() -> Response:
    LOG.warning("webhook refused: bad or missing signature")
    return PlainTextResponse("bad signature", status_code=401)


async def _read_capped(request: Request, limit: int) -> bytes | None:
    """The raw body, or None as soon as it is known to pass `limit` bytes."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        return None
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            return None
        chunks.append(chunk)
    return b"".join(chunks)

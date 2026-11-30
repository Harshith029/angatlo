"""The web server: WhatsApp's webhook in, the runtime's work on background workers.

Only /webhook and /health exist, and there are no API docs, because the tunnel exposes this server
to the internet. The webhook answers Meta at once:
- a missing or malformed signature header is refused before any of the body is read;
- the raw body (at most 1 MB) must carry Meta's HMAC signature;
- each message passes a per-maker rate limit, then joins that maker's queue (intake.KeyedWorker):
  her messages run one at a time in the order they came, other makers' alongside;
- when too much is waiting, the webhook answers 503 and Meta delivers the batch again later (the
  runtime's inbox drops any message of that batch that was already handled).

Run uvicorn with --no-access-log: Meta's handshake puts the verify token in the query string.

Known gap until the SQLite inbox lands: queued messages live in memory, so a crash or restart
after Meta's 200 and before a worker runs them loses them.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from functools import partial
from typing import Protocol

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse, Response

from angatlo.adapters.whatsapp import parse_webhook, valid_signature, verify_subscription
from angatlo.intake import KeyedWorker, RateLimit
from angatlo.runtime.ports import Inbound
from angatlo.settings import Settings

LOG = logging.getLogger(__name__)
MAX_WEBHOOK_BYTES = 1_000_000  # Meta's webhook calls are a few kilobytes
_SIGNATURE_HEADER = re.compile(r"sha256=[0-9a-f]{64}")


class MessageHandler(Protocol):
    def handle(self, inbound: Inbound) -> None: ...


class Worker(Protocol):
    def submit(self, key: str, task: Callable[[], None]) -> bool: ...


def create_app(settings: Settings, runtime: MessageHandler, worker: Worker | None = None,
               limiter: RateLimit | None = None) -> FastAPI:
    own_worker = KeyedWorker() if worker is None else None
    queue: Worker = own_worker if own_worker is not None else worker  # type: ignore[assignment]
    admit = limiter if limiter is not None else RateLimit()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        if own_worker is not None:
            await asyncio.to_thread(own_worker.close)  # finish the queued messages before exiting

    app = FastAPI(title="Angatlo", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    def handle_safely(inbound: Inbound) -> None:
        try:
            runtime.handle(inbound)
        except Exception as error:  # the runtime logged the details and released the message
            LOG.error("background message failed", extra={"error": type(error).__name__})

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
        for inbound in parse_webhook(payload):
            if not admit.allow(inbound.maker_id):
                LOG.warning("message dropped: its sender is over the rate limit", extra={"kind": inbound.kind.value})
                continue
            if not queue.submit(inbound.maker_id, partial(handle_safely, inbound)):
                LOG.warning("webhook deferred: too much work is waiting")
                return PlainTextResponse("busy", status_code=503)  # Meta delivers the batch again later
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

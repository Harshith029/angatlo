"""Calling outside HTTP services the same way in every adapter.

Every call has a timeout. Temporary failures are retried with jittered exponential backoff,
honouring Retry-After: a timeout, a dropped connection, HTTP 408, 425, 429 or 5xx, and any error
code the adapter names as transient (Meta reports some outages as HTTP 400). Anything else fails
at once. A billed call (Sarvam's speech, voice and translation, which charge for each request they work on
and take no idempotency key) is sent again only when the service surely did no work: it was never reached,
or it answered HTTP 408, 425, 429 or 503. Sarvam's docs tell clients to retry a 429 or a 503, but do not say
whether those are billed: this takes it that they are not (read 6 Dec 2026). After a timeout or a 500 it may
have worked, and charged, so the failure goes up instead, to the caller's own retry, which the spend guard
counts again. So the rule holds within one call, not across calls: the server runs her message up to three
times (server.RETRY_PAUSES), so Sarvam may bill a voice note once a run, and the guard charges each run first
(docs/adr/0004, decision 9).
Callers see only the port errors, TemporaryError and PermanentError. Their messages carry
the HTTP status and the service's own error code, never a request or response body, because those
can hold what a maker said. A service's own words that are shown or logged go through one_line first.
"""
from __future__ import annotations

import math
import random
import re
import time
from collections.abc import Callable, Mapping
from typing import Any

import httpx

from angatlo.runtime.ports import PermanentError, TemporaryError

DEFAULT_TIMEOUT = httpx.Timeout(30.0, connect=5.0)
MAX_ATTEMPTS = 3
BASE_WAIT_SECONDS = 1.0
MAX_WAIT_SECONDS = 8.0
RETRYABLE_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})
UNWORKED_STATUS = frozenset({408, 425, 429, 503})  # turned away before any work, so safe to send again when billed
_SAFE_ERROR_CODE = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_UNSAFE_TO_COPY = frozenset({"content-encoding", "content-length", "transfer-encoding"})  # body already decoded

Sleep = Callable[[float], None]


def call(http: httpx.Client, method: str, url: str, *, service: str, sleep: Sleep = time.sleep,
         attempts: int = MAX_ATTEMPTS, transient_codes: frozenset[str] = frozenset(),
         max_bytes: int | None = None, billed: bool = False, **request: Any) -> httpx.Response:
    """Send a request, retrying temporary failures; return the 2xx response or raise a port error.

    `request` goes to httpx as is (json=, data=, files=, headers=, timeout=), and every attempt is
    built afresh. With `max_bytes`, the reply is streamed and refused as soon as it grows past it.
    With `billed`, a failure is retried only if the service surely did no work (the module's notes).
    """
    request = {"timeout": DEFAULT_TIMEOUT, **request}
    attempt = 1
    while True:
        outcome = _try_once(http, method, url, request, service=service, transient_codes=transient_codes,
                            max_bytes=max_bytes)
        if isinstance(outcome, httpx.Response):
            return outcome
        failure, server_wait, unworked = outcome
        if attempt >= attempts or (billed and not unworked):
            raise failure
        sleep(backoff(attempt) if server_wait is None else server_wait)
        attempt += 1


def backoff(attempt: int) -> float:
    """Full jitter: a random wait of up to 1 s, 2 s, 4 s... for attempts 1, 2, 3..., capped at 8 s."""
    return random.uniform(0, min(MAX_WAIT_SECONDS, BASE_WAIT_SECONDS * 2 ** (attempt - 1)))


def retry_after(response: httpx.Response) -> float | None:
    """The server's Retry-After in seconds, capped at 8 s; None when it gives no usable number."""
    try:
        seconds = float(response.headers.get("retry-after", ""))
    except ValueError:
        return None
    if not math.isfinite(seconds) or seconds < 0:
        return None
    return min(seconds, MAX_WAIT_SECONDS)


def json_body(response: httpx.Response, service: str) -> dict[str, Any]:
    """The reply as a JSON object, or PermanentError: a reply we cannot read will not improve on retry."""
    try:
        body = response.json()
    except (ValueError, RecursionError) as error:
        raise PermanentError(f"{service}: the reply was not JSON") from error
    if not isinstance(body, dict):
        raise PermanentError(f"{service}: the reply was not a JSON object")
    return body


def base_type(mime_type: str) -> str:
    """'audio/ogg; codecs=opus' -> 'audio/ogg'."""
    return mime_type.split(";", 1)[0].strip().lower()


def one_line(value: object, limit: int) -> str:
    """A service's own words, safe to print or log: one line, with no control or format characters (a
    newline or a terminal code could forge a line), and at most `limit` letters. Anything but text gives ""."""
    words = " ".join(value.split()) if isinstance(value, str) else ""
    return "".join(letter for letter in words if letter.isprintable())[:limit]


def _try_once(http: httpx.Client, method: str, url: str, request: Mapping[str, Any], *, service: str,
              transient_codes: frozenset[str],
              max_bytes: int | None) -> httpx.Response | tuple[TemporaryError, float | None, bool]:
    """One attempt: the 2xx response, or a temporary failure with the server's own wait if it set one, and
    whether the service surely did no work on the request (it was never reached, or it turned it away)."""
    try:
        response = _send(http, method, url, request, service, max_bytes)
    except httpx.TimeoutException as error:
        unreached = isinstance(error, (httpx.ConnectTimeout, httpx.PoolTimeout))
        return _temporary(f"{service}: timed out", error), None, unreached
    except (httpx.NetworkError, httpx.RemoteProtocolError) as error:
        unreached = isinstance(error, httpx.ConnectError)
        return _temporary(f"{service}: connection failed ({type(error).__name__})", error), None, unreached
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        raise PermanentError(f"{service}: request failed ({type(error).__name__})") from error
    if response.is_success:
        return response
    code = _error_code(response)
    detail = f"{service}: HTTP {response.status_code}" + (f" (code {code})" if code else "")
    if response.status_code in RETRYABLE_STATUS or code in transient_codes:
        return TemporaryError(detail), retry_after(response), response.status_code in UNWORKED_STATUS
    raise PermanentError(detail)


def _send(http: httpx.Client, method: str, url: str, request: Mapping[str, Any], service: str,
          max_bytes: int | None) -> httpx.Response:
    """One request. With `max_bytes`, the reply is streamed and refused as soon as it is too large."""
    if max_bytes is None:
        return http.request(method, url, **request)
    with http.stream(method, url, **request) as streamed:
        declared = streamed.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > max_bytes:
            raise PermanentError(f"{service}: the reply is over {max_bytes} bytes")
        body = bytearray()
        for chunk in streamed.iter_bytes():
            body += chunk
            if len(body) > max_bytes:
                raise PermanentError(f"{service}: the reply is over {max_bytes} bytes")
        headers = [(key, value) for key, value in streamed.headers.multi_items() if key not in _UNSAFE_TO_COPY]
        return httpx.Response(streamed.status_code, headers=headers, content=bytes(body))


def _temporary(message: str, cause: BaseException) -> TemporaryError:
    error = TemporaryError(message)
    error.__cause__ = cause
    return error


def _error_code(response: httpx.Response) -> str:
    """The service's own name for the problem, without its message:
    - Gemini: {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED"}}, the status names it;
    - Meta: {"error": {"code": 131030}}; Sarvam: {"error": {"code": "invalid_request_error"}};
    - Sarvam Doc AI (RFC 7807): {"code": ...} or {"errors": [{"code": ...}]}.
    Only a plain number or identifier is kept; the error's message never is.
    """
    try:
        body = response.json()
    except (ValueError, RecursionError):
        return ""
    if not isinstance(body, dict):
        return ""
    error = body.get("error")
    candidates = [error.get("status"), error.get("code")] if isinstance(error, dict) else []
    errors = body.get("errors")
    candidates += [body.get("code"), errors[0].get("code") if isinstance(errors, list) and errors
                   and isinstance(errors[0], dict) else None]
    for code in candidates:
        if isinstance(code, int) and not isinstance(code, bool):
            return str(code)
        if isinstance(code, str) and _SAFE_ERROR_CODE.fullmatch(code):
            return code
    return ""

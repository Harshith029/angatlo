"""The label reader on Google's Gemini API: generateContent with structured JSON output.

Shapes follow ai.google.dev (checked 29 Nov 2026):
- POST https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent, with the key
  in the x-goog-api-key header, never in the URL;
- each photo is an inlineData part (base64) read at media_resolution_high, for small print, and the
  shared instructions come last as a text part;
- generationConfig.responseFormat.text asks for APPLICATION_JSON matching reading_schema();
- the reply's text is in candidates[0].content.parts; "thought" parts are skipped.
The temperature stays at the model's default, as Google advises for Gemini 3 models.

Privacy: on the free tier Google may use what we send to improve its products, so a free-tier key
reads only test labels (the bake-off), never a maker's photos (architecture.md, section 9).
"""
from __future__ import annotations

import base64
import json
import logging
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx

from angatlo.adapters.http import Sleep, base_type, call, json_body
from angatlo.adapters.label_reader import (
    INSTRUCTIONS,
    REPLY_LIMIT,
    ReadingError,
    check_photos,
    reading_from_reply,
    reading_schema,
)
from angatlo.models import LabelReading
from angatlo.runtime.ports import Media, PermanentError

LOG = logging.getLogger(__name__)
SERVICE = "Gemini"
GEMINI = "https://generativelanguage.googleapis.com/v1beta"
TIMEOUT = httpx.Timeout(60.0, connect=5.0)  # reading several photos of small print takes a while
ACCEPTED = ("image/jpeg", "image/png", "image/webp")
MAX_INLINE_BYTES = 14 * 1024 * 1024  # photo bytes; base64 adds a third, and Google takes 20 MB inline per request
ATTEMPTS = 2  # an unusable reply is asked for once more, then a helper takes over (ADR 0001)
MODEL_NAME = re.compile(r"[a-z0-9][a-z0-9.-]{0,63}")  # it goes into the URL path, so nothing else
_SAFE_WORD = re.compile(r"[A-Z_]{1,40}")


@dataclass(frozen=True)
class GeminiConfig:
    api_key: str = field(repr=False)
    model: str = "gemini-3.6-flash"


class GeminiLabelReader:
    """The LabelReader port. Safe to share between threads; it holds no state between reads."""

    def __init__(self, config: GeminiConfig, http: httpx.Client | None = None, sleep: Sleep = time.sleep) -> None:
        if not MODEL_NAME.fullmatch(config.model):
            raise ValueError("Gemini: the model name may hold only lowercase letters, digits, dots and dashes")
        self._config = config
        self._owns_http = http is None
        self._http = http or httpx.Client()
        self._sleep = sleep
        self._url = f"{GEMINI}/models/{config.model}:generateContent"

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def read(self, photos: Sequence[Media]) -> LabelReading:
        check_photos(photos, ACCEPTED)
        if sum(len(photo.data) for photo in photos) > MAX_INLINE_BYTES:
            raise PermanentError(f"{SERVICE}: the photos are too large to send together; send smaller ones")
        request = _request(photos)
        for attempt in range(1, ATTEMPTS + 1):
            reply = json_body(call(self._http, "POST", self._url, service=SERVICE, sleep=self._sleep, json=request,
                                   headers={"x-goog-api-key": self._config.api_key}, timeout=TIMEOUT,
                                   max_bytes=REPLY_LIMIT), SERVICE)
            try:
                return reading_from_reply(json.loads(_reply_text(reply)))
            except (ValueError, RecursionError) as error:  # ReadingError and JSONDecodeError are ValueErrors
                LOG.warning("unusable label reading", extra={"error": type(error).__name__, "attempt": attempt})
        raise PermanentError(f"{SERVICE}: no usable reading after {ATTEMPTS} tries")


def request_setup(config: GeminiConfig) -> str:
    """What a reading was asked with, without the key. A saved reading made with another model is read
    again in the bake-off."""
    return config.model


def _request(photos: Sequence[Media]) -> dict[str, Any]:
    parts: list[dict[str, Any]] = [
        {"inlineData": {"mimeType": base_type(photo.mime_type), "data": base64.b64encode(photo.data).decode("ascii")},
         "mediaResolution": {"level": "media_resolution_high"}}
        for photo in photos]
    parts.append({"text": INSTRUCTIONS})
    return {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseFormat": {"text": {"mimeType": "APPLICATION_JSON",
                                                             "schema": reading_schema()}}}}


def _reply_text(reply: Mapping[str, Any]) -> str:
    """The answer's text; ReadingError when there is none to use, PermanentError when Google blocked it."""
    feedback = reply.get("promptFeedback")
    if isinstance(feedback, Mapping) and feedback.get("blockReason"):
        reason = feedback["blockReason"]
        named = reason if isinstance(reason, str) and _SAFE_WORD.fullmatch(reason) else "no reason given"
        raise PermanentError(f"{SERVICE}: the photos were blocked ({named})")  # asking again will not help
    candidates = reply.get("candidates")
    if not isinstance(candidates, list) or not candidates or not isinstance(candidates[0], Mapping):
        raise ReadingError("the reply has no answer")
    candidate = candidates[0]
    if candidate.get("finishReason") not in (None, "STOP"):
        raise ReadingError("the answer stopped early")
    content = candidate.get("content")
    parts = content.get("parts") if isinstance(content, Mapping) else None
    texts = [part["text"] for part in parts or ()
             if isinstance(part, Mapping) and isinstance(part.get("text"), str) and not part.get("thought")]
    if not texts:
        raise ReadingError("the answer has no text")
    return "".join(texts)

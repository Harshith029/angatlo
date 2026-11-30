"""The label reader on Sarvam's Document AI: Extract, with the sarvam-vision-v1 model.

Shapes follow docs.sarvam.ai (checked 29 Nov 2026):
- POST /doc-ai/v1/job/extract (multipart): her photos as one flat ZIP of pages (01.jpg, 02.png...,
  read in name order), the shared schema as a JSON string, language, output_format=json and
  mode=basic (Rs 1 a page; advanced costs Rs 2.50). An Idempotency-Key makes a resubmitted job, after
  a timeout say, return the same job instead of charging again.
- GET /doc-ai/v1/job/{id}/status, until completed, partially_completed, failed, rejected or cancelled;
- GET /doc-ai/v1/job/{id}/results: `result` holds the fields, `annotations` a confidence for each.
A field read with a confidence under 0.6 counts as unreadable, so a shaky reading cannot pass.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import math
import re
import time
import zipfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx
from PIL import Image

from angatlo.adapters.http import Sleep, base_type, call, json_body
from angatlo.adapters.label_reader import (
    FIELDS,
    REPLY_LIMIT,
    ReadingError,
    check_photos,
    reading_from_reply,
    reading_schema,
)
from angatlo.models import LabelReading
from angatlo.runtime.ports import Media, PermanentError, TemporaryError

LOG = logging.getLogger(__name__)
SERVICE = "Sarvam Doc AI"
DOC_AI = "https://api.sarvam.ai/doc-ai/v1"
TIMEOUT = httpx.Timeout(30.0, connect=5.0)
ACCEPTED = ("image/jpeg", "image/png", "image/webp")  # WebP is turned into JPEG: Sarvam does not take it
ATTEMPTS = 2  # an unusable result is tried once more as a new job, then a helper takes over (ADR 0001)
FINISHED = frozenset({"completed", "partially_completed"})
ENDED = FINISHED | {"failed", "rejected", "cancelled"}
FIRST_PAUSE, PAUSE_GROWTH, LONGEST_PAUSE = 1.0, 1.5, 5.0  # seconds between status checks
SCHEMA_VERSION = "angatlo-label-1"  # in the idempotency key: a changed schema must be a new job
_JOB_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
_FIELD_NAME = re.compile(r"[a-z_]+")  # "fssai_number", or the start of "additives[0].ins"
_STATUS_WORD = re.compile(r"[a-z_]{1,32}")
_FIXED_TIME = (2026, 1, 1, 0, 0, 0)  # ZIP entries carry no real time, so the same photos make the same bytes


@dataclass(frozen=True)
class SarvamReaderConfig:
    api_key: str = field(repr=False)
    language: str = "en-IN"  # a label's required details are in English or Hindi (Reg 4(5))
    mode: str = "basic"
    min_confidence: float = 0.6
    deadline_seconds: float = 120.0


class SarvamLabelReader:
    """The LabelReader port. Safe to share between threads; it holds no state between reads."""

    def __init__(self, config: SarvamReaderConfig, http: httpx.Client | None = None, sleep: Sleep = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._config = config
        self._owns_http = http is None
        self._http = http or httpx.Client()
        self._sleep = sleep
        self._clock = clock
        self._auth = {"api-subscription-key": config.api_key}

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def read(self, photos: Sequence[Media]) -> LabelReading:
        check_photos(photos, ACCEPTED)
        pages = zip_pages(photos)
        for attempt in range(1, ATTEMPTS + 1):
            found = self._finished_job(self._submit(pages, attempt))
            try:
                return reading_from_reply(found.get("result"), doubtful=self._doubtful(found.get("annotations")))
            except ReadingError as error:
                LOG.warning("unusable label reading", extra={"error": type(error).__name__, "attempt": attempt})
        raise PermanentError(f"{SERVICE}: no usable reading after {ATTEMPTS} tries")

    def _submit(self, pages: bytes, attempt: int) -> str:
        schema = json.dumps(reading_schema())
        job = f"{SCHEMA_VERSION}:{self._config.language}:{self._config.mode}:{attempt}"
        key = hashlib.sha256(pages + schema.encode() + job.encode()).hexdigest()
        form = {"schema": schema, "language": self._config.language, "output_format": "json",
                "mode": self._config.mode}
        reply = json_body(self._call("POST", "/job/extract", data=form, files={"file": ("label.zip", pages,
                                                                                         "application/zip")},
                                     headers=self._auth | {"Idempotency-Key": key}), SERVICE)
        job_id = reply.get("job_id")
        if not isinstance(job_id, str) or not _JOB_ID.fullmatch(job_id):
            raise PermanentError(f"{SERVICE}: the job was not given a usable id")
        return job_id

    def _finished_job(self, job_id: str) -> dict[str, Any]:
        status = self._wait(job_id)
        if status not in FINISHED:
            error = PermanentError if status == "rejected" else TemporaryError
            raise error(f"{SERVICE}: the job ended {status}")
        return json_body(self._call("GET", f"/job/{job_id}/results"), SERVICE)

    def _wait(self, job_id: str) -> str:
        deadline = self._clock() + self._config.deadline_seconds
        pause = FIRST_PAUSE
        while True:
            reply = json_body(self._call("GET", f"/job/{job_id}/status"), SERVICE)
            status = reply.get("status")
            status = status.lower() if isinstance(status, str) and _STATUS_WORD.fullmatch(status.lower()) else ""
            if status in ENDED:
                return status
            if self._clock() + pause > deadline:
                limit = self._config.deadline_seconds
                raise TemporaryError(f"{SERVICE}: the job was still running after {limit:.0f} s")
            self._sleep(pause)
            pause = min(pause * PAUSE_GROWTH, LONGEST_PAUSE)

    def _doubtful(self, annotations: object) -> set[str]:
        """The fields Sarvam read with less confidence than we accept.

        A key may name a field ("fssai_number") or a part of one ("additives[0].ins"), and a confidence
        may come as a number or as text. If no field has a confidence the check cannot run, and that is
        logged as a warning, so a change on Sarvam's side shows in the bake-off instead of passing quietly.
        """
        names, rated = {item.name for item in FIELDS}, {}
        for key, note in annotations.items() if isinstance(annotations, Mapping) else ():
            field_name = _FIELD_NAME.match(str(key))
            confidence = _confidence(note.get("confidence")) if isinstance(note, Mapping) else None
            if field_name and field_name.group(0) in names and confidence is not None:
                name = field_name.group(0)
                rated[name] = min(confidence, rated.get(name, 1.0))  # a field is as sure as its least sure part
        if not rated:
            LOG.warning("Sarvam sent no confidence for any field, so the confidence check did not run")
        return {name for name, confidence in rated.items() if confidence < self._config.min_confidence}

    def _call(self, method: str, path: str, **request: Any) -> httpx.Response:
        options = {"timeout": TIMEOUT, "headers": self._auth, "max_bytes": REPLY_LIMIT} | request
        return call(self._http, method, f"{DOC_AI}{path}", service=SERVICE, sleep=self._sleep, **options)


def zip_pages(photos: Sequence[Media]) -> bytes:
    """Her photos as one flat ZIP, 01.jpg, 02.png..., which Sarvam reads as pages in name order."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:  # photos do not compress further
        for number, photo in enumerate(photos, start=1):
            data, extension = _page(photo)
            archive.writestr(zipfile.ZipInfo(f"{number:02d}.{extension}", date_time=_FIXED_TIME), data)
    return buffer.getvalue()


def _page(photo: Media) -> tuple[bytes, str]:
    mime = base_type(photo.mime_type)
    if mime == "image/jpeg":
        return photo.data, "jpg"
    if mime == "image/png":
        return photo.data, "png"
    try:  # WebP, the only other type check_photos lets through
        with Image.open(io.BytesIO(photo.data), formats=("WEBP",)) as image:
            buffer = io.BytesIO()
            image.convert("RGB").save(buffer, "JPEG", quality=92)
    except Exception as error:  # bytes from a stranger: any failure means we cannot send it
        raise PermanentError(f"{SERVICE}: a WebP photo would not open ({type(error).__name__})") from error
    return buffer.getvalue(), "jpg"


def _confidence(value: object) -> float | None:
    """A confidence as a number, whether Sarvam sent 0.4 or "0.4"; None for anything else."""
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None

"""The label reader on Sarvam's Document AI: Extract, with the sarvam-vision-v1 model.

Shapes follow docs.sarvam.ai (checked 29 Nov 2026):
- POST /doc-ai/v1/job/extract (multipart): her photos as one flat ZIP of pages (01.jpg, 02.png...,
  read in name order), the shared schema as a JSON string, language, output_format=json and
  mode=basic (Rs 1 a page; advanced costs Rs 2.50). Extract takes no instructions of its own, so the
  shared reading rules travel as the schema's description. An Idempotency-Key makes a resubmitted
  job, after a timeout say, return the same job instead of charging again.
- GET /doc-ai/v1/job/{id}/status, until completed, partially_completed, failed, rejected or cancelled.
  Only completed gives a reading: partially_completed means some photos failed, and their fields would
  look missing rather than unread.
- GET /doc-ai/v1/job/{id}/results: `result` holds the fields, and `annotations` mirrors it with a
  confidence at every leaf. A field read with a confidence under 0.6, in any of its parts, counts as
  unreadable, so a shaky reading cannot pass.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import math
import re
import threading
import time
import zipfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
from PIL import Image

from angatlo.adapters.http import Sleep, base_type, call, json_body
from angatlo.adapters.label_reader import (
    FIELDS,
    INSTRUCTIONS,
    REPLY_LIMIT,
    ReadingError,
    check_photos,
    reading_from_reply,
    reading_schema,
)
from angatlo.models import LabelReading
from angatlo.runtime.ports import Media, PermanentError, ServiceError, TemporaryError

LOG = logging.getLogger(__name__)
SERVICE = "Sarvam Doc AI"
DOC_AI = "https://api.sarvam.ai/doc-ai/v1"
TIMEOUT = httpx.Timeout(30.0, connect=5.0)
ACCEPTED = ("image/jpeg", "image/png", "image/webp")  # WebP is turned into JPEG: Sarvam does not take it
ATTEMPTS = 2  # an unusable result is tried once more as a new job, then a helper takes over (ADR 0001)
FINISHED = frozenset({"completed"})
ENDED = FINISHED | {"partially_completed", "failed", "rejected", "cancelled"}
MAX_NESTING = 8  # levels of an annotation searched for confidences; the schema nests at most 4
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


class SavedKeys(Protocol):
    """Where retired keys are kept across restarts (the SQLite store)."""

    def load(self) -> Iterable[str]: ...

    def add(self, key: str) -> None: ...


class RetiredKeys:
    """Idempotency keys whose jobs ended without a reading, which would only bring those jobs back.

    Every reader in this process shares one (RETIRED), so a fresh reader starts a new job too. With
    `saved`, the keys outlive a restart as well, so the reader goes straight to a new job. Without
    it, each failed job is fetched once more after a restart (that starts no job, so costs nothing)
    and its key retired then."""

    def __init__(self, saved: SavedKeys | None = None) -> None:
        self._saved = saved
        self._keys: set[str] = set(saved.load()) if saved is not None else set()
        self._guard = threading.Lock()

    def usable(self, key: str) -> str:
        """The key itself, or, if it is retired, the next one after it that is not."""
        with self._guard:
            while key in self._keys:
                key = hashlib.sha256(f"{key}:again".encode()).hexdigest()
            return key

    def retire(self, key: str) -> None:
        with self._guard:
            self._keys.add(key)
        if self._saved is None:
            return
        try:
            self._saved.add(key)
        except ServiceError as error:  # still retired for this run; only a restart would forget it
            LOG.warning("a retired job key could not be saved", extra={"error": type(error).__name__})


RETIRED = RetiredKeys()


class SarvamLabelReader:
    """The LabelReader port. Safe to share between threads; it holds no state between reads of its own."""

    def __init__(self, config: SarvamReaderConfig, http: httpx.Client | None = None, sleep: Sleep = time.sleep,
                 clock: Callable[[], float] = time.monotonic, retired: RetiredKeys = RETIRED) -> None:
        self._config = config
        self._owns_http = http is None
        self._http = http or httpx.Client()
        self._sleep = sleep
        self._clock = clock
        self._auth = {"api-subscription-key": config.api_key}
        self._schema = sarvam_schema()
        self._retired = retired

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def read(self, photos: Sequence[Media]) -> LabelReading:
        check_photos(photos, ACCEPTED)
        pages = zip_pages(photos)
        for attempt in range(1, ATTEMPTS + 1):
            key = self._key(pages, attempt)
            found = self._finished_job(self._submit(pages, key), key)
            try:
                return reading_from_reply(found.get("result"), doubtful=self._doubtful(found.get("annotations")))
            except ReadingError as error:
                LOG.warning("unusable label reading", extra={"error": type(error).__name__, "attempt": attempt})
        raise PermanentError(f"{SERVICE}: no usable reading after {ATTEMPTS} tries")

    def _key(self, pages: bytes, attempt: int) -> str:
        """The Idempotency-Key. The same photos and request give the same key, so a resubmission whose
        outcome is unknown (a timeout, say) brings back its job instead of paying for a second one. A key
        whose job ended without a reading is retired: it would only bring that job back."""
        job = f"{SCHEMA_VERSION}:{self._config.language}:{self._config.mode}:{attempt}"
        return self._retired.usable(hashlib.sha256(pages + self._schema.encode() + job.encode()).hexdigest())

    def _submit(self, pages: bytes, key: str) -> str:
        form = {"schema": self._schema, "language": self._config.language, "output_format": "json",
                "mode": self._config.mode}
        reply = json_body(self._call("POST", "/job/extract", data=form, files={"file": ("label.zip", pages,
                                                                                         "application/zip")},
                                     headers=self._auth | {"Idempotency-Key": key}), SERVICE)
        job_id = reply.get("job_id")
        if not isinstance(job_id, str) or not _JOB_ID.fullmatch(job_id):
            raise PermanentError(f"{SERVICE}: the job was not given a usable id")
        return job_id

    def _finished_job(self, job_id: str, key: str) -> dict[str, Any]:
        status = self._wait(job_id)
        if status not in FINISHED:
            self._retired.retire(key)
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

        A key may name a field ("fssai_number") or a part of one ("additives[0].ins"). A list or an
        object field carries a confidence for each of its parts, and the lowest one counts. A confidence
        may come as a number or as text. If no field has a confidence the check cannot run, and that is
        logged as a warning, so a change on Sarvam's side shows in the bake-off instead of passing quietly.
        """
        names, rated = {item.name for item in FIELDS}, {}
        for key, note in annotations.items() if isinstance(annotations, Mapping) else ():
            field_name = _FIELD_NAME.match(str(key))
            confidence = _lowest_confidence(note)
            if field_name and field_name.group(0) in names and confidence is not None:
                name = field_name.group(0)
                rated[name] = min(confidence, rated.get(name, 1.0))  # a field is as sure as its least sure part
        if not rated:
            LOG.warning("Sarvam sent no confidence for any field, so the confidence check did not run")
        return {name for name, confidence in rated.items() if confidence < self._config.min_confidence}

    def _call(self, method: str, path: str, **request: Any) -> httpx.Response:
        options = {"timeout": TIMEOUT, "headers": self._auth, "max_bytes": REPLY_LIMIT} | request
        return call(self._http, method, f"{DOC_AI}{path}", service=SERVICE, sleep=self._sleep, **options)


def sarvam_schema() -> str:
    """The schema as Sarvam gets it: the shared one, with the shared reading rules as its description."""
    return json.dumps(reading_schema() | {"description": INSTRUCTIONS})


def request_setup(config: SarvamReaderConfig) -> str:
    """What a reading was asked with, without the key. A saved reading made with other settings is
    read again in the bake-off."""
    schema = hashlib.sha256(sarvam_schema().encode()).hexdigest()[:12]
    return f"{config.language} {config.mode} min-confidence {config.min_confidence} schema {schema}"


def _lowest_confidence(note: object, depth: int = 0) -> float | None:
    """The lowest confidence in a field's annotation: its own, or its parts' when the field is a list
    or an object, such as the additives. Sources are skipped: their numbers are places on the page."""
    if depth > MAX_NESTING:
        return None
    if isinstance(note, Mapping):
        found = [_confidence(note.get("confidence"))]
        found += [_lowest_confidence(value, depth + 1) for key, value in note.items()
                  if key not in ("confidence", "sources")]
    elif isinstance(note, list):
        found = [_lowest_confidence(item, depth + 1) for item in note]
    else:
        return None
    numbers = [number for number in found if number is not None]
    return min(numbers) if numbers else None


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

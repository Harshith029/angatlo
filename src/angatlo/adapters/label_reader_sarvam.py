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
  confidence at every leaf. A field read with too little confidence counts as unreadable, so a shaky
  reading cannot pass (doubtful_fields): a text or number field with any part under 0.6, and a list with
  an entry under 0.6 that is not a copy of a sure entry of the list (copies are left out). A part seen
  to be empty has nothing to misread.

`read_reply` gives those two as Sarvam sent them, and `reading_from_sarvam` makes the reading from
them. The bake-off keeps the reply, so a new confidence rule is scored without paying for a new read.
The bot keeps nothing (no reading cache): it only calls `read`.
"""
from __future__ import annotations

import difflib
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
    MAX_ENTRIES,
    MAX_TEXT,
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
MIN_CONFIDENCE = 0.6  # a part read less surely than this is unsure
MAX_LETTERS_APART = 2  # an unsure list entry this many letters left out or added from a sure one is a copy
LISTS = frozenset(field.name for field in FIELDS if field.kind in ("texts", "additives"))
_JOB_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
_ANNOTATION_KEY = re.compile(r"([a-z_]+)(?:\[(\d{1,4})\])?(?:\.([a-z_]+))?")  # "batch", "additives[0].ins"
_NUMBERS = re.compile(r"\d+")
_STATUS_WORD = re.compile(r"[a-z_]{1,32}")

Rated = list[tuple[float, object]]  # each confidence, with the part of the result it rates
_UNKNOWN = object()  # no part of the result lines up with a note, so nothing shows it is empty: it counts
_FIXED_TIME = (2026, 1, 1, 0, 0, 0)  # ZIP entries carry no real time, so the same photos make the same bytes


@dataclass(frozen=True)
class SarvamReaderConfig:
    api_key: str = field(repr=False)
    language: str = "en-IN"  # a label's required details are in English or Hindi (Reg 4(5))
    mode: str = "basic"
    min_confidence: float = MIN_CONFIDENCE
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
                 clock: Callable[[], float] = time.monotonic, retired: RetiredKeys = RETIRED,
                 before_job: Callable[[int], None] = lambda pages: None) -> None:
        """`before_job` is called with the number of pages just before each job is sent: the spend guard charges
        the job there (runtime/spend.ReadCharge), or refuses it, and then no job is sent."""
        self._config = config
        self._before_job = before_job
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
        return reading_from_sarvam(self.read_reply(photos), self._config.min_confidence)

    def read_reply(self, photos: Sequence[Media]) -> dict[str, Any]:
        """Sarvam's reply to her photos as it was sent: the fields (`result`) and their confidences
        (`annotations`), and nothing else of the job. A reply that holds no reading is tried once more."""
        check_photos(photos, ACCEPTED)
        pages = zip_pages(photos)
        for attempt in range(1, ATTEMPTS + 1):
            key = self._key(pages, attempt)
            self._before_job(len(photos))
            found = self._finished_job(self._submit(pages, key), key)
            reply = {"result": found.get("result"), "annotations": found.get("annotations")}
            try:
                reading_from_reply(reply["result"])  # only to check that it holds a reading at all
            except ReadingError as error:
                LOG.warning("unusable label reading", extra={"error": type(error).__name__, "attempt": attempt})
                continue
            return reply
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

    def _call(self, method: str, path: str, **request: Any) -> httpx.Response:
        options = {"timeout": TIMEOUT, "headers": self._auth, "max_bytes": REPLY_LIMIT} | request
        return call(self._http, method, f"{DOC_AI}{path}", service=SERVICE, sleep=self._sleep, **options)


def sarvam_schema() -> str:
    """The schema as Sarvam gets it: the shared one, with the shared reading rules as its description."""
    return json.dumps(reading_schema() | {"description": INSTRUCTIONS})


def request_setup(config: SarvamReaderConfig) -> str:
    """What a reading was asked with, without the key. A saved reading made with other settings is
    read again in the bake-off. The confidence rule is not part of it: the rule is applied after the
    read, to the reply the bake-off keeps, so a new rule needs no new read."""
    schema = hashlib.sha256(sarvam_schema().encode()).hexdigest()[:12]
    return f"{config.language} {config.mode} schema {schema}"


def reading_from_sarvam(reply: Mapping[str, Any], min_confidence: float = MIN_CONFIDENCE) -> LabelReading:
    """The reading in a Sarvam reply (`result` and `annotations`, as `read_reply` gives them): its fields,
    less those read with too little confidence, which count as unreadable, and less the unsure copies of
    list entries that were read surely elsewhere. ReadingError if it holds no reading."""
    if not isinstance(reply, Mapping):
        raise ReadingError("the reply is not a JSON object")
    result = reply.get("result")
    doubtful, copies = _judge(reply.get("annotations"), result, min_confidence)
    return reading_from_reply(_without(result, copies), doubtful=doubtful)


def doubtful_fields(annotations: object, result: object = None, min_confidence: float = MIN_CONFIDENCE) -> set[str]:
    """The fields Sarvam read with less confidence than we accept, by the kind of field.

    A key may name a field ("fssai_number"), or an entry or a part of one ("additives[0].ins"), and a list
    or an object field may carry a confidence for each part. A confidence may come as a number or as text.
    - A part seen to be empty has nothing to misread, so its confidence (Sarvam gives such parts 0) does not
      count. A note that lines up with no part of the result counts.
    - A text or number field is doubtful if any part is under min_confidence: digits must be exact.
    - A list entry under it is a copy, and left out of the reading, when a sure entry of the same list
      repeats it with the same numbers (Sarvam copies a list once for each photo it is on), so everything
      kept in a list was read surely. Any other unsure entry makes the whole list doubtful, and so does a
      list rated as a whole under min_confidence.
    If no field has a confidence the check cannot run, and that is logged as a warning, so a change on
    Sarvam's side shows in the bake-off instead of passing quietly.
    """
    return _judge(annotations, result, min_confidence)[0]


def _judge(annotations: object, result: object, min_confidence: float) -> tuple[set[str], dict[str, set[int]]]:
    """The doubtful fields, and in each list the unsure entries that are copies of sure ones."""
    fields = _rated_fields(annotations, result)
    if not any(parts for entries in fields.values() for parts in entries.values()):
        LOG.warning("Sarvam sent no confidence for any field, so the confidence check did not run")
    values = result if isinstance(result, Mapping) else {}
    doubtful: set[str] = set()
    copies: dict[str, set[int]] = {}
    for name, entries in fields.items():
        verdict = _verdict(name, entries, values.get(name), min_confidence)
        if verdict is None:
            doubtful.add(name)
        elif verdict:
            copies[name] = verdict
    return doubtful, copies


def _without(result: object, copies: Mapping[str, set[int]]) -> object:
    """The result less the unsure copies of list entries; the sure entry each one copies stays."""
    if not copies or not isinstance(result, Mapping):
        return result
    trimmed = {name: [entry for index, entry in enumerate(result[name]) if index not in indexes]
               for name, indexes in copies.items() if isinstance(result.get(name), list)}
    return {**result, **trimmed}


def _rated_fields(annotations: object, result: object) -> dict[str, dict[int | None, Rated]]:
    """Each field's rated parts: by entry for a list (the entry's index), or for the field as a whole (None)."""
    names = {field.name for field in FIELDS}
    values = result if isinstance(result, Mapping) else {}
    found: dict[str, dict[int | None, Rated]] = {}
    for key, note in annotations.items() if isinstance(annotations, Mapping) else ():
        match = _ANNOTATION_KEY.match(str(key))
        if not match or match.group(1) not in names:
            continue
        name, index, part = match.group(1), match.group(2), match.group(3)
        value, entries = values.get(name), found.setdefault(name, {})
        if index is not None:  # one entry, or one part of one: "additives[0].ins"
            entry = _entry(value, int(index))
            rated = _rated(note, entry.get(part) if part and isinstance(entry, Mapping) else entry)
            entries.setdefault(int(index), []).extend(rated)
        elif isinstance(note, list):  # one note for each entry, in the list's order
            for number, child in enumerate(note):
                entries.setdefault(number, []).extend(_rated(child, _entry(value, number)))
        else:
            entries.setdefault(None, []).extend(_rated(note, value))
    return found


def _rated(note: object, value: object, depth: int = 0) -> Rated:
    """Each confidence in a note, with the part of the result it rates. Sources are places on the page."""
    if depth > MAX_NESTING:
        return []
    if isinstance(note, list):
        return [pair for number, child in enumerate(note) for pair in _rated(child, _entry(value, number), depth + 1)]
    if not isinstance(note, Mapping):
        return []
    own = _confidence(note.get("confidence"))
    rated: Rated = [(own, value)] if own is not None else []
    return rated + [pair for key, child in note.items() if key not in ("confidence", "sources")
                    for pair in _rated(child, value.get(key) if isinstance(value, Mapping) else _UNKNOWN, depth + 1)]


def _verdict(name: str, entries: Mapping[int | None, Rated], value: object, min_confidence: float) -> set[int] | None:
    """None if the field is doubtful; otherwise the unsure list entries that copy a sure one (doubtful_fields)."""
    whole = _lowest(entries.get(None, []))
    if whole is not None and whole < min_confidence:
        return None
    lows = {index: low for index, parts in entries.items() if index is not None and (low := _lowest(parts)) is not None}
    unsure = {index for index, low in lows.items() if low < min_confidence}
    if not unsure:
        return set()
    if name not in LISTS or len(unsure) > MAX_ENTRIES:
        return None  # a text or number field, or more unsure entries than a reading keeps
    sure = list(dict.fromkeys(_entry_text(_entry(value, index)) for index, low in lows.items() if low >= min_confidence))
    copies = all(_repeated(_entry_text(_entry(value, index)), sure[:MAX_ENTRIES]) for index in unsure)
    return unsure if copies else None


def _lowest(parts: Rated) -> float | None:
    """The lowest confidence among the parts that hold something."""
    held = [confidence for confidence, value in parts if not _empty(value)]
    return min(held) if held else None


def _empty(value: object, depth: int = 0) -> bool:
    """Whether a part is seen to hold nothing: no text, or only empty parts. An unknown part is not empty."""
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, Mapping | list) and depth < MAX_NESTING:
        return all(_empty(part, depth + 1) for part in (value.values() if isinstance(value, Mapping) else value))
    return value is None


def _entry(value: object, index: int) -> object:
    return value[index] if isinstance(value, list) and index < len(value) else _UNKNOWN


def _entry_text(entry: object) -> str:
    """A list entry as plain lower-case words, to tell a copy of an entry from a different entry."""
    if entry is _UNKNOWN:
        return ""  # nothing to compare: an unsure entry like this is never taken for a copy
    parts = entry.values() if isinstance(entry, Mapping) else (entry,)
    return " ".join(re.findall(r"\w+", " ".join(str(part)[:MAX_TEXT] for part in parts if part).lower()))


def _repeated(text: str, sure: list[str]) -> bool:
    """Whether a sure entry is a copy of this one: the same numbers (an INS number, a percentage) and the
    same words, give or take a letter or two left out or added ("Chilli" and "Chili"). A letter changed is
    never a copy, since it can name another thing: "Sodium nitrite" is not "Sodium nitrate"."""
    if not text:
        return False
    numbers = _NUMBERS.findall(text)
    return any(_letters_apart(text, entry) <= MAX_LETTERS_APART
               for entry in sure if _NUMBERS.findall(entry) == numbers)


def _letters_apart(text: str, other: str) -> float:
    """How many letters must be left out or added to make one entry the other; infinite if one must change."""
    edits = difflib.SequenceMatcher(None, text, other, autojunk=False).get_opcodes()
    if any(tag == "replace" for tag, *_ in edits):
        return math.inf
    return sum((end - start) + (other_end - other_start)
               for tag, start, end, other_start, other_end in edits if tag != "equal")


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

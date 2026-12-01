"""Cases as JSON, for the SQLite store.

The format is explicit and versioned. A stored case always reads back as exactly the case that was
stored, and a body written by another version, or damaged, is refused (CodecError) rather than
guessed at. Version 1, written before the quiet window (quiet_until, 1 Dec), still reads back, with
no quiet window. Sets are written sorted, so the same case is always written the same way.

The label reading is decoded field by field here, not by the label reader's reply parser: that
parser cleans up what a model wrote ("N/A" becomes empty, for one), which must never happen to a
reading already stored.
"""
from __future__ import annotations

import json
from dataclasses import asdict, fields
from datetime import datetime
from types import MappingProxyType
from typing import Any

from angatlo.agent.state import Case, Fact, Source, Stage
from angatlo.models import Additive, LabelReading

CODEC_VERSION = 2  # 2 added quiet_until on 1 Dec; a version 1 body reads back with no quiet window
READABLE_VERSIONS = (1, CODEC_VERSION)
_ADDITIVE_PARTS = tuple(item.name for item in fields(Additive))


class CodecError(ValueError):
    """A stored case that cannot be read back exactly."""


def encode_case(case: Case) -> str:
    body = {
        "v": CODEC_VERSION,
        "case_id": case.case_id,
        "maker_id": case.maker_id,
        "stage": case.stage.value,
        "consent_version": case.consent_version,
        "language": case.language,
        "photo_ids": list(case.photo_ids),
        "retakes": case.retakes,
        "reading": asdict(case.reading) if case.reading is not None else None,
        "read_failures": case.read_failures,
        "facts": {name: {"value": fact.value, "source": fact.source.value} for name, fact in case.facts.items()},
        "pending": case.pending,
        "proposed": case.proposed,
        "misreads": case.misreads,
        "open_handoffs": sorted(case.open_handoffs),
        "done_handoffs": sorted(case.done_handoffs),
        "label_hash": case.label_hash,
        "label_png": case.label_png,
        "label_pdf": case.label_pdf,
        "approvals": sorted(case.approvals),
        "validated_key": case.validated_key,
        "validator_retries": case.validator_retries,
        "submission_ref": case.submission_ref,
        "quiet_until": case.quiet_until.isoformat() if case.quiet_until is not None else None,
        "version": case.version,
    }
    return json.dumps(body, ensure_ascii=False, sort_keys=True)


def decode_case(text: str) -> Case:
    try:
        body = json.loads(text)
    except (ValueError, RecursionError) as error:
        raise CodecError("the stored case is not JSON") from error
    version = body.get("v") if isinstance(body, dict) else None
    if isinstance(version, bool) or version not in READABLE_VERSIONS:  # JSON true would pass for 1
        raise CodecError("the stored case was written by another version")
    try:
        return _case(body)
    except (KeyError, TypeError, ValueError) as error:
        raise CodecError(f"the stored case does not read back ({type(error).__name__})") from error


def _case(body: dict[str, Any]) -> Case:
    reading = body["reading"]
    return Case(
        case_id=_text(body["case_id"]),
        maker_id=_text(body["maker_id"]),
        stage=Stage(body["stage"]),
        consent_version=_text(body["consent_version"]),
        language=_text(body["language"]),
        photo_ids=_texts(body["photo_ids"]),
        retakes=_count(body["retakes"]),
        reading=None if reading is None else _reading(reading),
        read_failures=_count(body["read_failures"]),
        facts=MappingProxyType({_text(name): Fact(_text(fact["value"]), Source(fact["source"]))
                                for name, fact in _object(body["facts"]).items()}),
        pending=_maybe(body["pending"]),
        proposed=_maybe(body["proposed"]),
        misreads=_count(body["misreads"]),
        open_handoffs=frozenset(_texts(body["open_handoffs"])),
        done_handoffs=frozenset(_texts(body["done_handoffs"])),
        label_hash=_maybe(body["label_hash"]),
        label_png=_maybe(body["label_png"]),
        label_pdf=_maybe(body["label_pdf"]),
        approvals=frozenset(_texts(body["approvals"])),
        validated_key=_maybe(body["validated_key"]),
        validator_retries=_count(body["validator_retries"]),
        submission_ref=_maybe(body["submission_ref"]),
        quiet_until=_moment(body["quiet_until"]) if body["v"] >= 2 else None,
        version=_count(body["version"]),
    )


def _reading(raw: object) -> LabelReading:
    """Each field by the kind of its default: a flag, a list of texts, the additives, or a text."""
    body = _object(raw)
    values: dict[str, object] = {}
    for item in fields(LabelReading):
        value = body[item.name]
        if item.name == "additives":
            values[item.name] = tuple(Additive(*(_text(_object(entry)[part]) for part in _ADDITIVE_PARTS))
                                      for entry in _list(value))
        elif isinstance(item.default, bool):
            values[item.name] = _flag(value)
        elif isinstance(item.default, tuple):
            values[item.name] = _texts(value)
        else:
            values[item.name] = _text(value)
    return LabelReading(**values)  # type: ignore[arg-type]


def _object(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError("expected an object")
    return value


def _list(value: object) -> list[Any]:
    if not isinstance(value, list):
        raise TypeError("expected a list")
    return value


def _texts(value: object) -> tuple[str, ...]:
    return tuple(_text(entry) for entry in _list(value))


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("expected text")
    return value


def _maybe(value: object) -> str | None:
    return None if value is None else _text(value)


def _moment(value: object) -> datetime | None:
    return None if value is None else datetime.fromisoformat(_text(value))  # a wrong one raises ValueError


def _flag(value: object) -> bool:
    if not isinstance(value, bool):
        raise TypeError("expected true or false")
    return value


def _count(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("expected a whole number")
    return value

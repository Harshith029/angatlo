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
from angatlo.runtime.strict_json import as_count, as_flag, as_items, as_mapping, as_maybe_text, as_text, as_texts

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
        case_id=as_text(body["case_id"]),
        maker_id=as_text(body["maker_id"]),
        stage=Stage(body["stage"]),
        consent_version=as_text(body["consent_version"]),
        language=as_text(body["language"]),
        photo_ids=as_texts(body["photo_ids"]),
        retakes=as_count(body["retakes"]),
        reading=None if reading is None else _reading(reading),
        read_failures=as_count(body["read_failures"]),
        facts=MappingProxyType({as_text(name): Fact(as_text(fact["value"]), Source(fact["source"]))
                                for name, fact in as_mapping(body["facts"]).items()}),
        pending=as_maybe_text(body["pending"]),
        proposed=as_maybe_text(body["proposed"]),
        misreads=as_count(body["misreads"]),
        open_handoffs=frozenset(as_texts(body["open_handoffs"])),
        done_handoffs=frozenset(as_texts(body["done_handoffs"])),
        label_hash=as_maybe_text(body["label_hash"]),
        label_png=as_maybe_text(body["label_png"]),
        label_pdf=as_maybe_text(body["label_pdf"]),
        approvals=frozenset(as_texts(body["approvals"])),
        validated_key=as_maybe_text(body["validated_key"]),
        validator_retries=as_count(body["validator_retries"]),
        submission_ref=as_maybe_text(body["submission_ref"]),
        quiet_until=_moment(body["quiet_until"]) if body["v"] >= 2 else None,
        version=as_count(body["version"]),
    )


def _reading(raw: object) -> LabelReading:
    """Each field by the kind of its default: a flag, a list of texts, the additives, or a text."""
    body = as_mapping(raw)
    values: dict[str, object] = {}
    for item in fields(LabelReading):
        value = body[item.name]
        if item.name == "additives":
            values[item.name] = tuple(Additive(*(as_text(as_mapping(entry)[part]) for part in _ADDITIVE_PARTS))
                                      for entry in as_items(value))
        elif isinstance(item.default, bool):
            values[item.name] = as_flag(value)
        elif isinstance(item.default, tuple):
            values[item.name] = as_texts(value)
        else:
            values[item.name] = as_text(value)
    return LabelReading(**values)  # type: ignore[arg-type]


def _moment(value: object) -> datetime | None:
    return None if value is None else datetime.fromisoformat(as_text(value))  # a wrong one raises ValueError

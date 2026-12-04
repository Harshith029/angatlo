"""The case: everything the agent knows about one maker's product, as frozen data."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import Enum
from types import MappingProxyType

from angatlo.models import LabelReading


class Stage(str, Enum):
    NEW = "new"
    CONSENT = "consent"
    PHOTOS = "photos"
    READING = "reading"
    ASKING = "asking"
    WAITING = "waiting"  # a café helper is working on something
    RENDERING = "rendering"
    LABEL_REVIEW = "label_review"  # gate G1
    PRICE_REVIEW = "price_review"  # gate G2
    VALIDATING = "validating"
    SUBMIT_REVIEW = "submit_review"  # gate G3
    SUBMITTING = "submitting"
    SUBMITTED = "submitted"
    CLOSED = "closed"


class Source(str, Enum):
    LABEL = "label"  # copied from her photo
    MAKER = "maker"  # she told us, and confirmed the read-back
    ANGATLO = "angatlo"  # drafted by Angatlo, confirmed by her
    HELPER = "helper"  # entered or verified by a café helper
    LAB = "lab"  # from a lab report


@dataclass(frozen=True)
class Fact:
    value: str
    source: Source


def _no_facts() -> Mapping[str, Fact]:
    return MappingProxyType({})


@dataclass(frozen=True)
class Case:
    case_id: str
    maker_id: str
    stage: Stage = Stage.NEW
    consent_version: str = ""
    language: str = ""  # BCP-47 from her last voice note; the runtime replies in it, the core ignores it
    photo_ids: tuple[str, ...] = ()
    retakes: int = 0
    reading: LabelReading | None = None
    read_failures: int = 0
    facts: Mapping[str, Fact] = field(default_factory=_no_facts)
    pending: str | None = None  # question id awaiting her answer
    proposed: str | None = None  # her answer, awaiting read-back confirmation
    misreads: int = 0
    open_handoffs: frozenset[str] = frozenset()
    done_handoffs: frozenset[str] = frozenset()
    label_hash: str | None = None
    label_png: str | None = None
    label_pdf: str | None = None
    approvals: frozenset[str] = frozenset()  # "G1:<hash12>", "G2:<key12>", "G3:<key12>"
    validated_key: str | None = None
    validator_retries: int = 0
    submission_ref: str | None = None
    quiet_until: datetime | None = None  # until then, another message that does not move her case on goes unanswered
    version: int = 0

    def fact(self, name: str) -> str | None:
        found = self.facts.get(name)
        return found.value if found else None


def with_fact(case: Case, name: str, value: str, source: Source) -> Case:
    return replace(case, facts=MappingProxyType({**case.facts, name: Fact(value, source)}))


def without_facts(case: Case, names: tuple[str, ...]) -> Case:
    kept = {k: v for k, v in case.facts.items() if k not in names}
    return replace(case, facts=MappingProxyType(kept))

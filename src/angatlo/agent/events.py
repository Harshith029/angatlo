"""Events the core receives and commands it emits. All frozen; the core never does I/O."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType

from angatlo.models import LabelReading, Product


def _empty() -> Mapping[str, str]:
    return MappingProxyType({})


class Intent(str, Enum):
    ANSWER = "answer"
    DELETE = "delete"
    HUMAN = "human"
    HELP = "help"  # the guide again, then her current step
    START = "start"  # the /start command: her current step again, never read as an answer


# ---------- events (outside world -> core) ----------

@dataclass(frozen=True)
class TextIn:
    """Her text, or her voice note after speech-to-text. `answer` is the value parsed for the
    pending question, or None when the parser could not understand it. `confirms` is her plain yes
    (True) or no (False) to "Is that correct?", or None when no answer awaits it or her words say more."""

    text: str
    answer: str | None = None
    intent: Intent = Intent.ANSWER
    confirms: bool | None = None


@dataclass(frozen=True)
class ButtonIn:
    button_id: str


@dataclass(frozen=True)
class PhotoIn:
    media_id: str
    problem: str = ""  # empty when the photo passed the quality gate, else e.g. "blurry"


@dataclass(frozen=True)
class TimerFired:
    name: str


@dataclass(frozen=True)
class LabelRead:
    reading: LabelReading


@dataclass(frozen=True)
class ReadFailed:
    reason: str
    budget: str = ""  # "day" or "case" (runtime/ports.py): a spending limit refused it, so reading again cannot help


@dataclass(frozen=True)
class Rendered:
    label_hash: str
    png_id: str
    pdf_id: str


@dataclass(frozen=True)
class RenderFailed:
    reason: str


@dataclass(frozen=True)
class Validated:
    errors: tuple[str, ...] = ()  # field paths the validator rejected


@dataclass(frozen=True)
class ValidatorDown:
    reason: str = ""


@dataclass(frozen=True)
class Submitted:
    reference: str


@dataclass(frozen=True)
class SubmitFailed:
    reason: str


@dataclass(frozen=True)
class HelperResolved:
    kind: str
    facts: Mapping[str, str] = field(default_factory=_empty)


@dataclass(frozen=True)
class LabelNotSent:
    """Her label was made but neither file reached her (BUG-02): she cannot approve what she has not seen."""
    reason: str


@dataclass(frozen=True)
class BatchNotSaved:
    """Her batch record could not be written (BUG-03): her approval is not final until it is kept."""
    reason: str


@dataclass(frozen=True)
class NewChat:
    """She starts over on her chat page, which has asked her first: all of this case goes, with no goodbye."""


Event = (TextIn | ButtonIn | PhotoIn | NewChat | TimerFired | LabelRead | ReadFailed | Rendered | RenderFailed
         | Validated | ValidatorDown | Submitted | SubmitFailed | HelperResolved | LabelNotSent | BatchNotSaved)


# ---------- commands (core -> outside world) ----------

@dataclass(frozen=True)
class Button:
    id: str  # routed on; never on the title
    title: str  # message id of the title text


@dataclass(frozen=True)
class Say:
    message: str  # message id in messages.MESSAGES, translated at send time
    params: Mapping[str, str] = field(default_factory=_empty)
    buttons: tuple[Button, ...] = ()


@dataclass(frozen=True)
class SendLabel:
    png_id: str
    pdf_id: str


@dataclass(frozen=True)
class ReadLabel:
    photo_ids: tuple[str, ...]


@dataclass(frozen=True)
class RenderLabel:
    reading: LabelReading
    product: Product
    label_hash: str


@dataclass(frozen=True)
class ValidateListing:
    listing: Mapping[str, str]


@dataclass(frozen=True)
class SubmitListing:
    idempotency_key: str
    listing: Mapping[str, str]


@dataclass(frozen=True)
class OpenHandoff:
    kind: str
    detail: Mapping[str, str] = field(default_factory=_empty)


@dataclass(frozen=True)
class StartTimer:
    name: str
    seconds: int


@dataclass(frozen=True)
class RecordBatch:
    """Keep this batch in her batch log: she approved the label it is packed under (gate G1)."""

    batch: str  # as her label prints it
    packed_on: str  # ISO yyyy-mm-dd, the packing date she gave
    shelf_life_days: int
    label_hash: str  # the label she approved for it


@dataclass(frozen=True)
class Purge:
    """Delete everything stored about this case."""


Command = (Say | SendLabel | ReadLabel | RenderLabel | ValidateListing | SubmitListing | OpenHandoff
           | StartTimer | RecordBatch | Purge)

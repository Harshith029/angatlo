"""How far her case has come, in the four steps her chat page shows above her chat (templates/chat.html): her
label photos, the questions, her new label, and selling online.

It reads her case only, with the agent's own rules, so the page shows where the bot really is:
- Once she has approved the label the agent would print now (gate G1, as planner.advance checks it), she is
  selling online: the questions after it (her price, her sales) and a café helper's work then belong there.
- Before that, while a café helper works on her case (Stage.WAITING), it stays on the step it had reached: her
  new label once one is drawn, the questions once her photos are read, and her photos before that.
"""
from __future__ import annotations

from types import MappingProxyType

from angatlo.agent.hashing import short
from angatlo.agent.planner import label_hash
from angatlo.agent.state import Case, Stage

NOT_STARTED, PHOTOS, QUESTIONS, LABEL, LISTING, DONE = range(6)  # DONE: her listing is in, all four are done

_NOT_STARTED = frozenset({Stage.NEW, Stage.CONSENT, Stage.CLOSED})  # not asked yet, being asked, or she said no
_LISTING = frozenset({Stage.PRICE_REVIEW, Stage.VALIDATING, Stage.SUBMIT_REVIEW, Stage.SUBMITTING})
_BEFORE_HER_LABEL = MappingProxyType({
    Stage.PHOTOS: PHOTOS, Stage.READING: PHOTOS,
    Stage.ASKING: QUESTIONS,
    Stage.RENDERING: LABEL, Stage.LABEL_REVIEW: LABEL,
})


def step(case: Case | None) -> int:
    """The step she is on, PHOTOS to LISTING; NOT_STARTED before she agrees to start (or once she said no), and
    DONE once her listing is in."""
    if case is None or case.stage in _NOT_STARTED:
        return NOT_STARTED
    if case.stage is Stage.SUBMITTED:
        return DONE
    if case.stage in _LISTING or _label_approved(case):
        return LISTING
    if case.stage is Stage.WAITING:
        return _reached(case)
    return _BEFORE_HER_LABEL.get(case.stage, NOT_STARTED)


def _label_approved(case: Case) -> bool:
    current = label_hash(case)
    return current is not None and f"G1:{short(current)}" in case.approvals


def _reached(case: Case) -> int:
    """The step a case waiting for a café helper had reached, before her label is approved."""
    if case.label_hash:
        return LABEL
    if case.reading is not None:
        return QUESTIONS
    return PHOTOS

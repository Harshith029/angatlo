"""How far her case has come, in the four steps her chat page shows (agent/progress.py)."""
from dataclasses import replace

import pytest

from angatlo.agent.hashing import short
from angatlo.agent.planner import label_hash
from angatlo.agent.progress import DONE, LABEL, LISTING, NOT_STARTED, PHOTOS, QUESTIONS, step
from angatlo.agent.state import Case, Source, Stage, with_fact
from angatlo.models import LabelReading

DRAWN_HASH = "ab" * 32  # a label drawn for her earlier
BEFORE_HER_YES = {Stage.NEW, Stage.CONSENT, Stage.CLOSED}  # not asked yet, being asked, or she said no


def masala(stage: Stage) -> Case:
    """A case whose label can be drawn: her photos read, and her kind of product known."""
    return with_fact(Case("c1", "m1", stage=stage, reading=LabelReading()), "category", "spice_mix", Source.MAKER)


def approved(case: Case) -> Case:
    """Her yes to the label the agent would print now (gate G1)."""
    return replace(case, approvals=case.approvals | {f"G1:{short(label_hash(case))}"})


@pytest.mark.parametrize(("stage", "expected"), [
    (Stage.NEW, NOT_STARTED), (Stage.CONSENT, NOT_STARTED), (Stage.CLOSED, NOT_STARTED),
    (Stage.PHOTOS, PHOTOS), (Stage.READING, PHOTOS),
    (Stage.ASKING, QUESTIONS),
    (Stage.RENDERING, LABEL), (Stage.LABEL_REVIEW, LABEL),
    (Stage.PRICE_REVIEW, LISTING), (Stage.VALIDATING, LISTING), (Stage.SUBMIT_REVIEW, LISTING),
    (Stage.SUBMITTING, LISTING),
    (Stage.SUBMITTED, DONE),
])
def test_each_stage_is_on_one_of_the_four_steps(stage, expected):
    assert step(Case("c1", "m1", stage=stage)) == expected


def test_every_stage_after_her_yes_to_start_is_on_a_step():
    assert all(PHOTOS <= step(Case("c1", "m1", stage=stage)) <= DONE for stage in Stage if stage not in BEFORE_HER_YES)


def test_no_case_yet_is_not_started():
    assert step(None) == NOT_STARTED


def test_while_a_helper_works_on_her_case_it_stays_on_the_step_it_had_reached():
    waiting = Case("c1", "m1", stage=Stage.WAITING)
    assert step(waiting) == PHOTOS  # her label not read yet
    read = replace(waiting, reading=LabelReading())
    assert step(read) == QUESTIONS  # checking her FSSAI number, say
    assert step(replace(read, label_hash=DRAWN_HASH)) == LABEL  # she asked to change her new label


def test_once_her_label_is_approved_the_questions_and_a_helpers_work_after_it_are_selling_online():
    """Her price and her sales are asked after gate G1 (agent/planner._after_label): the bar goes on, never back."""
    asking = masala(Stage.ASKING)
    assert step(asking) == QUESTIONS
    assert step(approved(asking)) == LISTING
    assert step(approved(masala(Stage.WAITING))) == LISTING  # a helper sees to her FSSAI licence, say


def test_a_yes_to_an_earlier_label_leaves_her_on_her_new_label():
    """An answer that changes her label has it drawn again, and the new one needs her yes."""
    changed = with_fact(approved(masala(Stage.ASKING)), "food_name", "Sambar powder", Source.MAKER)
    assert step(replace(changed, stage=Stage.RENDERING)) == LABEL
    assert step(replace(changed, stage=Stage.WAITING, label_hash=DRAWN_HASH)) == LABEL

"""A judge on the public demo who strays from the demo's path still reaches a submitted listing: the demo helper's
answers (demo_helper.sample_facts), put through the real chat with fakes for the outside world, move on each step
that waits for a café helper."""
from datetime import date
from types import SimpleNamespace

from test_runtime import CHECKED, MAKER, Phone, make_world, run_demo

from angatlo.agent.policy import DEFAULT_POLICY
from angatlo.agent.state import Stage
from angatlo.demo_helper import KINDS, SAMPLE_FSSAI, already_checked, sample_facts

TODAY = date(2026, 12, 3)


def close_as_the_demo_helper_does(world, kind: str) -> None:
    """With the details her task was opened with, as the demo helper reads them from the task."""
    case = world.case(MAKER)
    assert case.stage == Stage.WAITING and kind in case.open_handoffs
    detail = next(opened[2] for opened in reversed(world.handoffs.opened) if opened[1] == kind)
    world.runtime.resolve_handoff(MAKER, kind, sample_facts(kind, detail, case, TODAY))
    assert kind not in world.case(MAKER).open_handoffs


def says_its_note(world, kind: str) -> bool:
    """Whether the demo helper tells her its note when it closes this task now (demo_helper.already_checked), on her
    case as the real chat saved it."""
    detail = next(opened[2] for opened in reversed(world.handoffs.opened) if opened[1] == kind)
    return not already_checked(SimpleNamespace(kind=kind, detail=detail), world.case(MAKER))


def assert_opened(world, expected: list[str]) -> None:
    """Each task opened once, in this order, and each is one the demo helper closes."""
    kinds = [handoff[1] for handoff in world.handoffs.opened]
    assert kinds == expected and set(kinds) <= set(KINDS)


def start(world, category: str = "spice_mix") -> Phone:
    phone = Phone(world)
    phone.text("hi")
    phone.tap(f"G0:yes:{DEFAULT_POLICY.consent_version}")
    phone.photo("p1")  # blurry: she is asked to retake it
    phone.photo("p2")
    phone.photo("p3")
    world.runtime.fire_timer(MAKER, "photos_settled")
    phone.tap(f"A:q_category:{category}")
    return phone


def after_fssai(phone: Phone, shelf_life: str = "own_trial") -> None:
    phone.text("9876543211")
    phone.tap("RB:yes")
    phone.tap("A:q_batch:new")
    phone.text("1/12/2026")
    phone.tap("RB:yes")
    phone.tap(f"A:q_shelf_basis:{shelf_life}")
    if shelf_life == "own_trial":
        phone.text("120 days")
        phone.tap("RB:yes")


def approve_and_price(phone: Phone, sales: str = "about 3 lakh rupees a year") -> None:
    phone.tap(phone.last_buttons()[0])  # G1: approve the label she was sent
    phone.text("40")
    phone.tap("RB:yes")
    phone.text("85")
    phone.tap("RB:yes")
    phone.tap(phone.last_buttons()[0])  # G2: use this price
    phone.voice("v2", english=sales)
    phone.tap("RB:yes")


def submit(phone: Phone) -> None:
    phone.tap("A:q_other_states:no")
    phone.tap("A:q_gst_registered:no")
    phone.tap(phone.last_buttons()[0])  # G3: submit


def test_shelf_life_not_tested_gets_a_sample_lab_test_and_reaches_a_submitted_listing():
    world = make_world()
    phone = start(world)
    phone.voice("v1", english="My FSSAI number is 2012 3456 7890 12")
    phone.tap("RB:yes")
    after_fssai(phone, shelf_life="none")  # not tested: a café helper's task, which nobody answers on a public demo
    close_as_the_demo_helper_does(world, "shelf_life_test")
    assert says_its_note(world, "verify_fssai")  # a number she gave herself, though it has the sample's digits
    close_as_the_demo_helper_does(world, "verify_fssai")
    approve_and_price(phone)
    submit(phone)
    case = world.case(MAKER)
    assert case.stage == Stage.SUBMITTED
    assert (case.fact("shelf_life_basis"), case.fact("shelf_life_days")) == ("lab", "180")
    assert_opened(world, ["verify_fssai", "shelf_life_test"])


def test_an_answer_the_chat_cannot_understand_is_asked_again_and_reaches_a_submitted_listing():
    world = make_world()
    phone = start(world)
    for attempt in range(DEFAULT_POLICY.max_misreads):
        phone.voice(f"v0-{attempt}", english="umm")
    said = len(world.audit.said(world.case(MAKER).case_id))
    close_as_the_demo_helper_does(world, "couldnt_understand")
    case = world.case(MAKER)
    assert case.stage == Stage.ASKING and case.pending == "q_fssai"  # nobody answered for her: she is asked again
    assert len(world.audit.said(case.case_id)) > said
    phone.voice("v1", english="My FSSAI number is 2012 3456 7890 12")
    phone.tap("RB:yes")
    after_fssai(phone)
    close_as_the_demo_helper_does(world, "verify_fssai")
    approve_and_price(phone)
    submit(phone)
    assert world.case(MAKER).stage == Stage.SUBMITTED
    assert_opened(world, ["couldnt_understand", "verify_fssai"])


def test_no_fssai_number_gets_the_sample_number_and_reaches_a_submitted_listing():
    world = make_world()
    phone = start(world)
    phone.text("I don't have one")  # a café helper registers her, and nobody does on a public demo
    assert says_its_note(world, "register_fssai")
    close_as_the_demo_helper_does(world, "register_fssai")
    after_fssai(phone)
    assert not says_its_note(world, "verify_fssai")  # the number the registration filled in: its note said it
    close_as_the_demo_helper_does(world, "verify_fssai")  # the check of her new number
    approve_and_price(phone)
    submit(phone)
    case = world.case(MAKER)
    assert case.stage == Stage.SUBMITTED and case.fact("fssai_number") == SAMPLE_FSSAI
    assert_opened(world, ["register_fssai", "verify_fssai"])


def test_change_on_her_label_brings_the_same_label_back_to_approve_and_reaches_a_submitted_listing():
    world = make_world()
    phone = run_demo(world)
    world.runtime.resolve_handoff(MAKER, "verify_fssai", CHECKED)
    label = world.case(MAKER).label_hash
    phone.tap("CHANGE:label")  # a café helper would ask her what is wrong; nobody can on a public demo
    close_as_the_demo_helper_does(world, "label_change")
    assert world.case(MAKER).label_hash == label  # nothing on her label changed
    approve_and_price(phone)
    submit(phone)
    assert world.case(MAKER).stage == Stage.SUBMITTED
    assert_opened(world, ["verify_fssai", "label_change"])


def test_sales_that_need_a_licence_are_marked_done_and_reach_a_submitted_listing():
    world = make_world()
    phone = run_demo(world)
    world.runtime.resolve_handoff(MAKER, "verify_fssai", CHECKED)
    approve_and_price(phone, sales="about 2 crore rupees a year")  # above the registration limit
    phone.tap("A:q_other_states:no")
    phone.tap("A:q_gst_registered:no")
    close_as_the_demo_helper_does(world, "fssai_licence")  # checked where she may sell: a café helper's task
    phone.tap(phone.last_buttons()[0])  # G3: submit
    assert world.case(MAKER).stage == Stage.SUBMITTED
    assert_opened(world, ["verify_fssai", "fssai_licence"])


def test_nutrition_not_yet_tested_gets_sample_values_the_label_rules_accept_and_reaches_a_submitted_listing():
    world = make_world()
    phone = start(world, category="pickle")  # a pickle needs nutrition values, and her label photo has none
    phone.tap("A:q_nutrition:not_yet")  # a café helper books a lab test, and nobody does on a public demo
    close_as_the_demo_helper_does(world, "book_lab")
    assert world.case(MAKER).fact("nutrition").startswith("Per 100 g: Energy=217 kcal")
    phone.voice("v1", english="My FSSAI number is 2012 3456 7890 12")
    phone.tap("RB:yes")
    after_fssai(phone)
    close_as_the_demo_helper_does(world, "verify_fssai")
    approve_and_price(phone)
    submit(phone)
    assert world.case(MAKER).stage == Stage.SUBMITTED
    assert_opened(world, ["book_lab", "verify_fssai"])

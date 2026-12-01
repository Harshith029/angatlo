"""The helper console's forms: what a helper fills in for each kind of task, and the facts it gives her case."""
from dataclasses import replace
from datetime import date
from types import MappingProxyType

import pytest
from conftest import GOOD_LABEL

from angatlo.agent.draft import merge
from angatlo.agent.state import Case, Fact, Source
from angatlo.console_forms import FOSCOS, form_for, read_form
from angatlo.models import Product, Status
from angatlo.rules.label_rules import check_label

TODAY = date(2026, 12, 3)


def facts_from(kind: str, submitted: dict, detail: dict | None = None) -> dict:
    facts, problems = read_form(form_for(kind, detail or {}), submitted, TODAY)
    assert problems == [], problems
    return facts


def test_the_fssai_check_records_what_foscos_said():
    form = form_for("verify_fssai", {"number": "20123456789012"})
    assert form.link == FOSCOS and "20123456789012" in form.task
    assert facts_from("verify_fssai", {"fssai_verified": "yes"}) == {"fssai_verified": "yes"}
    assert facts_from("verify_fssai", {"fssai_verified": "no"}) == {"fssai_verified": "no"}


def test_a_choice_that_is_not_offered_is_refused():
    facts, problems = read_form(form_for("verify_fssai", {}), {"fssai_verified": "maybe"}, TODAY)
    assert facts == {} and len(problems) == 1


def test_a_new_fssai_number_needs_all_14_digits_and_counts_as_verified():
    assert facts_from("register_fssai", {"fssai_number": "2012 3456 7890 12"}) == {
        "fssai_number": "20123456789012", "fssai_verified": "yes"}
    facts, problems = read_form(form_for("register_fssai", {}), {"fssai_number": "2012345"}, TODAY)
    assert facts == {} and "14" in problems[0]


def test_an_answer_the_bot_could_not_understand_is_read_by_the_bots_own_parser():
    assert facts_from("couldnt_understand", {"packing_date": "1/12/2026"},
                      {"question": "q_packing_date"}) == {"packing_date": "2026-12-01"}
    assert facts_from("couldnt_understand", {"mrp": "Rs 90"}, {"question": "q_mrp"}) == {"mrp": "90"}
    facts, problems = read_form(form_for("couldnt_understand", {"question": "q_packing_date"}),
                                {"packing_date": "soon"}, TODAY)
    assert facts == {} and problems


def test_a_choice_question_offers_only_the_answers_a_helper_can_give():
    form = form_for("couldnt_understand", {"question": "q_shelf_basis"})
    [field] = form.fields
    assert [value for value, _ in field.choices] == ["lab", "own_trial"]  # "not tested" opens another task


def test_a_stuck_label_item_asks_for_each_of_its_answers():
    form = form_for("resolve:dates", {"item": "dates"})
    assert [field.name for field in form.fields] == ["packing_date", "shelf_life_basis", "shelf_life_days"]
    assert facts_from("resolve:dates", {"packing_date": "1/12/2026", "shelf_life_basis": "own_trial",
                                        "shelf_life_days": "120 days"}) == {
        "packing_date": "2026-12-01", "shelf_life_basis": "own_trial", "shelf_life_days": "120"}


def test_a_date_the_bot_cannot_read_comes_back_with_the_format_it_reads():
    [field] = form_for("couldnt_understand", {"question": "q_packing_date"}).fields
    assert field.hint == "Day/month/year, such as 1/12/2026."
    facts, [problem] = read_form(form_for("couldnt_understand", {"question": "q_packing_date"}),
                                 {"packing_date": "1 Dec 2026"}, TODAY)
    assert facts == {} and problem.endswith("Day/month/year, such as 1/12/2026.")


def test_nutrition_values_from_a_lab_report_pass_the_nutrition_rule():
    typed = {"energy": "250", "protein": "2.5", "carbohydrate": "10", "total_sugars": "1", "total_fat": "22"}
    for kind in ("nutrition_report", "book_lab"):
        facts = facts_from(kind, typed)
        assert facts == {"nutrition": "Per 100 g: Energy=250 kcal; Protein=2.5 g; Carbohydrate=10 g; "
                                      "Total sugars=1 g; Total fat=22 g"}
    reading = replace(GOOD_LABEL, nutrition_text="", nutrients=())
    case = Case("c1", "m1", reading=reading,
                facts=MappingProxyType({"nutrition": Fact(facts["nutrition"], Source.HELPER)}))
    [nutrition] = [f for f in check_label(merge(case), Product("Murukku", "snack")) if f.key == "nutrition"]
    assert nutrition.status == Status.PRESENT


@pytest.mark.parametrize("value", ["-1", "lots", "1e9"])
def test_a_nutrition_value_must_be_a_plain_amount(value):
    typed = {"energy": value, "protein": "2", "carbohydrate": "10", "total_sugars": "1", "total_fat": "22"}
    facts, problems = read_form(form_for("nutrition_report", {}), typed, TODAY)
    assert facts == {} and problems[0].startswith("Energy")


@pytest.mark.parametrize("kind", ["resolve:additives", "resolve:batch"])
def test_a_form_never_asks_the_helper_to_press_her_buttons(kind):
    """The WhatsApp questions say "press None" or "press New batch"; a web form has no such buttons."""
    assert all("press" not in field.label + field.hint for field in form_for(kind, {}).fields)


@pytest.mark.parametrize("typed", ["new", "naya", "కొత్త"])
def test_a_typed_new_is_never_saved_as_her_batch_number(typed):
    """Only her own "New batch" button makes a number. Typed by a helper, "new" would be printed as the batch."""
    facts, problems = read_form(form_for("resolve:batch", {}), {"batch": typed}, TODAY)
    assert facts == {} and problems
    assert facts_from("resolve:batch", {"batch": "PK-07"}) == {"batch": "PK-07"}


def test_none_still_means_she_adds_no_additive():
    assert facts_from("resolve:additives", {"additives": "none"}) == {"additives": "none"}


def test_a_shelf_life_test_records_its_basis_and_days():
    assert facts_from("shelf_life_test", {"shelf_life_basis": "lab", "shelf_life_days": "90"}) == {
        "shelf_life_basis": "lab", "shelf_life_days": "90"}


def test_a_changed_allergen_line_is_kept_as_typed():
    assert facts_from("label_change", {"allergen_line": " Contains: peanut, milk "}) == {
        "allergen_line": "Contains: peanut, milk"}


@pytest.mark.parametrize("kind", ["unreadable_label", "maker_asked", "message_lost", "fssai_licence",
                                  "render_failed", "listing_error", "something_new"])
def test_tasks_done_outside_the_bot_only_need_marking_done(kind):
    form = form_for(kind, {})
    assert form.fields == () and form.task
    assert read_form(form, {}, TODAY) == ({}, [])


@pytest.mark.parametrize("typed", ["", "   ", "x" * 301, "bad\x00byte"])
def test_empty_overlong_or_odd_text_is_refused_with_a_plain_message(typed):
    facts, problems = read_form(form_for("label_change", {}), {"allergen_line": typed}, TODAY)
    assert facts == {} and len(problems) == 1 and "Allergen line" in problems[0]


def test_a_task_naming_an_unknown_question_falls_back_to_marking_done():
    assert form_for("couldnt_understand", {"question": "q_gone"}).fields == ()

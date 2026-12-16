"""The helper console's forms: what a helper fills in for each kind of task, and the facts it gives her case."""
import re
from dataclasses import replace
from datetime import UTC, date, datetime
from types import MappingProxyType

import pytest
from conftest import GOOD_LABEL

from angatlo.agent.draft import merge
from angatlo.agent.state import Case, Fact, Source
from angatlo.catalogue import WorkingHours
from angatlo.console_forms import FOSCOS, current_answers, form_for, read_form, read_shop
from angatlo.runtime.shops import TEST_SELLER_APP
from angatlo.models import LabelReading, Product, Status
from angatlo.rules.allergens import declared_groups
from angatlo.rules.label_rules import check_label

TODAY = date(2026, 12, 3)
NOW = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
# Her shop as a café helper would type it, with the small slips people make: spaces in the phone, five
# decimals in the pin, a colon in the hours, and a test name.
SHOP_FORM = {
    "shop_name": "Lakshmi Home Foods (test)", "street": "2-14 Main Road", "locality": "Brodipet", "city": "Guntur",
    "state": "Andhra Pradesh", "pin_code": "522001", "std_code": "0863", "gps": "16.306652, 80.43654",
    "phone": "+91 98765 43210", "email": "lakshmi.foods@example.org", "days": "1-6", "opens_at": "9:00",
    "closes_at": "19:30", "photo_url": "https://example.org/angatlo/mango-pickle-front.jpg",
    "care_name": "Lakshmi", "care_email": "care@example.org", "ean": "",
}


def test_a_shop_form_makes_her_profile_in_the_shape_ondc_wants():
    profile, problems = read_shop(SHOP_FORM, NOW)
    assert problems == []
    shop = profile.shop
    assert (shop.gps, shop.phone, shop.hours) == ("16.306652,80.436540", "9876543210",
                                                   WorkingHours(day_from=1, day_to=6, opens_at="0900", closes_at="1930"))
    assert (profile.std_code, profile.image_urls, shop.symbol_url) == ("0863", (SHOP_FORM["photo_url"],),
                                                                       SHOP_FORM["photo_url"])
    assert re.fullmatch(r"lakshmi-home-foods-test-[0-9a-f]{6}", shop.provider_id)
    assert profile.seller_app == TEST_SELLER_APP


@pytest.mark.parametrize("field, value, says", [
    ("pin_code", "52200", "PIN"),
    ("gps", "16.3", "pin"),
    ("gps", "51.507400, -0.127800", "India"),  # London
    ("std_code", "abc", "STD"),
    ("days", "8", "days"),
    ("closes_at", "08:00", "close"),
    ("photo_url", "http://example.org/x.jpg", "https"),
    ("phone", "12345", "phone"),
    ("ean", "9521234000014", "barcode"),  # a wrong check digit, found by the catalogue's own rule
    ("shop_name", "", "shop name"),
    ("opens_at", "100", "24-hour"),  # 1:00 or 10:00? asked again, never guessed
    ("phone", "1234567890", "phone"),  # no Indian mobile starts with 1
    ("photo_url", "https://user@evil.example/x.jpg", "https"),  # a user hidden in front of the site's name
], ids=["pin", "half-a-pin", "outside-india", "std", "days", "closes-first", "plain-http", "phone", "ean-digit",
        "no-name", "ambiguous-time", "not-a-mobile", "link-with-a-user"])
def test_a_shop_form_with_a_mistake_says_what_to_fix(field, value, says):
    profile, problems = read_shop({**SHOP_FORM, field: value}, NOW)
    assert profile is None and any(says.lower() in problem.lower() for problem in problems), problems


def test_her_state_is_saved_as_india_post_spells_it(pin_directory):
    """Her listing's delivery area is her state's PIN codes, found by India Post's name for her state."""
    profile, problems = read_shop({**SHOP_FORM, "state": " ap "}, NOW)
    assert problems == [] and profile.shop.address.state == "Andhra Pradesh"


def test_a_state_india_post_does_not_know_is_refused_never_guessed(pin_directory):
    profile, problems = read_shop({**SHOP_FORM, "state": "Andhra"}, NOW)
    assert profile is None and any(problem.startswith("State:") for problem in problems), problems


def test_a_pin_code_india_post_lists_only_in_another_state_is_refused(pin_directory):
    profile, problems = read_shop({**SHOP_FORM, "pin_code": "500001"}, NOW)
    assert profile is None and any("Telangana" in problem for problem in problems), problems


def test_a_new_pin_code_india_post_does_not_list_yet_is_kept(pin_directory):
    """India Post's list is a month old at most; a code it lacks is no sign of another state."""
    profile, problems = read_shop({**SHOP_FORM, "pin_code": "522999"}, NOW)
    assert problems == [] and profile.shop.address.pin_code == "522999"


def test_a_shop_name_in_telugu_still_gets_a_sound_provider_id():
    """Review, 1 Dec: a name with no English letters made the id "-92b507"."""
    profile, problems = read_shop({**SHOP_FORM, "shop_name": "లక్ష్మి ఫుడ్స్"}, NOW)
    assert problems == [] and re.fullmatch(r"shop-[0-9a-f]{6}", profile.shop.provider_id)


def test_her_provider_id_is_made_at_random_and_kept_afterwards():
    """Review, 1 Dec: a tag hashed from her phone number let anyone test a guessed number against it. ONDC
    knows her shop by this id, so a later save keeps it, whatever her shop is called by then."""
    first, _ = read_shop(SHOP_FORM, NOW)
    second, _ = read_shop(SHOP_FORM, NOW)
    assert first.shop.provider_id != second.shop.provider_id
    renamed, _ = read_shop({**SHOP_FORM, "shop_name": "Lakshmi Pickles"}, NOW, provider_id=first.shop.provider_id)
    assert renamed.shop.provider_id == first.shop.provider_id


def facts_from(kind: str, submitted: dict, detail: dict | None = None) -> dict:
    facts, problems = read_form(form_for(kind, detail or {}), submitted, TODAY)
    assert problems == [], problems
    return facts


def test_the_fssai_check_records_what_foscos_said():
    form = form_for("verify_fssai", {"number": "20123456789012"})
    assert form.link == FOSCOS and "20123456789012" in form.task
    assert facts_from("verify_fssai", {"fssai_verified": "yes"}) == {"fssai_verified": "yes"}
    assert facts_from("verify_fssai", {"fssai_verified": "no"}) == {"fssai_verified": "no"}


def test_the_fssai_check_records_which_number_was_checked():
    """What FoSCoS said holds only for that number: if hers changes later, the bot asks for another check
    (agent/planner.py)."""
    assert facts_from("verify_fssai", {"fssai_verified": "yes"}, {"number": "10015022003936"}) == {
        "fssai_checked": "10015022003936", "fssai_verified": "yes"}


def test_a_choice_that_is_not_offered_is_refused():
    facts, problems = read_form(form_for("verify_fssai", {}), {"fssai_verified": "maybe"}, TODAY)
    assert facts == {} and len(problems) == 1


def test_a_new_fssai_number_needs_all_14_digits_and_counts_as_verified():
    assert facts_from("register_fssai", {"fssai_number": "2012 3456 7890 12"}) == {
        "fssai_number": "20123456789012", "fssai_verified": "yes", "fssai_checked": "20123456789012"}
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


# Her label as the reader left it in the live test of 2 Dec: Chilli was lost from "Mustard, Chilli Powder".
MISREAD = replace(GOOD_LABEL, food_name_front="mango pickle",
                  ingredients=("Green Mango (66.5%)", "Edible Common Salt", "Mustard Powder", "Preservative (INS 211)"),
                  allergen_statement="", address_prefix="Manufactured by",
                  address_text="Lakshmi Home Foods, 2-14 Main Road, Guntur 522002")
LINES = {"food_name": "mango pickle",
         "ingredients": "Green Mango (66.5%), Edible Common Salt, Mustard Powder, Preservative (INS 211)",
         "allergen_line": "", "maker_address": "Lakshmi Home Foods, 2-14 Main Road, Guntur 522002"}


def label_case(reading: LabelReading = MISREAD, facts: dict | None = None) -> Case:
    return Case("c1", "m1", reading=reading,
                facts=MappingProxyType({k: Fact(v, Source.HELPER) for k, v in (facts or {}).items()}))


def changed(submitted: dict, current: dict = LINES) -> tuple[dict, list]:
    return read_form(form_for("label_change", {}), submitted, TODAY, current)


def test_a_label_change_shows_every_line_the_reader_copied_as_her_label_has_it_now():
    """Live test, 2 Dec: the reader lost Chilli from "Mustard, Chilli Powder", and "Change" let the helper
    edit only the allergen line, so the wrong ingredients could not be fixed."""
    form = form_for("label_change", {})
    assert [field.name for field in form.fields] == ["food_name", "ingredients", "allergen_line", "maker_address"]
    assert current_answers(form, label_case()) == LINES


def test_only_the_lines_a_helper_changes_are_saved_and_reach_her_label():
    fixed = {**LINES, "ingredients": "Green Mango (66.5%), Edible Common Salt, Mustard, Chilli Powder, "
                                     "Preservative (INS 211)"}
    assert changed(fixed) == ({"ingredients": fixed["ingredients"]}, [])
    assert "Chilli Powder" in merge(label_case(facts={"ingredients": fixed["ingredients"]})).ingredients


@pytest.mark.parametrize("submitted", [LINES, {**LINES, "food_name": "  mango   pickle "}], ids=["as-is", "spaces"])
def test_a_label_change_saved_with_nothing_changed_saves_nothing(submitted):
    assert changed(submitted) == ({}, [])


def test_emptying_the_allergen_line_takes_it_off_her_label():
    current = {**LINES, "allergen_line": "Contains: milk"}
    assert changed({**current, "allergen_line": ""}, current) == ({"allergen_line": "none"}, [])
    case = label_case(replace(MISREAD, allergen_statement="Contains: milk"), {"allergen_line": "none"})
    assert merge(case).allergen_statement == ""


def test_a_changed_allergen_line_is_kept_as_typed():
    assert changed({**LINES, "allergen_line": " Contains: peanut, milk "}) == (
        {"allergen_line": "Contains: peanut, milk"}, [])


@pytest.mark.parametrize("line", ["Mustard", "Containsx: milk", "Contained milk", "May contain milk"])
def test_an_allergen_line_needs_the_word_contains(line):
    facts, problems = changed({**LINES, "allergen_line": line})
    assert facts == {} and len(problems) == 1 and "Contains" in problems[0]


@pytest.mark.parametrize("line", ["Allergen information: Contains wheat, milk", "ALLERGY ADVICE: contains peanuts"])
def test_an_allergen_line_as_packs_print_it_is_kept_as_the_label_rules_read_it(line):
    """Live run, 4 Dec: the form filled in her allergen line as her pack prints it, then refused it once the
    helper corrected it, because it did not start with "Contains". The label rules read the word anywhere."""
    assert changed({**LINES, "allergen_line": line}) == ({"allergen_line": line}, [])
    assert declared_groups(line)  # what the label rules then read from it


def test_her_ingredients_get_room_for_a_long_list_but_not_an_endless_one():
    long_list = ", ".join(f"Spice number {n}" for n in range(50))  # about 840 characters
    assert changed({**LINES, "ingredients": long_list}) == ({"ingredients": long_list}, [])
    facts, problems = changed({**LINES, "ingredients": "x" * 1001})
    assert facts == {} and "1000 characters" in problems[0]


@pytest.mark.parametrize("kind", ["unreadable_label", "maker_asked", "message_lost", "fssai_licence",
                                  "render_failed", "listing_error", "something_new"])
def test_tasks_done_outside_the_bot_only_need_marking_done(kind):
    form = form_for(kind, {})
    assert form.fields == () and form.task
    assert read_form(form, {}, TODAY) == ({}, [])


def test_the_task_for_a_label_that_was_not_sent_says_that_the_bot_sends_it():
    """Code review of #14, 14 Dec: the helper was told to send the label, but closing the task makes it again and
    sends it (tests/test_runtime.py), so she would get it twice."""
    task = form_for("label_delivery", {}).task
    assert "Mark this done" in task and "makes her label again and sends it" in task and "Send it to her" not in task


@pytest.mark.parametrize("typed", ["", "   ", "x" * 301, "bad\x00byte"])
def test_empty_overlong_or_odd_text_is_refused_with_a_plain_message(typed):
    facts, problems = changed({**LINES, "food_name": typed})
    assert facts == {} and len(problems) == 1 and "name on the front" in problems[0]


def test_a_task_naming_an_unknown_question_falls_back_to_marking_done():
    assert form_for("couldnt_understand", {"question": "q_gone"}).fields == ()


WEB_TASKS = [("couldnt_understand", {"question": "q_mrp"}), ("label_change", {}), ("maker_asked", {}),
             ("message_lost", {})]


@pytest.mark.parametrize(("kind", "detail"), WEB_TASKS, ids=[kind for kind, _ in WEB_TASKS])
def test_a_web_makers_task_says_to_write_to_her_as_she_has_no_number_to_call(kind, detail):
    """Live run, 4 Dec: her label-change task said "Call her", but a web chat maker has no phone number."""
    web, whatsapp = form_for(kind, detail, web=True), form_for(kind, detail)
    assert "Call" not in web.task and '"Write to her" box' in web.task
    assert "Call" in whatsapp.task and "Write to her" not in whatsapp.task
    assert web.fields == whatsapp.fields  # only the words change, never what is saved


@pytest.mark.parametrize("typed", ["no", "nahi"])
def test_a_helper_who_types_no_for_her_fssai_number_saves_nothing(typed):
    """CodeRabbit on #16: "no" was saved as her FSSAI number "none". Only her own answer opens the registration help."""
    form = form_for("couldnt_understand", {"question": "q_fssai"})
    field = form.fields[0]
    facts, problems = read_form(form, {field.name: typed}, TODAY)
    assert facts == {} and problems


def test_a_bare_shelf_life_number_in_the_console_form_is_days():
    """The form asks for days, so "90" is 90 days there; in her chat a bare number is asked again for its unit."""
    assert facts_from("shelf_life_test", {"shelf_life_basis": "lab", "shelf_life_days": " 90 "}) == {
        "shelf_life_basis": "lab", "shelf_life_days": "90"}

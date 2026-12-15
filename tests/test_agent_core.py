"""Conversation scenarios for the pure decision core: one event in, new case and commands out."""
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from conftest import GOOD_LABEL

from angatlo.agent.core import step
from angatlo.agent.draft import merge
from angatlo.agent.events import (
    ButtonIn,
    HelperResolved,
    Intent,
    LabelRead,
    OpenHandoff,
    PhotoIn,
    Purge,
    ReadFailed,
    ReadLabel,
    RecordBatch,
    Rendered,
    RenderFailed,
    RenderLabel,
    Say,
    SendLabel,
    StartTimer,
    SubmitFailed,
    SubmitListing,
    Submitted,
    TextIn,
    TimerFired,
    Validated,
    ValidateListing,
    ValidatorDown,
)
from angatlo.agent.messages import HANDOFF_TOPICS, ITEM_TOPICS, MAX_BUTTONS, MAX_TITLE, MESSAGES, topic
from angatlo.agent.planner import batch_of, readback_tag, submit_key
from angatlo.agent.policy import DEFAULT_POLICY
from angatlo.agent.state import Case, Source, Stage, with_fact, without_facts
from angatlo.models import LabelReading
from angatlo.rules.items import ITEM_KEYS

NOW = datetime(2026, 12, 3, 10, 0)
SAMBAR = LabelReading(food_name_front="Sambar Podi",
                      ingredients=("Coriander", "Red chilli", "Toor dal", "Chana dal", "Cumin", "Asafoetida"),
                      veg_mark="veg", address_prefix="Manufactured by",
                      address_text="Sri Lakshmi Home Foods, 4-12 Temple Street, Guntur 522002",
                      net_quantity="200 g", mrp_text="MRP Rs 90", storage="Store in a cool, dry place",
                      languages=("Telugu",))


def run(case, *events):
    commands = []
    for event in events:
        result = step(case, event, NOW)
        case = result.case
        commands.extend(result.commands)
    _assert_whatsapp_limits(commands)
    return case, commands


def _assert_whatsapp_limits(commands):
    for c in commands:
        if isinstance(c, Say):
            assert c.message in MESSAGES, c.message
            assert len(c.buttons) <= MAX_BUTTONS
            assert all(b.title in MESSAGES and len(MESSAGES[b.title]) <= MAX_TITLE for b in c.buttons)


def said(commands):
    return [c.message for c in commands if isinstance(c, Say)]


def last_buttons(commands):
    return [b.id for b in next(c for c in reversed(commands) if isinstance(c, Say) and c.buttons).buttons]


def answer(value):
    return TextIn(text=value, answer=value)


def start():
    return Case(case_id="c1", maker_id="m1")


def consented():
    case, _ = run(start(), TextIn(text="hi"), ButtonIn(f"G0:yes:{DEFAULT_POLICY.consent_version}"))
    return case


def read_and_categorised():
    case, _ = run(consented(), PhotoIn("p1"), PhotoIn("p2"), TimerFired("photos_settled"), LabelRead(SAMBAR),
                  ButtonIn("A:q_category:spice_mix"))
    return case


def confirmed(case, value):
    return run(case, answer(value), ButtonIn("RB:yes"))


def test_first_message_gets_the_guide_then_the_consent_question_with_two_buttons():
    """WhatsApp no longer tells a bot that a chat was opened (Meta removed that event in March 2026), so the
    guide answers her first message, whatever it is."""
    case, commands = run(start(), TextIn(text="hi"))
    assert case.stage == Stage.CONSENT
    assert said(commands) == ["guide", "welcome_consent"]
    assert last_buttons(commands) == [f"G0:yes:{DEFAULT_POLICY.consent_version}", "G0:no"]


def test_help_sends_the_guide_then_her_current_question_and_keeps_her_place():
    case = read_and_categorised()
    again, commands = run(case, TextIn(text="help", intent=Intent.HELP))
    assert said(commands) == ["guide", "ask_fssai"]
    assert (again.pending, again.facts, again.misreads) == (case.pending, case.facts, case.misreads)


def test_help_as_her_first_message_sends_the_guide_once():
    case, commands = run(start(), TextIn(text="help", intent=Intent.HELP))
    assert case.stage == Stage.CONSENT
    assert said(commands) == ["guide", "welcome_consent"]


def test_start_repeats_her_current_step_and_is_never_taken_as_her_answer():
    case = read_and_categorised()
    again, commands = run(case, TextIn(text="/start", answer="/start", intent=Intent.START))
    assert said(commands) == ["ask_fssai"]
    assert (again.pending, again.proposed, again.misreads) == (case.pending, None, case.misreads)


def test_saying_no_to_consent_closes_the_case():
    case, commands = run(start(), TextIn(text="hi"), ButtonIn("G0:no"))
    assert case.stage == Stage.CLOSED
    assert said(commands)[-1] == "goodbye"


def test_photos_are_grouped_before_one_read():
    case, commands = run(consented(), PhotoIn("p1"), PhotoIn("p2"))
    assert [c for c in commands if isinstance(c, StartTimer)][-1] == StartTimer("photos_settled", 8)
    case, commands = run(case, TimerFired("photos_settled"))
    assert case.stage == Stage.READING
    assert ReadLabel(("p1", "p2")) in commands


def test_blurry_photo_is_rejected_before_any_ai_runs():
    case, commands = run(consented(), PhotoIn("p1", problem="blurry"))
    assert case.photo_ids == ()
    assert said(commands) == ["photo_problem"]
    assert not any(isinstance(c, ReadLabel) for c in commands)


def test_reading_gives_a_summary_then_asks_the_product_type():
    case, commands = run(consented(), PhotoIn("p1"), TimerFired("photos_settled"), LabelRead(SAMBAR))
    assert said(commands)[-2:] == ["summary", "ask_category"]
    assert case.pending == "q_category"


@pytest.mark.parametrize("kind, expected", [
    ("resolve:additives", "the additives on your label"), ("resolve:address", "your name and address on your label"),
    ("verify_fssai", "checking your FSSAI number"), ("resolve:something_new", "your case"),
])
def test_a_helper_task_names_what_the_helper_works_on(kind, expected):
    """Live test, 1 Dec: a helper task for her additives told her only "a helper will help with your case"."""
    assert topic(kind) == expected


def test_every_label_item_has_a_name_for_its_helper_task():
    assert set(ITEM_TOPICS) == set(ITEM_KEYS)


def waiting_for_fssai():
    return replace(read_and_categorised(), stage=Stage.WAITING, pending=None, open_handoffs=frozenset({"verify_fssai"}))


def told_over(case, timed_events):
    """What she is told when each event comes the given number of seconds after NOW."""
    told = []
    for seconds, event in timed_events:
        result = step(case, event, NOW + timedelta(seconds=seconds))
        case, told = result.case, told + said(result.commands)
    return told


def test_a_burst_of_photos_while_a_helper_works_gets_one_reply():
    """Live test, 1 Dec: ten photos sent while her FSSAI number was being checked got ten copies of
    "A helper is still working on checking your FSSAI number"."""
    assert told_over(waiting_for_fssai(), [(2 * n, PhotoIn(f"p{n}")) for n in range(10)]) == ["waiting"]


def test_a_message_after_a_pause_is_answered_again():
    pause = DEFAULT_POLICY.burst_seconds + 1
    assert told_over(waiting_for_fssai(), [(0, TextIn(text="hi")), (pause, TextIn(text="any news?"))]) == [
        "waiting", "waiting"]


def test_stickers_before_any_photo_get_one_request_for_photos():
    """Live test, 1 Dec: four stickers, which reach the bot as empty texts, got four copies of "Please send
    clear photos of your label"."""
    assert told_over(consented(), [(n, TextIn(text="")) for n in range(4)]) == ["ask_photos"]


def test_a_question_she_has_not_answered_is_always_asked_again():
    """The quiet is for messages that only say where her case stands, never for a question she must answer."""
    first = step(read_and_categorised(), TextIn(text="hmm"), NOW)
    second = step(first.case, TextIn(text="hmm"), NOW + timedelta(seconds=1))
    assert said(first.commands) and said(second.commands)


def asked_for_batch():
    return replace(read_and_categorised(), stage=Stage.ASKING, pending="q_batch", proposed=None)


def test_she_is_told_the_batch_number_made_for_her():
    """Live test, 1 Dec: "New batch" moved on to the next question without saying the number it made."""
    _, commands = run(asked_for_batch(), ButtonIn("A:q_batch:new"))
    told = next(c for c in commands if isinstance(c, Say) and c.message == "batch_made")
    assert told.params["batch"] == "SP-261203-1530"  # 10:00 UTC is 3:30 pm in India


def test_a_batch_made_after_midnight_in_india_carries_indias_date():
    """At 1:30 am in India on 4 Dec it is still 3 Dec in UTC, the bot's clock."""
    result = step(asked_for_batch(), ButtonIn("A:q_batch:new"), datetime(2026, 12, 3, 20, 0, tzinfo=UTC))
    assert result.case.fact("batch") == "SP-261204-0130"


def test_two_lots_started_on_one_day_get_their_own_batch_numbers():
    """CodeRabbit, 5 Dec: each new batch of a day was numbered "-1", so a second lot made that day took the first
    one's place in her batch log, with its packing date and shelf life."""
    morning = step(asked_for_batch(), ButtonIn("A:q_batch:new"), datetime(2026, 12, 3, 4, 0, tzinfo=UTC))
    evening = step(asked_for_batch(), ButtonIn("A:q_batch:new"), datetime(2026, 12, 3, 12, 15, tzinfo=UTC))
    assert (morning.case.fact("batch"), evening.case.fact("batch")) == ("SP-261203-0930", "SP-261203-1745")


def test_a_typed_answer_is_not_read_back_as_heard():
    """Live test, 1 Dec: typed answers came back as "I heard: ...". The read-back fits typed and spoken alike."""
    assert "heard" not in MESSAGES["readback"]


def test_she_is_not_asked_about_additives_her_ingredients_already_named():
    """Live test, 1 Dec: she listed "acidity regulator INS 260" and "preservative INS 211" in her ingredients,
    then was asked "Do you add any preservative, colour or other additive?" all the same."""
    unread = replace(SAMBAR, ingredients=(), additives=(), unreadable=("ingredients", "additives"))
    case = replace(read_and_categorised(), reading=unread, retakes=DEFAULT_POLICY.max_retakes,
                   stage=Stage.ASKING, pending="q_ingredients", proposed=None)
    case, commands = run(case, answer("Coriander, chilli, acidity regulator INS 330, preservative INS 211"),
                         ButtonIn("RB:yes"))
    assert case.pending != "q_additives" and "ask_additives" not in said(commands)


def test_the_storage_line_is_quoted_without_a_stray_full_stop():
    """Live test, 1 Dec: "Keep the lid closed.'. Is that right?"."""
    text = MESSAGES["ask_storage"].format(storage=DEFAULT_POLICY.default_storage)
    assert ".'." not in text and text.endswith("Is that right?")


def test_the_storage_line_she_is_offered_fits_a_pouch_as_well_as_a_jar():
    """Live run, 4 Dec: her papad pouch was offered "Keep the lid closed", and a pouch has no lid."""
    storage = DEFAULT_POLICY.default_storage.lower()
    assert "lid" not in storage and "pack" in storage and storage.startswith("store in a cool, dry place")


def summary_of(reading):
    _, commands = run(consented(), PhotoIn("p1"), TimerFired("photos_settled"), LabelRead(reading))
    return next(c.params for c in commands if isinstance(c, Say) and c.message == "summary")


def test_the_summary_counts_a_part_the_reader_could_not_read_as_not_clear():
    """Live test, 1 Dec: the summary said "Not clear: 1", then asked for clearer photos of three parts it
    had counted as missing. A part the reader could not read may well be on her label."""
    before = summary_of(SAMBAR)
    after = summary_of(replace(SAMBAR, ingredients=(), unreadable=("ingredients",)))
    assert int(after["unclear"]) == int(before["unclear"]) + 1
    assert (after["missing"], after["total"]) == (before["missing"], before["total"])


def test_a_shelf_life_is_read_back_with_its_unit():
    """She may have said months; the read-back shows the days that will be printed, so she can change them."""
    case = replace(read_and_categorised(), stage=Stage.ASKING, pending="q_shelf_days", proposed=None)
    _, commands = run(case, answer("360"))
    readback = next(c for c in commands if isinstance(c, Say) and c.message == "readback")
    assert readback.params["value"] == "360 days"


@pytest.mark.parametrize("question_id, typed, shown", [
    ("q_storage_text", "Store in a cool, dry place. Close the pack after opening.",
     "Store in a cool, dry place. Close the pack after opening"),
    ("q_mrp", "82", "₹82"),
    ("q_mrp", "82.", "₹82"),
    ("q_mrp", "1250.50", "₹1,250.50"),
    ("q_annual_sales", "300000", "₹3,00,000"),
    ("q_annual_sales", "12345678", "₹1,23,45,678"),
])
def test_a_read_back_shows_her_answer_with_one_full_stop_and_rupees_as_rupees(question_id, typed, shown):
    """Live run, 4 Dec: "...Close the pack after opening.. Is that correct?", and "I understood: 82." for her MRP.
    Rupees are grouped as on her price tags (₹3,00,000, review of 4 Dec). What is saved is still her answer as
    she gave it."""
    asked = replace(read_and_categorised(), stage=Stage.ASKING, pending=question_id, proposed=None)
    case, commands = run(asked, answer(typed))
    readback = next(c for c in commands if isinstance(c, Say) and c.message == "readback")
    assert (readback.params["value"], case.proposed) == (shown, typed)


def test_answers_are_read_back_before_they_count():
    case, commands = run(read_and_categorised(), answer("20123456789012"))
    assert said(commands) == ["readback"]
    assert "fssai_number" not in case.facts
    case, _ = run(case, ButtonIn("RB:yes"))
    assert case.facts["fssai_number"].value == "20123456789012"


def test_change_on_a_read_back_asks_again():
    case, commands = run(read_and_categorised(), answer("2012345"), ButtonIn("RB:no"))
    assert case.pending == "q_fssai"
    assert said(commands)[-1] == "ask_fssai"


def test_a_plain_yes_or_no_to_a_read_back_counts_as_its_button():
    """Live run, 4 Dec: she said "Yes, that is correct." to "I understood: 10015022003936. Is that correct?", was
    told "Sorry, I did not catch that" and asked for the number again. Only the Correct button worked."""
    case, _ = run(read_and_categorised(), answer("20123456789012"), TextIn(text="Yes, that is correct.", confirms=True))
    assert case.facts["fssai_number"].value == "20123456789012"
    case, commands = run(read_and_categorised(), answer("20123456789012"), TextIn(text="No", confirms=False))
    assert (case.pending, case.proposed, said(commands)[-1]) == ("q_fssai", None, "ask_fssai")


def test_a_yes_or_no_to_a_read_back_is_never_saved_as_her_answer():
    """The parser reads a reply against the question, so a "yes" to her food name's read-back was a new food name
    ("yes"), and a "no" to her additives' read-back chose "no additives"."""
    naming = replace(read_and_categorised(), stage=Stage.ASKING, pending="q_food_name", proposed=None)
    case, _ = run(naming, answer("Sambar Podi"), TextIn(text="yes", answer="yes", confirms=True))
    assert case.facts["food_name"].value == "Sambar Podi"
    adding = replace(read_and_categorised(), stage=Stage.ASKING, pending="q_additives", proposed=None)
    case, commands = run(adding, answer("citric acid"), TextIn(text="no", answer="none", confirms=False))
    assert ("additives" in case.facts, case.pending, said(commands)[-1]) == (False, "q_additives", "ask_additives")


def test_a_yes_with_nothing_to_confirm_is_not_understood():
    _, commands = run(read_and_categorised(), TextIn(text="yes", confirms=True))
    assert said(commands) == ["not_understood", "ask_fssai"]


def test_correct_on_an_older_read_back_never_confirms_the_answer_waiting_now():
    """CodeRabbit, 5 Dec: Correct on an earlier read-back confirmed the answer waiting for its own read-back, which
    she may never have seen read back (a misheard voice note, say). Now it repeats the read-back waiting."""
    case, commands = run(read_and_categorised(), answer("20123456789012"))
    older_correct, older_change = last_buttons(commands)
    case, _ = run(case, ButtonIn(older_correct), answer("9876543210"))
    case, commands = run(case, ButtonIn(older_correct))
    assert ("consumer_care" in case.facts, case.proposed, said(commands)) == (False, "9876543210", ["readback"])
    case, _ = run(case, ButtonIn(older_change))  # nor does an older Change drop the answer waiting
    assert ("consumer_care" in case.facts, case.proposed, case.pending) == (False, "9876543210", "q_care")
    case, _ = run(case, ButtonIn(last_buttons(commands)[0]))
    assert case.facts["consumer_care"].value == "9876543210"


def test_a_reply_not_understood_at_a_read_back_repeats_the_read_back():
    """Live run, 4 Dec: after "Sorry, I did not catch that" she was asked for her FSSAI number again, while the
    number she had given still waited for her yes."""
    case, commands = run(read_and_categorised(), answer("20123456789012"), TextIn(text="hmm"))
    assert (said(commands)[-2:], case.proposed) == (["not_understood", "readback"], "20123456789012")


# Her label as the reader read it in the live run of 4 Dec: all 14 digits of her FSSAI number, but no FSSAI logo.
LABELLED = replace(SAMBAR, fssai_number="10015022003936")
CHECKED_LABEL_NUMBER = HelperResolved("verify_fssai", {"fssai_checked": "10015022003936", "fssai_verified": "yes"})
# A helper's check of the number she gave, closed as the console closes it: with the number checked.
CHECKED_GIVEN_NUMBER = HelperResolved("verify_fssai", {"fssai_checked": "20123456789012", "fssai_verified": "yes"})


def labelled():
    return run(consented(), PhotoIn("p1"), TimerFired("photos_settled"), LabelRead(LABELLED),
               ButtonIn("A:q_category:spice_mix"))


def test_the_fssai_number_her_label_shows_is_offered_for_her_yes_not_asked_for_again():
    """Live run, 4 Dec: the reader read all 14 digits of her FSSAI number and only the logo was missing, yet she
    was asked to type the number."""
    case, commands = labelled()
    offer = [c for c in commands if isinstance(c, Say)][-1]
    assert (offer.message, dict(offer.params), case.proposed) == (
        "fssai_on_label", {"number": "10015022003936"}, "10015022003936")
    tag = readback_tag("q_fssai", "10015022003936")
    assert [b.id for b in offer.buttons] == [f"RB:yes:{tag}", f"RB:no:{tag}"]
    case, _ = run(case, TextIn(text="Yes", confirms=True))
    assert case.facts["fssai_number"].value == "10015022003936" and merge(case).fssai_logo


def test_no_to_the_number_on_her_label_asks_her_for_it_and_does_not_offer_it_again():
    case, commands = run(labelled()[0], ButtonIn("RB:no"))
    assert (case.pending, case.proposed, said(commands)[-1]) == ("q_fssai", None, "ask_fssai")
    case, commands = run(case, answer("2012345"), ButtonIn("RB:no"))
    assert said(commands)[-1] == "ask_fssai"


def test_a_reply_not_understood_at_her_labels_number_offers_it_again():
    case, commands = run(labelled()[0], TextIn(text="hmm"))
    assert said(commands) == ["not_understood", "fssai_on_label"] and case.proposed == "10015022003936"


def test_a_number_she_gives_after_another_was_checked_is_checked_before_her_label():
    """Live run, 4 Dec: a helper checked one number on FoSCoS, and a number she gave after it would have gone onto
    her label unchecked."""
    case, _ = run(labelled()[0], ButtonIn("RB:no"), answer("20123456789012"), ButtonIn("RB:yes"))
    case, commands = run(case, CHECKED_LABEL_NUMBER, answer("9876543211"), ButtonIn("RB:yes"))
    opened = [(c.kind, dict(c.detail)) for c in commands if isinstance(c, OpenHandoff)]
    assert opened == [("verify_fssai", {"number": "20123456789012"})]
    assert "fssai_verified" not in case.facts and "verify_fssai" in case.open_handoffs


def test_the_number_she_confirmed_is_checked_once():
    case, _ = run(labelled()[0], ButtonIn("RB:yes"))
    case, commands = run(case, CHECKED_LABEL_NUMBER, answer("9876543211"), ButtonIn("RB:yes"))
    assert not [c for c in commands if isinstance(c, OpenHandoff) and c.kind == "verify_fssai"]
    assert case.facts["fssai_verified"].value == "yes"


def test_a_check_closed_without_the_number_it_checked_is_done_again():
    """CodeRabbit, 5 Dec: a check closed before 4 Dec has no checked number, so it cannot vouch for the number her
    label prints now; a number she changed after it would have gone onto her label unchecked."""
    case, _ = run(labelled()[0], ButtonIn("RB:yes"))
    closed_before_4_dec = HelperResolved("verify_fssai", {"fssai_verified": "yes"})
    case, commands = run(case, closed_before_4_dec, answer("9876543211"), ButtonIn("RB:yes"))
    opened = [(c.kind, dict(c.detail)) for c in commands if isinstance(c, OpenHandoff)]
    assert opened == [("verify_fssai", {"number": "10015022003936"})]
    assert "fssai_verified" not in case.facts and "verify_fssai" in case.open_handoffs


def test_three_misheard_answers_hand_over_to_a_helper():
    misheard = TextIn(text="hmm", answer=None)
    case, commands = run(read_and_categorised(), misheard, misheard, misheard)
    assert any(isinstance(c, OpenHandoff) for c in commands)
    assert said(commands)[-1] == "helper_takes_over"


def test_failed_label_reading_retries_once_then_goes_to_a_helper():
    case, commands = run(consented(), PhotoIn("p1"), TimerFired("photos_settled"), ReadFailed("timeout"))
    assert commands.count(ReadLabel(("p1",))) == 2
    case, commands = run(case, ReadFailed("timeout"))
    assert case.stage == Stage.WAITING
    assert OpenHandoff("unreadable_label", {"photos": "1"}) in commands


@pytest.mark.parametrize("limit", ["day", "case"])
def test_a_read_a_spending_limit_refused_goes_to_a_helper_at_once_and_she_is_told_why(limit):
    """Reading again would only be refused again: a person reads her label, and she hears why, not just "a helper"."""
    case, commands = run(consented(), PhotoIn("p1"), PhotoIn("p2"), TimerFired("photos_settled"))
    case, commands = run(case, ReadFailed("BudgetReached", budget=limit))
    assert case.stage == Stage.WAITING and ReadLabel(("p1", "p2")) not in commands
    assert OpenHandoff("unreadable_label", {"photos": "2", "budget": limit}) in commands
    assert said(commands) == ["ai_budget_used", "helper_takes_over"]
    case, commands = run(case, HelperResolved("unreadable_label", {}))  # a helper marked it done: new photos, please
    assert case.stage == Stage.PHOTOS and said(commands) == ["ask_photos"]


def _through_label_questions():
    case, _ = confirmed(read_and_categorised(), "20123456789012")
    case, _ = confirmed(case, "9876543210")
    case, _ = run(case, ButtonIn("A:q_batch:new"))
    case, _ = confirmed(case, "2026-12-01")
    case, _ = run(case, ButtonIn("A:q_shelf_basis:own_trial"))
    return confirmed(case, "120")


def test_the_fssai_number_waits_for_a_helper_check_before_rendering():
    case, commands = _through_label_questions()
    assert case.stage == Stage.WAITING
    assert any(isinstance(c, OpenHandoff) and c.kind == "verify_fssai" for c in commands) or \
        "verify_fssai" in case.open_handoffs
    case, commands = run(case, CHECKED_GIVEN_NUMBER)
    assert case.stage == Stage.RENDERING
    assert any(isinstance(c, RenderLabel) for c in commands)


def test_a_maker_with_no_fssai_registration_is_told_what_to_do_next_and_a_helper_is_asked():
    """BUG-16: "I do not have one" was misheard until a helper was asked about "your last answer"."""
    case = read_and_categorised()
    assert case.pending == "q_fssai"
    case, commands = run(case, TextIn(text="I do not have one", answer="none"))
    assert case.stage == Stage.WAITING and "register_fssai" in case.open_handoffs
    assert said(commands)[0] == "register_fssai_steps"
    assert any(isinstance(c, OpenHandoff) and c.kind == "register_fssai" for c in commands)
    text = MESSAGES["register_fssai_steps"]
    assert "FoSCoS" in text and "1.5 crore" in text and "I do not apply" in text


def test_a_number_the_check_says_is_not_registered_gets_the_same_next_steps():
    case, _ = _through_label_questions()
    case, commands = run(case, HelperResolved("verify_fssai", {"fssai_checked": "20123456789012", "fssai_verified": "no"}))
    assert said(commands)[0] == "register_fssai_steps"


def test_a_question_a_helper_is_answering_is_not_asked_again_when_another_task_closes():
    """Live run, 4 Dec: she said she has a lab report, so a helper took over the nutrition values. When the FSSAI
    check closed first, she was asked about the lab report again."""
    no_nutrition = replace(GOOD_LABEL, nutrition_text="", nutrients=())
    case, commands = run(consented(), PhotoIn("p1"), TimerFired("photos_settled"), LabelRead(no_nutrition),
                         ButtonIn("A:q_category:pickle"))
    assert (case.pending, case.open_handoffs) == ("q_nutrition", frozenset({"verify_fssai"}))
    case, commands = run(case, ButtonIn("A:q_nutrition:have"))
    assert case.open_handoffs == frozenset({"verify_fssai", "nutrition_report"})

    case, commands = run(case, CHECKED_GIVEN_NUMBER)
    assert (case.stage, case.pending, said(commands)) == (Stage.WAITING, None, ["waiting"])

    values = "Per 100 g: Energy=250 kcal; Protein=2.5 g; Carbohydrate=10 g; Total sugars=1 g; Total fat=22 g"
    case, commands = run(case, HelperResolved("nutrition_report", {"nutrition": values}))
    assert case.stage == Stage.RENDERING and any(isinstance(c, RenderLabel) for c in commands)


def _rendered():
    case, _ = _through_label_questions()
    case, commands = run(case, CHECKED_GIVEN_NUMBER)
    render = next(c for c in commands if isinstance(c, RenderLabel))
    return run(case, Rendered(render.label_hash, "png1", "pdf1"))


def test_label_approval_is_tied_to_the_label_version():
    case, commands = _rendered()
    assert case.stage == Stage.LABEL_REVIEW
    assert SendLabel("png1", "pdf1") in commands
    stale, commands = run(case, ButtonIn("G1:000000000000"))
    assert stale.stage == Stage.LABEL_REVIEW
    assert said(commands) == ["label_ready"]


def test_a_label_that_failed_to_render_is_made_again_and_never_offered_for_approval():
    """BUG-01: the hash is kept before rendering, so a helper closing render_failed took it for a made label."""
    case, _ = _through_label_questions()
    case, commands = run(case, CHECKED_GIVEN_NUMBER)
    case, _ = run(case, RenderFailed("browser crashed"))
    assert case.stage == Stage.WAITING
    case, commands = run(case, HelperResolved("render_failed", {}))
    assert case.stage == Stage.RENDERING
    assert any(isinstance(c, RenderLabel) for c in commands)
    assert "label_ready" not in said(commands)
    assert case.label_png is None and case.label_pdf is None


def test_spoken_yes_at_a_gate_only_repeats_the_buttons():
    case, _ = _rendered()
    case, commands = run(case, TextIn(text="haan", answer="yes"))
    assert case.stage == Stage.LABEL_REVIEW
    assert said(commands) == ["label_ready"]


def _approved_label():
    case, commands = _rendered()
    return run(case, ButtonIn(last_buttons(commands)[0]))


def test_approving_her_label_keeps_its_batch_with_the_packing_date_and_shelf_life_she_gave():
    case, commands = _rendered()
    _, commands = run(case, ButtonIn(last_buttons(commands)[0]))
    assert [c for c in commands if isinstance(c, RecordBatch)] == [
        RecordBatch("SP-261203-1530", "2026-12-01", 120, case.label_hash or "")]


def _through_dates(packed, days):
    yes = ButtonIn("RB:yes")
    return run(read_and_categorised(), answer("20123456789012"), yes, answer("9876543210"), yes,
               ButtonIn("A:q_batch:new"), answer(packed), yes, ButtonIn("A:q_shelf_basis:own_trial"),
               answer(days), yes)


@pytest.mark.parametrize("packed, days, said_message", [
    ("2026-01-01", "120", "dates_expired"),  # use-by 1 May 2026, long gone on 3 Dec 2026
    ("2026-11-30", "2", "dates_expired"),  # use-by 2 Dec 2026, a day ago
])
def test_dates_that_make_an_expired_or_unpacked_batch_are_asked_again_not_labelled(packed, days, said_message):
    """BUG-07: these went all the way to a submitted listing."""
    case, commands = _through_dates(packed, days)
    assert said_message in said(commands)
    assert case.stage == Stage.ASKING and case.pending == "q_packing_date"
    assert case.fact("packing_date") is None and case.fact("shelf_life_days") is None


def test_her_shelf_life_is_asked_again_even_when_the_pack_prints_a_use_by_date():
    """Code review of #14, 14 Dec: the use-by date on her old pack filled the gap, so her shelf life was never asked
    again, and the batch on her new label was already past that date."""
    printed = replace(SAMBAR, mfg_or_pack_date="", use_by_or_expiry="Use by: 30/11/2026")
    yes = ButtonIn("RB:yes")
    case, _ = run(consented(), PhotoIn("p1"), TimerFired("photos_settled"), LabelRead(printed),
                  ButtonIn("A:q_category:spice_mix"), answer("20123456789012"), yes, answer("9876543210"), yes,
                  ButtonIn("A:q_batch:new"), answer("2026-12-01"), yes, ButtonIn("A:q_shelf_basis:own_trial"))
    case, commands = run(case, answer("1"), yes)  # use-by 2 Dec 2026, a day ago
    assert "dates_expired" in said(commands) and case.pending == "q_packing_date"
    case, _ = run(case, answer("2026-11-29"), yes)
    assert case.pending == "q_shelf_days"


def test_a_packing_date_after_today_is_asked_again_at_once():
    yes = ButtonIn("RB:yes")
    case, commands = run(read_and_categorised(), answer("20123456789012"), yes, answer("9876543210"), yes,
                         ButtonIn("A:q_batch:new"), answer("2026-12-04"), yes)  # a plan, not a batch
    assert "dates_in_future" in said(commands)
    assert case.pending == "q_packing_date" and case.fact("packing_date") is None


def test_a_batch_whose_dates_went_bad_before_she_approves_is_not_approved():
    case, commands = _rendered()
    stale = with_fact(case, "packing_date", "2026-01-01", Source.HELPER)
    after, commands = run(stale, ButtonIn(last_buttons(commands)[0]))
    assert not any(isinstance(c, RecordBatch) for c in commands)
    assert after.pending == "q_packing_date" and "dates_expired" in said(commands)


def test_a_label_whose_packing_date_she_did_not_give_keeps_no_batch():
    """Dates printed on her own pack are kept as printed, never parsed, so they give no dates to keep."""
    case, commands = _rendered()
    _, commands = run(without_facts(case, ("packing_date",)), ButtonIn(last_buttons(commands)[0]))
    assert not any(isinstance(c, RecordBatch) for c in commands)


def test_her_packing_date_beside_a_use_by_date_printed_on_her_pack_keeps_her_batch():
    """Review, 14 Dec: with only the use-by date printed she gives the packing date, and her batch was not recorded."""
    case, _ = _rendered()
    case = replace(without_facts(case, ("shelf_life_days",)),
                   reading=replace(case.reading, use_by_or_expiry="Use by: 31/03/2027"))
    assert batch_of(case) == RecordBatch("SP-261203-1530", "2026-12-01", 120, case.label_hash or "")
    month_only = replace(case, reading=replace(case.reading, use_by_or_expiry="Use by: 03/2027"))
    assert batch_of(month_only) is None  # no day is invented


def _approve_as_printed(packed_fact, packed, use_by):
    """Her label, approved on 3 Dec 2026, with these dates printed on her own pack and no shelf life from her."""
    case, commands = _rendered()
    case = without_facts(case, ("packing_date", "shelf_life_days"))
    if packed_fact:
        case = with_fact(case, "packing_date", packed_fact, Source.HELPER)
    case = replace(case, reading=replace(case.reading, mfg_or_pack_date=packed, use_by_or_expiry=use_by))
    return run(case, ButtonIn(last_buttons(commands)[0]))


@pytest.mark.parametrize("packed_fact, packed, use_by", [
    ("", "Pkd: 01/10/2026", "Use by: 01/11/2026"),  # both dates from her old pack, a month past
    ("2026-12-01", "", "Use by: 02/12/2026"),  # her packing date beside her pack's use-by date, a day past
])
def test_a_label_that_would_print_a_past_use_by_date_is_not_approved(packed_fact, packed, use_by):
    """CodeRabbit on #16: with no shelf life from her, the dates came from her pack and were never checked against
    today, so a batch already past its use-by date was approved and kept."""
    after, commands = _approve_as_printed(packed_fact, packed, use_by)
    assert not any(isinstance(c, RecordBatch) for c in commands)
    assert "dates_expired" in said(commands) and after.pending == "q_packing_date"


@pytest.mark.parametrize("packed_fact, packed, use_by, printed", [
    ("", "Pkd: 09/2026", "Use by: 11/2026", "11/2026"),  # all of November is past on 3 Dec
    ("2026-10-01", "", "Best before: Nov 2026", "11/2026"),
    ("", "Pkd: 10/2026", "Use by: 01/11/2026", "01/11/2026"),  # its packing day is not known, but it is past
    ("2026-12-01", "", "Use by: 01/11/2026", "01/11/2026"),  # the wrong way round, and past
])
def test_a_label_whose_printed_month_has_passed_is_not_approved(packed_fact, packed, use_by, printed):
    """CodeRabbit's re-check of #16: a date that names only a month was never checked, though its last day was gone.
    No day is made up for it: she is told the month."""
    after, commands = _approve_as_printed(packed_fact, packed, use_by)
    assert not any(isinstance(c, RecordBatch) for c in commands)
    assert "use_by_passed" in said(commands) and after.pending == "q_packing_date"
    assert [c.params["use_by"] for c in commands if isinstance(c, Say) and c.message == "use_by_passed"] == [printed]


def test_a_label_packed_in_a_month_still_to_come_is_not_approved():
    after, commands = _approve_as_printed("", "Pkd: 01/2027", "Use by: 06/2027")
    assert "dates_in_future" in said(commands) and after.pending == "q_packing_date"


@pytest.mark.parametrize("use_by", ["Use by: 12/2026", "Use by: 03/2027", "Best before 9 months from packing"])
def test_a_label_whose_printed_month_may_still_be_ahead_is_approved(use_by):
    _, commands = _approve_as_printed("", "Pkd: 12/2026", use_by)
    assert not {"use_by_passed", "dates_expired", "dates_in_future"} & set(said(commands))


def test_a_label_that_prints_a_use_by_date_still_ahead_is_approved_with_its_batch():
    after, commands = _approve_as_printed("", "Pkd: 01/12/2026", "Use by: 31/03/2027")
    assert "dates_expired" not in said(commands)
    assert [c.packed_on for c in commands if isinstance(c, RecordBatch)] == ["2026-12-01"]


@pytest.mark.parametrize("days", ["²", "3²"])
def test_a_shelf_life_that_is_not_plain_digits_keeps_no_batch_instead_of_crashing(days):
    """Code review, 6 Dec: "²" passes str.isdigit(), but int() refuses it."""
    case, _ = _rendered()
    assert batch_of(with_fact(case, "shelf_life_days", days, Source.MAKER)) is None


def test_price_below_the_lowest_safe_price_warns_and_asks_again():
    case, _ = _approved_label()
    case, _ = confirmed(case, "80")
    case, commands = confirmed(case, "70")
    assert "price_below_floor" in said(commands)
    assert case.pending == "q_selling_price"


@pytest.mark.parametrize("price", ["85", "150"])
def test_an_mrp_below_the_lowest_safe_price_is_asked_again_instead_of_going_round_in_circles(price):
    """14 Dec: at a cost of Rs 100 and an MRP of Rs 90, "choose a higher price" and "give Rs 90 or less" took turns,
    and no price she could give was accepted."""
    case, _ = _approved_label()
    approved = case.label_hash
    case, _ = confirmed(case, "100")
    case, commands = confirmed(case, price)
    assert said(commands)[-2:] == ["mrp_below_floor", "ask_mrp"] and case.pending == "q_mrp"
    case, commands = confirmed(case, "150")
    assert case.label_hash != approved and any(isinstance(c, RenderLabel) for c in commands)  # a new label to approve


def test_a_selling_price_above_the_mrp_on_her_label_is_flagged_at_once():
    """BUG-17: the price went on to a listing that a seller app would refuse, or sold above the printed MRP."""
    case, _ = _approved_label()
    mrp = Decimal(re.search(r"\d+(?:\.\d+)?", merge(case).mrp_text).group(0))
    case, _ = confirmed(case, "40")
    case, commands = confirmed(case, str(mrp + 10))
    assert "price_above_mrp" in said(commands) and case.pending == "q_selling_price"
    assert case.fact("selling_price") is None
    case, commands = confirmed(case, str(mrp))  # the MRP itself is allowed
    assert case.stage == Stage.PRICE_REVIEW


def _listing_being_saved():
    """The spice journey from her approved label to her test listing being saved."""
    case, _ = _approved_label()
    case, _ = confirmed(case, "40")
    case, commands = confirmed(case, "85")
    assert case.stage == Stage.PRICE_REVIEW
    case, _ = run(case, ButtonIn(last_buttons(commands)[0]))
    case, _ = confirmed(case, "300000")
    case, _ = run(case, ButtonIn("A:q_other_states:no"))
    case, commands = run(case, ButtonIn("A:q_gst_registered:no"))
    assert case.stage == Stage.VALIDATING
    listing = next(c for c in commands if isinstance(c, ValidateListing)).listing
    assert listing["radius"] == "state" and listing["category_id"] == "Masala & Seasoning"
    case, commands = run(case, Validated())
    assert case.stage == Stage.SUBMIT_REVIEW
    case, commands = run(case, ButtonIn(last_buttons(commands)[0]))
    assert any(isinstance(c, SubmitListing) for c in commands)
    return case


def test_the_final_approval_shows_her_the_whole_listing():
    """BUG-14: she was asked to submit a listing she had not seen."""
    case, _ = _approved_label()
    case, _ = confirmed(case, "40")
    case, commands = confirmed(case, "85.5")
    case, _ = run(case, ButtonIn(last_buttons(commands)[0]))
    case, _ = confirmed(case, "300000")
    case, _ = run(case, ButtonIn("A:q_other_states:no"))
    case, commands = run(case, ButtonIn("A:q_gst_registered:no"))
    case, commands = run(case, Validated())
    review = next(c for c in commands if c.__class__ is Say and c.message == "listing_passes")
    assert MESSAGES["listing_passes"].format(**review.params) == (  # read as she reads it
        "Your listing passes ONDC's checks. Please read it once more: Sambar Podi, 200 g. MRP Rs 90.00, your price "
        "Rs 85.50. FSSAI number 20123456789012. Batch number SP-261203-1530. It can reach buyers in your own state. "
        "Shall I submit it as a test listing? It will not go live on ONDC yet.")


@pytest.mark.parametrize("other_states, expected", [("no", "state"), ("yes", "india")])
def test_gst_registration_never_widens_the_area_she_chose(other_states, expected):
    """BUG-12: "no other states" plus "I have GST" gave a listing for all of India."""
    case, _ = _approved_label()
    case, _ = confirmed(case, "40")
    case, commands = confirmed(case, "85")
    case, _ = run(case, ButtonIn(last_buttons(commands)[0]))
    case, _ = confirmed(case, "300000")
    case, _ = run(case, ButtonIn(f"A:q_other_states:{other_states}"))
    case, commands = run(case, ButtonIn("A:q_gst_registered:yes"))
    assert case.fact("radius") == expected
    listing = next(c for c in commands if isinstance(c, ValidateListing)).listing
    assert listing["radius"] == expected


def test_a_failed_submission_is_tried_again_with_the_same_key_once_the_helper_is_done():
    """BUG-05: after the helper closed the task she was told "submitting" and nothing was ever sent."""
    case = _listing_being_saved()
    first_key = submit_key(case)
    case, commands = run(case, SubmitFailed("503"))
    assert case.stage == Stage.WAITING
    case, commands = run(case, HelperResolved("listing_error", {}))
    again = [c for c in commands if isinstance(c, SubmitListing)]
    assert len(again) == 1 and again[0].idempotency_key == first_key and case.stage == Stage.SUBMITTING
    case, commands = run(case, TextIn(text="/start", intent=Intent.START))  # a stuck case sends it again
    assert any(isinstance(c, SubmitListing) for c in commands)
    case, commands = run(case, Submitted("SANDBOX-1"))
    assert case.stage == Stage.SUBMITTED


def test_full_spice_journey_ends_submitted_in_test_mode():
    case, commands = run(_listing_being_saved(), Submitted("SANDBOX-1"))
    assert case.stage == Stage.SUBMITTED
    assert said(commands) == ["submitted", "freshness"]


def test_once_her_listing_is_saved_she_is_told_until_when_her_batch_may_be_sold_herself_and_online():
    """Packed on 1 Dec 2026 with 120 days' shelf life, so her label's use-by date is 31 Mar 2027. Online, FSSAI wants
    30% of the shelf life (36 days) or 45 days still left when it reaches the buyer: 36 days before is 23 Feb."""
    _, commands = run(_listing_being_saved(), Submitted("SANDBOX-1"))
    [told] = [c for c in commands if isinstance(c, Say) and c.message == "freshness"]
    assert dict(told.params) == {"batch": "SP-261203-1530", "use_by": "31/03/2027", "online_by": "23/02/2027"}


def test_without_the_packing_date_she_gave_she_is_told_only_that_her_listing_is_saved():
    _, commands = run(without_facts(_listing_being_saved(), ("packing_date",)), Submitted("SANDBOX-1"))
    assert said(commands) == ["submitted"]


def run_with(policy, case, *events):
    commands = []
    for event in events:
        result = step(case, event, NOW, policy)
        case = result.case
        commands.extend(result.commands)
    _assert_whatsapp_limits(commands)
    return case, commands


def _where_to_sell(sales, other_states, registered):
    case, _ = _approved_label()
    case, _ = confirmed(case, "40")
    case, commands = confirmed(case, "85")
    case, _ = run(case, ButtonIn(last_buttons(commands)[0]))
    case, _ = confirmed(case, sales)
    return run(case, ButtonIn(f"A:q_other_states:{other_states}"), ButtonIn(f"A:q_gst_registered:{registered}"))


@pytest.mark.parametrize("sales, other_states, registered, message", [
    ("300000", "yes", "yes", "radius_registered"),
    ("300000", "yes", "no", "radius_other_states"),
    ("5000000", "no", "no", "radius_over_threshold"),
    ("300000", "no", "no", "radius_pan_enrolment"),
])
def test_she_is_told_in_her_own_words_where_her_listing_can_reach(sales, other_states, registered, message):
    _, commands = _where_to_sell(sales, other_states, registered)
    assert message in said(commands)


def test_she_is_told_in_her_own_words_that_she_needs_an_fssai_licence():
    case, commands = _where_to_sell("20000000", "no", "no")
    assert "fssai_licence_needed" in said(commands)
    assert "fssai_licence" in case.open_handoffs


THIRD_PERSON = re.compile(r"\b(she|her|hers|herself)\b", re.IGNORECASE)


def test_no_message_to_her_speaks_of_her_as_she():
    """Live test, 2 Dec: she was told "Until then, listings stay in her state", a reason written for helpers
    and sent to her through a "{reason}" message."""
    texts = [*MESSAGES.values(), *HANDOFF_TOPICS.values(), *ITEM_TOPICS.values()]
    assert [text for text in texts if THIRD_PERSON.search(text)] == []
    assert [name for name, text in MESSAGES.items() if "{reason}" in text] == []


@pytest.mark.parametrize("courier, message", [(Decimal("0"), "price_review"), (Decimal("15"), "price_review_courier")])
def test_the_price_message_names_a_courier_cost_only_when_one_is_counted(courier, message):
    """Live test, 2 Dec: it said "after the app's commission and courier" though no courier cost was counted."""
    policy = replace(DEFAULT_POLICY, courier_per_unit=courier)
    case, _ = _approved_label()
    case, _ = run_with(policy, case, answer("40"), ButtonIn("RB:yes"), answer("85"))
    case, commands = run_with(policy, case, ButtonIn("RB:yes"))
    [review] = [c for c in commands if isinstance(c, Say) and c.message.startswith("price_review")]
    assert review.message == message
    assert ("courier" in review.params) == (courier > 0)
    assert "courier" not in MESSAGES["price_review"]


def test_known_listing_error_re_asks_the_matching_question():
    case, _ = _approved_label()
    case, _ = confirmed(case, "40")
    case, commands = confirmed(case, "85")
    case, _ = run(case, ButtonIn(last_buttons(commands)[0]))
    case, _ = confirmed(case, "300000")
    case, _ = run(case, ButtonIn("A:q_other_states:no"), ButtonIn("A:q_gst_registered:no"))
    case, commands = run(case, Validated(("@ondc/org/statutory_reqs_packaged_commodities.contact_details_consumer_care",)))
    assert "listing_needs_fix" in said(commands)
    assert case.pending == "q_care"


def test_an_old_button_in_any_stage_only_repeats_the_current_step():
    case = consented()
    for stale in ("G1:000000000000", "A:q_veg:veg", "RB:yes"):
        again, commands = run(case, ButtonIn(stale))
        assert again.stage == case.stage
        assert said(commands) == ["ask_photos"]


def test_asking_for_a_human_opens_a_handoff_without_losing_her_place():
    case = read_and_categorised()
    again, commands = run(case, TextIn(text="I want a helper", intent=Intent.HUMAN))
    assert again.pending == case.pending
    assert any(isinstance(c, OpenHandoff) and c.kind == "maker_asked" for c in commands)
    assert said(commands)[-1] == "human_requested"


def test_keeping_her_data_repeats_the_current_question():
    case = read_and_categorised()
    case, _ = run(case, TextIn(text="delete", intent=Intent.DELETE))
    case, commands = run(case, ButtonIn("DEL:no"))
    assert said(commands)[:2] == ["kept", "ask_fssai"]


def test_validator_down_retries_once_then_hands_over():
    case = Case(case_id="c1", maker_id="m1", stage=Stage.VALIDATING)
    case, commands = run(case, ValidatorDown("timeout"))
    assert any(isinstance(c, StartTimer) for c in commands)
    case, commands = run(case, ValidatorDown("timeout"))
    assert case.stage == Stage.WAITING
    assert any(isinstance(c, OpenHandoff) and c.kind == "listing_error" for c in commands)


def test_failed_render_hands_over_to_a_helper():
    case = Case(case_id="c1", maker_id="m1", stage=Stage.RENDERING, label_hash="abc")
    case, commands = run(case, RenderFailed("browser crashed"))
    assert case.stage == Stage.WAITING
    assert any(isinstance(c, OpenHandoff) and c.kind == "render_failed" for c in commands)


def test_a_maker_who_said_no_at_the_start_can_start_again():
    """It told her "Send 'hi' to start a new one", and 'hi' only repeated that."""
    closed, _ = run(start(), TextIn(text="hi"), ButtonIn("G0:no"))
    case, commands = run(closed, TextIn(text="hi"))
    assert case.stage == Stage.CONSENT
    assert said(commands) == ["guide", "welcome_consent"]
    case, _ = run(case, ButtonIn(f"G0:yes:{DEFAULT_POLICY.consent_version}"))
    assert case.stage == Stage.PHOTOS


def test_she_can_delete_her_data_after_saying_no_at_the_start():
    closed, _ = run(start(), TextIn(text="hi"), ButtonIn("G0:no"))
    case, commands = run(closed, TextIn(text="delete", intent=Intent.DELETE))
    assert said(commands) == ["confirm_delete"]
    _, commands = run(case, ButtonIn("DEL:yes"))
    assert Purge() in commands


def test_failed_submission_goes_to_a_helper():
    case, commands = run(Case(case_id="c1", maker_id="m1", stage=Stage.SUBMITTING), SubmitFailed("timeout"))
    assert case.stage == Stage.WAITING
    assert OpenHandoff("listing_error", {"errors": "timeout"}) in commands


def test_saying_new_for_the_batch_counts_as_the_new_batch_button():
    case, _ = confirmed(read_and_categorised(), "20123456789012")
    case, _ = confirmed(case, "9876543210")
    assert case.pending == "q_batch"
    case, _ = run(case, TextIn(text="new one", answer="new"))
    assert case.fact("batch") == "SP-261203-1530"


def test_delete_asks_first_then_purges():
    case, commands = run(read_and_categorised(), TextIn(text="delete my data", intent=Intent.DELETE))
    assert said(commands) == ["confirm_delete"]
    case, commands = run(case, ButtonIn("DEL:yes"))
    assert case.stage == Stage.CLOSED
    assert Purge() in commands
    assert case.facts == {}


@pytest.mark.parametrize("timer", ["photos_settled", "validate_retry", "something_else"])
def test_a_timer_from_an_earlier_stage_is_dropped_without_a_word(timer):
    """A real timer can fire after she has moved on (a photo came in as it fired); it must not repeat a message."""
    case, _ = run(consented(), PhotoIn("p1"), TimerFired("photos_settled"), LabelRead(SAMBAR))
    after, commands = run(case, TimerFired(timer))
    assert (after, commands) == (case, [])


def test_a_timer_on_a_closed_case_is_dropped_without_a_word():
    closed, _ = run(start(), TextIn(text="hi"), ButtonIn("G0:no"))
    assert run(closed, TimerFired("photos_settled")) == (closed, [])


def test_the_label_summary_reads_right_for_any_count():
    text = MESSAGES["summary"].format(total="15", fine="14", missing="1", unclear="0")
    assert "1 are" not in text and "Missing: 1" in text and "Fine: 14" in text


def test_she_hears_the_label_is_being_read_before_the_reading_starts():
    """The reading takes up to a minute, and the runtime carries out commands in order."""
    _, commands = run(consented(), PhotoIn("p1"), TimerFired("photos_settled"))
    told = next(i for i, command in enumerate(commands) if isinstance(command, Say) and command.message == "reading")
    read = next(i for i, command in enumerate(commands) if isinstance(command, ReadLabel))
    assert told < read


def test_a_retake_reads_only_her_new_photos_and_keeps_what_was_read_before():
    blurred = replace(SAMBAR, net_quantity="", unreadable=("net_qty",))
    case, commands = run(consented(), PhotoIn("p1"), PhotoIn("p2"), TimerFired("photos_settled"), LabelRead(blurred),
                         ButtonIn("A:q_category:spice_mix"))
    assert case.stage == Stage.PHOTOS and case.photo_ids == () and said(commands)[-1] == "retake_parts"
    case, commands = run(case, PhotoIn("p3"), TimerFired("photos_settled"))
    assert ReadLabel(("p3",)) in commands  # not p1 and p2 again
    case, _ = run(case, LabelRead(LabelReading(net_quantity="Net Wt. 200 g")))
    assert (case.reading.net_quantity, case.reading.food_name_front) == ("Net Wt. 200 g", "Sambar Podi")
    assert case.reading.unreadable == ()


HALF_READ_DATES = replace(GOOD_LABEL, use_by_or_expiry="BB 12/", unreadable=("dates",))


def test_a_part_read_only_in_half_is_photographed_again_not_passed():
    """Code review, 6 Dec: a use-by read only as "BB 12/", its part marked unreadable, passed on the half that was
    read, because the corrected reading forgot what was unreadable. The half-read date could reach her label."""
    case, commands = run(consented(), PhotoIn("p1"), TimerFired("photos_settled"), LabelRead(HALF_READ_DATES),
                         ButtonIn("A:q_category:pickle"))
    assert case.stage == Stage.PHOTOS and said(commands)[-1] == "retake_parts"


def test_the_summary_counts_a_half_read_part_as_not_clear():
    before, after = summary_of(GOOD_LABEL), summary_of(HALF_READ_DATES)
    assert int(after["unclear"]) == int(before["unclear"]) + 1


def test_once_her_retakes_are_used_a_half_read_part_is_asked_and_passes_on_her_answers():
    case, _ = run(consented(), PhotoIn("p1"), TimerFired("photos_settled"), LabelRead(HALF_READ_DATES))
    case = replace(case, retakes=DEFAULT_POLICY.max_retakes)  # her new photos read the same half each time
    case, _ = run(case, ButtonIn("A:q_category:pickle"))
    assert case.pending == "q_packing_date"
    case, _ = confirmed(case, "2026-12-01")
    case, _ = run(case, ButtonIn("A:q_shelf_basis:own_trial"))
    case, _ = confirmed(case, "120")
    assert (case.stage, case.pending) == (Stage.WAITING, None)  # for the FSSAI check, then her label
    assert merge(case).use_by_or_expiry.startswith("Use by: ")


def test_a_part_with_nothing_to_ask_is_not_photographed_again():
    """Her corrected label always carries English, so a language the reader could not tell needs no new photo."""
    unsure = replace(GOOD_LABEL, unreadable=("language",))
    _, commands = run(consented(), PhotoIn("p1"), TimerFired("photos_settled"), LabelRead(unsure),
                      ButtonIn("A:q_category:pickle"))
    assert "retake_parts" not in said(commands)


def test_a_word_sent_along_with_her_photos_gets_no_reminder():
    case, commands = run(consented(), PhotoIn("p1"), TextIn(text="sent"))
    assert "ask_photos" not in said(commands[1:]) and case.photo_ids == ("p1",)


def test_a_word_before_any_photo_gets_the_reminder():
    _, commands = run(consented(), TextIn(text="what now"))
    assert said(commands) == ["ask_photos"]


def _where(address, sales="2500000", registered="no"):
    from angatlo.agent.planner import _where_to_sell
    case = with_fact(with_fact(with_fact(with_fact(read_and_categorised(), "annual_sales", sales, Source.MAKER),
                                         "sells_other_states", "no", Source.MAKER),
                               "gst_registered", registered, Source.MAKER),
                     "maker_address", address, Source.MAKER)
    return _where_to_sell(case)


def test_her_state_is_read_from_her_address_and_a_lower_limit_state_needs_registration_at_rs_25_lakh():
    case, said_now = _where("7 Main Road, Hyderabad, Telangana 500001")
    assert [s.message for s in said_now] == ["radius_over_threshold"]


@pytest.mark.parametrize("sales, message", [("1000000", "radius_pan_enrolment"), ("1200000", "radius_over_threshold")])
def test_a_state_with_the_rs_10_lakh_limit_is_held_to_it(sales, message):
    _, said_now = _where("12 Circular Road, Dimapur, Nagaland 797112", sales)
    assert [s.message for s in said_now] == [message]


@pytest.mark.parametrize("sales, unsure", [("1000000", []), ("1200000", ["gst_state_unknown"]),
                                           ("2500000", ["gst_state_unknown"]), ("4000000", ["gst_state_unknown"])])
def test_an_address_with_no_state_in_it_gets_a_note_about_the_lower_limit_states(sales, unsure):
    """The note starts at the lowest limit, Rs 10 lakh, not at Rs 20 lakh."""
    _, said_now = _where("7 Main Road, Hyderabad 500001", sales)
    assert [s.message for s in said_now] == ["radius_pan_enrolment", *unsure]


@pytest.mark.parametrize("sales, registered, message", [
    ("2500000", "yes", "radius_registered_state"), ("5000000", "no", "radius_over_threshold")])
def test_a_maker_whose_answer_a_lower_limit_cannot_change_gets_no_note_about_it(sales, registered, message):
    """She has GST registration, or needs it in every State."""
    _, said_now = _where("7 Main Road, Hyderabad 500001", sales, registered)
    assert [s.message for s in said_now] == [message]


def test_a_state_with_the_usual_limit_gets_no_note():
    _, said_now = _where("4-12 Temple Street, Guntur, Andhra Pradesh 522002")
    assert [s.message for s in said_now] == ["radius_pan_enrolment"]

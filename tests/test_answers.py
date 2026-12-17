from datetime import date

import pytest

from angatlo.agent.events import Intent
from angatlo.agent.questions import QUESTIONS
from angatlo.runtime.answers import RuleAnswerParser

PARSER = RuleAnswerParser()
TODAY = date(2026, 12, 3)


def parse(question_id: str, text: str) -> str | None:
    return PARSER.parse(text, QUESTIONS[question_id], TODAY)


@pytest.mark.parametrize("text", [
    "My FSSAI number is 2012 3456 7890 12",
    "౨౦౧౨౩౪౫౬౭౮౯౦౧౨",  # Telugu digits
    "२०१२३४५६७८९०१२",  # Devanagari digits
])
def test_fssai_number_is_read_in_any_script(text):
    assert parse("q_fssai", text) == "20123456789012"


def test_no_digits_means_no_fssai_answer():
    assert parse("q_fssai", "I don't know") is None


@pytest.mark.parametrize("text, expected", [
    ("40", "40"), ("Rs 85.50", "85.50"), ("3 lakh", "300000"), ("1.5 lakh", "150000"),
    ("3,00,000", "300000"), ("120 days", "120"), ("about 3 lakh rupees a year", "300000"),
])
def test_amounts_handle_lakhs_and_indian_commas(text, expected):
    assert parse("q_annual_sales", text) == expected


def test_no_number_is_not_an_amount():
    assert parse("q_unit_cost", "I am not sure") is None


@pytest.mark.parametrize("text, expected", [
    ("120", "120"), ("120 days", "120"), ("12 months", "360"), ("12months", "360"), ("6 to 8 months", "180"),
    ("1 year", "365"), ("1.5 years", "547"), ("2 weeks", "14"), ("6 నెలలు", "180"), ("6 महीने", "180"),
])
def test_a_shelf_life_in_weeks_months_or_years_is_counted_in_days(text, expected):
    """Live test, 1 Dec: "12 months" was read back as "12" and, confirmed, would have been saved as 12 days.
    A week counts 7 days, a month 30 and a year 365; the read-back shows her the days."""
    assert parse("q_shelf_days", text) == expected


@pytest.mark.parametrize("text", ["1 year 6 months", "1 nela 15 rojulu", "about six months", "40 years", "0 days"])
def test_a_shelf_life_that_is_mixed_unclear_or_impossible_is_asked_again(text):
    assert parse("q_shelf_days", text) is None


@pytest.mark.parametrize("text, expected", [
    ("1/12/2026", "2026-12-01"), ("01-12-2026", "2026-12-01"), ("1.12.26", "2026-12-01"),
    ("2026-12-01", "2026-12-01"), ("today", "2026-12-03"), ("packed it aaj", "2026-12-03"),
    ("yesterday", "2026-12-02"),
])
def test_dates_are_read_day_first(text, expected):
    assert parse("q_packing_date", text) == expected


def test_impossible_date_is_not_understood():
    assert parse("q_packing_date", "31/02/2026") is None


@pytest.mark.parametrize("text", ["yes", "Haan ji", "అవును", "हाँ"])
def test_yes_words_choose_yes(text):
    assert parse("q_other_states", text) == "yes"


@pytest.mark.parametrize("text", ["no", "nahi", "లేదు", "नहीं"])
def test_no_words_choose_no(text):
    assert parse("q_gst_registered", text) == "no"


def test_no_inside_another_word_is_not_a_no():
    assert parse("q_gst_registered", "I know it") is None


@pytest.mark.parametrize("text", [
    "yes", "Yes, that is correct.", "correct", "That's right", "ok", "Haan ji, sahi hai", "ಹೌದು", "ಸರಿ", "అవును",
    "Yes, the number is correct, thank you.", "YES!", "ok fine", "it is correct", "all correct",
    "Correct, thank you.", "yes, the address is correct",
])
def test_a_plain_yes_to_a_read_back_confirms_it(text):
    """Live run, 4 Dec: a spoken "Yes, that is correct." to "I understood: 10015022003936. Is that correct?" was
    not understood."""
    assert PARSER.confirmation(text) is True


@pytest.mark.parametrize("text", [
    "no", "No, that's wrong.", "not correct", "galat hai", "ಇಲ್ಲ", "no, ok", "nahi ji", "No, wrong.",
    "that's not right",
])
def test_a_plain_no_to_a_read_back_asks_again(text):
    """A no, a wrong or a yes with a no: being asked again costs her one answer, a wrong yes costs her label."""
    assert PARSER.confirmation(text) is False


@pytest.mark.parametrize("text", [
    "", "   ", "hmm", "thank you", "yes but the last digit is 7", "no, it is 10015022003937",
    "Sambar Podi", "yes no", "yes, no",
])
def test_anything_more_than_a_plain_yes_or_no_is_read_as_her_answer(text):
    assert PARSER.confirmation(text) is None


@pytest.mark.parametrize("text", [
    "correct it", "Correct this.", "please correct it", "Please correct.", "correct the price", "Ok, correct that",
])
def test_correct_as_a_request_to_change_is_a_no(text):
    """Review, 4 Dec: "correct it" counted as a yes, because "correct" is a yes word and "it" a filler word. So the
    value she asked to change would have gone onto her label. Now she is asked again."""
    assert PARSER.confirmation(text) is False


@pytest.mark.parametrize("text", ["correct address, please", "Correct number", "correct price"])
def test_correct_right_before_a_field_is_neither_a_yes_nor_a_no(text):
    """CodeRabbit, 5 Dec: "correct address, please" counted as a yes. It may say the address is correct, or ask
    for it to be corrected, so neither is taken and the read-back comes again."""
    assert PARSER.confirmation(text) is None


@pytest.mark.parametrize("text", ["is it correct?", "Is that right", "is it fine", "Correct?", "Right?"])
def test_a_question_back_is_neither_a_yes_nor_a_no(text):
    """She asks instead of answering, so the read-back comes again for her answer."""
    assert PARSER.confirmation(text) is None


@pytest.mark.parametrize("text", ["not wrong", "It's not incorrect.", "galat nahi hai", "ತಪ್ಪು ಇಲ್ಲ", "tappu ledu"])
def test_not_wrong_is_neither_a_yes_nor_a_no(text):
    """ "Not wrong", or "ತಪ್ಪು ಇಲ್ಲ" (no mistake), most likely means yes. Read as a no, it asked her the question
    again each time she said it. Now the read-back comes again, and after three tries a helper takes over."""
    assert PARSER.confirmation(text) is None


@pytest.mark.parametrize("text, expected", [
    ("it is veg", "veg"), ("non veg", "non-veg"), ("yes", "veg"), ("no", "non-veg"),
])
def test_veg_question(text, expected):
    assert parse("q_veg", text) == expected


@pytest.mark.parametrize("text, expected", [
    ("sambar powder", "spice_mix"), ("avakaya pickle", "pickle"), ("murukku", "snack"),
])
def test_product_type_from_everyday_words(text, expected):
    assert parse("q_category", text) == expected


def test_phone_number_for_consumer_care_drops_the_country_code():
    assert parse("q_care", "call +91 98765 43210") == "9876543210"


def test_email_for_consumer_care():
    assert parse("q_care", "care@lakshmi.in") == "care@lakshmi.in"


@pytest.mark.parametrize("text, expected", [
    ("200 g", "200 g"), ("200 grams", "200 g"), ("1 kg", "1 kg"), ("500ml", "500 ml"),
])
def test_net_quantity_keeps_a_standard_unit(text, expected):
    assert parse("q_net_qty", text) == expected


def test_net_quantity_without_a_unit_is_not_understood():
    assert parse("q_net_qty", "200") is None


def test_batch_new_word_chooses_a_new_batch():
    assert parse("q_batch", "make a new one") == "new"


def test_free_text_is_trimmed():
    assert parse("q_food_name", "  Sambar powder ") == "Sambar powder"


def test_blank_text_is_not_an_answer():
    assert parse("q_food_name", "   ") is None


@pytest.mark.parametrize("question_id, text", [
    ("q_other_states", "nahi ji"), ("q_other_states", "not correct"), ("q_other_states", "no, ok"),
    ("q_veg", "not veg"),
])
def test_mixed_or_negated_answers_are_asked_again(question_id, text):
    assert parse(question_id, text) is None


@pytest.mark.parametrize("question_id, text, expected", [
    ("q_veg", "pure veg, no egg", "veg"),
    ("q_shelf_basis", "no lab report", "none"),
    ("q_shelf_basis", "not tested in lab", "none"),
    ("q_nutrition", "I do not have", "not_yet"),
    ("q_nutrition", "I don’t have", "not_yet"),
])
def test_negation_is_respected(question_id, text, expected):
    assert parse(question_id, text) == expected


def test_a_long_additive_answer_is_kept_as_her_words():
    assert parse("q_additives", "no, I add citric acid") == "no, I add citric acid"


def test_amount_written_next_to_a_unit():
    assert parse("q_selling_price", "250rs") == "250"


def test_zero_is_not_an_amount():
    assert parse("q_unit_cost", "0") is None


@pytest.mark.parametrize("text", ["not today", "1/1/2030", "1/1/2001"])
def test_negated_future_or_very_old_dates_are_asked_again(text):
    assert parse("q_packing_date", text) is None


def test_a_packing_date_after_today_is_asked_again_and_today_still_works():
    """BUG-07: a batch not yet packed is a plan, not a batch."""
    assert parse("q_packing_date", "4/12/2026") is None
    assert parse("q_packing_date", "3/12/2026") == "2026-12-03"


def test_fssai_number_needs_all_fourteen_digits():
    assert parse("q_fssai", "2012345678901") is None


def test_quantity_with_a_thousands_comma():
    assert parse("q_net_qty", "1,000 g") == "1000 g"


def test_a_number_that_cannot_be_an_indian_mobile_is_rejected():
    assert parse("q_care", "12345 67890") is None


def test_dont_delete_is_not_a_delete_request():
    assert PARSER.intent("don't delete it") == Intent.ANSWER


@pytest.mark.parametrize("text, intent", [
    ("please delete my data", Intent.DELETE), ("నా డేటా తొలగించండి", Intent.DELETE),
    ("I want a helper", Intent.HUMAN), ("20123456789012", Intent.ANSWER),
])
def test_intent(text, intent):
    assert PARSER.intent(text) == intent


@pytest.mark.parametrize("text", ["help", "Help!", "HELP?", "/help", "help me please", "help pls", "/help please"])
def test_help_or_the_help_command_asks_for_the_guide(text):
    assert PARSER.intent(text) == Intent.HELP


@pytest.mark.parametrize("text", [
    "Sri Lakshmi Self Help Group, 4-12 Temple Street, Guntur 522002",  # many home food makers sell as an SHG
    "Self Help Group",
    "helpline 9876543210",
    "Help Foods",  # review, 2 Dec: a shop name that starts with "help" is her answer, not a call for the guide
    "Help Group Pickles",
])
def test_help_inside_her_answer_stays_her_answer(text):
    assert PARSER.intent(text) == Intent.ANSWER


@pytest.mark.parametrize("text, intent", [
    ("/start", Intent.START), ("/delete", Intent.DELETE), ("/helper", Intent.HUMAN),
    ("madad", Intent.HUMAN), ("sahayam", Intent.HUMAN), ("ಸಹಾಯ", Intent.HUMAN),  # her words for help reach a helper
])
def test_the_whatsapp_commands_and_her_own_words_for_help(text, intent):
    assert PARSER.intent(text) == intent


# ---------- BUG-09: amounts and durations keep every part of what she said ----------

@pytest.mark.parametrize("text, expected", [
    ("2 lakh 50 thousand", "250000"), ("2 lakh and 50 thousand", "250000"), ("1 crore 20 lakh", "12000000"),
    ("3 lakh", "300000"), ("1.5 lakh", "150000"), ("2 lakh 50 thousand 500", "250500"),
])
def test_a_spoken_amount_in_parts_is_added_up(text, expected):
    assert parse("q_annual_sales", text) == expected


@pytest.mark.parametrize("text, expected", [
    ("₹120/-", "120"), ("Rs. 120", "120"), ("120 rupees", "120"), ("Rs.120/- only", "120"), ("MRP - 120", "120"),
    ("₹1,250", "1250"), ("Rs 1,00,000/-", "100000"), ("12 lakh 50 thousand", "1250000"),
    ("2 lakh, 50 thousand", "250000"), ("₹ 1,250.50", "1250.50"),
])
def test_an_amount_written_with_its_sign_words_or_commas_is_read_whole(text, expected):
    assert parse("q_annual_sales", text) == expected


@pytest.mark.parametrize("text", ["100-120", "100 or 120", "-120", "− 120", "+120", "99,50", "1,5 lakh", "1,00 rupees"])
def test_an_amount_that_is_not_one_clear_number_is_asked_again(text):
    """"99,50" was read as 9950 and "1,5 lakh" as 15 lakh: a comma that groups nothing is not left out."""
    assert parse("q_selling_price", text) is None


@pytest.mark.parametrize("text", ["50+10", "-95", "95 to 100", "95-100", "50 or 60", "2 lakh 3 lakh", "50 thousand 2 lakh",
                                  "100 x 3"])
def test_a_sum_a_range_or_a_sign_is_asked_again_never_half_read(text):
    assert parse("q_selling_price", text) is None


@pytest.mark.parametrize("text, expected", [
    ("30-60 days", "30"), ("3 to 4 months", "90"), ("6 months", "180"), ("1.5 years", "547"),
    ("2 or 3 weeks", "14"),
])
def test_a_shelf_life_range_takes_the_shorter_safer_value(text, expected):
    assert parse("q_shelf_days", text) == expected


@pytest.mark.parametrize("text", ["1 year 6 months", "30 days 5 days 2", "months"])
def test_a_shelf_life_that_is_not_one_value_or_one_range_is_asked_again(text):
    assert parse("q_shelf_days", text) is None


@pytest.mark.parametrize("text", ["no", "I do not have one", "I don't have FSSAI", "nahi", "not yet registered"])
def test_no_fssai_number_is_a_clear_answer_to_the_fssai_question(text):
    assert parse("q_fssai", text) == "none"


@pytest.mark.parametrize("text", ["no", "No.", "no sir", "no fssai", "No, I do not have it", "nahi hai", "ledu andi", "లేదు",
                                  "ನನ್ನ ಬಳಿ ಇಲ್ಲ"])
def test_a_short_or_plain_no_still_says_she_has_no_fssai_number(text):
    assert parse("q_fssai", text) == "none"


@pytest.mark.parametrize("text", ["What is FSSAI no?", "my fssai no is on the pack", "FSSAI no", "licence no",
                                  "na FSSAI number pack meeda undi", "where do I find the fssai no"])
def test_no_for_number_and_na_for_my_do_not_say_that_she_has_none(text):
    """14 Dec: "no" is also short for "number", and "na" is Telugu for "my", so a question about the number opened a task
    to register her."""
    assert parse("q_fssai", text) is None


def test_digits_win_over_a_no_word_in_the_fssai_answer():
    assert parse("q_fssai", "no problem, it is 20123456789012") == "20123456789012"


def test_a_mistyped_fssai_number_is_asked_again_not_taken_as_having_none():
    assert parse("q_fssai", "FSSAI no 1234567890123") is None


@pytest.mark.parametrize("text", ["No. on pack", "No: on the pack", "no. printed on the label"])
def test_no_with_a_mark_after_it_is_short_for_number_not_a_no(text):
    """CodeRabbit on #16: "No. on pack" means her number is on the pack; it opened a task to register her."""
    assert parse("q_fssai", text) is None


# --- Answers read wrongly before: negations after the noun, units, lakh spellings, codes ---

@pytest.mark.parametrize("text", [
    "-5 days", "-5", "−5 days", "life: -5 days", "6 manthu", "1.5", "about 3 months", "around 2 weeks",
    "maybe 3 months", "probably 120 days",
])
def test_a_shelf_life_with_a_sign_an_unknown_word_or_a_guess_is_asked_again(text):
    """An unknown word is not days ("manthu" may be months), and a minus, in any dash a phone types, is not a plus.
    "About 3 months" is asked again although every shelf life is read back: the read-back shows only "90 days", not
    that she guessed, and her label prints the days as a promise."""
    assert parse("q_shelf_days", text) is None


@pytest.mark.parametrize("text, expected", [
    ("120", "120"), ("6", "6"), (" 90 ", "90"), ("120.", "120"), ("१२०", "120"), ("90 to 120", "90"), ("90-120", "90"),
])
def test_a_reply_that_is_only_a_number_is_days(text, expected):
    """The question is "How many days does it stay good?", so a number alone is days, and the read-back shows her
    "6 days" before it counts. A range keeps its shorter end, as it does with a unit."""
    assert parse("q_shelf_days", text) == expected


@pytest.mark.parametrize("text, expected", [
    ("6 months", "180"), ("6 mahine", "180"), ("3-4 months", "90"), ("3 - 4 months", "90"),
    ("6 months if kept in fridge", "180"),
])
def test_clear_shelf_lives_still_read(text, expected):
    assert parse("q_shelf_days", text) == expected


@pytest.mark.parametrize("text, expected", [
    ("120 rojulu", "120"), ("120rojulu", "120"), ("1 roju", "1"), ("4 nelalu", "120"), ("1 nela", "30"),
    ("2 vaaralu", "14"), ("2 varalu", "14"), ("1 vaaram", "7"), ("1 samvatsaram", "365"), ("2 samvatsaralu", "730"),
])
def test_telugu_units_typed_in_english_letters_are_counted_in_days(text, expected):
    """Telugu in English letters: "rojulu" are days, "nelalu" months, "vaaralu" weeks, "samvatsaram" a year, so
    "4 nelalu" is 120 days, not 4."""
    assert parse("q_shelf_days", text) == expected


@pytest.mark.parametrize("text", [
    "120 dina", "120 dinagalu", "120 ದಿನಗಳು", "120 naal", "120 naatkal", "120 natkal", "120 நாள்", "120 நாட்கள்",
    "120 divasam", "120 divasangal", "120 ദിവസം", "120 ദിവസങ്ങൾ", "120 divas", "120 diwas", "120 दिवस", "120 દિવસ",
    "120 দিন", "120 ଦିନ", "120 ਦਿਨ", "120 dino tak", "120 dinon tak", "120 दिनों तक", "120 rojula varaku",
    "120 రోజుల వరకు",
])
def test_the_word_for_days_in_each_of_her_languages_is_days(text):
    """A number with an unknown word is asked again ("6 manthu" may be months), so the word for days in each language
    she can choose, in its own letters and in English ones, must be known."""
    assert parse("q_shelf_days", text) == "120"


@pytest.mark.parametrize("text", ["5 lakh", "5 laakh", "5 lakhs", "5 lac", "5 lacs", "5 laakhs", "5 LAKH"])
def test_every_common_spelling_of_lakh_is_five_hundred_thousand(text):
    assert parse("q_annual_sales", text) == "500000"


@pytest.mark.parametrize("text", [
    "not yet packed, 2/12/2026 was the plan", "not packed, 2/12/2026", "2/12/2026, not yet", "planned for 2/12/2026",
    "2/12/2026 is the plan", "today, not packed yet", "yesterday? not yet",
])
def test_a_date_for_a_batch_not_packed_yet_is_asked_again(text):
    """Only "not packed", "not yet" or a plan says the batch is not packed. Each day here is today or before it, so
    what asks again is her words, not the rule against dates still to come."""
    assert parse("q_packing_date", text) is None


@pytest.mark.parametrize("text, expected", [
    ("aaj hi pack kiya", "2026-12-03"), ("packed on 2/12/2026", "2026-12-02"), ("na pack date 2/12/2026", "2026-12-02"),
    ("aaj nahi", None), ("packed 2/12/2026, will send photo", "2026-12-02"), ("2/12/2026, not 1st", "2026-12-02"),
    ("packed 2/12/2026, don't have the photo now", "2026-12-02"),
])
def test_clear_packing_dates_still_read(text, expected):
    assert parse("q_packing_date", text) == expected


@pytest.mark.parametrize("text", ["no egg", "no eggs", "no meat no fish", "no meat, no egg", "pure veg, no egg"])
def test_no_egg_or_meat_is_veg(text):
    assert parse("q_veg", text) == "veg"


@pytest.mark.parametrize("text", ["contains egg", "no meat but egg", "fish pickle", "non veg"])
def test_egg_or_meat_that_is_in_it_is_non_veg(text):
    assert parse("q_veg", text) == "non-veg"


@pytest.mark.parametrize("text", [
    "lab report ledu", "lab report nahi hai", "lab report nahin", "lab report illa", "lab ledu", "lab kadu",
    "lab report pending", "lab report not yet",
])
def test_a_negation_after_the_lab_report_means_she_has_none(text):
    """Telugu and Hindi put the no after the noun, and "pending" means she does not have it."""
    assert parse("q_shelf_basis", text) == "none"


@pytest.mark.parametrize("text, expected", [
    ("lab", "lab"), ("lab report", "lab"), ("lab report, own trial nahi", "lab"), ("own trial", "own_trial"),
    ("no lab report", "none"), ("not tested", "none"),
])
def test_clear_shelf_bases_still_read(text, expected):
    assert parse("q_shelf_basis", text) == expected


@pytest.mark.parametrize("text", [
    "no preservatives, only citric acid", "nothing but sodium benzoate", "none except colour 102",
    "no, only salt",
])
def test_an_additive_named_after_none_is_kept_as_her_words(text):
    assert parse("q_additives", text) == text


@pytest.mark.parametrize("text", ["none", "no additives", "no preservatives", "nothing", "no"])
def test_no_additives_is_none(text):
    assert parse("q_additives", text) == "none"


@pytest.mark.parametrize("text, expected", [
    ("NEW-91", "NEW-91"), ("new91", "new91"), ("new batch please", "new"), ("kotha batch", "new"), ("new", "new"),
])
def test_a_batch_code_that_starts_with_new_is_kept_and_a_new_batch_is_still_new(text, expected):
    assert parse("q_batch", text) == expected


@pytest.mark.parametrize("text", ["yes no", "Yes, no", "haan nahi"])
def test_a_yes_and_a_no_in_that_order_is_a_contradiction_asked_again(text):
    assert PARSER.confirmation(text) is None


@pytest.mark.parametrize("text, expected", [
    ("yes please", True), ("ok thanks", True), ("haan theek hai", True), ("no", False),
])
def test_clear_read_back_replies_still_read(text, expected):
    assert PARSER.confirmation(text) is expected


@pytest.mark.parametrize("text", [
    "ok no problem", "yes, no changes", "haan koi problem nahi", "no problem", "ok no problem sir", "no issues",
    "correct, no changes needed", "problem ledu", "theek hai, koi dikkat nahi",
])
def test_a_no_that_says_all_is_well_is_a_yes_to_a_read_back(text):
    """These were never a yes: on a text question "ok no problem" was read as her answer, and came back to her as
    her food name."""
    assert PARSER.confirmation(text) is True


@pytest.mark.parametrize("text", ["no change", "no change it", "no, change it", "no changes please"])
def test_a_no_that_may_ask_for_a_change_is_never_a_yes(text):
    """"No change" may be "no, change it": it is read as her answer, never as her yes."""
    assert PARSER.confirmation(text) is None


@pytest.mark.parametrize("question_id", ["q_storage", "q_allergens"])
@pytest.mark.parametrize("text", ["no problem", "ok no problem", "haan koi problem nahi", "yes, no changes"])
def test_a_no_that_says_all_is_well_keeps_the_line_she_was_shown(question_id, text):
    """"I will write: ... Is that right?" "No problem" chose "change" before, and "ok no problem" was asked again."""
    assert parse(question_id, text) == "yes"


@pytest.mark.parametrize("question_id", ["q_storage", "q_allergens"])
@pytest.mark.parametrize("text", [
    "no problem, change it", "no problem but add peanuts", "no issues wrong", "koi problem nahi, galat", "no problem?",
])
def test_a_no_problem_with_more_after_it_still_asks_for_the_change(question_id, text):
    """These two answers are kept with no read-back, so only a plain yes keeps the line: "no problem but add peanuts"
    asks for a change, as before (code review, 17 Dec)."""
    assert parse(question_id, text) == "change"


def test_all_is_well_counts_only_where_she_is_asked_is_that_right():
    assert parse("q_other_states", "ok no problem") is None  # "Do you want to sell in other states?" shows no line
    assert parse("q_storage", "no") == "change"

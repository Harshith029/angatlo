"""The contract every label reader shares: the fields, the instructions, and the strict reading of a reply.

The costly error is a false pass, so anything in a reply that cannot be trusted must end up as
"unreadable", never as a value the rules could pass.
"""
from dataclasses import asdict, fields

import pytest

from angatlo.adapters.label_reader import (
    FIELDS,
    INSTRUCTIONS,
    ReadingError,
    check_photos,
    reading_from_reply,
    reading_schema,
)
from angatlo.models import Additive, LabelReading
from angatlo.rules.items import ITEM_KEYS
from angatlo.runtime.ports import Media, PermanentError

SAMBAR_REPLY = {
    "food_name_front": " Sambar Powder ", "ingredients": ["Coriander", "Red chilli", "Toor dal"],
    "nutrition_text": "", "nutrients": [], "veg_mark": "veg",
    "additives": [{"functional_class": "Anticaking agent", "name": "", "ins": "551"}],
    "address_prefix": "Manufactured by", "address_text": "Savitri Home Masala, Guntur 522002",
    "fssai_logo": True, "fssai_number": "20123456789012", "net_quantity": "Net Wt. 200 g",
    "mrp_text": "MRP Rs 90 (incl. of all taxes)", "consumer_care": "Call 9876543210", "batch": "B-12",
    "mfg_or_pack_date": "01/12/2026", "use_by_or_expiry": "Use by 31/03/2027", "best_before": "",
    "storage": "Store in a cool, dry place", "allergen_statement": "", "languages": ["English", "Telugu"],
    "unreadable": [],
}


def depth(schema: dict) -> int:
    children = list(schema.get("properties", {}).values()) + ([schema["items"]] if "items" in schema else [])
    return 1 + max((depth(child) for child in children), default=0)


def test_every_reading_field_is_asked_for_except_the_raw_ingredient_line():
    asked = {field.name for field in FIELDS} | {"unreadable"}
    assert asked == {f.name for f in fields(LabelReading)} - {"ingredients_text"}


def test_every_field_belongs_to_one_of_the_fifteen_items():
    assert {field.item for field in FIELDS} == set(ITEM_KEYS)


def test_the_schema_fits_sarvams_limits():
    schema = reading_schema()
    assert schema["type"] == "object" and set(schema["properties"]) == {f.name for f in FIELDS} | {"unreadable"}
    assert depth(schema) <= 4  # Sarvam Extract allows nesting depth 4
    for name, prop in schema["properties"].items():
        assert prop["type"] and prop["description"], name
    assert schema["properties"]["unreadable"]["items"]["enum"] == list(ITEM_KEYS)


def test_the_instructions_forbid_guessing_and_completing():
    text = INSTRUCTIONS.lower()
    for words in ("never guess", "do not complete, correct, translate", "digit for digit", "unreadable"):
        assert words in text


def test_a_clean_reply_becomes_a_reading():
    reading = reading_from_reply(SAMBAR_REPLY)
    assert reading.food_name_front == "Sambar Powder"
    assert reading.ingredients == ("Coriander", "Red chilli", "Toor dal")
    assert reading.additives == (Additive("Anticaking agent", "", "551"),)
    assert reading.fssai_logo is True and reading.fssai_number == "20123456789012"
    assert reading.veg_mark == "veg" and reading.languages == ("English", "Telugu")
    assert reading.unreadable == ()


@pytest.mark.parametrize("field, value, item", [
    ("fssai_number", 2.01e13, "fssai"),            # a float has lost digits
    ("fssai_logo", "maybe", "fssai"),
    ("ingredients", {"a": 1}, "ingredients"),
    ("veg_mark", "green dot", "veg_mark"),
    ("additives", ["Preservative 211"], "additives"),
    ("net_quantity", ["200 g"], "net_qty"),
])
def test_a_field_of_the_wrong_kind_is_dropped_and_its_item_marked_unreadable(field, value, item):
    reading = reading_from_reply(SAMBAR_REPLY | {field: value})
    assert item in reading.unreadable
    assert getattr(reading, field) == getattr(LabelReading(), field)


def test_doubtful_fields_are_dropped_and_their_items_marked_unreadable():
    reading = reading_from_reply(SAMBAR_REPLY, doubtful={"fssai_number", "mrp_text"})
    assert reading.fssai_number == "" and reading.mrp_text == ""
    assert reading.unreadable == ("fssai", "mrp")  # in the fixed item order


def test_a_doubtful_empty_field_stays_not_seen_so_she_is_not_asked_to_retake_it():
    reading = reading_from_reply(SAMBAR_REPLY | {"nutrition_text": "", "fssai_logo": False},
                                 doubtful={"nutrition_text", "fssai_logo"})
    assert reading.unreadable == () and reading.fssai_logo is False


def test_the_readers_own_unreadable_items_are_kept_and_unknown_ones_ignored():
    reading = reading_from_reply(SAMBAR_REPLY | {"unreadable": ["batch", "not-an-item", "dates", 7]})
    assert reading.unreadable == ("batch", "dates")


@pytest.mark.parametrize("value, expected", [
    ("veg", "veg"), ("Non-Veg", "non-veg"), ("non veg", "non-veg"), ("none", ""), ("", ""),
])
def test_the_veg_mark_is_one_of_three_answers(value, expected):
    assert reading_from_reply({"veg_mark": value}).veg_mark == expected


def test_a_null_part_of_an_additive_means_not_printed_like_a_missing_field():
    no_name = {"functional_class": "Preservative", "name": None, "ins": "211"}  # as Sarvam sends it
    reading = reading_from_reply(SAMBAR_REPLY | {"additives": [no_name]})
    assert reading.additives == (Additive("Preservative", "", "211"),) and reading.unreadable == ()


def test_an_additive_with_nothing_in_it_is_dropped():
    nothing = {"functional_class": None, "name": "", "ins": None}
    reading = reading_from_reply(SAMBAR_REPLY | {"additives": [nothing]})
    assert reading.additives == () and reading.unreadable == ()


def test_english_ingredients_count_as_english_whatever_the_reader_guessed_about_languages():
    reading = reading_from_reply(SAMBAR_REPLY | {"languages": ["Hindi", "English"]}, doubtful={"languages"})
    assert reading.languages == ("English",) and reading.unreadable == ()


def test_english_is_added_to_the_languages_the_reader_named_when_the_text_shows_it():
    assert reading_from_reply(SAMBAR_REPLY | {"languages": ["Telugu"]}).languages == ("English", "Telugu")


def test_the_readers_own_language_flag_stays():
    assert reading_from_reply(SAMBAR_REPLY | {"unreadable": ["language"]}).unreadable == ("language",)


def test_a_label_with_hardly_any_english_keeps_the_readers_answer():
    telugu = {"food_name_front": "Priya ఆవకాయ", "ingredients": ["మామిడి", "ఉప్పు", "కారం"], "languages": ["Telugu"]}
    assert reading_from_reply(telugu).languages == ("Telugu",)


def test_english_only_in_the_name_address_or_weight_does_not_count():
    kannada = {"food_name_front": "Sri Lakshmi Mango Pickle", "address_text": "Sri Lakshmi Foods, Mysuru 570001",
               "net_quantity": "Net Wt. 200 g", "ingredients": ["ಮಾವು", "ಉಪ್ಪು", "ಮೆಣಸಿನ ಪುಡಿ", "ಎಣ್ಣೆ"],
               "languages": ["Kannada"]}
    assert reading_from_reply(kannada).languages == ("Kannada",)


def test_ingredients_mostly_in_another_script_are_left_to_the_reader():
    mixed = {"ingredients": ["Mango pieces మామిడి కాయ ముక్కలు నూనె", "Edible salt ఉప్పు రాతి ఉప్పు",
                             "Chilli powder కారం పొడి మిరప"], "languages": ["Telugu"]}
    assert reading_from_reply(mixed).languages == ("Telugu",)


def test_each_of_the_ingredients_nutrition_and_allergen_text_must_be_in_english_on_its_own():
    long_english = ["Green mango pieces", "Edible common salt", "Mustard oil", "Red chilli powder", "Turmeric powder"]
    kannada_allergens = {"ingredients": long_english, "allergen_statement": "ಅಲರ್ಜಿ ಮಾಹಿತಿ: ಸಾಸಿವೆ ಇದೆ",
                         "languages": ["Kannada"]}
    assert reading_from_reply(kannada_allergens).languages == ("Kannada",)


def test_english_with_hindi_counts_as_english():
    both = {"ingredients": ["Mango (आम)", "Salt (नमक)", "Mustard oil (सरसों तेल)", "Red chilli powder (लाल मिर्च)"],
            "languages": ["Hindi"]}
    assert reading_from_reply(both).languages == ("English", "Hindi")


def test_a_whole_number_fssai_is_kept_digit_for_digit():
    assert reading_from_reply({"fssai_number": 20123456789012}).fssai_number == "20123456789012"


def test_an_ingredient_line_sent_as_one_string_is_split_at_commas():
    assert reading_from_reply({"ingredients": "Mango, Mustard ,Chilli,"}).ingredients == ("Mango", "Mustard", "Chilli")


@pytest.mark.parametrize("junk", ["-", "N/A", "n/a", "null", "None", "Not visible", "not mentioned.", "...", "?"])
def test_placeholder_answers_mean_not_seen_never_present(junk):
    reading = reading_from_reply({"batch": junk, "ingredients": [junk, "Salt"]})
    assert reading.batch == "" and reading.ingredients == ("Salt",) and reading.unreadable == ()


@pytest.mark.parametrize("word", ["illegible", "Unreadable", "blurred", "not clear"])
def test_a_value_that_says_it_could_not_be_read_marks_the_item_unreadable(word):
    reading = reading_from_reply({"fssai_number": word, "ingredients": ["Salt", word]})
    assert reading.fssai_number == "" and reading.unreadable == ("ingredients", "fssai")


def test_missing_fields_mean_not_seen():
    assert reading_from_reply({}) == LabelReading()


def test_runaway_text_is_capped():
    reading = reading_from_reply({"storage": "x" * 50_000, "ingredients": ["salt"] * 500})
    assert len(reading.storage) == 2000 and len(reading.ingredients) == 100


@pytest.mark.parametrize("reply", [None, [], "a string", 42])
def test_a_reply_that_is_not_an_object_is_an_error(reply):
    with pytest.raises(ReadingError):
        reading_from_reply(reply)


def test_a_saved_reading_reads_back_the_same():
    reading = reading_from_reply(SAMBAR_REPLY | {"unreadable": ["dates"]})
    assert reading_from_reply(asdict(reading)) == reading


@pytest.mark.parametrize("photos", [
    [], [Media("p", "image/jpeg", b"x")] * 9, [Media("p", "image/gif", b"x")], [Media("p", "image/jpeg")],
], ids=["none", "too-many", "gif", "no-bytes"])
def test_photos_a_reader_cannot_use_are_refused_before_any_call(photos):
    with pytest.raises(PermanentError):
        check_photos(photos, accepted=("image/jpeg", "image/png"))

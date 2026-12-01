"""A retake's reading laid over the earlier one: the new photos settle the parts she retook, and nothing more."""
from dataclasses import fields, replace

from conftest import GOOD_LABEL

from angatlo.adapters.label_reader import FIELDS
from angatlo.agent.readings import combine_readings
from angatlo.models import LabelReading
from angatlo.rules.items import ITEM_KEYS, READING_FIELD_ITEMS


def test_every_reading_field_belongs_to_the_label_item_the_readers_name():
    assert set(READING_FIELD_ITEMS) == {item.name for item in fields(LabelReading)} - {"unreadable"}
    assert set(READING_FIELD_ITEMS.values()) <= set(ITEM_KEYS)
    assert all(READING_FIELD_ITEMS[field.name] == field.item for field in FIELDS)


def test_a_part_she_retook_is_taken_from_her_new_photos():
    earlier = replace(GOOD_LABEL, net_quantity="", unreadable=("net_qty",))
    combined = combine_readings(earlier, LabelReading(net_quantity="Net Wt. 500 g"))
    assert combined == replace(GOOD_LABEL, net_quantity="Net Wt. 500 g")


def test_a_part_still_unreadable_in_her_new_photos_stays_unreadable():
    earlier = replace(GOOD_LABEL, address_text="", unreadable=("address",))  # the prefix was read, the rest was not
    combined = combine_readings(earlier, LabelReading(unreadable=("address",)))
    assert (combined.address_prefix, combined.address_text) == (GOOD_LABEL.address_prefix, "")
    assert combined.unreadable == ("address",)


def test_a_part_read_before_keeps_its_first_reading():
    """A close-up of one part says nothing new about the others, even when it catches them blurred."""
    assert combine_readings(GOOD_LABEL, LabelReading(batch="B-99", unreadable=("mrp",))) == GOOD_LABEL


def test_a_part_not_seen_before_is_taken_from_her_new_photos():
    earlier = replace(GOOD_LABEL, allergen_statement="")
    later = LabelReading(allergen_statement="Contains: mustard")
    assert combine_readings(earlier, later).allergen_statement == "Contains: mustard"


def test_a_part_not_seen_before_that_her_new_photos_show_blurred_is_unreadable():
    earlier = replace(GOOD_LABEL, allergen_statement="")
    assert combine_readings(earlier, LabelReading(unreadable=("allergens",))).unreadable == ("allergens",)

"""BUG-08: one shared reading of a quantity, so the same words give the same amount everywhere."""
from decimal import Decimal

import pytest

from angatlo.rules.label_rules import check_label
from angatlo.models import LabelReading, Product, Status
from angatlo.rules.quantity import Quantity, UnclearQuantity, parse_quantity
from angatlo.runtime.answers import RuleAnswerParser
from angatlo.runtime.listing import _net_quantity
from angatlo.agent.questions import QUESTIONS
from datetime import date


@pytest.mark.parametrize("text, amount, unit", [
    ("200 g", "200", "g"), ("200 gm", "200", "g"), ("200 grams", "200", "g"), ("500gm", "500", "g"),
    ("1 kg", "1", "kg"), ("1.5 kg", "1.5", "kg"), ("0.5 kg", "0.5", "kg"), ("1/2 kg", "0.5", "kg"),
    ("½ kg", "0.5", "kg"), ("1 1/2 kg", "1.5", "kg"), ("1½ kg", "1.5", "kg"), ("3/4 litre", "0.75", "l"),
    ("500 ml", "500", "ml"), ("1,000 g", "1000", "g"), ("Net Wt. 250 g", "250", "g"),
    ("NET WEIGHT: 200 g (7.05 oz)", "200", "g"), ("२०० ग्राम", "200", "g"), ("౨౫౦ g", "250", "g"),
    ("1.50 kg", "1.5", "kg"),
])
def test_a_clear_quantity_is_read_whole(text, amount, unit):
    assert parse_quantity(text) == Quantity(Decimal(amount), unit)


@pytest.mark.parametrize("text", [
    "2 x 250 g", "2x250g", "20 g + 30 g", "200 g and 300 g", "200-250 g", "200 to 250 g", "0 g", "0.0 kg",
    "1/3 kg", "1,5 kg", "5/0 kg", "200 g x 2",
])
def test_an_unclear_quantity_is_refused_so_she_is_asked_again(text):
    with pytest.raises(UnclearQuantity):
        parse_quantity(text)


@pytest.mark.parametrize("text", ["", "200", "Net quantity", "two hundred"])
def test_words_with_no_quantity_in_them_give_none(text):
    assert parse_quantity(text) is None


def test_it_shows_the_quantity_as_she_would_write_it():
    assert str(Quantity(Decimal("0.50"), "kg")) == "0.5 kg"


def _parse_answer(text):
    return RuleAnswerParser().parse(text, QUESTIONS["q_net_qty"], date(2026, 12, 3))


@pytest.mark.parametrize("text, expected", [
    ("1/2 kg", "0.5 kg"), ("½ kg", "0.5 kg"), ("500gm", "500 g"), ("200 grams", "200 g"),
    ("2 x 250 g", None), ("20 g + 30 g", None), ("0 g", None),
])
def test_her_answer_gives_the_same_amount_the_listing_will_use(text, expected):
    assert _parse_answer(text) == expected


@pytest.mark.parametrize("text, amount, unit", [("200 gm", "200", "GRAM"), ("500 grams", "500", "GRAM"),
                                                ("1/2 kg", "0.5", "KILOGRAM")])
def test_the_listing_reads_the_unit_words_her_answer_allows(text, amount, unit):
    net = _net_quantity(text)
    assert (net.amount, net.unit.name) == (Decimal(amount), unit)


@pytest.mark.parametrize("text", ["2 x 200 g", "0 g", "20 g + 30 g"])
def test_the_listing_refuses_a_quantity_that_is_not_clear(text):
    with pytest.raises(ValueError, match="net_quantity"):
        _net_quantity(text)


def _verdict(text):
    findings = check_label(LabelReading(net_quantity=text), Product(name="x", category="pickle"))
    return next(f for f in findings if f.key == "net_qty").status


@pytest.mark.parametrize("text, status", [("200 g", Status.PRESENT), ("", Status.MISSING), ("200", Status.MISSING),
                                          ("2 x 200 g", Status.UNCLEAR), ("0 g", Status.UNCLEAR),
                                          ("1/2 kg", Status.PRESENT)])
def test_the_label_check_does_not_call_an_unclear_quantity_fine(text, status):
    assert _verdict(text) == status


def test_an_equivalent_in_another_unit_is_not_a_second_quantity():
    assert parse_quantity("200 g / 7.05 oz") == Quantity(Decimal(200), "g")


# ---------- code review of #14, 14 Dec ----------

@pytest.mark.parametrize("text, amount", [
    ("1,00,000 g", "100000"), ("12,34,567 g", "1234567"), ("10,000 g", "10000"), ("1,000,000 g", "1000000"),
    ("Net Wt. 1,500.5 g", "1500.5"), ("१,००,००० ग्राम", "100000"),
])
def test_commas_in_thousands_or_in_lakhs_are_part_of_the_number(text, amount):
    assert parse_quantity(text) == Quantity(Decimal(amount), "g")


@pytest.mark.parametrize("text", ["1,5 kg", "0,500 kg", "1,00 g", "10,00,00 g", "1,0000 g", "1,,000 g", "1.2.5 kg"])
def test_a_number_that_is_not_written_in_thousands_or_lakhs_is_never_read_in_part(text):
    with pytest.raises(UnclearQuantity):
        parse_quantity(text)


@pytest.mark.parametrize("text", [".5 kg", "Net Wt .5 kg", "Net Wt .500 g"])
def test_a_loose_dot_before_the_amount_is_asked_again(text):
    """It may be half a kilo, or the full stop of "Wt." after a space: ".5 kg" was read as 5 kg."""
    with pytest.raises(UnclearQuantity):
        parse_quantity(text)


def test_the_full_stop_of_the_heading_is_no_decimal_point():
    assert parse_quantity("Net Wt.500 g") == Quantity(Decimal(500), "g")


@pytest.mark.parametrize("text", ["-½ kg", "-200 g", "−200 g", "–1/2 kg", " - 200 g"])
def test_a_minus_before_the_amount_is_refused_not_dropped(text):
    with pytest.raises(UnclearQuantity):
        parse_quantity(text)


@pytest.mark.parametrize("text, amount, unit", [
    ("Net Wt - 500 g", "500", "g"), ("Net Wt -200 g", "200", "g"), ("Net Wt:- 200 g", "200", "g"),
    ("Net Wt. – 200 g", "200", "g"), ("Net Wt—½ kg", "0.5", "kg"), ("Net weight, 200 g", "200", "g"),
])
def test_a_dash_after_the_heading_is_not_a_minus(text, amount, unit):
    assert parse_quantity(text) == Quantity(Decimal(amount), unit)


@pytest.mark.parametrize("text", [
    "2 packs of ½ kg", "2 packs of 500 g", "two packets of 500 g", "3 big jars of 200 g", "2 pouches 200 g",
    "2 N x 250 g", "2 nos. x 250 g", "500 g x 2 N", "500 g, pack of 2", "Pack of 4 - 200 g", "500 g (2 bottles)",
    "20 pieces of 10 g", "one dozen packets of 50 g", "half dozen jars of 200 g", "2-pack 500 g", "twin pack 100 g",
    "500 ग्राम के 2 पैकेट", "2 पैकेट 500 ग्राम", "2 ప్యాకెట్లు 500 g",
])
def test_a_count_of_packs_is_asked_again_not_read_as_one_pack(text):
    with pytest.raises(UnclearQuantity):
        parse_quantity(text)


@pytest.mark.parametrize("text, amount, unit", [
    ("1 pack of 500 g", "500", "g"), ("pack of 500 g", "500", "g"), ("one jar of 200 g", "200", "g"),
    ("200 g pack", "200", "g"), ("500 ml bottle", "500", "ml"), ("200 g (20 pieces)", "200", "g"),
    ("1 N x 200 g", "200", "g"), ("Family pack 1 kg", "1", "kg"),
])
def test_one_pack_with_its_amount_stays_clear(text, amount, unit):
    assert parse_quantity(text) == Quantity(Decimal(amount), unit)


@pytest.mark.parametrize("text, amount, unit", [
    ("1 पैकेट 500 g", "500", "g"), ("500 ग्राम का 1 पैकेट", "500", "g"), ("1 ಪ್ಯಾಕೆಟ್ 200 g", "200", "g"),
    ("1 ప్యాకెట్ 250 g", "250", "g"), ("1 பாக்கெட் 100 g", "100", "g"), ("1 প্যাকেট 500 g", "500", "g"),
    ("1 बोतल 500 ml", "500", "ml"), ("200 g / 1 डिब्बा", "200", "g"),
])
def test_a_count_of_one_pack_written_in_her_script_stays_clear(text, amount, unit):
    """"1 पैकेट 500 g" was refused: the 1 before an Indian-script word was taken for the amount printed again."""
    assert parse_quantity(text) == Quantity(Decimal(amount), unit)


@pytest.mark.parametrize("text", ["3 पैकेट 500 g", "500 g x 2 डिब्बे", "200 g / 250 ग्राम", "1 पैकेट 500 g / 400 ग्राम"])
def test_more_packs_or_another_amount_in_her_script_is_still_asked_again(text):
    with pytest.raises(UnclearQuantity):
        parse_quantity(text)


@pytest.mark.parametrize("text", ["500 g x 1.5", "500 g, pack of 1.5", "1.5 packs of 500 g", "500 g x 1/2",
                                  "pack of 1,5 - 500 g", "1.5 पैकेट 500 g"])
def test_a_count_of_packs_that_is_no_whole_number_is_read_in_full_and_asked_again(text):
    """"500 g x 1.5" was read as "x 1", a count of one, so 500 g passed."""
    with pytest.raises(UnclearQuantity):
        parse_quantity(text)


@pytest.mark.parametrize("text, amount, unit", [
    ("Net Wt. 200 g / नेट वजन 200 ग्राम", "200", "g"), ("नेट वजन २०० ग्राम / Net Wt. 200 g", "200", "g"),
    ("1 kg (1000 g)", "1", "kg"), ("0.5 l (500 ml)", "0.5", "l"), ("500 g / ½ kg", "500", "g"),
    ("200 g / 0.2 kg / 7.05 oz", "200", "g"), ("Net Wt. 200 g - नेट वजन 200 ग्राम", "200", "g"),
    ("Net Wt. 200 g / ನಿವ್ವಳ ತೂಕ 200 ಗ್ರಾಂ", "200", "g"), ("200 గ్రాములు / 200 g", "200", "g"),
    ("1 kg / 1000 ಗ್ರಾಂ", "1", "kg"), ("200 g-200 ಗ್ರಾಂ", "200", "g"), ("500 ml / 500 मिलीलीटर", "500", "ml"),
])
def test_the_same_amount_printed_twice_is_one_amount(text, amount, unit):
    """Bilingual packs are common in India: the second number is the first again, in another language or unit."""
    assert parse_quantity(text) == Quantity(Decimal(amount), unit)


@pytest.mark.parametrize("text", [
    "200 g / 250 g", "1 kg (100 g)", "500 g (500 ml)", "200 g + 200 g", "200 g and 200 g", "200 g & 200 g",
    "Net Wt. 200 g / ನಿವ್ವಳ ತೂಕ 250 ಗ್ರಾಂ", "Net Wt. 200 g / नेट वजन 250 ग्राम", "200 g + 200 ಗ್ರಾಂ", "1 ಕೆಜಿ 500 g",
])
def test_amounts_that_differ_or_add_up_stay_unclear(text):
    with pytest.raises(UnclearQuantity):
        parse_quantity(text)


@pytest.mark.parametrize("text", ["200 or 250 g", "200 g or 250", "200 ± 5 g", "200/250 g", "200—250 g", "200 ~ 250 g"])
def test_a_choice_or_a_range_is_asked_again_however_it_is_written(text):
    with pytest.raises(UnclearQuantity):
        parse_quantity(text)

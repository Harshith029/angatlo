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

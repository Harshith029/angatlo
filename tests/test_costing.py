from decimal import Decimal

import pytest

from angatlo.costing import CostInputs, cost_sheet


def batch(**overrides):
    base = dict(units=100, ingredients=Decimal("4000"), packing=Decimal("1500"), label=Decimal("500"),
                labour=Decimal("2000"), fuel=Decimal("500"))
    base.update(overrides)
    return CostInputs(**base)


def test_unit_cost_adds_every_cost_and_divides_by_units():
    assert cost_sheet(batch()).unit_cost == Decimal("85.00")


def test_floor_price_covers_courier_and_commission_and_rounds_up():
    sheet = cost_sheet(batch(courier_per_unit=Decimal("15"), commission_pct=Decimal("10")))
    # (85 + 15) / 0.90 = 111.11..., rounded up to the next paisa
    assert sheet.floor_price == Decimal("111.12")


def test_suggested_price_adds_her_margin_and_rounds_up_to_a_rupee():
    sheet = cost_sheet(batch(courier_per_unit=Decimal("15"), commission_pct=Decimal("10"),
                             margin_pct=Decimal("20")))
    assert sheet.suggested_price == Decimal("134")


def test_price_below_the_floor_warns_her():
    sheet = cost_sheet(batch(courier_per_unit=Decimal("15"), commission_pct=Decimal("10"),
                             her_price=Decimal("100")))
    assert sheet.below_cost
    assert sheet.warnings


def test_price_at_or_above_the_floor_has_no_warning():
    sheet = cost_sheet(batch(her_price=Decimal("120")))
    assert not sheet.below_cost
    assert sheet.warnings == ()


def test_zero_units_is_rejected():
    with pytest.raises(ValueError, match="units"):
        cost_sheet(batch(units=0))


def test_commission_of_one_hundred_percent_is_rejected():
    with pytest.raises(ValueError, match="commission"):
        cost_sheet(batch(commission_pct=Decimal("100")))


def test_negative_cost_is_rejected():
    with pytest.raises(ValueError, match="packing"):
        cost_sheet(batch(packing=Decimal("-1")))

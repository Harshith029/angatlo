"""Cost sheet: what one unit costs her, and the lowest price that still covers it.

Money uses Decimal, never float. The lowest safe price is rounded up to the next
paisa and the suggested price up to the next rupee, so neither loses money.
"""
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal

ZERO = Decimal("0")
PAISA = Decimal("0.01")
RUPEE = Decimal("1")
HUNDRED = Decimal("100")
BATCH_COSTS = ("ingredients", "packing", "label", "labour", "fuel", "other")


@dataclass(frozen=True)
class CostInputs:
    units: int  # units made in this batch
    ingredients: Decimal = ZERO  # whole-batch costs, in rupees
    packing: Decimal = ZERO
    label: Decimal = ZERO
    labour: Decimal = ZERO
    fuel: Decimal = ZERO
    other: Decimal = ZERO
    courier_per_unit: Decimal = ZERO
    commission_pct: Decimal = ZERO  # the seller app's cut of the selling price
    margin_pct: Decimal = ZERO  # her profit on top of the lowest safe price
    her_price: Decimal | None = None  # the price she plans to charge, if she has one


@dataclass(frozen=True)
class CostSheet:
    unit_cost: Decimal
    floor_price: Decimal  # lowest price that covers cost, courier and commission
    suggested_price: Decimal
    below_cost: bool
    warnings: tuple[str, ...]


def _validate(inputs: CostInputs) -> None:
    if inputs.units < 1:
        raise ValueError("units must be at least 1")
    for name in BATCH_COSTS + ("courier_per_unit",):
        if getattr(inputs, name) < ZERO:
            raise ValueError(f"{name} cannot be negative")
    if not ZERO <= inputs.commission_pct < HUNDRED:
        raise ValueError("commission_pct must be at least 0 and below 100")
    if inputs.margin_pct < ZERO:
        raise ValueError("margin_pct cannot be negative")
    if inputs.her_price is not None and inputs.her_price < ZERO:
        raise ValueError("her_price cannot be negative")


def cost_sheet(inputs: CostInputs) -> CostSheet:
    """Work out the unit cost, the lowest safe price and a suggested price."""
    _validate(inputs)
    batch_total = sum((getattr(inputs, name) for name in BATCH_COSTS), ZERO)
    unit_cost = (batch_total / inputs.units).quantize(PAISA, rounding=ROUND_CEILING)
    share_she_keeps = (HUNDRED - inputs.commission_pct) / HUNDRED
    floor_price = ((unit_cost + inputs.courier_per_unit) / share_she_keeps).quantize(PAISA, rounding=ROUND_CEILING)
    suggested = (floor_price * (HUNDRED + inputs.margin_pct) / HUNDRED).quantize(RUPEE, rounding=ROUND_CEILING)
    below_cost = inputs.her_price is not None and inputs.her_price < floor_price
    warnings = ((f"At Rs {inputs.her_price} she loses money on each unit; "
                 f"the lowest safe price is Rs {floor_price}."),) if below_cost else ()
    return CostSheet(unit_cost=unit_cost, floor_price=floor_price, suggested_price=suggested,
                     below_cost=below_cost, warnings=warnings)

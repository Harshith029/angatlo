"""Builds the packaged-food part of an ONDC catalogue item, and checks it.

Field names follow ONDC's own protocol schema (github.com/ONDC-Official/py-protocol-layer,
webserver/main/request_models/schema.py): the blocks
'@ondc/org/statutory_reqs_packaged_commodities' and
'@ondc/org/statutory_reqs_prepackaged_food'. FSSAI's order on the ONDC model
(18 March 2026) also asks for a clear label image, and FSSAI's rules need the
14-digit licence number shown before sale.
"""
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

PACKAGED_BLOCK = "@ondc/org/statutory_reqs_packaged_commodities"
FOOD_BLOCK = "@ondc/org/statutory_reqs_prepackaged_food"
CONSUMER_CARE = "@ondc/org/contact_details_consumer_care"

ONDC_SCHEMA = "ONDC protocol schema"
FSSAI_RULES = "FSSAI labelling rules"
FSSAI_ONDC_ORDER = "FSSAI order on the ONDC model, 18 Mar 2026"

FSSAI_DIGITS = 14
MONTH_YEAR = re.compile(r"^(0[1-9]|1[0-2])/\d{4}$")

PACKAGED_REQUIRED = (
    "manufacturer_or_packer_name",
    "manufacturer_or_packer_address",
    "common_or_generic_name_of_commodity",
    "net_quantity_or_measure_of_commodity_in_pkg",
    "month_year_of_manufacture_packing_import",
    "contact_details_consumer_care",
)
FOOD_REQUIRED = (
    "ingredients_info",
    "nutritional_info",
    "additives_info",
    "brand_owner_FSSAI_license_no",
    "net_quantity",
    "contact_details_consumer_care",
)


@dataclass(frozen=True)
class ListingFacts:
    item_id: str
    name: str
    common_name: str
    image_urls: tuple[str, ...]
    mrp_rupees: str
    net_quantity: str
    month_year_of_packing: str  # MM/YYYY
    maker_name: str
    maker_address: str
    consumer_care: str
    fssai_number: str
    ingredients: str
    nutrition: str
    additives: str  # "NA" when there are none
    single_ingredient: bool = False


@dataclass(frozen=True)
class Issue:
    path: str
    problem: str
    source: str


def build_item(facts: ListingFacts) -> dict[str, Any]:
    """Return the ONDC item fields Angatlo fills in for one product."""
    ingredients = facts.ingredients or (f"{facts.common_name} (100%)" if facts.single_ingredient else "")
    return {
        "id": facts.item_id,
        "descriptor": {"name": facts.name, "images": list(facts.image_urls)},
        "price": {"currency": "INR", "value": facts.mrp_rupees, "maximum_value": facts.mrp_rupees},
        CONSUMER_CARE: facts.consumer_care,
        PACKAGED_BLOCK: {
            "manufacturer_or_packer_name": facts.maker_name,
            "manufacturer_or_packer_address": facts.maker_address,
            "common_or_generic_name_of_commodity": facts.common_name,
            "net_quantity_or_measure_of_commodity_in_pkg": facts.net_quantity,
            "month_year_of_manufacture_packing_import": facts.month_year_of_packing,
            "contact_details_consumer_care": facts.consumer_care,
        },
        FOOD_BLOCK: {
            "ingredients_info": ingredients,
            "nutritional_info": facts.nutrition,
            "additives_info": facts.additives,
            "brand_owner_name": facts.maker_name,
            "brand_owner_address": facts.maker_address,
            "brand_owner_FSSAI_license_no": facts.fssai_number,
            "net_quantity": facts.net_quantity,
            "contact_details_consumer_care": facts.consumer_care,
        },
    }


def _check_basics(item: dict[str, Any]) -> Iterator[Issue]:
    if not (item.get("descriptor") or {}).get("images"):
        yield Issue("descriptor.images", "Add a clear photo of the label.", FSSAI_ONDC_ORDER)
    if not str((item.get("price") or {}).get("maximum_value") or "").strip():
        yield Issue("price.maximum_value", "Add the MRP.", FSSAI_RULES)


def _check_block(item: dict[str, Any], block_name: str, required: tuple[str, ...]) -> Iterator[Issue]:
    block = item.get(block_name)
    if not isinstance(block, dict):
        yield Issue(block_name, "Must be an object with the listed fields, not text.", ONDC_SCHEMA)
        return
    for field in required:
        if not str(block.get(field) or "").strip():
            yield Issue(f"{block_name}.{field}", f"Fill in the {field.replace('_', ' ')}.", ONDC_SCHEMA)


def _check_formats(item: dict[str, Any]) -> Iterator[Issue]:
    packaged, food = item.get(PACKAGED_BLOCK), item.get(FOOD_BLOCK)
    if isinstance(packaged, dict):
        month = str(packaged.get("month_year_of_manufacture_packing_import") or "").strip()
        if month and not MONTH_YEAR.match(month):
            yield Issue(f"{PACKAGED_BLOCK}.month_year_of_manufacture_packing_import",
                        "Write the month and year as MM/YYYY, for example 10/2026.", ONDC_SCHEMA)
    if isinstance(food, dict):
        digits = re.sub(r"\D", "", str(food.get("brand_owner_FSSAI_license_no") or ""))
        if digits and len(digits) != FSSAI_DIGITS:
            yield Issue(f"{FOOD_BLOCK}.brand_owner_FSSAI_license_no",
                        f"An FSSAI number has {FSSAI_DIGITS} digits.", FSSAI_RULES)


def validate_item(item: dict[str, Any]) -> tuple[Issue, ...]:
    """Return every problem that would stop this item passing a seller app's checks."""
    return (*_check_basics(item),
            *_check_block(item, PACKAGED_BLOCK, PACKAGED_REQUIRED),
            *_check_block(item, FOOD_BLOCK, FOOD_REQUIRED),
            *_check_formats(item))

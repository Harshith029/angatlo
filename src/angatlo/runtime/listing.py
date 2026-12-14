"""Checks her listing with Angatlo's copy of ONDC's rules before anything leaves the laptop.

A café helper fills a SellerProfile once, at onboarding: her shop as ONDC needs it (address, GPS,
hours, photos, and the barcode if her pack has one). The case supplies the label facts. Together they make the on_search
catalogue a seller app would publish; validate_on_search mirrors the official validator.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import uuid4

from angatlo.areas import pin_ranges, pincodes_in, state_named
from angatlo.rules.quantity import UnclearQuantity, parse_quantity
from angatlo.catalogue import (
    ALL_INDIA,
    Catalogue,
    CatalogueItem,
    ConsumerCare,
    FoodMark,
    NetQuantity,
    ProductCode,
    SearchRequest,
    SellerApp,
    ServiceArea,
    Shop,
    Unit,
    build_on_search,
    seller_code,
    validate_on_search,
)

NO_PROFILE = "seller_profile"  # no café helper has onboarded her shop yet
ALL_OF_INDIA = "india"  # the listing's radius once she has GST registration (agent/planner._where_to_sell)
UNKNOWN_STATE = "state"  # her shop's state is not one India Post knows: a helper corrects her shop profile
NOT_APPLICABLE = "NA"
UNIT_BY_LABEL = {"g": Unit.GRAM, "kg": Unit.KILOGRAM, "ml": Unit.MILLILITRE, "l": Unit.LITRE}
FOOD_MARK = {"veg": FoodMark.VEG, "non-veg": FoodMark.NON_VEG}
PHONE_LENGTHS = (10, 11)


@dataclass(frozen=True)
class SellerProfile:
    seller_app: SellerApp
    shop: Shop
    image_urls: tuple[str, ...]
    care_name: str
    care_email: str
    ean: str = ""  # the 8 or 13 digits under her pack's barcode; empty when it has none, as for most makers
    std_code: str = ""  # her city's STD code, such as 0863 for Guntur: a buyer app's search names her city by it


def search_for(template: SearchRequest, profile: SellerProfile) -> SearchRequest:
    """A fresh search, as a buyer app's full-catalogue refresh for her city would send it: new ids each time."""
    city = f"std:{profile.std_code}" if profile.std_code else template.city
    return replace(template, transaction_id=str(uuid4()), message_id=str(uuid4()), city=city)


def _slug(text: str) -> str:
    """The name as an id. Letters this id cannot hold (an Indian script) are lost, so a name with any gets a short
    hash of the whole name: two products never share an id for losing their words (BUG-15). An English name keeps
    its plain id."""
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if text.isascii():
        return slug
    return f"{slug}-{hashlib.sha256(text.strip().encode()).hexdigest()[:6]}".strip("-")


def _field(listing: Mapping[str, str], name: str) -> str:
    """A fact the listing cannot go without; a missing one is reported by its name."""
    value = (listing.get(name) or "").strip()
    if not value:
        raise ValueError(name)
    return value


def _food_mark(listing: Mapping[str, str]) -> FoodMark:
    """Her own veg or non-veg answer: a wrong mark on a listing is a false claim, so no default."""
    mark = FOOD_MARK.get((listing.get("veg_mark") or "").strip().lower())
    if mark is None:
        raise ValueError("veg_mark")
    return mark


def _money(listing: Mapping[str, str], field: str) -> Decimal:
    try:
        return Decimal(listing[field])
    except (InvalidOperation, KeyError) as error:
        raise ValueError(field) from error


def _net_quantity(text: str) -> NetQuantity:
    """Her net quantity by the one shared reading (rules/quantity.py): an unclear one is a fix she is asked for."""
    try:
        found = parse_quantity(text)
    except UnclearQuantity as error:
        raise ValueError("net_quantity") from error
    if found is None:
        raise ValueError("net_quantity")
    return NetQuantity(found.amount, UNIT_BY_LABEL[found.unit])


def _phone(care: str, profile: SellerProfile) -> str:
    digits = re.sub(r"\D", "", care)
    return digits if len(digits) in PHONE_LENGTHS else profile.shop.phone


def _product_code(item_id: str, profile: SellerProfile) -> ProductCode:
    """Her barcode's EAN if the pack has one; otherwise a seller code, which ONDC grocery also accepts."""
    return ProductCode.ean(profile.ean) if profile.ean else seller_code(item_id)


def catalogue_item(listing: Mapping[str, str], profile: SellerProfile) -> CatalogueItem:
    """Her listing facts as an ONDC catalogue item. Raises ValueError(field) for a fact it cannot use."""
    name, common_name = _field(listing, "name"), _field(listing, "common_name")
    item_id = _slug(name)
    return CatalogueItem(
        item_id=item_id, name=name, common_name=common_name,
        category_id=_field(listing, "category_id"), code=_product_code(item_id, profile), short_desc=common_name,
        long_desc=f"{common_name} made at home by {profile.shop.name}, {profile.shop.address.city}.",
        image_urls=profile.image_urls, selling_price=_money(listing, "price"), mrp=_money(listing, "mrp"),
        net_quantity=_net_quantity(_field(listing, "net_quantity")),
        month_year_of_packing=_field(listing, "month_year_of_packing"),
        maker_name=profile.shop.name, maker_address=_field(listing, "maker_name_address"),
        consumer_care=ConsumerCare(profile.care_name, profile.care_email,
                                   _phone(_field(listing, "consumer_care"), profile)),
        fssai_number=_field(listing, "fssai_number"), ingredients=listing.get("ingredients") or "",
        nutrition=listing.get("nutrition") or NOT_APPLICABLE, additives=listing.get("additives") or NOT_APPLICABLE,
        food_mark=_food_mark(listing),
    )


def service_area(listing: Mapping[str, str], shop: Shop) -> ServiceArea:
    """All of India once she has GST registration; until then her own state's PIN codes, since selling to
    another state needs it (CGST Act, section 24(i)). Raises ValueError("state") for a state India Post does
    not know, so a helper sees what to correct, and nothing is ever listed beyond her state by a guess."""
    if listing.get("radius") == ALL_OF_INDIA:
        return ALL_INDIA
    state = state_named(shop.address.state)
    codes = pincodes_in(state) if state else ()
    if not codes:
        raise ValueError(UNKNOWN_STATE)
    return ServiceArea(pin_ranges(codes))


def on_search_for(listing: Mapping[str, str], profile: SellerProfile, search: SearchRequest,
                  responded_at: datetime) -> dict[str, Any]:
    """The on_search reply a seller app would publish for this one listing."""
    catalogue = Catalogue(profile.seller_app, profile.shop, (catalogue_item(listing, profile),),
                          area=service_area(listing, profile.shop))
    return build_on_search(catalogue, search, responded_at)


class InHouseListingChecker:
    """The ListingChecker port, backed by Angatlo's mirror of ONDC's official checks. No network."""

    def __init__(self, profile_for: Callable[[str], SellerProfile | None], search: SearchRequest,
                 clock: Callable[[], datetime]) -> None:
        self._profile_for = profile_for
        self._search = search
        self._clock = clock

    def check(self, maker_id: str, listing: Mapping[str, str]) -> tuple[str, ...]:
        profile = self._profile_for(maker_id)
        if profile is None:
            return (NO_PROFILE,)
        try:
            envelope = on_search_for(listing, profile, search_for(self._search, profile), self._clock())
        except ValueError as error:
            return (str(error),)
        return tuple(issue.path for issue in validate_on_search(envelope))

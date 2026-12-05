"""Her shop as ONDC needs it: saved once by a café helper, and read again for every listing check.

Every shop is listed through the one seller app below, and it is plainly a test: its name says so, and
its addresses sit under ".example", a name kept for examples. Nothing Angatlo lists can pass for a live
ONDC listing until a real seller app takes it on (audit, S2.6).

A profile is stored as JSON, in full, and read back exactly; a damaged one, or one of another version, is
refused rather than guessed at. The seller app is not stored with it: it is the same for every shop.
"""
from __future__ import annotations

import json
from dataclasses import asdict, fields
from datetime import datetime
from types import MappingProxyType
from typing import Any

from angatlo.catalogue import Address, OrderTerms, SearchRequest, SellerApp, Shop, WorkingHours, validate_on_search
from angatlo.runtime.listing import SellerProfile, on_search_for, search_for
from angatlo.runtime.strict_json import as_count, as_flag, as_mapping, as_text, as_texts

PROFILE_VERSION = 1
TEST_SELLER_APP = SellerApp(
    bpp_id="seller.angatlo.example",
    bpp_uri="https://seller.angatlo.example/ondc",
    name="Angatlo test seller app",
    symbol_url="https://seller.angatlo.example/logo.png",
    short_desc="Test seller app for home food makers",
    long_desc="The Angatlo prototype's test seller app: what it lists is not live on ONDC.",
)
# A buyer app's full-catalogue search, as each listing check replays it with fresh ids and her own city.
TEST_SEARCH = SearchRequest(bap_id="buyer.angatlo.example", bap_uri="https://buyer.angatlo.example/ondc",
                            transaction_id="", message_id="", city="std:080")


# The demo conversation's own listing, a sambar powder. It passes ONDC's checks through a sound shop, so
# every problem shop_problems finds with it is the shop's own (tests/test_shops.py guards this).
SAMPLE_LISTING = MappingProxyType({
    "category_id": "Masala & Seasoning", "name": "Sambar Podi 200 g", "common_name": "Sambar Podi",
    "net_quantity": "200 g", "mrp": "90", "price": "85", "month_year_of_packing": "12/2026",
    "maker_name_address": "Savitri Home Masala, 7-3 Arundelpet 4th Line, Guntur 522002",
    "consumer_care": "9876543211", "fssai_number": "20123456789012",
    "ingredients": "Coriander, Red chilli, Toor dal, Chana dal, Cumin, Asafoetida",
    "nutrition": "NA", "additives": "NA", "batch": "SP-261203-1530", "veg_mark": "veg", "radius": "state",
})


def shop_problems(profile: SellerProfile, now: datetime) -> list[str]:
    """What ONDC's checks find wrong with her shop, in the catalogue's own words, found by listing the
    sample through it. Empty when her shop would pass."""
    try:
        envelope = on_search_for(SAMPLE_LISTING, profile, search_for(TEST_SEARCH, profile), now)
    except ValueError as error:  # a fact the catalogue cannot use, such as a state India Post does not know
        return [f"Her shop cannot be listed yet: check her {error}."]
    return list(dict.fromkeys(issue.problem for issue in validate_on_search(envelope)))


def encode_profile(profile: SellerProfile) -> str:
    body = {"v": PROFILE_VERSION, "shop": asdict(profile.shop), "image_urls": list(profile.image_urls),
            "care_name": profile.care_name, "care_email": profile.care_email, "ean": profile.ean,
            "std_code": profile.std_code}
    return json.dumps(body, ensure_ascii=False, sort_keys=True)


def decode_profile(text: str, seller_app: SellerApp) -> SellerProfile:
    """Her profile exactly as it was stored. Raises ValueError for one damaged or of another version."""
    try:
        body = as_mapping(json.loads(text))
        if isinstance(body.get("v"), bool) or body.get("v") != PROFILE_VERSION:
            raise ValueError("another version")
        return SellerProfile(seller_app=seller_app, shop=_shop(as_mapping(body["shop"])),
                             image_urls=as_texts(body["image_urls"]), care_name=as_text(body["care_name"]),
                             care_email=as_text(body["care_email"]), ean=as_text(body["ean"]),
                             std_code=as_text(body["std_code"]))
    except (KeyError, TypeError, ValueError, RecursionError) as error:
        raise ValueError(f"the stored shop profile does not read back ({type(error).__name__})") from error


def _shop(body: dict[str, Any]) -> Shop:
    address, hours, terms = as_mapping(body["address"]), as_mapping(body["hours"]), as_mapping(body["terms"])
    return Shop(
        provider_id=as_text(body["provider_id"]), name=as_text(body["name"]), symbol_url=as_text(body["symbol_url"]),
        short_desc=as_text(body["short_desc"]), long_desc=as_text(body["long_desc"]),
        address=Address(**{item.name: as_text(address[item.name]) for item in fields(Address)}),
        gps=as_text(body["gps"]), phone=as_text(body["phone"]), email=as_text(body["email"]),
        hours=WorkingHours(day_from=as_count(hours["day_from"]), day_to=as_count(hours["day_to"]),
                           opens_at=as_text(hours["opens_at"]), closes_at=as_text(hours["closes_at"])),
        terms=OrderTerms(returnable=as_flag(terms["returnable"]), return_window=as_text(terms["return_window"]),
                         cancellable=as_flag(terms["cancellable"]),
                         seller_pickup_return=as_flag(terms["seller_pickup_return"]),
                         time_to_ship=as_text(terms["time_to_ship"]),
                         cash_on_delivery=as_flag(terms["cash_on_delivery"])),
    )

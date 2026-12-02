"""Tests for the ONDC RET10 catalogue (on_search) that Angatlo builds and checks.

The frozen fixtures in tests/fixtures/ondc were posted to ONDC's official
log-validation-utility (commit pinned in tools/ondc_validator/README.md) and it
reported zero errors. The live test posts them again; it is opt-in:

    python -m pytest -m ondc_live
"""
import copy
import hashlib
import json
import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from angatlo.catalogue import (
    STATUTORY_BLOCK_BY_CATEGORY,
    Address,
    Catalogue,
    CatalogueItem,
    ConsumerCare,
    NetQuantity,
    OrderTerms,
    ProductCode,
    SearchRequest,
    SellerApp,
    ServiceArea,
    Shop,
    Unit,
    WorkingHours,
    build_on_search,
    search_request_from,
    seller_code,
    validate_on_search,
)
from angatlo import areas
from angatlo.ondc import CONSUMER_CARE, FOOD_BLOCK, PACKAGED_BLOCK

FIXTURES = Path(__file__).parent / "fixtures" / "ondc"
BUYER_SEARCH = FIXTURES / "buyer_search.json"
WORKBENCH_RESULTS = FIXTURES / "workbench_results.json"  # ONDC's hosted Protocol Workbench, 29 Nov 2026
ACK = {"message": {"ack": {"status": "ACK"}}}
RESPONDED_AT = datetime(2026, 11, 29, 5, 30, tzinfo=timezone.utc)

SEARCH_KEY = "search_full_catalog_refresh"
ON_SEARCH_KEY = "on_search_full_catalog_refresh"
SEARCH_ONLY_FLOW = "8"  # the validator's flow for search + on_search alone
VALIDATOR_URL_ENV = "ANGATLO_ONDC_VALIDATOR_URL"
DEFAULT_VALIDATOR_URL = "http://127.0.0.1:3006/api/validate"
REFREEZE_ENV = "ANGATLO_REFREEZE_ONDC_FIXTURES"
VALIDATOR_TIMEOUT_SECONDS = 120

PROVIDER = "bpp/providers[0]"
ITEM = f"{PROVIDER}.items[0]"
TIMING_TAG = f"{PROVIDER}.tags[1]"  # after the one serviceability tag

# A voice answer in Telugu or Hindi can come back in that script's digits; the validator reads ASCII digits only.
TELUGU_DIGITS = str.maketrans("0123456789", "౦౧౨౩౪౫౬౭౮౯")
DEVANAGARI_DIGITS = str.maketrans("0123456789", "०१२३४५६७८९")

SEARCH = SearchRequest(
    bap_id="buyer.example.org",
    bap_uri="https://buyer.example.org/ondc",
    transaction_id="9d4f7c2a-3b1e-4f8a-9c6d-2e5b7a1f0c34",
    message_id="4c8e1a9b-7d2f-4e3a-8b5c-1f6d9e2a7b40",
    city="std:0863",
)
SELLER_APP = SellerApp(
    bpp_id="seller.example.org",
    bpp_uri="https://seller.example.org/ondc",
    name="Example Seller App",
    symbol_url="https://seller.example.org/logo.png",
    short_desc="Seller app for home food makers",
    long_desc="A seller app that lists home food makers' packaged foods on ONDC.",
)
HOURS = WorkingHours(day_from=1, day_to=7, opens_at="0900", closes_at="1900")

SAVITRI = Shop(
    provider_id="savitri-home-masala",
    name="Savitri Home Masala",
    symbol_url="https://example.org/angatlo/savitri-home-masala.jpg",
    short_desc="Home-ground spice powders from Guntur",
    long_desc="Spice powders ground in small batches at home in Guntur, Andhra Pradesh.",
    address=Address(street="7-3 Arundelpet 4th Line", locality="Arundelpet", city="Guntur",
                    state="Andhra Pradesh", pin_code="522002"),
    gps="16.299860,80.457710",
    phone="9876543211",
    email="savitri.masala@example.org",
    hours=HOURS,
)
SAMBAR_POWDER = CatalogueItem(
    item_id="sambar-powder-200g",
    name="Sambar Powder 200 g",
    common_name="Sambar powder",
    category_id="Masala & Seasoning",
    code=ProductCode.ean("9521234000013"),  # GS1 prefix 952 is reserved for demos and examples
    short_desc="Home-ground sambar powder",
    long_desc="Sambar powder of roasted coriander, chillies, dals and spices, ground at home in small batches.",
    image_urls=("https://example.org/angatlo/sambar-front.jpg", "https://example.org/angatlo/sambar-back.jpg"),
    selling_price=Decimal("110"),
    mrp=Decimal("120"),
    net_quantity=NetQuantity(Decimal("200"), Unit.GRAM),
    month_year_of_packing="11/2026",
    maker_name="Savitri Home Masala",
    maker_address="7-3 Arundelpet 4th Line, Guntur, Andhra Pradesh 522002",
    consumer_care=ConsumerCare(name="Savitri Home Masala", email="savitri.masala@example.org", phone="9876543211"),
    fssai_number="20198765432109",
    ingredients=("Coriander seeds, Red chillies, Bengal gram dal, Toor dal, Cumin, Fenugreek, Black pepper, "
                 "Curry leaves, Turmeric, Asafoetida"),
    nutrition=("Per 100 g: Energy 325 kcal, Protein 14 g, Carbohydrate 45 g, Total sugars 3 g, Added sugars 0 g, "
               "Total fat 10 g, Saturated fat 1.5 g, Sodium 60 mg"),
    additives="NA",
)

LAKSHMI = Shop(
    provider_id="lakshmi-foods",
    name="Lakshmi Foods",
    symbol_url="https://example.org/angatlo/lakshmi-foods.jpg",
    short_desc="Home-made pickles from Guntur",
    long_desc="Andhra pickles made at home in small batches in Guntur, Andhra Pradesh.",
    address=Address(street="2-14 Main Road", locality="Brodipet", city="Guntur",
                    state="Andhra Pradesh", pin_code="522001"),
    gps="16.306652,80.436540",
    phone="9876543210",
    email="lakshmi.foods@example.org",
    hours=HOURS,
)
MANGO_PICKLE = CatalogueItem(
    item_id="mango-pickle-500g",
    name="Mango Pickle 500 g",
    common_name="Mango pickle",
    category_id="Pickles and Chutney",
    code=ProductCode.ean("9521234000020"),
    short_desc="Andhra avakaya mango pickle",
    long_desc="Raw mango pickle in gingelly oil with chilli, mustard and fenugreek, made at home in Guntur.",
    image_urls=("https://example.org/angatlo/mango-pickle-front.jpg",
                "https://example.org/angatlo/mango-pickle-back.jpg"),
    selling_price=Decimal("165"),
    mrp=Decimal("180"),
    net_quantity=NetQuantity(Decimal("500"), Unit.GRAM),
    month_year_of_packing="10/2026",
    maker_name="Lakshmi Foods",
    maker_address="2-14 Main Road, Guntur, Andhra Pradesh 522001",
    consumer_care=ConsumerCare(name="Lakshmi Foods", email="lakshmi.foods@example.org", phone="9876543210"),
    fssai_number="20123456789012",
    ingredients="Raw mango, Gingelly oil, Red chilli powder, Salt, Mustard, Fenugreek, Garlic",
    nutrition=("Per 100 g: Energy 250 kcal, Protein 2 g, Carbohydrate 10 g, Total sugars 1 g, Added sugars 0 g, "
               "Total fat 22 g, Saturated fat 3 g, Sodium 1800 mg"),
    additives="NA",
)

# Most home makers have no barcode: this pickle goes out with a seller code ("5:", ONDC's "others" type).
GONGURA_PICKLE = replace(
    MANGO_PICKLE,
    item_id="gongura-pickle-250g",
    name="Gongura Pickle 250 g",
    common_name="Gongura pickle",
    code=seller_code("gongura-pickle-250g"),
    short_desc="Andhra gongura (sorrel leaf) pickle",
    long_desc="Gongura leaves pickled with red chilli, garlic and gingelly oil, made at home in Guntur.",
    image_urls=("https://example.org/angatlo/gongura-front.jpg", "https://example.org/angatlo/gongura-back.jpg"),
    selling_price=Decimal("95"),
    mrp=Decimal("100"),
    net_quantity=NetQuantity(Decimal("250"), Unit.GRAM),
    month_year_of_packing="11/2026",
    ingredients="Gongura leaves, Gingelly oil, Red chilli powder, Garlic, Salt, Mustard, Fenugreek",
    nutrition=("Per 100 g: Energy 230 kcal, Protein 3 g, Carbohydrate 9 g, Total sugars 1 g, Added sugars 0 g, "
               "Total fat 20 g, Saturated fat 3 g, Sodium 1700 mg"),
)

SAMBAR_CATALOGUE = Catalogue(seller_app=SELLER_APP, shop=SAVITRI, items=(SAMBAR_POWDER,))
PICKLE_CATALOGUE = Catalogue(seller_app=SELLER_APP, shop=LAKSHMI, items=(MANGO_PICKLE,))
GONGURA_CATALOGUE = Catalogue(seller_app=SELLER_APP, shop=LAKSHMI, items=(GONGURA_PICKLE,))
FIXTURE_CATALOGUES = {"sambar_powder": SAMBAR_CATALOGUE, "mango_pickle": PICKLE_CATALOGUE,
                      "gongura_pickle": GONGURA_CATALOGUE}
FIXTURE_NAMES = tuple(FIXTURE_CATALOGUES)
# The old validator (log-validation-utility) wants an EAN on every grocery item, so it objects to the seller
# code and to nothing else. ONDC's current Protocol Workbench accepts it (rule ^(1|5):).
SELLER_CODE_ERROR = "bpp/providers[0]/items[0]/descriptor/code"
OLD_VALIDATOR_ERRORS = {"sambar_powder": frozenset(), "mango_pickle": frozenset(),
                        "gongura_pickle": frozenset({SELLER_CODE_ERROR})}
BOTH_CATALOGUES = pytest.mark.parametrize("catalogue", [SAMBAR_CATALOGUE, PICKLE_CATALOGUE], ids=["masala", "pickle"])


def on_search(catalogue: Catalogue) -> dict[str, Any]:
    return build_on_search(catalogue, SEARCH, RESPONDED_AT)


def first_provider(envelope: dict[str, Any]) -> dict[str, Any]:
    return envelope["message"]["catalog"]["bpp/providers"][0]


def first_item(envelope: dict[str, Any]) -> dict[str, Any]:
    return first_provider(envelope)["items"][0]


def with_item_changes(catalogue: Catalogue, **changes: Any) -> Catalogue:
    return replace(catalogue, items=(replace(catalogue.items[0], **changes),))


def with_shop_changes(catalogue: Catalogue, **changes: Any) -> Catalogue:
    return replace(catalogue, shop=replace(catalogue.shop, **changes))


def with_item_field(envelope: dict[str, Any], keys: tuple[str, ...], value: Any) -> dict[str, Any]:
    """Return a copy of the envelope with one field of its first item set to value."""
    changed = copy.deepcopy(envelope)
    target = first_item(changed)
    for key in keys[:-1]:
        target = target[key]
    target[keys[-1]] = value
    return changed


def paths(issues: tuple[Any, ...]) -> list[str]:
    return [issue.path for issue in issues]


def tag_value(tag: dict[str, Any], code: str) -> str:
    return next(entry["value"] for entry in tag["list"] if entry["code"] == code)


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def on_search_path(name: str) -> Path:
    return FIXTURES / f"{name}.on_search.json"


def response_path(name: str) -> Path:
    return FIXTURES / f"{name}.validator_response.json"


def validator_log(name: str) -> dict[str, Any]:
    return {SEARCH_KEY: load_json(BUYER_SEARCH), ON_SEARCH_KEY: load_json(on_search_path(name))}


def validator_request(log: dict[str, Any]) -> dict[str, Any]:
    context = log[ON_SEARCH_KEY]["context"]
    return {"domain": context["domain"], "version": context["core_version"], "flow": SEARCH_ONLY_FLOW,
            "bap_id": context["bap_id"], "bpp_id": context["bpp_id"], "payload": log}


# --- the envelope ---------------------------------------------------------------------------------

def test_on_search_answers_the_buyer_search_it_was_asked():
    context = on_search(SAMBAR_CATALOGUE)["context"]
    echoed = {key: context[key] for key in ("bap_id", "bap_uri", "transaction_id", "message_id", "city")}
    assert echoed == {"bap_id": SEARCH.bap_id, "bap_uri": SEARCH.bap_uri, "transaction_id": SEARCH.transaction_id,
                      "message_id": SEARCH.message_id, "city": SEARCH.city}
    assert (context["domain"], context["action"], context["core_version"]) == ("ONDC:RET10", "on_search", "1.2.0")
    assert (context["bpp_id"], context["bpp_uri"], context["ttl"]) == (SELLER_APP.bpp_id, SELLER_APP.bpp_uri, "PT30S")


def test_timestamps_are_utc_with_milliseconds_as_the_validator_reads_them():
    envelope = on_search(SAMBAR_CATALOGUE)
    assert envelope["context"]["timestamp"] == "2026-11-29T05:30:00.000Z"
    assert first_item(envelope)["time"] == {"label": "enable", "timestamp": "2026-11-29T05:30:00.000Z"}


def test_indian_time_is_written_in_utc():
    india = timezone(timedelta(hours=5, minutes=30))
    envelope = build_on_search(SAMBAR_CATALOGUE, SEARCH, datetime(2026, 11, 29, 11, 0, tzinfo=india))
    assert envelope["context"]["timestamp"] == "2026-11-29T05:30:00.000Z"


def test_a_time_without_a_timezone_is_refused():
    with pytest.raises(ValueError, match="timezone"):
        build_on_search(SAMBAR_CATALOGUE, SEARCH, datetime(2026, 11, 29, 11, 0))


def test_seller_app_declares_its_network_participant_type():
    descriptor = on_search(SAMBAR_CATALOGUE)["message"]["catalog"]["bpp/descriptor"]
    assert descriptor["name"] == SELLER_APP.name
    assert descriptor["tags"] == [{"code": "bpp_terms", "list": [{"code": "np_type", "value": "MSN"}]}]


# --- the item ---------------------------------------------------------------------------------------

def test_price_is_the_approved_selling_price_and_maximum_value_is_the_mrp():
    price = first_item(on_search(SAMBAR_CATALOGUE))["price"]
    assert price == {"currency": "INR", "value": "110.00", "maximum_value": "120.00"}


@BOTH_CATALOGUES
def test_every_food_item_carries_both_statutory_blocks(catalogue):
    item, facts = first_item(on_search(catalogue)), catalogue.items[0]
    assert item["category_id"] == facts.category_id
    assert item[PACKAGED_BLOCK]["manufacturer_or_packer_name"] == facts.maker_name
    assert item[PACKAGED_BLOCK]["month_year_of_manufacture_packing_import"] == facts.month_year_of_packing
    assert item[FOOD_BLOCK]["brand_owner_FSSAI_license_no"] == facts.fssai_number
    assert item[FOOD_BLOCK]["nutritional_info"] == facts.nutrition


def test_licence_numbers_that_do_not_apply_are_marked_na():
    food = first_item(on_search(PICKLE_CATALOGUE))[FOOD_BLOCK]
    assert (food["other_FSSAI_license_no"], food["importer_FSSAI_license_no"]) == ("NA", "NA")


def test_consumer_care_is_written_as_name_email_phone():
    item = first_item(on_search(SAMBAR_CATALOGUE))
    expected = "Savitri Home Masala,savitri.masala@example.org,9876543211"
    assert item[CONSUMER_CARE] == expected
    assert item[PACKAGED_BLOCK]["contact_details_consumer_care"] == expected


def test_barcode_is_sent_as_an_ean_code_and_label_photos_as_images():
    descriptor = first_item(on_search(SAMBAR_CATALOGUE))["descriptor"]
    assert descriptor["code"] == "1:9521234000013"
    assert descriptor["symbol"] == SAMBAR_POWDER.image_urls[0]
    assert descriptor["images"] == list(SAMBAR_POWDER.image_urls)


def test_pack_size_is_given_in_ondc_units_and_as_label_text():
    item = first_item(on_search(SAMBAR_CATALOGUE))
    assert item["quantity"] == {"unitized": {"measure": {"unit": "gram", "value": "200"}},
                                "available": {"count": "99"}, "maximum": {"count": "10"}}
    assert item[FOOD_BLOCK]["net_quantity"] == "200 g"
    assert item[PACKAGED_BLOCK]["net_quantity_or_measure_of_commodity_in_pkg"] == "200 g"


def test_each_item_sits_in_a_variant_group_as_the_validator_requires():
    provider = first_provider(on_search(SAMBAR_CATALOGUE))
    group = provider["categories"][0]
    assert provider["items"][0]["parent_item_id"] == group["id"]
    assert {"code": "type", "list": [{"code": "type", "value": "variant_group"}]} in group["tags"]


def serviceability(envelope: dict[str, Any]) -> list[dict[str, Any]]:
    return [tag for tag in first_provider(envelope)["tags"] if tag["code"] == "serviceability"]


def area_of(tag: dict[str, Any]) -> list[str]:
    return [tag_value(tag, code) for code in ("type", "val", "unit")]


def test_an_empty_pin_code_area_is_refused_never_read_as_all_of_india():
    """Review, 2 Dec: an empty list of PIN codes read as all of India, so a slip would widen her listing."""
    with pytest.raises(ValueError, match="PIN code"):
        ServiceArea("")


def test_all_of_india_is_ondc_type_12():
    [tag] = serviceability(on_search(SAMBAR_CATALOGUE))
    assert area_of(tag) == ["12", "IND", "country"]


def test_her_states_pin_codes_are_ondc_type_11_and_pass_the_in_house_check():
    """Live test, 2 Dec: she was told her listing stays in her state, but the listing said all of India."""
    envelope = on_search(replace(SAMBAR_CATALOGUE, area=ServiceArea("522001-522003,522005")))
    [tag] = serviceability(envelope)
    assert area_of(tag) == ["11", "522001-522003,522005", "pincode"]
    assert validate_on_search(envelope) == ()


@pytest.mark.parametrize("code, value", [("val", "52200"), ("val", "522001-52200x"), ("val", ""),
                                         ("unit", "km"), ("type", "13")])
def test_the_in_house_check_refuses_a_delivery_area_the_validator_would(code, value):
    envelope = on_search(replace(SAMBAR_CATALOGUE, area=ServiceArea("522001")))
    [tag] = serviceability(envelope)
    next(entry for entry in tag["list"] if entry["code"] == code)["value"] = value
    assert any(path.startswith(f"{PROVIDER}.tags[0].") for path in paths(validate_on_search(envelope)))


def test_the_in_house_check_wants_one_delivery_area_for_each_product_category():
    envelope = on_search(SAMBAR_CATALOGUE)
    first_provider(envelope)["tags"] = [tag for tag in first_provider(envelope)["tags"]
                                        if tag["code"] != "serviceability"]
    assert f"{PROVIDER}.tags" in paths(validate_on_search(envelope))


@pytest.mark.parametrize("code", ["location", "category"])
def test_the_in_house_check_wants_the_area_to_name_this_shop_and_its_category(code):
    envelope = on_search(SAMBAR_CATALOGUE)
    [tag] = serviceability(envelope)
    next(entry for entry in tag["list"] if entry["code"] == code)["value"] = "elsewhere"
    assert f"{PROVIDER}.tags[0]" in paths(validate_on_search(envelope))


def test_serviceability_names_each_item_category_once():
    rasam = replace(SAMBAR_POWDER, item_id="rasam-powder-100g", name="Rasam Powder 100 g",
                    common_name="Rasam powder", code=ProductCode.ean("9521234000037"))
    provider = first_provider(on_search(replace(SAMBAR_CATALOGUE, items=(SAMBAR_POWDER, rasam, MANGO_PICKLE))))
    serviceability = [tag for tag in provider["tags"] if tag["code"] == "serviceability"]
    assert [tag_value(tag, "category") for tag in serviceability] == ["Masala & Seasoning", "Pickles and Chutney"]
    assert len({item["parent_item_id"] for item in provider["items"]}) == 3


def test_shop_hours_become_one_timing_for_orders_and_delivery():
    provider = first_provider(on_search(SAMBAR_CATALOGUE))
    location_id = provider["locations"][0]["id"]
    timings = [tag for tag in provider["tags"] if tag["code"] == "timing"]
    assert timings == [{"code": "timing", "list": [
        {"code": "type", "value": "All"}, {"code": "location", "value": location_id},
        {"code": "day_from", "value": "1"}, {"code": "day_to", "value": "7"},
        {"code": "time_from", "value": "0900"}, {"code": "time_to", "value": "1900"},
    ]}]


# --- the buyer's search -------------------------------------------------------------------------

def test_search_request_is_read_from_the_buyer_search():
    assert search_request_from(load_json(BUYER_SEARCH)) == SEARCH


def test_a_search_outside_ret10_grocery_is_refused():
    search = load_json(BUYER_SEARCH)
    elsewhere = {**search, "context": {**search["context"], "domain": "ONDC:RET11"}}
    with pytest.raises(ValueError, match="RET10"):
        search_request_from(elsewhere)


def test_a_search_on_another_core_version_is_refused():
    search = load_json(BUYER_SEARCH)
    newer = {**search, "context": {**search["context"], "core_version": "1.2.5"}}
    with pytest.raises(ValueError, match="core version"):
        search_request_from(newer)


def test_a_search_without_its_ids_is_refused():
    search = load_json(BUYER_SEARCH)
    context = {key: value for key, value in search["context"].items() if key != "message_id"}
    with pytest.raises(ValueError, match="message_id"):
        search_request_from({**search, "context": context})


# --- the in-house check, mirroring the validator -------------------------------------------------

def test_category_map_mirrors_the_validator():
    assert len(STATUTORY_BLOCK_BY_CATEGORY) == 29
    assert STATUTORY_BLOCK_BY_CATEGORY["Pickles and Chutney"] == FOOD_BLOCK
    assert STATUTORY_BLOCK_BY_CATEGORY["Masala & Seasoning"] == PACKAGED_BLOCK
    assert STATUTORY_BLOCK_BY_CATEGORY["Fruits and Vegetables"] is None


@BOTH_CATALOGUES
def test_a_complete_catalogue_passes_the_in_house_check(catalogue):
    assert validate_on_search(on_search(catalogue)) == ()


def test_a_category_outside_the_grocery_list_is_reported():
    envelope = on_search(with_item_changes(SAMBAR_CATALOGUE, category_id="Podi"))
    assert paths(validate_on_search(envelope)) == [f"{ITEM}.category_id"]


def test_masala_needs_the_packers_name_in_its_packaged_commodities_block():
    envelope = on_search(with_item_changes(SAMBAR_CATALOGUE, maker_name=""))
    assert paths(validate_on_search(envelope)) == [f"{ITEM}.{PACKAGED_BLOCK}.manufacturer_or_packer_name"]


def test_pickle_needs_nutrition_in_its_prepackaged_food_block():
    envelope = on_search(with_item_changes(PICKLE_CATALOGUE, nutrition=""))
    assert paths(validate_on_search(envelope)) == [f"{ITEM}.{FOOD_BLOCK}.nutritional_info"]


@pytest.mark.parametrize("value", ["", "  ", None, 12345678901234], ids=["empty", "blank", "null", "number"])
def test_a_food_block_needs_every_licence_field_as_text_even_on_masala(value):
    envelope = with_item_field(on_search(SAMBAR_CATALOGUE), (FOOD_BLOCK, "importer_FSSAI_license_no"), value)
    assert paths(validate_on_search(envelope)) == [f"{ITEM}.{FOOD_BLOCK}.importer_FSSAI_license_no"]


def test_selling_price_above_the_mrp_is_reported():
    envelope = on_search(with_item_changes(SAMBAR_CATALOGUE, selling_price=Decimal("130")))
    assert paths(validate_on_search(envelope)) == [f"{ITEM}.price.value"]


@pytest.mark.parametrize("selling", [Decimal("0.50"), Decimal("0")], ids=["paise", "zero"])
def test_a_selling_price_below_one_rupee_is_reported(selling):
    envelope = on_search(with_item_changes(SAMBAR_CATALOGUE, selling_price=selling))
    assert paths(validate_on_search(envelope)) == [f"{ITEM}.price.value"]


def test_an_mrp_that_is_not_a_number_is_reported():
    envelope = with_item_field(on_search(SAMBAR_CATALOGUE), ("price", "maximum_value"), "one twenty")
    assert paths(validate_on_search(envelope)) == [f"{ITEM}.price.maximum_value"]


@pytest.mark.parametrize("ean", ["12345", "9521234000014", "952123400001A"], ids=["short", "check-digit", "letter"])
def test_barcode_must_be_a_valid_8_or_13_digit_ean(ean):
    envelope = on_search(with_item_changes(SAMBAR_CATALOGUE, code=ProductCode.ean(ean)))
    assert paths(validate_on_search(envelope)) == [f"{ITEM}.descriptor.code"]


def test_an_eight_digit_ean_is_accepted():
    eight_digits = ProductCode.ean("95200002")
    assert validate_on_search(on_search(with_item_changes(SAMBAR_CATALOGUE, code=eight_digits))) == ()


def test_a_product_without_a_barcode_goes_out_with_a_seller_code():
    envelope = on_search(GONGURA_CATALOGUE)
    assert first_item(envelope)["descriptor"]["code"] == "5:GONGURAPICKLE250G"
    assert validate_on_search(envelope) == ()


def test_a_seller_code_is_the_item_id_in_capital_letters_and_digits():
    assert seller_code("mango-pickle-500g") == ProductCode.seller("MANGOPICKLE500G")
    assert ProductCode.seller("MANGOPICKLE500G").as_ondc() == "5:MANGOPICKLE500G"


@pytest.mark.parametrize("code", ["5:ANG-0001", "5:", "5:ANG 1", "5:" + "0001".translate(TELUGU_DIGITS)],
                         ids=["hyphen", "empty", "space", "telugu-digits"])
def test_a_seller_code_must_be_plain_letters_and_digits(code):
    envelope = with_item_field(on_search(GONGURA_CATALOGUE), ("descriptor", "code"), code)
    assert paths(validate_on_search(envelope)) == [f"{ITEM}.descriptor.code"]


@pytest.mark.parametrize("code", ["3:9521234000013", "4:0904", "2:9789352134656"], ids=["gtin", "hsn", "isbn"])
def test_grocery_takes_only_an_ean_or_a_seller_code(code):
    envelope = with_item_field(on_search(SAMBAR_CATALOGUE), ("descriptor", "code"), code)
    assert paths(validate_on_search(envelope)) == [f"{ITEM}.descriptor.code"]


@pytest.mark.parametrize("care", [
    ConsumerCare(name="Savitri, Guntur", email="savitri.masala@example.org", phone="9876543211"),
    ConsumerCare(name="Savitri Home Masala", email="savitri.masala", phone="9876543211"),
    ConsumerCare(name="Savitri Home Masala", email="savitri.masala@example.org", phone="98765 43211"),
    ConsumerCare(name="Savitri Home Masala", email="savitri.masala@example.org",
                 phone="9876543211".translate(TELUGU_DIGITS)),
], ids=["comma-in-name", "bad-email", "phone-with-space", "phone-in-telugu-digits"])
def test_consumer_care_must_be_name_email_and_a_plain_phone_number(care):
    envelope = on_search(with_item_changes(SAMBAR_CATALOGUE, consumer_care=care))
    assert paths(validate_on_search(envelope)) == [f"{ITEM}.{CONSUMER_CARE}"]


def test_a_pack_size_below_one_unit_is_reported():
    half_kilo = NetQuantity(Decimal("0.5"), Unit.KILOGRAM)
    envelope = on_search(with_item_changes(SAMBAR_CATALOGUE, net_quantity=half_kilo))
    assert paths(validate_on_search(envelope)) == [f"{ITEM}.quantity.unitized.measure.value"]


@pytest.mark.parametrize(("key", "value"), [("unit", "kg"), ("value", "two hundred")], ids=["unit", "amount"])
def test_a_pack_size_ondc_cannot_read_is_reported(key, value):
    envelope = with_item_field(on_search(SAMBAR_CATALOGUE), ("quantity", "unitized", "measure", key), value)
    assert paths(validate_on_search(envelope)) == [f"{ITEM}.quantity.unitized.measure.{key}"]


def test_a_statutory_block_sent_as_text_is_reported():
    envelope = with_item_field(on_search(PICKLE_CATALOGUE), (FOOD_BLOCK,), "Ingredients: mango, oil")
    assert paths(validate_on_search(envelope)) == [f"{ITEM}.{FOOD_BLOCK}"]


def test_an_envelope_without_a_shop_is_reported():
    envelope = on_search(SAMBAR_CATALOGUE)
    catalog = {**envelope["message"]["catalog"], "bpp/providers": []}
    assert paths(validate_on_search({**envelope, "message": {"catalog": catalog}})) == ["bpp/providers"]


@pytest.mark.parametrize(("changes", "path"), [
    ({"gps": "16.2998,80.4577"}, f"{PROVIDER}.locations[0].gps"),
    ({"phone": "+91 98765 43211"}, f"{PROVIDER}.fulfillments[0].contact.phone"),
    ({"phone": "9876543211".translate(TELUGU_DIGITS)}, f"{PROVIDER}.fulfillments[0].contact.phone"),
    ({"email": "savitri.masala"}, f"{PROVIDER}.fulfillments[0].contact.email"),
    ({"email": "savitri..masala@example.org"}, f"{PROVIDER}.fulfillments[0].contact.email"),
    ({"email": "a@@b.c"}, f"{PROVIDER}.fulfillments[0].contact.email"),
    ({"address": replace(SAVITRI.address, pin_code="52200")}, f"{PROVIDER}.locations[0].address.area_code"),
    ({"address": replace(SAVITRI.address, pin_code="522002\n")}, f"{PROVIDER}.locations[0].address.area_code"),
    ({"address": replace(SAVITRI.address, pin_code="522002".translate(DEVANAGARI_DIGITS))},
     f"{PROVIDER}.locations[0].address.area_code"),
], ids=["gps", "phone", "phone-in-telugu-digits", "email", "email-double-dot", "email-two-ats", "pin-code",
        "pin-code-with-newline", "pin-code-in-devanagari-digits"])
def test_shop_details_the_validator_checks_are_reported(changes, path):
    envelope = on_search(with_shop_changes(SAMBAR_CATALOGUE, **changes))
    assert paths(validate_on_search(envelope)) == [path]


@pytest.mark.parametrize(("hours", "path"), [
    (replace(HOURS, opens_at="9:00"), f"{TIMING_TAG}.time_from"),
    (replace(HOURS, opens_at="1900", closes_at="0900"), f"{TIMING_TAG}.time_from"),
    (replace(HOURS, closes_at="2400"), f"{TIMING_TAG}.time_from"),
    (replace(HOURS, day_from=6, day_to=2), f"{TIMING_TAG}.day_from"),
    (replace(HOURS, day_to=8), f"{TIMING_TAG}.day_from"),
], ids=["colon", "closes-before-opening", "hour-24", "days-backwards", "day-8"])
def test_shop_hours_the_validator_cannot_read_are_reported(hours, path):
    envelope = on_search(with_shop_changes(SAMBAR_CATALOGUE, hours=hours))
    assert paths(validate_on_search(envelope)) == [path]


@pytest.mark.parametrize(("terms", "key"), [
    (OrderTerms(time_to_ship="1 day"), "@ondc/org/time_to_ship"),
    (OrderTerms(return_window="7 days"), "@ondc/org/return_window"),
], ids=["time-to-ship", "return-window"])
def test_order_terms_must_be_iso_8601_durations(terms, key):
    envelope = on_search(with_shop_changes(SAMBAR_CATALOGUE, terms=terms))
    assert paths(validate_on_search(envelope)) == [f"{ITEM}.{key}"]


@pytest.mark.parametrize(("changes", "path"), [
    ({"bpp_uri": "https://other.example.org/ondc"}, "context.bpp_uri"),
    ({"bpp_id": "https://seller.example.org"}, "context.bpp_id"),
], ids=["uri-without-id", "id-is-a-url"])
def test_seller_app_ids_the_validator_checks_are_reported(changes, path):
    envelope = on_search(replace(SAMBAR_CATALOGUE, seller_app=replace(SELLER_APP, **changes)))
    assert paths(validate_on_search(envelope)) == [path]


def test_buyer_ids_the_validator_checks_are_reported():
    search = replace(SEARCH, bap_uri="https://elsewhere.example.org/ondc", message_id=SEARCH.transaction_id)
    envelope = build_on_search(SAMBAR_CATALOGUE, search, RESPONDED_AT)
    assert paths(validate_on_search(envelope)) == ["context.bap_uri", "context.message_id"]


@pytest.mark.parametrize("field", ["short_desc", "long_desc"])
def test_an_item_needs_both_descriptions(field):
    envelope = on_search(with_item_changes(SAMBAR_CATALOGUE, **{field: ""}))
    assert paths(validate_on_search(envelope)) == [f"{ITEM}.descriptor.{field}"]


def test_an_item_needs_a_name():
    envelope = on_search(with_item_changes(SAMBAR_CATALOGUE, name="  "))
    assert paths(validate_on_search(envelope)) == [f"{ITEM}.descriptor.name"]


@pytest.mark.parametrize("cap", [0, -1], ids=["zero", "negative"])
def test_a_per_order_limit_below_one_is_reported(cap):
    envelope = on_search(with_item_changes(SAMBAR_CATALOGUE, max_per_order=cap))
    assert paths(validate_on_search(envelope)) == [f"{ITEM}.quantity.maximum.count"]


def test_an_available_count_other_than_99_or_0_is_reported():
    envelope = with_item_field(on_search(SAMBAR_CATALOGUE), ("quantity", "available", "count"), "5")
    assert paths(validate_on_search(envelope)) == [f"{ITEM}.quantity.available.count"]


@pytest.mark.parametrize(("keys", "value"), [
    (("price", "value"), "110.00".translate(DEVANAGARI_DIGITS)),
    (("descriptor", "code"), "1:" + "9521234000013".translate(TELUGU_DIGITS)),
    (("quantity", "unitized", "measure", "value"), "200".translate(DEVANAGARI_DIGITS)),
    (("quantity", "unitized", "measure", "value"), "1e3"),
], ids=["price-in-devanagari-digits", "ean-in-telugu-digits", "pack-in-devanagari-digits", "pack-as-exponent"])
def test_numbers_must_be_plain_ascii_digits_as_the_validator_reads_them(keys, value):
    envelope = with_item_field(on_search(SAMBAR_CATALOGUE), keys, value)
    assert paths(validate_on_search(envelope)) == [f"{ITEM}.{'.'.join(keys)}"]


def test_a_catalogue_without_items_is_reported():
    envelope = on_search(replace(SAMBAR_CATALOGUE, items=()))
    assert paths(validate_on_search(envelope)) == [f"{PROVIDER}.items"]


def test_every_issue_names_its_source():
    envelope = on_search(with_item_changes(SAMBAR_CATALOGUE, category_id="Podi", nutrition=""))
    issues = validate_on_search(envelope)
    assert issues and all(issue.source for issue in issues)


# --- the frozen proof -----------------------------------------------------------------------------

@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_fixture_is_exactly_what_build_on_search_makes(name):
    assert load_json(on_search_path(name)) == on_search(FIXTURE_CATALOGUES[name])


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_fixture_passes_the_in_house_check(name):
    assert validate_on_search(load_json(on_search_path(name))) == ()


def old_validator_errors(response: dict[str, Any]) -> frozenset[str]:
    """The error keys the old validator reported for our on_search; none when it accepted the log."""
    report = response["response"]["report"] or {}
    return frozenset(report.get(ON_SEARCH_KEY) or ())


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_frozen_validator_reply_is_for_exactly_this_fixture(name):
    assert load_json(response_path(name))["response"]["payload"] == validator_log(name)


@pytest.mark.parametrize("name", [name for name in FIXTURE_NAMES if not OLD_VALIDATOR_ERRORS[name]])
def test_official_validator_found_zero_errors_in_the_frozen_barcode_fixtures(name):
    response = load_json(response_path(name))
    assert response["success"] is True
    assert response["response"]["message"] == "Logs were verified successfully"
    assert response["response"]["report"] == {}


def test_old_validator_objects_to_the_seller_code_and_nothing_else():
    response = load_json(response_path("gongura_pickle"))
    assert response["success"] is False
    assert old_validator_errors(response) == OLD_VALIDATOR_ERRORS["gongura_pickle"]


def fingerprint(payload: Any) -> str:
    """SHA-256 of the payload as canonical JSON, so line endings and spacing do not matter."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_ondc_workbench_accepted_exactly_this_fixture(name):
    """ONDC's current compliance tool ACKed each fixture, including the one without a barcode."""
    result = load_json(WORKBENCH_RESULTS)["fixtures"][name]
    assert result["sha256"] == fingerprint(load_json(on_search_path(name)))
    assert result["reply"] == ACK


def test_ondc_workbench_refused_the_broken_controls():
    """The ACKs mean something: the same tool refused a GTIN item code and a missing domain."""
    gtin_code, no_domain = (control["reply"] for control in load_json(WORKBENCH_RESULTS)["controls"])
    assert gtin_code["message"]["ack"]["status"] == "NACK"
    assert "ITEMS_DESCRIPTOR_CODE" in gtin_code["error"]["message"]
    assert no_domain != ACK


def post_to_validator(url: str, log: dict[str, Any]) -> dict[str, Any]:
    try:
        reply = httpx.post(url, json=validator_request(log), timeout=VALIDATOR_TIMEOUT_SECONDS)
    except httpx.TransportError as error:
        pytest.fail(f"No ONDC validator at {url} ({error}). Start it as tools/ondc_validator/README.md shows.")
    return reply.json()


def broken_copy(envelope: dict[str, Any]) -> dict[str, Any]:
    """The same catalogue with one schema error and three rule errors that the validator must catch."""
    broken = copy.deepcopy(envelope)
    item = first_item(broken)
    item["quantity"]["available"]["count"] = "5"
    item["price"]["value"] = "999.00"
    item["descriptor"]["code"] = "1:12345"
    del item[FOOD_BLOCK]["nutritional_info"]
    return broken


@pytest.fixture(scope="module")
def checked_validator_url() -> str:
    """The URL of a local validator that is shown to run all of its checks.

    Upstream, the on_search schema has a 'required' list inside 'properties', so AJV rejects the schema on
    its first compile and the validator skips schema checks for that one request. AJV keeps the schema, so
    later requests are schema-checked. Hence one throwaway post, then a broken copy that must fail both ways.
    """
    url = os.environ.get(VALIDATOR_URL_ENV, DEFAULT_VALIDATOR_URL)
    envelope = on_search(FIXTURE_CATALOGUES[FIXTURE_NAMES[0]])
    search = load_json(BUYER_SEARCH)
    post_to_validator(url, {SEARCH_KEY: search, ON_SEARCH_KEY: envelope})
    control = post_to_validator(url, {SEARCH_KEY: search, ON_SEARCH_KEY: broken_copy(envelope)})
    report = control["response"]["report"][ON_SEARCH_KEY]
    assert any(key.startswith("schemaErr") for key in report), report
    assert len(report) >= 4, report
    return url


@pytest.mark.ondc_live
@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_official_validator_gives_the_expected_verdict(name, checked_validator_url):
    """Posts a fixture to the local validator: barcode fixtures must pass, and the seller-code fixture must fail
    on its item code alone. Set ANGATLO_REFREEZE_ONDC_FIXTURES=1 to rebuild the fixtures and re-save the replies."""
    refreeze = os.environ.get(REFREEZE_ENV) == "1"
    if refreeze:
        write_json(on_search_path(name), on_search(FIXTURE_CATALOGUES[name]))
    response = post_to_validator(checked_validator_url, validator_log(name))
    if refreeze:
        write_json(response_path(name), response)
    report = json.dumps(response["response"].get("report"), indent=2)
    assert old_validator_errors(response) == OLD_VALIDATOR_ERRORS[name], report
    assert response["success"] is (not OLD_VALIDATOR_ERRORS[name]), report


@pytest.mark.ondc_live
def test_official_validator_accepts_every_states_real_delivery_area(checked_validator_url):
    """India Post's codes for each of the 36 states and union territories (india_post/state_pincodes.csv), written
    as Angatlo writes them; the largest, Gujarat's, is about 6,400 characters."""
    search, refused = load_json(BUYER_SEARCH), {}
    for state in areas.directory().states:
        area = ServiceArea(areas.pin_ranges(areas.pincodes_in(state)))
        reply = post_to_validator(checked_validator_url,
                                  {SEARCH_KEY: search, ON_SEARCH_KEY: on_search(replace(SAMBAR_CATALOGUE, area=area))})
        if reply["success"] is not True:
            refused[state] = reply["response"].get("report")
    assert len(areas.directory().states) == 36 and refused == {}, json.dumps(refused, indent=2)[:2000]


@pytest.mark.ondc_live
def test_official_validator_accepts_her_area_by_pin_code_and_refuses_a_broken_one(checked_validator_url):
    """2 Dec: until she has GST registration her listing names her state's PIN codes (type 11), not all of
    India. ONDC's validator must accept that area as Angatlo writes it, ranges and single codes together, and
    must refuse a code that is not 6 digits, so that its acceptance means something."""
    search = load_json(BUYER_SEARCH)
    good = on_search(replace(SAMBAR_CATALOGUE, area=ServiceArea("522001-522003,522005,522007-522009")))
    reply = post_to_validator(checked_validator_url, {SEARCH_KEY: search, ON_SEARCH_KEY: good})
    assert reply["success"] is True, json.dumps(reply["response"].get("report"), indent=2)
    broken = copy.deepcopy(good)
    [tag] = serviceability(broken)
    next(entry for entry in tag["list"] if entry["code"] == "val")["value"] = "522001-52200"
    control = post_to_validator(checked_validator_url, {SEARCH_KEY: search, ON_SEARCH_KEY: broken})
    report = control["response"]["report"][ON_SEARCH_KEY]
    assert control["success"] is False and any("pincode" in str(message) for message in report.values()), report

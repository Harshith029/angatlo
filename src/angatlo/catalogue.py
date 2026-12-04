"""Builds the ONDC catalogue reply (on_search) for a home food maker, and checks it before it is sent.

Target: retail grocery, domain ONDC:RET10, core version 1.2.0. The shape follows ONDC's official
log-validation-utility (github.com/ONDC-Official/log-validation-utility, commit 4d13362; files
utils/Retail/Search/on_search.ts, utils/index.ts, constants/category.ts and schema/Retail/RET/on_search.ts).
The validator's rules are mirrored in validate_on_search, so the agent can ask her to fix a fact before
anything is published. The two statutory blocks come from angatlo.ondc.build_item.

One rule follows ONDC's current compliance tool, the Protocol Workbench, instead: a grocery item code may be
an EAN ("1:") or a seller's own code ("5:", ONDC's "others"), so a maker without a barcode can still list.
See docs/research/ean-barcode-path.md.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum
from types import MappingProxyType
from typing import Any

from angatlo.ondc import CONSUMER_CARE, FOOD_BLOCK, PACKAGED_BLOCK, Issue, ListingFacts, build_item, validate_item

DOMAIN = "ONDC:RET10"
CORE_VERSION = "1.2.0"
COUNTRY = "IND"
CONTEXT_TTL = "PT30S"  # the only context ttl the validator accepts
CATALOGUE_TTL = "P1D"  # how long buyer apps may keep the catalogue
CURRENCY = "INR"
NOT_APPLICABLE = "NA"
ENABLED = "enable"
IN_STOCK = "99"  # ONDC's available counts: "99" in stock, "0" out of stock
OUT_OF_STOCK = "0"
LOCATION_ID = "L1"
FULFILLMENT_ID = "F1"
DELIVERY = "Delivery"
TIMING = "timing"
ALL_TIMINGS = "All"  # one timing for taking orders and for delivery
SERVICEABILITY = "serviceability"
ALL_INDIA_TYPE, ALL_INDIA_UNIT = "12", "country"
PAN_INDIA = (("type", ALL_INDIA_TYPE), ("val", COUNTRY), ("unit", ALL_INDIA_UNIT))  # serviceability type 12
PIN_CODES_TYPE, PIN_CODES_UNIT = "11", "pincode"  # serviceability type 11, "intercity": a list of PIN codes
SERVICEABILITY_ENTRIES = 5  # location, category, type, val and unit: the validator wants exactly these
TIME_TO_SHIP = "@ondc/org/time_to_ship"
RETURN_WINDOW = "@ondc/org/return_window"
MIN_PRICE_RUPEES = Decimal("1")
MIN_PACK_AMOUNT = Decimal("1")
MIN_PER_ORDER = 1

ONDC_VALIDATOR = "ONDC log-validation-utility (RET10, 1.2.0)"
ONDC_WORKBENCH = "ONDC Protocol Workbench (RET10 release rules, 26 Nov 2026)"
ONDC_PRICE_FORMAT = "ONDC price format (rupees as a decimal string)"
ONDC_GPS_RULE = "ONDC's six-decimal GPS rule (the validator's own check of it never fails)"
GS1_RULES = "GS1 barcode check digit"
ANGATLO_RULES = "Angatlo listing rules"

# category_id -> the statutory block the validator demands for it (constants/category.ts,
# groceryCategoryMappingWithStatutory). None: no block demanded. A category outside this list fails.
STATUTORY_BLOCK_BY_CATEGORY: Mapping[str, str | None] = MappingProxyType({
    "Bakery, Cakes & Dairy": FOOD_BLOCK,
    "Dairy and Cheese": FOOD_BLOCK,
    "Snacks, Dry Fruits, Nuts": FOOD_BLOCK,
    "Cereals and Breakfast": FOOD_BLOCK,
    "Sauces, Spreads and Dips": FOOD_BLOCK,
    "Chocolates and Biscuits": FOOD_BLOCK,
    "Tinned and Processed Food": FOOD_BLOCK,
    "Energy and Soft Drinks": FOOD_BLOCK,
    "Fruit Juices and Fruit Drinks": FOOD_BLOCK,
    "Snacks and Namkeen": FOOD_BLOCK,
    "Ready to Cook and Eat": FOOD_BLOCK,
    "Pickles and Chutney": FOOD_BLOCK,
    "Indian Sweets": FOOD_BLOCK,
    "Frozen Snacks": FOOD_BLOCK,
    "Masala & Seasoning": PACKAGED_BLOCK,
    "Oil & Ghee": PACKAGED_BLOCK,
    "Eggs, Meat & Fish": PACKAGED_BLOCK,
    "Pet Care": PACKAGED_BLOCK,
    "Pasta, Soup and Noodles": PACKAGED_BLOCK,
    "Cooking and Baking Needs": PACKAGED_BLOCK,
    "Atta, Flours and Sooji": PACKAGED_BLOCK,
    "Rice and Rice Products": PACKAGED_BLOCK,
    "Dals and Pulses": PACKAGED_BLOCK,
    "Salt, Sugar and Jaggery": PACKAGED_BLOCK,
    "Tea and Coffee": PACKAGED_BLOCK,
    "Fruits and Vegetables": None,
    "Water": None,
    "Frozen Vegetables": None,
    "Gift Voucher": None,
})

# Fields the validator needs as non-empty text in each block (utils/index.ts, checkForStatutory).
# On RET10 it also needs every food-block field whenever that block is sent (on_search.ts).
STATUTORY_FIELDS: Mapping[str, tuple[str, ...]] = MappingProxyType({
    FOOD_BLOCK: ("nutritional_info", "additives_info", "brand_owner_FSSAI_license_no",
                 "other_FSSAI_license_no", "importer_FSSAI_license_no"),
    PACKAGED_BLOCK: ("manufacturer_or_packer_name", "manufacturer_or_packer_address",
                     "common_or_generic_name_of_commodity", "month_year_of_manufacture_packing_import"),
})
LICENCES_NOT_APPLICABLE = MappingProxyType({
    "other_FSSAI_license_no": NOT_APPLICABLE,  # she holds no other FSSAI licence for this product
    "importer_FSSAI_license_no": NOT_APPLICABLE,  # she makes it; nothing is imported
})

ONDC_UNITS = frozenset({"unit", "dozen", "gram", "kilogram", "tonne", "litre", "millilitre"})
STOCK_COUNTS = frozenset({IN_STOCK, OUT_OF_STOCK})
URL_LIKE_ID = ("http", "www")  # the validator's checkBppIdOrBapId refuses ids that start like a URL

# The validator is JavaScript: there \d means 0-9 only, and $ never matches before a final newline. So these
# patterns spell out [0-9] and are used with fullmatch. A number in Telugu or Devanagari digits fails, as it does there.
PRICE = re.compile(r"[0-9]+(\.[0-9]{1,2})?")
MEASURE = re.compile(r"[0-9]+(\.[0-9]+)?")
COUNT = re.compile(r"[0-9]+")
EAN_CODE = re.compile(r"1:([0-9]{8}|[0-9]{13})")
SELLER_CODE = re.compile(r"5:[A-Za-z0-9]+")  # the old schema allows only letters and digits after "5:"
NOT_CODE_CHARACTER = re.compile(r"[^A-Za-z0-9]")
CARE_PHONE = re.compile(r"0?[0-9]{10,11}")  # what the validator's isValidPhoneNumber accepts, digits only
SHOP_PHONE = re.compile(r"[0-9]{10,11}")  # the schema also caps the shop phone at 11 characters
PIN_CODE = re.compile(r"[0-9]{6}")
GPS = re.compile(r"-?[0-9]{1,3}\.[0-9]{6},-?[0-9]{1,3}\.[0-9]{6}")  # exactly six decimal places each
HHMM = re.compile(r"([01][0-9]|2[0-3])[0-5][0-9]")
WEEKDAY = re.compile(r"[1-7]")
EMAIL = re.compile(r"\S+@\S+\.\S+")  # the validator's emailRegex, which it uses for consumer care
# ajv-formats' "email" and "duration" formats (full mode): the schema applies them to the shop email and order terms.
EMAIL_FORMAT = re.compile(r"[a-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
                          r"@(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]*[a-z0-9])?",
                          re.ASCII | re.IGNORECASE)
DURATION = re.compile(r"P(?!\Z)(([0-9]+Y)?([0-9]+M)?([0-9]+D)?(T(?=[0-9])([0-9]+H)?([0-9]+M)?([0-9]+S)?)?"
                      r"|([0-9]+W)?)")


class Unit(str, Enum):
    """Pack-size units ONDC accepts in item.quantity.unitized.measure.unit."""

    GRAM = "gram"
    KILOGRAM = "kilogram"
    MILLILITRE = "millilitre"
    LITRE = "litre"
    PIECE = "unit"


LABEL_UNIT = MappingProxyType({
    Unit.GRAM: "g", Unit.KILOGRAM: "kg", Unit.MILLILITRE: "ml", Unit.LITRE: "l", Unit.PIECE: "pieces",
})


class FoodMark(str, Enum):
    """The veg / non-veg mark, as ONDC's veg_nonveg tag codes it."""

    VEG = "veg"
    NON_VEG = "non_veg"
    EGG = "egg"


class CodeType(str, Enum):
    """The item code types grocery accepts: ONDC numbers an EAN barcode 1 and a seller's own code 5 ("others")."""

    EAN = "1"
    SELLER = "5"


@dataclass(frozen=True)
class ProductCode:
    """The item code ONDC sends as "<type>:<value>": her EAN if the pack has a barcode, else a seller code."""

    type: CodeType
    value: str

    @classmethod
    def ean(cls, digits: str) -> ProductCode:
        return cls(CodeType.EAN, digits)

    @classmethod
    def seller(cls, code: str) -> ProductCode:
        return cls(CodeType.SELLER, code)

    def as_ondc(self) -> str:
        return f"{self.type.value}:{self.value}"


def seller_code(item_id: str) -> ProductCode:
    """A stable code for a product without a barcode: its item id in capital letters and digits only."""
    return ProductCode.seller(NOT_CODE_CHARACTER.sub("", item_id).upper())


@dataclass(frozen=True)
class SellerApp:
    """The seller app (BPP) that publishes the maker's catalogue on ONDC."""

    bpp_id: str
    bpp_uri: str  # must contain bpp_id
    name: str
    symbol_url: str
    short_desc: str
    long_desc: str
    np_type: str = "MSN"  # MSN: a marketplace for many sellers; ISN: the seller's own app


@dataclass(frozen=True)
class Address:
    street: str
    locality: str
    city: str
    state: str
    pin_code: str  # 6 digits; ONDC calls it area_code


@dataclass(frozen=True)
class WorkingHours:
    """When she takes and ships orders: days 1 (Monday) to 7 (Sunday), times as HHMM."""

    day_from: int
    day_to: int
    opens_at: str
    closes_at: str


@dataclass(frozen=True)
class OrderTerms:
    """Her order terms. The defaults suit home-made food: no returns, cancel before dispatch, prepaid."""

    returnable: bool = False
    return_window: str = "P0D"  # ISO 8601 duration
    cancellable: bool = True
    seller_pickup_return: bool = False
    time_to_ship: str = "P1D"
    cash_on_delivery: bool = False


@dataclass(frozen=True)
class Shop:
    """Her shop: one ONDC provider with one location. Where it delivers is the catalogue's area."""

    provider_id: str
    name: str
    symbol_url: str  # a photo of her or her shop
    short_desc: str
    long_desc: str
    address: Address
    gps: str  # "latitude,longitude", six decimal places each
    phone: str  # 10 digits
    email: str
    hours: WorkingHours
    terms: OrderTerms = OrderTerms()


@dataclass(frozen=True)
class ConsumerCare:
    name: str
    email: str
    phone: str  # digits only

    def as_ondc(self) -> str:
        """ONDC writes consumer care as 'name,email,phone'."""
        return f"{self.name},{self.email},{self.phone}"


@dataclass(frozen=True)
class NetQuantity:
    amount: Decimal
    unit: Unit

    @property
    def label(self) -> str:
        """The net quantity as a label shows it, for example '200 g'."""
        return f"{_plain_number(self.amount)} {LABEL_UNIT[self.unit]}"


@dataclass(frozen=True)
class CatalogueItem:
    """One product as she sells it: the label facts plus what a seller app needs on ONDC."""

    item_id: str
    name: str
    common_name: str
    category_id: str  # one of STATUTORY_BLOCK_BY_CATEGORY, ONDC's RET10 grocery list
    code: ProductCode  # her barcode's EAN, or seller_code(item_id) when the pack has no barcode
    short_desc: str
    long_desc: str
    image_urls: tuple[str, ...]  # label photos; the first is shown first
    selling_price: Decimal  # the price she approved, in rupees
    mrp: Decimal  # the MRP printed on the label, in rupees
    net_quantity: NetQuantity
    month_year_of_packing: str  # MM/YYYY
    maker_name: str
    maker_address: str
    consumer_care: ConsumerCare
    fssai_number: str
    ingredients: str
    nutrition: str
    additives: str  # "NA" when there are none
    food_mark: FoodMark = FoodMark.VEG
    max_per_order: int = 10
    single_ingredient: bool = False


@dataclass(frozen=True)
class ServiceArea:
    """Where her shop delivers: all of India (ONDC serviceability type 12) when pin_codes is None; otherwise
    ONDC's type 11, her PIN codes written as "522001-522003,522005" (areas.pin_ranges). An empty list is
    refused, never read as all of India, so a slip can only narrow her listing, never widen it."""

    pin_codes: str | None = None

    def __post_init__(self) -> None:
        if self.pin_codes is not None and not self.pin_codes.strip():
            raise ValueError("a delivery area by PIN code needs at least one PIN code")

    def entries(self) -> tuple[tuple[str, str], ...]:
        if self.pin_codes is None:
            return PAN_INDIA
        return (("type", PIN_CODES_TYPE), ("val", self.pin_codes), ("unit", PIN_CODES_UNIT))


ALL_INDIA = ServiceArea()


@dataclass(frozen=True)
class Catalogue:
    """Who publishes, whose shop, which products, and where they go: everything build_on_search needs."""

    seller_app: SellerApp
    shop: Shop
    items: tuple[CatalogueItem, ...]
    area: ServiceArea = ALL_INDIA


@dataclass(frozen=True)
class SearchRequest:
    """The buyer app's search that the catalogue answers; on_search must echo these values."""

    bap_id: str
    bap_uri: str
    transaction_id: str
    message_id: str
    city: str  # "std:<STD code>", for example "std:0863" for Guntur


SEARCH_ECHO_FIELDS = ("bap_id", "bap_uri", "transaction_id", "message_id", "city")


def search_request_from(search: Mapping[str, Any]) -> SearchRequest:
    """Read, from a buyer app's search, the values an on_search must echo."""
    context = search.get("context") or {}
    if context.get("domain") != DOMAIN or context.get("core_version") != CORE_VERSION:
        raise ValueError(f"Angatlo answers {DOMAIN} searches on core version {CORE_VERSION} only.")
    missing = [field for field in SEARCH_ECHO_FIELDS if not context.get(field)]
    if missing:
        raise ValueError(f"The search context has no {', '.join(missing)}.")
    return SearchRequest(**{field: context[field] for field in SEARCH_ECHO_FIELDS})


def build_on_search(catalogue: Catalogue, search: SearchRequest, responded_at: datetime) -> dict[str, Any]:
    """Return the on_search reply to a buyer's search: the context, then her catalogue."""
    stamp = _timestamp(responded_at)
    return {
        "context": _context(catalogue.seller_app, search, stamp),
        "message": {"catalog": {
            "bpp/descriptor": _seller_app_descriptor(catalogue.seller_app),
            "bpp/providers": [_provider(catalogue.shop, catalogue.items, catalogue.area, stamp)],
        }},
    }


def _timestamp(moment: datetime) -> str:
    """UTC with milliseconds, the only form the validator accepts (JavaScript's toISOString)."""
    if moment.utcoffset() is None:
        raise ValueError("Give the time with a timezone, for example datetime.now(timezone.utc).")
    utc = moment.astimezone(timezone.utc)
    return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"


def _context(app: SellerApp, search: SearchRequest, stamp: str) -> dict[str, Any]:
    return {
        "domain": DOMAIN, "country": COUNTRY, "city": search.city, "action": "on_search",
        "core_version": CORE_VERSION, "bap_id": search.bap_id, "bap_uri": search.bap_uri,
        "bpp_id": app.bpp_id, "bpp_uri": app.bpp_uri, "transaction_id": search.transaction_id,
        "message_id": search.message_id, "timestamp": stamp, "ttl": CONTEXT_TTL,
    }


def _tag(code: str, entries: Iterable[tuple[str, str]]) -> dict[str, Any]:
    return {"code": code, "list": [{"code": key, "value": value} for key, value in entries]}


def _seller_app_descriptor(app: SellerApp) -> dict[str, Any]:
    return {
        "name": app.name, "symbol": app.symbol_url, "short_desc": app.short_desc,
        "long_desc": app.long_desc, "images": [app.symbol_url],
        "tags": [_tag("bpp_terms", (("np_type", app.np_type),))],
    }


def _provider(shop: Shop, items: tuple[CatalogueItem, ...], area: ServiceArea, stamp: str) -> dict[str, Any]:
    group_ids = tuple(f"V{number}" for number in range(1, len(items) + 1))
    return {
        "id": shop.provider_id,
        "time": {"label": ENABLED, "timestamp": stamp},
        "fulfillments": [{"id": FULFILLMENT_ID, "type": DELIVERY,
                          "contact": {"phone": shop.phone, "email": shop.email}}],
        "descriptor": {"name": shop.name, "symbol": shop.symbol_url, "short_desc": shop.short_desc,
                       "long_desc": shop.long_desc, "images": [shop.symbol_url]},
        "ttl": CATALOGUE_TTL,
        "locations": [_location(shop, stamp)],
        "categories": [_variant_group(group_id, item) for group_id, item in zip(group_ids, items, strict=True)],
        "items": [_item(item, group_id, shop.terms, stamp) for group_id, item in zip(group_ids, items, strict=True)],
        "tags": [*_serviceability(items, area), _timing(shop.hours)],
    }


def _location(shop: Shop, stamp: str) -> dict[str, Any]:
    hours, address = shop.hours, shop.address
    days = ",".join(str(day) for day in range(hours.day_from, hours.day_to + 1))
    return {
        "id": LOCATION_ID,
        "time": {"label": ENABLED, "timestamp": stamp, "days": days, "schedule": {"holidays": []},
                 "range": {"start": hours.opens_at, "end": hours.closes_at}},
        "gps": shop.gps,
        "address": {"locality": address.locality, "street": address.street, "city": address.city,
                    "area_code": address.pin_code, "state": address.state},
    }


def _variant_group(group_id: str, item: CatalogueItem) -> dict[str, Any]:
    """The validator demands categories, so each product gets a variant group; variants differ by pack size."""
    return {
        "id": group_id,
        "descriptor": {"name": item.common_name},
        "tags": [_tag("type", (("type", "variant_group"),)),
                 _tag("attr", (("name", "item.quantity.unitized.measure"), ("seq", "1")))],
    }


def _serviceability(items: tuple[CatalogueItem, ...], area: ServiceArea) -> list[dict[str, Any]]:
    """One construct per item category, as the validator counts them, each with the shop's area."""
    categories = dict.fromkeys(item.category_id for item in items)
    return [_tag(SERVICEABILITY, (("location", LOCATION_ID), ("category", category), *area.entries()))
            for category in categories]


def _timing(hours: WorkingHours) -> dict[str, Any]:
    return _tag(TIMING, (("type", ALL_TIMINGS), ("location", LOCATION_ID),
                         ("day_from", str(hours.day_from)), ("day_to", str(hours.day_to)),
                         ("time_from", hours.opens_at), ("time_to", hours.closes_at)))


def _item(item: CatalogueItem, group_id: str, terms: OrderTerms, stamp: str) -> dict[str, Any]:
    statutory = build_item(_listing_facts(item))
    return {
        "id": item.item_id,
        "time": {"label": ENABLED, "timestamp": stamp},
        "parent_item_id": group_id,
        "descriptor": _item_descriptor(item),
        "quantity": _quantity(item),
        "price": {"currency": CURRENCY, "value": _rupees(item.selling_price), "maximum_value": _rupees(item.mrp)},
        "category_id": item.category_id,
        "fulfillment_id": FULFILLMENT_ID,
        "location_id": LOCATION_ID,
        **_order_terms(terms),
        CONSUMER_CARE: statutory[CONSUMER_CARE],
        PACKAGED_BLOCK: statutory[PACKAGED_BLOCK],
        FOOD_BLOCK: {**statutory[FOOD_BLOCK], **LICENCES_NOT_APPLICABLE},
        "tags": [_tag("origin", (("country", COUNTRY),)), _tag("veg_nonveg", ((item.food_mark.value, "yes"),))],
    }


def _listing_facts(item: CatalogueItem) -> ListingFacts:
    return ListingFacts(
        item_id=item.item_id, name=item.name, common_name=item.common_name, image_urls=item.image_urls,
        mrp_rupees=_rupees(item.mrp), net_quantity=item.net_quantity.label,
        month_year_of_packing=item.month_year_of_packing, maker_name=item.maker_name,
        maker_address=item.maker_address, consumer_care=item.consumer_care.as_ondc(),
        fssai_number=item.fssai_number, ingredients=item.ingredients, nutrition=item.nutrition,
        additives=item.additives, single_ingredient=item.single_ingredient,
    )


def _item_descriptor(item: CatalogueItem) -> dict[str, Any]:
    return {
        "name": item.name, "code": item.code.as_ondc(),
        "symbol": item.image_urls[0] if item.image_urls else "",
        "short_desc": item.short_desc, "long_desc": item.long_desc, "images": list(item.image_urls),
    }


def _quantity(item: CatalogueItem) -> dict[str, Any]:
    measure = {"unit": item.net_quantity.unit.value, "value": _plain_number(item.net_quantity.amount)}
    return {"unitized": {"measure": measure}, "available": {"count": IN_STOCK},
            "maximum": {"count": str(item.max_per_order)}}


def _order_terms(terms: OrderTerms) -> dict[str, Any]:
    return {
        "@ondc/org/returnable": terms.returnable,
        "@ondc/org/cancellable": terms.cancellable,
        RETURN_WINDOW: terms.return_window,
        "@ondc/org/seller_pickup_return": terms.seller_pickup_return,
        TIME_TO_SHIP: terms.time_to_ship,
        "@ondc/org/available_on_cod": terms.cash_on_delivery,
    }


def _rupees(amount: Decimal) -> str:
    return f"{amount:.2f}"


def _plain_number(amount: Decimal) -> str:
    """'200', not '2E+2', and '0.5', not '0.50'."""
    return format(amount.normalize(), "f")


# --- the in-house check ------------------------------------------------------------------------------

def validate_on_search(envelope: Mapping[str, Any]) -> tuple[Issue, ...]:
    """Return every problem that would make the validator reject this on_search, plus a few stricter checks.

    Each Issue names its source, so the agent can tell ONDC's rules from Angatlo's own.
    """
    context_issues = tuple(_context_issues(envelope.get("context") or {}))
    providers = ((envelope.get("message") or {}).get("catalog") or {}).get("bpp/providers") or []
    if not providers:
        return (*context_issues, Issue("bpp/providers", "Add her shop to the catalogue.", ONDC_VALIDATOR))
    return (*context_issues, *(issue for index, provider in enumerate(providers)
                               for issue in _provider_issues(f"bpp/providers[{index}]", provider)))


def _context_issues(context: Mapping[str, Any]) -> Iterator[Issue]:
    """The validator's id rules: an id is not a URL, its URI contains it, and the two message ids differ."""
    for role in ("bap", "bpp"):
        node_id, uri = str(context.get(f"{role}_id") or ""), str(context.get(f"{role}_uri") or "")
        if not node_id or node_id.startswith(URL_LIKE_ID):
            yield Issue(f"context.{role}_id", f"The {role}_id must be a plain id, not a URL.", ONDC_VALIDATOR)
        elif node_id not in uri:
            yield Issue(f"context.{role}_uri", f"The {role}_uri must contain the {role}_id.", ONDC_VALIDATOR)
    if context.get("transaction_id") == context.get("message_id"):
        yield Issue("context.message_id", "The message_id must differ from the transaction_id.", ONDC_VALIDATOR)


def _provider_issues(path: str, provider: Mapping[str, Any]) -> Iterator[Issue]:
    shop_issues = (*_location_issues(provider), *_contact_issues(provider), *_timing_issues(provider),
                   *_serviceability_issues(provider))
    yield from _prefixed(path, shop_issues)
    items = provider.get("items") or []
    if not items:
        yield Issue(f"{path}.items", "Add at least one product.", ONDC_VALIDATOR)
    for index, item in enumerate(items):
        yield from _prefixed(f"{path}.items[{index}]", _item_issues(item))


def _prefixed(prefix: str, issues: Iterable[Issue]) -> Iterator[Issue]:
    return (replace(issue, path=f"{prefix}.{issue.path}") for issue in issues)


def _location_issues(provider: Mapping[str, Any]) -> Iterator[Issue]:
    for index, location in enumerate(provider.get("locations") or []):
        if not GPS.fullmatch(str(location.get("gps") or "")):
            yield Issue(f"locations[{index}].gps",
                        "Share the shop's location pin again; it needs six decimal places.", ONDC_GPS_RULE)
        if not PIN_CODE.fullmatch(str((location.get("address") or {}).get("area_code") or "")):
            yield Issue(f"locations[{index}].address.area_code", "Add the 6-digit PIN code.", ONDC_VALIDATOR)


def _contact_issues(provider: Mapping[str, Any]) -> Iterator[Issue]:
    for index, fulfillment in enumerate(provider.get("fulfillments") or []):
        contact = fulfillment.get("contact") or {}
        if not SHOP_PHONE.fullmatch(str(contact.get("phone") or "")):
            yield Issue(f"fulfillments[{index}].contact.phone",
                        "Give the shop phone as 10 digits, without +91 or spaces.", ONDC_VALIDATOR)
        if not EMAIL_FORMAT.fullmatch(str(contact.get("email") or "")):
            yield Issue(f"fulfillments[{index}].contact.email", "Add the shop's email address.", ONDC_VALIDATOR)


def _serviceability_issues(provider: Mapping[str, Any]) -> Iterator[Issue]:
    """The validator's rules for where a shop delivers (utils/Retail/Search/on_search.ts): one construct for
    each item category, each naming this shop's location and one of its categories, with an area Angatlo
    sends: all of India (type 12) or her PIN codes (type 11)."""
    locations = {str(location.get("id")) for location in provider.get("locations") or []}
    categories = {str(item.get("category_id")) for item in provider.get("items") or []}
    found = [(index, tag) for index, tag in enumerate(provider.get("tags") or []) if tag.get("code") == SERVICEABILITY]
    if len(found) != len(categories):
        yield Issue("tags", "Give one delivery area for each product category.", ONDC_VALIDATOR)
    for index, tag in found:
        values = _tag_values(tag)
        if (len(tag.get("list") or []) != SERVICEABILITY_ENTRIES or values.get("location") not in locations
                or values.get("category") not in categories):
            yield Issue(f"tags[{index}]", "Name the shop's location and the product's category in its delivery "
                                          "area.", ONDC_VALIDATOR)
        yield from _prefixed(f"tags[{index}]", _area_issues(values))


def _area_issues(values: Mapping[str, str]) -> Iterator[Issue]:
    kind, value, unit = values.get("type"), values.get("val", ""), values.get("unit")
    if kind == PIN_CODES_TYPE:
        codes = re.split(r"[,-]", value)
        if unit != PIN_CODES_UNIT or not value or not all(PIN_CODE.fullmatch(code) for code in codes):
            yield Issue("val", "List her PIN codes as 6-digit codes or ranges, such as 522001-522003,522005.",
                        ONDC_VALIDATOR)
    elif kind == ALL_INDIA_TYPE:
        if (value, unit) != (COUNTRY, ALL_INDIA_UNIT):
            yield Issue("val", "All of India is written as IND, with the unit country.", ONDC_VALIDATOR)
    else:
        yield Issue("type", "Angatlo lists a shop for all of India (type 12) or for her PIN codes (type 11).",
                    ANGATLO_RULES)


def _timing_issues(provider: Mapping[str, Any]) -> Iterator[Issue]:
    for index, tag in enumerate(provider.get("tags") or []):
        if tag.get("code") == TIMING:
            yield from _prefixed(f"tags[{index}]", _hours_issues(_tag_values(tag)))


def _tag_values(tag: Mapping[str, Any]) -> dict[str, str]:
    return {str(entry.get("code")): str(entry.get("value") or "") for entry in tag.get("list") or []}


def _hours_issues(values: Mapping[str, str]) -> Iterator[Issue]:
    opens, closes = values.get("time_from", ""), values.get("time_to", "")
    if not (HHMM.fullmatch(opens) and HHMM.fullmatch(closes) and opens < closes):
        yield Issue("time_from", "Give opening and closing times as four digits, for example 0900 and 1900, "
                                 "closing after opening.", ONDC_VALIDATOR)
    first, last = values.get("day_from", ""), values.get("day_to", "")
    if not (WEEKDAY.fullmatch(first) and WEEKDAY.fullmatch(last) and first <= last):
        yield Issue("day_from", "Give working days as 1 (Monday) to 7 (Sunday), the last on or after the first.",
                    ONDC_VALIDATOR)


def _item_issues(item: Mapping[str, Any]) -> tuple[Issue, ...]:
    found = (*_category_issues(item), *_statutory_issues(item), *_descriptor_issues(item), *_price_issues(item),
             *_code_issues(item), *_consumer_care_issues(item), *_quantity_issues(item),
             *_order_terms_issues(item), *validate_item(dict(item)))
    return _first_per_path(found)


def _first_per_path(issues: Iterable[Issue]) -> tuple[Issue, ...]:
    """Keep one issue per field, so she is asked about each field once."""
    first: dict[str, Issue] = {}
    for issue in issues:
        first.setdefault(issue.path, issue)
    return tuple(first.values())


def _has_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _amount(text: Any, pattern: re.Pattern[str]) -> Decimal | None:
    """The number in text if all of it matches pattern (ASCII digits only), else None."""
    return Decimal(text) if isinstance(text, str) and pattern.fullmatch(text) else None


def _category(item: Mapping[str, Any]) -> str:
    category = item.get("category_id")
    return category if isinstance(category, str) else ""


def _category_issues(item: Mapping[str, Any]) -> Iterator[Issue]:
    if _category(item) not in STATUTORY_BLOCK_BY_CATEGORY:
        yield Issue("category_id", "Pick the category from ONDC's grocery list, for example Pickles and Chutney.",
                    ONDC_VALIDATOR)


def _statutory_blocks_needed(item: Mapping[str, Any]) -> tuple[str, ...]:
    """The block her category demands, and the food block whenever it is sent."""
    demanded = STATUTORY_BLOCK_BY_CATEGORY.get(_category(item))
    return tuple(name for name in STATUTORY_FIELDS if name == demanded or (name == FOOD_BLOCK and name in item))


def _statutory_issues(item: Mapping[str, Any]) -> Iterator[Issue]:
    for block_name in _statutory_blocks_needed(item):
        block = item.get(block_name)
        if not isinstance(block, Mapping):
            yield Issue(block_name, "Must be an object with the listed fields, not text.", ONDC_VALIDATOR)
            continue
        for field in STATUTORY_FIELDS[block_name]:
            if not _has_text(block.get(field)):
                yield Issue(f"{block_name}.{field}", _fill_in(field), ONDC_VALIDATOR)


def _fill_in(field: str) -> str:
    hint = "; write NA if there is none" if field.endswith("license_no") else ""
    return f"Fill in the {field.replace('_', ' ')}{hint}."


def _descriptor_issues(item: Mapping[str, Any]) -> Iterator[Issue]:
    descriptor = item.get("descriptor") or {}
    if not _has_text(descriptor.get("name")):
        yield Issue("descriptor.name", "Add the product's name.", ANGATLO_RULES)
    if not _has_text(descriptor.get("short_desc")):
        yield Issue("descriptor.short_desc", "Add a one-line description of the product.", ONDC_VALIDATOR)
    if not _has_text(descriptor.get("long_desc")):
        yield Issue("descriptor.long_desc", "Add a longer description: what is in it and how she makes it.",
                    ONDC_VALIDATOR)


def _price_issues(item: Mapping[str, Any]) -> Iterator[Issue]:
    price = item.get("price") or {}
    selling, mrp = _amount(price.get("value"), PRICE), _amount(price.get("maximum_value"), PRICE)
    if mrp is None:
        yield Issue("price.maximum_value", "Write the MRP in rupees, for example 120.00.", ONDC_PRICE_FORMAT)
    if selling is None or selling < MIN_PRICE_RUPEES:
        yield Issue("price.value", "Add the selling price in rupees, at least 1.", ONDC_VALIDATOR)
    elif mrp is not None and selling > mrp:
        yield Issue("price.value", "The selling price can't be more than the MRP.", ONDC_VALIDATOR)


def _code_issues(item: Mapping[str, Any]) -> Iterator[Issue]:
    """An EAN with a correct check digit, or a seller code of plain letters and digits (Workbench: ^(1|5):)."""
    code = str((item.get("descriptor") or {}).get("code") or "")
    if code.startswith(f"{CodeType.SELLER.value}:"):
        if not SELLER_CODE.fullmatch(code):
            yield Issue("descriptor.code", "Make the seller code from English letters and digits only.", ONDC_WORKBENCH)
        return
    match = EAN_CODE.fullmatch(code)
    if not match:
        yield Issue("descriptor.code", "Read out the 8- or 13-digit number under the barcode, or list the product "
                                       "without one.", ONDC_WORKBENCH)
    elif not _ean_check_digit_ok(match.group(1)):
        yield Issue("descriptor.code", "One barcode digit is wrong; please read the number again.", GS1_RULES)


def _ean_check_digit_ok(digits: str) -> bool:
    """GS1 check digit: weights 3 and 1 alternate from the right, starting next to the check digit."""
    *body, check = (int(digit) for digit in digits)
    total = sum(digit * (3 if position % 2 == 0 else 1) for position, digit in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


def _consumer_care_issues(item: Mapping[str, Any]) -> Iterator[Issue]:
    parts = [part.strip() for part in str(item.get(CONSUMER_CARE) or "").split(",")]
    if len(parts) != 3 or not parts[0] or not EMAIL.fullmatch(parts[1]) or not CARE_PHONE.fullmatch(parts[2]):
        yield Issue(CONSUMER_CARE, "Give consumer care as a name without commas, an email and a phone number "
                                   "of digits only.", ONDC_VALIDATOR)


def _quantity_issues(item: Mapping[str, Any]) -> Iterator[Issue]:
    quantity = item.get("quantity") or {}
    measure = (quantity.get("unitized") or {}).get("measure") or {}
    unit, amount = measure.get("unit"), _amount(measure.get("value"), MEASURE)
    if not (isinstance(unit, str) and unit in ONDC_UNITS):
        yield Issue("quantity.unitized.measure.unit",
                    "Give the pack size in gram, kilogram, millilitre, litre or pieces.", ONDC_VALIDATOR)
    if amount is None or amount < MIN_PACK_AMOUNT:
        yield Issue("quantity.unitized.measure.value",
                    "Give the pack size as 1 or more of a unit, for example 500 gram, not 0.5 kilogram.",
                    ONDC_VALIDATOR)
    yield from _stock_issues(quantity)


def _stock_issues(quantity: Mapping[str, Any]) -> Iterator[Issue]:
    available = (quantity.get("available") or {}).get("count")
    cap = _amount((quantity.get("maximum") or {}).get("count"), COUNT)
    if not (isinstance(available, str) and available in STOCK_COUNTS):
        yield Issue("quantity.available.count", "Mark the product as in stock (99) or out of stock (0).",
                    ONDC_VALIDATOR)
    if cap is None or (available == IN_STOCK and cap < MIN_PER_ORDER):
        yield Issue("quantity.maximum.count", "Set how many packs one order may have: 1 or more.", ONDC_VALIDATOR)


def _order_terms_issues(item: Mapping[str, Any]) -> Iterator[Issue]:
    if not _is_duration(item.get(TIME_TO_SHIP)):
        yield Issue(TIME_TO_SHIP, "Say how soon she ships, as an ISO 8601 duration such as P1D.", ONDC_VALIDATOR)
    window = item.get(RETURN_WINDOW)
    if window is not None and not _is_duration(window):
        yield Issue(RETURN_WINDOW, "Give the return window as an ISO 8601 duration such as P7D.", ONDC_VALIDATOR)


def _is_duration(value: Any) -> bool:
    return isinstance(value, str) and DURATION.fullmatch(value) is not None

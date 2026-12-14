"""Her listing's delivery area: her own state's PIN codes until she has GST registration, then all of India.

The tests read conftest.PIN_DIRECTORY, where Andhra Pradesh has 522001-522003 and 522005."""
from dataclasses import replace

from test_runtime import MAKER, NOW, PROFILE, SEARCH

from angatlo.runtime.listing import InHouseListingChecker, on_search_for
from angatlo.runtime.shops import SAMPLE_LISTING


def area(listing, profile=PROFILE) -> list[str]:
    provider = on_search_for(listing, profile, SEARCH, NOW)["message"]["catalog"]["bpp/providers"][0]
    [tag] = [tag for tag in provider["tags"] if tag["code"] == "serviceability"]
    return [next(entry["value"] for entry in tag["list"] if entry["code"] == code) for code in ("type", "val", "unit")]


def test_without_gst_registration_her_listing_reaches_only_her_states_pin_codes(pin_directory):
    """Live test, 2 Dec: she was told her listing stays in her state, but the listing said all of India."""
    assert area({**SAMPLE_LISTING, "radius": "state"}) == ["11", "522001-522003,522005", "pincode"]


def test_with_gst_registration_her_listing_reaches_all_of_india(pin_directory):
    assert area({**SAMPLE_LISTING, "radius": "india"}) == ["12", "IND", "country"]


def test_a_listing_that_does_not_say_how_far_it_may_reach_stays_in_her_state(pin_directory):
    listing = {key: value for key, value in SAMPLE_LISTING.items() if key != "radius"}
    assert area(listing)[0] == "11"


def test_a_shop_in_a_state_india_post_does_not_know_is_a_listing_problem_never_a_guess(pin_directory):
    elsewhere = replace(PROFILE, shop=replace(PROFILE.shop, address=replace(PROFILE.shop.address, state="Atlantis")))
    checker = InHouseListingChecker(lambda maker: elsewhere, SEARCH, clock=lambda: NOW)
    assert checker.check(MAKER, {**SAMPLE_LISTING, "radius": "state"}) == ("state",)
    assert checker.check(MAKER, {**SAMPLE_LISTING, "radius": "india"}) == ()  # all of India needs no state


def test_two_products_with_indian_script_names_get_their_own_ids():
    """BUG-15: both became "200-g", and their seller codes "200G"."""
    from angatlo.runtime.listing import catalogue_item
    first = catalogue_item({**SAMPLE_LISTING, "name": "కారం పొడి 200 g", "common_name": "కారం పొడి"},
                           replace(PROFILE, ean=""))
    second = catalogue_item({**SAMPLE_LISTING, "name": "పసుపు 200 g", "common_name": "పసుపు"}, replace(PROFILE, ean=''))
    assert first.item_id != second.item_id
    assert first.item_id != "200-g" and second.item_id != "200-g"
    assert first.code != second.code


def test_an_english_name_keeps_its_plain_id():
    from angatlo.runtime.listing import catalogue_item
    assert catalogue_item({**SAMPLE_LISTING, "name": "Sambar Podi 200 g", "common_name": "Sambar Podi"},
                          PROFILE).item_id == "sambar-podi-200-g"

"""Her shop profile: saved once by a café helper, read again for every listing check."""
import json
from dataclasses import fields, replace

import pytest
from test_runtime import MAKER, NOW, PROFILE, Phone, finish_demo, make_world, run_demo
from test_sqlite_store import raw_sql, sqlite_runtime

from angatlo.agent.draft import listing_facts
from angatlo.agent.state import Case
from angatlo.catalogue import Address, OrderTerms, Shop, WorkingHours
from angatlo.runtime.listing import InHouseListingChecker, SellerProfile, search_for
from angatlo.runtime.ports import PermanentError
from angatlo.runtime.shops import SAMPLE_LISTING, TEST_SEARCH, TEST_SELLER_APP, encode_profile, shop_problems
from angatlo.runtime.sqlite_store import Database, SqliteCaseStore, SqliteShops

OTHER_MAKER = "919800000002"
# Every stored part away from its default, so the round trip cannot lean on one.
SAVED = replace(PROFILE, seller_app=TEST_SELLER_APP, std_code="0863", shop=replace(
    PROFILE.shop, hours=WorkingHours(day_from=1, day_to=6, opens_at="0830", closes_at="2000"),
    terms=OrderTerms(returnable=True, return_window="P7D", cancellable=False, seller_pickup_return=True,
                     time_to_ship="P2D", cash_on_delivery=True)))


@pytest.fixture
def database(tmp_path):
    opened = Database(tmp_path / "angatlo.db")
    yield opened
    opened.close()


@pytest.fixture
def shops(database):
    return SqliteShops(database, clock=lambda: NOW)


def with_case(database: Database, maker: str = MAKER, case_id: str = "") -> str:
    """Her case on file, and its id: a shop profile is saved only for the case its task belongs to."""
    case_id = case_id or f"case-{maker}"
    SqliteCaseStore(database).save(Case(case_id, maker), 0)
    return case_id


def test_her_saved_profile_comes_back_as_it_was_saved(database, shops):
    assert shops.save(MAKER, with_case(database), SAVED) is True
    assert shops.get(MAKER) == SAVED


def test_a_maker_no_helper_has_onboarded_has_no_profile(shops):
    assert shops.get(MAKER) is None


def test_deleting_her_case_deletes_her_shop_profile_and_no_one_elses(database, shops):
    """Review, 1 Dec: "delete my data" kept her shop profile, with her address, location pin and phone."""
    world = make_world()
    world.runtime = sqlite_runtime(world, database)
    phone = Phone(world)
    phone.text("hi")
    shops.save(MAKER, SqliteCaseStore(database).load(MAKER).case_id, SAVED)
    shops.save(OTHER_MAKER, with_case(database, OTHER_MAKER), SAVED)
    phone.text("please delete my data")
    phone.tap("DEL:yes")
    assert shops.get(MAKER) is None
    assert shops.get(OTHER_MAKER) == SAVED


def test_a_save_after_her_case_is_deleted_saves_nothing(database, shops):
    """Review, 1 Dec: a helper's save that began before she deleted her case wrote her profile back."""
    case_id = with_case(database)
    SqliteCaseStore(database).purge(MAKER)
    assert shops.save(MAKER, case_id, SAVED) is False
    assert shops.get(MAKER) is None


def test_a_save_for_her_deleted_case_saves_nothing_even_once_she_starts_a_new_one(database, shops):
    """Review, 1 Dec: her number alone let an old save restore what she had deleted, once she wrote again."""
    deleted = with_case(database)
    SqliteCaseStore(database).purge(MAKER)
    with_case(database, case_id="her-new-case")
    assert shops.save(MAKER, deleted, SAVED) is False
    assert shops.get(MAKER) is None


def test_saving_again_replaces_her_profile(database, shops):
    case_id = with_case(database)
    shops.save(MAKER, case_id, SAVED)
    moved = replace(SAVED, std_code="040", ean="")
    shops.save(MAKER, case_id, moved)
    assert shops.get(MAKER) == moved


def test_her_shop_keeps_the_id_ondc_first_knew_it_by(database, shops):
    """Review, 5 Dec (CodeRabbit): two helpers saving her first profile at once each made a new id, and the later
    save replaced the one stored first, which a listing may already carry."""
    case_id = with_case(database)
    shops.save(MAKER, case_id, SAVED)
    made_meanwhile = replace(SAVED, std_code="040", shop=replace(SAVED.shop, provider_id="made-meanwhile"))
    assert shops.save(MAKER, case_id, made_meanwhile) is True
    assert shops.get(MAKER) == replace(made_meanwhile, shop=SAVED.shop)  # all of the new save, under the first id


def test_a_profile_damaged_past_reading_is_replaced_whole(tmp_path):
    """No id can be read from it, so the helper's save stands as it came, with the id her form gave it."""
    path = tmp_path / "angatlo.db"
    database = Database(path)
    try:
        shops = SqliteShops(database, clock=lambda: NOW)
        case_id = with_case(database)
        shops.save(MAKER, case_id, SAVED)
        raw_sql(path, "UPDATE shops SET body = '{\"v\": 1}'")
        fresh = replace(SAVED, shop=replace(SAVED.shop, provider_id="a-new-id"))
        assert shops.save(MAKER, case_id, fresh) is True
        assert shops.get(MAKER) == fresh
    finally:
        database.close()


def test_every_field_of_her_shop_is_stored():
    """Guards the round trip: a field added to the shop or its parts must be stored too."""
    stored = json.loads(encode_profile(SAVED))
    shop = stored["shop"]
    assert set(shop) == {item.name for item in fields(Shop)}
    assert set(shop["address"]) == {item.name for item in fields(Address)}
    assert set(shop["hours"]) == {item.name for item in fields(WorkingHours)}
    assert set(shop["terms"]) == {item.name for item in fields(OrderTerms)}
    assert set(stored) - {"v", "shop"} == {item.name for item in fields(SellerProfile)} - {"seller_app", "shop"}


def test_a_damaged_profile_is_refused_not_guessed(tmp_path):
    path = tmp_path / "angatlo.db"
    database = Database(path)
    try:
        SqliteShops(database, clock=lambda: NOW).save(MAKER, with_case(database), SAVED)
        raw_sql(path, "UPDATE shops SET body = '{\"v\": 1}'")
        with pytest.raises(PermanentError, match="shop profile"):
            SqliteShops(database, clock=lambda: NOW).get(MAKER)
    finally:
        database.close()


def test_the_seller_app_is_plainly_a_test_one():
    """Nothing listed through it can pass for a live ONDC listing (audit, S2.6)."""
    assert "test" in TEST_SELLER_APP.name.lower() and "not live" in TEST_SELLER_APP.long_desc.lower()
    hosts = [url.split("/")[2] for url in (TEST_SELLER_APP.bpp_uri, TEST_SELLER_APP.symbol_url, TEST_SEARCH.bap_uri)]
    assert all(host.endswith(".example") for host in hosts)  # a name reserved for examples, never a real site


def test_each_check_is_a_fresh_search_for_her_own_city():
    first, second = search_for(TEST_SEARCH, SAVED), search_for(TEST_SEARCH, SAVED)
    assert first.city == "std:0863" and first.transaction_id != second.transaction_id
    assert first.message_id != second.message_id
    assert search_for(TEST_SEARCH, replace(SAVED, std_code="")).city == TEST_SEARCH.city


def test_the_sample_listing_passes_with_a_sound_shop():
    """Guards shop_problems: the sample must pass, so every problem it finds is the shop's own."""
    assert InHouseListingChecker(lambda maker: SAVED, TEST_SEARCH, clock=lambda: NOW).check(MAKER, SAMPLE_LISTING) == ()
    assert shop_problems(SAVED, NOW) == []


def test_a_shop_problem_is_said_in_the_catalogues_own_words():
    wrong = replace(SAVED, shop=replace(SAVED.shop, gps="16.3,80.4"))
    assert shop_problems(wrong, NOW) == ["Share the shop's location pin again; it needs six decimal places."]


def test_her_saved_profile_lets_her_listing_pass_the_check(database, shops):
    """Step 2's aim: with her shop on file, the check stops asking for a profile and passes her listing."""
    world = make_world()
    finish_demo(world, run_demo(world))
    facts = listing_facts(world.case(MAKER))
    checker = InHouseListingChecker(shops.get, TEST_SEARCH, clock=lambda: NOW)
    assert checker.check(MAKER, facts) == ("seller_profile",)
    shops.save(MAKER, with_case(database), SAVED)
    assert checker.check(MAKER, facts) == ()

"""The test seller app: what she approves at G3 is kept on this laptop, under a reference that says TEST."""
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from test_catalogue import SEARCH
from test_runtime import MAKER, NOW, PROFILE, finish_demo, make_world, run_demo
from test_sqlite_store import raw_sql, sqlite_runtime

from angatlo.agent.draft import listing_facts
from angatlo.agent.planner import submit_key
from angatlo.agent.state import Case, Stage
from angatlo.catalogue import validate_on_search
from angatlo.runtime.ports import PermanentError
from angatlo.runtime.sandbox import SandboxSubmitter
from angatlo.runtime.shops import SAMPLE_LISTING
from angatlo.runtime.sqlite_store import Database, SqliteCaseStore, SqliteHandoffs, SqliteSubmissions

KEY = "5e" * 32  # an idempotency key is a SHA-256 hash of her case, label and listing
OTHER_MAKER = "919800000002"


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def path(tmp_path):
    return tmp_path / "angatlo.db"


@pytest.fixture
def database(path):
    opened = Database(path)
    yield opened
    opened.close()


@pytest.fixture
def clock():
    return Clock(NOW)


@pytest.fixture
def submissions(database, clock):
    for maker in (MAKER, OTHER_MAKER):  # a test listing is kept only while she has a case here
        SqliteCaseStore(database).save(Case(f"case-{maker}", maker), 0)
    return SqliteSubmissions(database, clock=clock)


@pytest.fixture
def sandbox(submissions, clock):
    profiles = {MAKER: PROFILE, OTHER_MAKER: PROFILE}
    return SandboxSubmitter(profiles.get, submissions, SEARCH, clock=clock)


def kept(path) -> int:
    """How many submissions the file holds, counted behind the store's back."""
    connection = sqlite3.connect(path)
    try:
        [(count,)] = connection.execute("SELECT COUNT(*) FROM submissions").fetchall()
    finally:
        connection.close()
    return count


def test_her_approved_listing_is_kept_under_a_test_reference(sandbox, submissions):
    reference = sandbox.submit(MAKER, KEY, SAMPLE_LISTING)
    assert reference == "TEST-20261203-1"
    submission = submissions.get(reference)
    assert submission.listing == dict(SAMPLE_LISTING)
    assert submission.maker_id == MAKER
    assert submissions.get("TEST-20261203-2") is None


def test_workers_submitting_at_once_get_one_reference_per_listing_and_never_share_one(sandbox, path):
    """Each of the 12 workers must come back with a reference: one that fails raises its error here."""
    keys = [f"k{n % 4}" for n in range(12)]  # 4 listings, 3 workers each
    with ThreadPoolExecutor(max_workers=len(keys)) as pool:
        references = list(pool.map(lambda key: sandbox.submit(MAKER, key, SAMPLE_LISTING), keys))
    by_listing = {key: {reference for each, reference in zip(keys, references, strict=True) if each == key}
                  for key in set(keys)}
    assert all(len(found) == 1 for found in by_listing.values())  # one per listing, however many workers sent it
    assert sorted(set(references)) == [f"TEST-20261203-{n}" for n in range(1, 5)]  # and no two listings share one
    assert kept(path) == 4


def test_a_listing_that_cannot_be_stored_is_refused_as_permanent_not_crashed_on(submissions, path):
    with pytest.raises(PermanentError, match="cannot be stored"):
        submissions.add(KEY, MAKER, {"price": Decimal("85")}, {})  # not text: JSON cannot hold it
    assert kept(path) == 0


def test_a_listing_for_a_maker_whose_case_is_gone_is_not_kept(sandbox, database, path):
    SqliteCaseStore(database).purge(MAKER)
    with pytest.raises(PermanentError, match="no longer here"):
        sandbox.submit(MAKER, KEY, SAMPLE_LISTING)
    assert kept(path) == 0


def test_a_retry_gets_the_same_reference_and_keeps_one_copy(sandbox, submissions, clock, path):
    first = sandbox.submit(MAKER, KEY, SAMPLE_LISTING)
    assert sandbox.submit(MAKER, KEY, SAMPLE_LISTING) == first
    no_shop_now = SandboxSubmitter(lambda maker: None, submissions, SEARCH, clock=clock)
    assert no_shop_now.submit(MAKER, KEY, SAMPLE_LISTING) == first  # kept already, so nothing is built again
    assert kept(path) == 1


def test_references_count_up_through_indias_day_and_start_again_the_next(sandbox, clock):
    assert sandbox.submit(MAKER, "k1", SAMPLE_LISTING) == "TEST-20261203-1"
    assert sandbox.submit(OTHER_MAKER, "k2", SAMPLE_LISTING) == "TEST-20261203-2"
    clock.now = datetime(2026, 12, 3, 19, 0, tzinfo=UTC)  # still 3 Dec in UTC, but half past midnight in India
    assert sandbox.submit(MAKER, "k3", SAMPLE_LISTING) == "TEST-20261204-1"


def test_a_reference_is_never_given_out_twice_even_after_a_maker_deletes_hers(sandbox, database):
    sandbox.submit(MAKER, "k1", SAMPLE_LISTING)
    sandbox.submit(OTHER_MAKER, "k2", SAMPLE_LISTING)
    SqliteCaseStore(database).purge(OTHER_MAKER)  # she deleted her case
    assert sandbox.submit(MAKER, "k3", SAMPLE_LISTING) == "TEST-20261203-3"


def test_the_kept_reply_is_the_catalogue_a_buyer_app_would_get_and_passes_ondcs_checks(sandbox, submissions):
    on_search = submissions.get(sandbox.submit(MAKER, KEY, SAMPLE_LISTING)).on_search
    assert validate_on_search(on_search) == ()
    assert on_search["context"]["bpp_id"] == PROFILE.seller_app.bpp_id
    [provider] = on_search["message"]["catalog"]["bpp/providers"]
    assert [item["descriptor"]["name"] for item in provider["items"]] == [SAMPLE_LISTING["name"]]


def test_without_her_shop_profile_nothing_is_kept(submissions, clock, path):
    sandbox = SandboxSubmitter(lambda maker: None, submissions, SEARCH, clock=clock)
    with pytest.raises(PermanentError, match="shop profile"):
        sandbox.submit(MAKER, KEY, SAMPLE_LISTING)
    assert kept(path) == 0


def test_a_listing_ondcs_checks_refuse_is_not_kept(sandbox, path):
    with pytest.raises(PermanentError, match="price.value"):
        sandbox.submit(MAKER, KEY, {**SAMPLE_LISTING, "price": "95"})  # more than the MRP of 90
    with pytest.raises(PermanentError, match="veg_mark"):
        sandbox.submit(MAKER, KEY, {name: value for name, value in SAMPLE_LISTING.items() if name != "veg_mark"})
    assert kept(path) == 0


def test_deleting_her_case_deletes_her_test_listings_and_no_one_elses(sandbox, submissions, database):
    mine = sandbox.submit(MAKER, "k1", SAMPLE_LISTING)
    theirs = sandbox.submit(OTHER_MAKER, "k2", SAMPLE_LISTING)
    SqliteCaseStore(database).purge(MAKER)
    assert submissions.get(mine) is None
    assert submissions.get(theirs).maker_id == OTHER_MAKER


def test_a_damaged_kept_listing_is_refused_not_guessed_at(sandbox, submissions, path):
    reference = sandbox.submit(MAKER, KEY, SAMPLE_LISTING)
    raw_sql(path, "UPDATE submissions SET listing = '{\"name\": 7}'")
    with pytest.raises(PermanentError, match="does not read back"):
        submissions.get(reference)


def demo_with_the_test_seller_app(database, profile_for=lambda maker: PROFILE):
    """The demo conversation on SQLite, its listing going to the test seller app instead of a fake."""
    world = make_world()
    submissions = SqliteSubmissions(database, clock=lambda: NOW)
    world.submitter = SandboxSubmitter(profile_for, submissions, SEARCH, clock=lambda: NOW)
    world.runtime = sqlite_runtime(world, database)
    phone = run_demo(world)
    finish_demo(world, phone)
    return world, phone, submissions


def test_the_demo_ends_with_her_listing_kept_exactly_as_she_approved_it(database):
    world, _, submissions = demo_with_the_test_seller_app(database)
    case = SqliteCaseStore(database).load(MAKER)
    assert (case.stage, case.submission_ref) == (Stage.SUBMITTED, "TEST-20261203-1")
    assert submissions.get(case.submission_ref).listing == listing_facts(case)
    assert world.submitter.submit(MAKER, submit_key(case), listing_facts(case)) == "TEST-20261203-1"  # a retry


def test_she_is_told_plainly_it_is_a_test_listing_before_and_after_she_approves(database):
    world, _, _ = demo_with_the_test_seller_app(database)
    told = world.messenger.texts(MAKER)
    [question] = [text for text in told if text.startswith("Your listing passes")]
    assert "test listing" in question and "not go live on ONDC" in question
    assert "TEST-20261203-1" in told[-2] and "test listing" in told[-2] and "not live on ONDC" in told[-2]


def test_last_she_is_told_until_when_her_batch_may_be_sold_herself_and_online(database):
    """Packed on 1 Dec with 120 days' shelf life: her label's use-by date is 31 Mar 2027, and online orders must reach
    buyers while 30% of the shelf life (36 days) is left, so by 23 Feb (channels.py)."""
    world, _, _ = demo_with_the_test_seller_app(database)
    last = world.messenger.texts(MAKER)[-1]
    assert "SP-261203-1530" in last and "31/03/2027" in last and "23/02/2027" in last and "FSSAI" in last


def test_a_listing_the_test_seller_app_refuses_goes_to_a_cafe_helper(database):
    _, _, submissions = demo_with_the_test_seller_app(database, profile_for=lambda maker: None)
    case = SqliteCaseStore(database).load(MAKER)
    assert case.submission_ref is None
    assert [task.kind for task in SqliteHandoffs(database).waiting()] == ["verify_fssai", "listing_error"]
    assert submissions.get("TEST-20261203-1") is None


def test_when_she_deletes_her_case_her_test_listing_goes_too(database):
    _, phone, submissions = demo_with_the_test_seller_app(database)
    phone.text("please delete my data")
    phone.tap("DEL:yes")
    assert submissions.get("TEST-20261203-1") is None

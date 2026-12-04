"""What a case cost and how long it took (runtime/costs.py)."""
from datetime import timedelta
from decimal import Decimal

import pytest

from angatlo.runtime.costs import (
    USAGE_LABELS,
    duration_words,
    price_of,
    priced,
    quantity_words,
    time_to,
    took,
    unpriced,
)

USAGE = {("label_reader", "photos"): 4.0, ("sarvam_stt", "calls"): 3.0,
         ("sarvam_translate", "characters"): 4000.0, ("sarvam_tts", "characters"): 3000.0}
STEPS = [("2026-12-04T05:00:00.000+00:00", "event", "TextIn"),
         ("2026-12-04T05:20:00.000+00:00", "say", "label_ready"),
         ("2026-12-04T05:42:30.000+00:00", "say", "listing_passes"),
         ("2026-12-04T05:50:00.000+00:00", "say", "listing_passes")]


def test_a_case_is_priced_at_sarvams_rates_with_every_job_a_read_may_take():
    # 4 photos at Rs 1 a page for each of 2 jobs = 8; 3 voice notes at 25 paise = 0.75;
    # 4,000 characters translated at Rs 2 per 1,000 = 8; 3,000 spoken at Rs 3 per 1,000 = 9
    assert priced(USAGE, read_jobs=2) == Decimal("25.75")


def test_each_service_is_priced_on_its_own_line():
    lines = {key: price_of(key, quantity, read_jobs=2) for key, quantity in USAGE.items()}
    assert lines == {("label_reader", "photos"): Decimal("8.00"), ("sarvam_stt", "calls"): Decimal("0.75"),
                     ("sarvam_translate", "characters"): Decimal("8.00"),
                     ("sarvam_tts", "characters"): Decimal("9.00")}


def test_one_job_a_read_halves_what_the_photos_cost():
    assert priced({("label_reader", "photos"): 4.0}, read_jobs=1) == Decimal("4.00")


def test_part_of_a_paisa_is_rounded_up_on_each_line():
    usage = {("sarvam_translate", "characters"): 1.0, ("sarvam_tts", "characters"): 1.0}
    assert priced(usage, read_jobs=2) == Decimal("0.02")


def test_nothing_used_costs_nothing():
    assert priced({}, read_jobs=2) == Decimal("0.00")


def test_a_service_with_no_price_is_named_and_not_counted_as_free():
    usage = USAGE | {("gemini", "tokens"): 900.0}
    assert priced(usage, read_jobs=2) == Decimal("25.75")
    assert price_of(("gemini", "tokens"), 900.0, read_jobs=2) is None
    assert unpriced(usage) == [("gemini", "tokens")]


def test_every_priced_service_has_words_for_the_page():
    assert set(USAGE_LABELS) == set(USAGE)


def test_time_to_a_message_runs_from_her_first_step_to_its_first_send():
    assert time_to(STEPS, "label_ready") == timedelta(minutes=20)
    assert time_to(STEPS, "listing_passes") == timedelta(minutes=42, seconds=30)


def test_a_message_never_sent_has_no_time():
    assert time_to(STEPS[:2], "listing_passes") is None
    assert time_to([], "label_ready") is None


def test_how_long_a_message_took_reads_in_words_or_not_yet():
    assert took(STEPS, "listing_passes") == "42 min 30 s"
    assert took(STEPS[:2], "listing_passes") == "not yet"


@pytest.mark.parametrize(("quantity", "words"), [(4000.0, "4,000"), (3.0, "3"), (2.5, "2.50"), (0.0, "0")])
def test_a_count_reads_plainly(quantity, words):
    assert quantity_words(quantity) == words


def test_a_message_that_did_not_reach_her_is_not_counted():
    steps = [STEPS[0], ("2026-12-04T05:10:00.000+00:00", "say_failed", "label_ready"), STEPS[1]]
    assert time_to(steps, "label_ready") == timedelta(minutes=20)


@pytest.mark.parametrize(("delta", "words"), [
    (timedelta(seconds=45), "45 s"),
    (timedelta(seconds=45, milliseconds=600), "45 s"),
    (timedelta(minutes=42, seconds=30), "42 min 30 s"),
    (timedelta(minutes=42), "42 min"),
    (timedelta(hours=26, minutes=5, seconds=9), "26 h 5 min"),
    (timedelta(hours=3), "3 h"),
])
def test_a_time_reads_plainly(delta, words):
    assert duration_words(delta) == words

"""India's date, whatever the clock's timezone: her label and her answers mean India's day."""
from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from angatlo.agent.india_time import INDIA, india_clock, india_date


@pytest.mark.parametrize("moment, expected", [
    (datetime(2026, 12, 3, 20, 0, tzinfo=UTC), date(2026, 12, 4)),  # 1:30 am in India
    (datetime(2026, 12, 3, 18, 29, tzinfo=UTC), date(2026, 12, 3)),  # 11:59 pm in India
    (datetime(2026, 12, 3, 20, 0), date(2026, 12, 4)),  # no timezone counts as UTC, as the bot's clock gives
    (datetime(2026, 12, 4, 1, 30, tzinfo=INDIA), date(2026, 12, 4)),
    (datetime(2026, 12, 3, 12, 0, tzinfo=timezone(timedelta(hours=-8))), date(2026, 12, 4)),  # noon in California
], ids=["after-midnight", "before-midnight", "no-timezone", "already-india", "another-zone"])
def test_the_date_is_indias(moment, expected):
    assert india_date(moment) == expected


def test_a_time_reads_as_indias_clock_with_or_without_the_year():
    moment = datetime(2026, 11, 30, 19, 35, tzinfo=UTC)  # 1:05 am on 1 Dec in India
    assert india_clock(moment) == "1 Dec, 01:05"
    assert india_clock(moment, with_year=True) == "1 Dec 2026, 01:05"
    assert india_clock(moment.replace(tzinfo=None)) == "1 Dec, 01:05"  # no timezone counts as UTC

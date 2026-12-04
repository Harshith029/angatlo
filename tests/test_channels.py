"""Until when a batch may be sold, by channel (channels.py): her own sales, and online under FSSAI's rule."""
from datetime import date

import pytest

from angatlo.channels import Freshness, freshness

PACKED = date(2026, 12, 1)


@pytest.mark.parametrize(("days", "use_by", "online_by"), [
    (180, date(2027, 5, 30), date(2027, 4, 15)),  # 30% is 54 days; 45 days left is enough
    (150, date(2027, 4, 30), date(2027, 3, 16)),  # 30% and 45 days are the same
    (120, date(2027, 3, 31), date(2027, 2, 23)),  # 30% is 36 days, fewer than 45
    (10, date(2026, 12, 11), date(2026, 12, 8)),  # 30% is 3 days
    (7, date(2026, 12, 8), date(2026, 12, 5)),  # 30% is 2.1 days, rounded up to 3
    (1, date(2026, 12, 2), date(2026, 12, 1)),  # 30% of 1 day still needs a whole day left
], ids=["long", "even", "medium", "short", "rounded-up", "one-day"])
def test_a_batch_goes_online_until_30_percent_or_45_days_of_its_shelf_life_are_left(days, use_by, online_by):
    assert freshness(PACKED, days) == Freshness(use_by=use_by, online_by=online_by)


def test_she_sells_it_herself_until_the_use_by_date_her_label_prints():
    assert freshness(PACKED, 120).use_by == date(2027, 3, 31)  # agent/draft.py: packed plus her shelf life


@pytest.mark.parametrize("days", [0, -3, 10_000_000])
def test_a_shelf_life_of_no_days_or_past_the_calendar_has_no_dates(days):
    with pytest.raises(ValueError, match="shelf life"):
        freshness(PACKED, days)

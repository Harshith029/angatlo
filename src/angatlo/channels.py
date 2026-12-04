"""Until when a batch may be sold, by channel, from her packing date and her shelf life.

Only rules from an official source are here:
- She sells it herself (her shop, fairs, the orders she delivers): until the use-by date on her label,
  her packing date plus her shelf life, the same date agent/draft.py prints.
- Online, on ONDC or any other app: FSSAI's rule for e-commerce food businesses, "Any food article
  delivered to consumer by e-commerce FBO shall have shelf life of 30 percent or 45 days before expiry at
  the time of delivery to the consumer" (Food Safety and Standards (Licensing and Registration of Food
  Business) Amendment Regulations, 2018, as FSSAI's press note on fssai.gov.in gives them; repeated in
  FSSAI's advisory RCD-13/1/2024-Regulatory-FSSAI (E-13150) of 3 Dec 2024: "a minimum shelf life of 30%
  or at least 45 days before expiry, at the time of delivery").
  The rule says "or", and is read as written: either is enough. A long shelf life goes online until 45
  days before its use-by date; a short one until 30% of it is left, rounded up to whole days. This is the
  one reading that leaves every shelf life some days online.
No rule that one app or one buyer sets is here: none was found in an official, public source.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

ONLINE_PERCENT_LEFT = 30
ONLINE_DAYS_LEFT = 45


@dataclass(frozen=True)
class Freshness:
    use_by: date  # the last day she may sell the batch herself: the use-by date on her label
    online_by: date  # the last day an online order of it may reach the buyer


def freshness(packed_on: date, shelf_life_days: int) -> Freshness:
    """Her batch's two dates; a ValueError for a shelf life of no days, or one that runs past the calendar."""
    if shelf_life_days < 1:
        raise ValueError(f"a shelf life of {shelf_life_days} days has no dates")
    try:
        use_by = packed_on + timedelta(days=shelf_life_days)
    except OverflowError as error:
        raise ValueError(f"a shelf life of {shelf_life_days} days runs past the calendar") from error
    percent_left = -(-shelf_life_days * ONLINE_PERCENT_LEFT // 100)  # rounded up: a part of a day is a day
    return Freshness(use_by=use_by, online_by=use_by - timedelta(days=min(percent_left, ONLINE_DAYS_LEFT)))

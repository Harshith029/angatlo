"""A retake's reading laid over the earlier one.

After a retake request she sends new photos of the parts the reader could not read, and only those
photos are read: the earlier ones were read already, and reading them again costs money and can
undo good readings. Each label item then comes from one reading, decided item by item:
- an item the earlier reading could not read is taken from the new photos, if they read it;
  otherwise it stays unreadable, keeping any part of it the earlier reading did catch;
- an item the earlier reading read keeps that reading, whatever the new photos show of it;
- an item the earlier reading did not see is taken from the new photos when they show it, and is
  unreadable when they show it but cannot read it.
"""
from __future__ import annotations

from dataclasses import replace

from angatlo.models import LabelReading
from angatlo.rules.items import ITEM_KEYS, READING_FIELD_ITEMS

_FIELDS_BY_ITEM = {item: tuple(name for name, of in READING_FIELD_ITEMS.items() if of == item) for item in ITEM_KEYS}


def combine_readings(earlier: LabelReading, later: LabelReading) -> LabelReading:
    values: dict[str, object] = {}
    unreadable: list[str] = []
    for item, names in _FIELDS_BY_ITEM.items():
        later_read = item not in later.unreadable and any(getattr(later, name) for name in names)
        earlier_seen = any(getattr(earlier, name) for name in names)
        if item in earlier.unreadable:
            take_later = later_read
        else:
            take_later = not earlier_seen and later_read
        source = later if take_later else earlier
        values.update({name: getattr(source, name) for name in names})
        still_unknown = (item in earlier.unreadable and not later_read) or (
            not earlier_seen and not later_read and item in later.unreadable)
        if still_unknown:
            unreadable.append(item)
    return replace(earlier, **values, unreadable=tuple(unreadable))  # type: ignore[arg-type]

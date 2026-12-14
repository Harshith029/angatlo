"""Reads a date as a pack prints it, only to compare two of them (BUG-07).

A date it cannot read is None and is never called wrong: the label rule then falls back to "a date is there".
Month-only dates ("10/2026", "Oct 2026") stand for the start of the month as a packing date and the end of the
month as a use-by date, the way a month-only use-by is read on a pack.
"""
from __future__ import annotations

import calendar
import re
import unicodedata
from datetime import date

_MONTHS = {name: number for number, name in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), start=1)}
_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)")
_DMY = re.compile(r"(?<![\d/.\-])(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4}|\d{2})(?!\d)")
_DAY_MONTH_NAME = re.compile(r"(?<!\d)(\d{1,2})\s*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s,.\-]*(\d{4})")
_MONTH_NAME = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s,.\-]*(\d{4})")
_MONTH_YEAR = re.compile(r"(?<![\d/.\-])(\d{1,2})[/.\-](\d{4})(?!\d)")
_TWO_DIGIT_YEAR_BASE = 2000


def _fold(text: str) -> str:
    folded = unicodedata.normalize("NFC", text).lower()
    return "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in folded)


def _make(year: int, month: int, day: int | None, last_day: bool) -> date | None:
    try:
        if day is None:
            day = calendar.monthrange(year, month)[1] if last_day else 1
        return date(year, month, day)
    except ValueError:
        return None


def exact_printed_date(text: str) -> date | None:
    """The day printed in these words, or None when only a month is printed: a day is never invented."""
    found = printed_date(text)
    return found if found is not None and found == printed_date(text, last_day=True) else None


def printed_date(text: str, last_day: bool = False) -> date | None:
    """The date in these words, or None when there is none or it cannot be read. `last_day`: a month-only date
    stands for the end of its month (a use-by date) instead of its start (a packing date)."""
    clean = _fold(text)
    if found := _ISO.search(clean):
        year, month, day = (int(g) for g in found.groups())
        return _make(year, month, day, last_day)
    if found := _DMY.search(clean):
        day, month, year = (int(g) for g in found.groups())
        return _make(year if year >= 100 else _TWO_DIGIT_YEAR_BASE + year, month, day, last_day)
    if found := _DAY_MONTH_NAME.search(clean):
        return _make(int(found.group(3)), _MONTHS[found.group(2)], int(found.group(1)), last_day)
    if found := _MONTH_NAME.search(clean):
        return _make(int(found.group(2)), _MONTHS[found.group(1)], None, last_day)
    if found := _MONTH_YEAR.search(clean):
        return _make(int(found.group(2)), int(found.group(1)), None, last_day)
    return None

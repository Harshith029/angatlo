"""What each case cost, as a Markdown report for the team and the submission:

    python -m angatlo.cli.cost_report [--db PATH] [--since YYYY-MM-DD] [--out FILE]

It reads the bot's database, by default the one the bot uses (sqlite_store.default_path), and changes
none of its data. Each case's paid use of Sarvam is priced at the spend guard's rates, "at most"
(runtime/costs.py says why). While her case is kept, the report also says how long her corrected label
and her passing listing took from her first step. A deleted case keeps only what it used, under its case
id, so it is counted without times.

Below the cases comes the spend guard's own ledger over the same time, as a cross-check: it holds every
call the guard let through, failed ones and retries too, but not the phrases the bot had kept from before.

No maker is named: each case appears by its case id only.
"""
from __future__ import annotations

import argparse
import statistics
import sys
from collections.abc import Callable, Sequence
from datetime import date, datetime, time
from decimal import ROUND_CEILING, Decimal
from pathlib import Path

from angatlo.adapters.label_reader_sarvam import ATTEMPTS
from angatlo.agent.india_time import INDIA, india_clock
from angatlo.runtime.costs import (
    LABEL_READY,
    LISTING_PASSES,
    PAISA,
    PHOTOS,
    SPOKEN,
    TRANSLATED,
    VOICE_NOTES,
    Step,
    price_of,
    priced,
    quantity_words,
    took,
    unpriced,
)
from angatlo.runtime.ports import ServiceError
from angatlo.runtime.sqlite_store import CaseUsage, Database, SqliteAudit, SqliteMeter, SqliteSpend, default_path, utc_now

COLUMNS = ("Case", "First paid use (India time)", "Photos read", "Voice notes", "Characters translated",
           "Characters spoken", "Label ready after", "Listing passed after", "Cost, at most")
ALIGN = ("---", "---", "---:", "---:", "---:", "---:", "---", "---", "---:")
COUNTED = (PHOTOS, VOICE_NOTES, TRANSLATED, SPOKEN)
TIMED = (LABEL_READY, LISTING_PASSES)
DELETED = "deleted"  # a case's steps go with her case; what it used stays


def main(argv: Sequence[str] | None = None, now: Callable[[], datetime] = utc_now) -> int:
    args = _parser().parse_args(argv)
    path = args.db or default_path()
    if not path.is_file():  # opening it would make an empty one
        print(f"No database at {path}. Start the bot once, or pass --db.", file=sys.stderr)
        return 1
    try:
        database = Database(path)
        try:
            text = report(database, args.since, ATTEMPTS, now())
        finally:
            database.close()
    except ServiceError as error:
        print(f"The database could not be read ({error}).", file=sys.stderr)
        return 1
    if args.out is None:
        print(text, end="")
    else:
        args.out.write_text(text, encoding="utf-8")
        print(f"Wrote {args.out}")
    return 0


def report(database: Database, since: date | None, read_jobs: int, now: datetime) -> str:
    """The report: each case that used a paid service (from `since` on, an India date), then a summary."""
    start = datetime.combine(since, time(), INDIA) if since is not None else None
    cases = SqliteMeter(database).by_case(since=start)
    lines = ["# What each case cost", "", _made(now, since), "", _about(read_jobs), ""]
    if not cases:
        return "\n".join([*lines, "No case has used a paid service yet.", ""])
    audit = SqliteAudit(database)
    costs = [priced(case.usage, read_jobs) for case in cases]
    lines += [_row(COLUMNS), _row(ALIGN)]
    lines += [_case_row(case, audit.steps(case.case_id), cost) for case, cost in zip(cases, costs, strict=True)]
    first = datetime.fromisoformat(cases[0].first_at)
    charged = Decimal(SqliteSpend(database).spent_since(first)) / 100
    lines += ["", "## Summary", "", f"- Cases: {len(cases)}",
              f"- Cost per case, at most: median Rs {_up(statistics.median(costs))}, "
              f"mean Rs {_up(statistics.mean(costs))}, highest Rs {max(costs)}.",
              *_unpriced_lines(cases),
              f"- The spend guard charged Rs {charged:.2f} from {india_clock(first)} to now: every call it let "
              "through in that time, for any case, failed ones and retries too, but not the phrases the bot had "
              "kept from before.", ""]
    return "\n".join(lines)


def _made(now: datetime, since: date | None) -> str:
    counted = f", from {since.day} {since:%b %Y} on" if since is not None else ""
    return (f"Made on {india_clock(now, with_year=True)} India time by `python -m angatlo.cli.cost_report`, "
            f"from the bot's database. It counts every case that used a paid service{counted}.")


def _about(read_jobs: int) -> str:
    return (f"Each cost is an upper estimate of what Sarvam charged: a voice note is priced as a 30-second one "
            f"(Rs {price_of(VOICE_NOTES, 1, read_jobs)}), a label photo for every job a read may take "
            f"(Rs {price_of(PHOTOS, 1, read_jobs)}), and a message the bot had kept from before as if it were "
            "paid for again. A time runs from her first step to the first time the bot sent her that message. "
            "A deleted case keeps only what it used, so its times are gone. No maker is named: each case "
            "appears by its case id only.")


def _case_row(case: CaseUsage, steps: Sequence[Step], cost: Decimal) -> str:
    counts = [quantity_words(case.usage.get(key, 0.0)) for key in COUNTED]
    times = [took(steps, message) if steps else DELETED for message in TIMED]  # a kept case always has steps
    return _row((case.case_id, india_clock(datetime.fromisoformat(case.first_at)), *counts, *times, f"Rs {cost}"))


def _unpriced_lines(cases: Sequence[CaseUsage]) -> list[str]:
    found: dict[tuple[str, str], int] = {}
    for case in cases:
        for key in unpriced(case.usage):
            found[key] = found.get(key, 0) + 1
    if not found:
        return []
    named = "; ".join(f"{service} ({unit}), in {count} case{'' if count == 1 else 's'}"
                      for (service, unit), count in sorted(found.items()))
    return [f"- Used, but not priced here: {named}."]


def _row(cells: Sequence[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def _up(amount: Decimal) -> Decimal:
    return amount.quantize(PAISA, rounding=ROUND_CEILING)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m angatlo.cli.cost_report", description="What each case cost.")
    parser.add_argument("--db", type=Path, help="the bot's database (default: the one the bot uses)")
    parser.add_argument("--since", type=date.fromisoformat, help="only the cases that began on or after this "
                                                                 "India date, as YYYY-MM-DD")
    parser.add_argument("--out", type=Path, help="write the report to this file (default: print it)")
    return parser


if __name__ == "__main__":
    sys.exit(main())

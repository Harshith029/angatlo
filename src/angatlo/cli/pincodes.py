"""Keep India Post's PIN code directory as india_post/state_pincodes.csv, the file areas.py reads.

    python -m angatlo.cli.pincodes --api                 (DATA_GOV_IN_API_KEY in .env)
    python -m angatlo.cli.pincodes DOWNLOADED_CSV [--out PATH]

The source is India Post's All India Pincode Directory on data.gov.in: one row per post office, fetched
through data.gov.in's API with the team's key, or read from the CSV its download form gives. Only each
row's PIN code and state are kept, each pair once, with the state written plainly ("ANDHRA PRADESH" becomes
"Andhra Pradesh"). Rows without a 6-digit PIN code or a state are skipped and counted. It prints the counts
and a fingerprint of what it read, for india_post/README.md. The key is never printed.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import httpx

from angatlo.adapters.http import call, json_body
from angatlo.areas import DATA, PIN_CODE, state_key
from angatlo.runtime.ports import PermanentError, ServiceError
from angatlo.settings import HEADER_SAFE, ConfigError, read_variables

MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024  # the whole directory is tens of megabytes
MAX_STATE_LETTERS = 80
SMALL_WORDS = frozenset({"and", "of", "the"})
# How India Post writes "no state given": such a row names no state, so its PIN code stays with its real one.
NO_STATE = frozenset({"na", "n/a", "n.a", "nil", "null", "none", "-"})
# India has 28 states and 8 union territories, and India Post lists about 19,000 PIN codes: a download far
# smaller is cut off or wrong, and would shrink every maker's area without anyone seeing it.
MIN_STATES = 30
MIN_PIN_CODES = 15_000
# India Post's directory on data.gov.in: "All India Pincode Directory till last month", updated monthly.
API_URL = "https://api.data.gov.in/resource/5c2f62fe-5afa-4119-a499-fec9d604d5bd"
SERVICE = "data.gov.in"
KEY_VARIABLE = "DATA_GOV_IN_API_KEY"
PAGE_SIZE = 1000
MAX_PAGES = 400  # about 170 pages of 1,000 hold India Post's 165,000 post offices
MAX_PAGE_BYTES = 8 * 1024 * 1024
PAUSE_SECONDS = 0.3  # between pages, to go easy on a public service


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m angatlo.cli.pincodes",
                                     description="Keep India Post's PIN code directory for her listing's area.")
    parser.add_argument("source", type=Path, nargs="?", help="a CSV downloaded from data.gov.in")
    parser.add_argument("--api", action="store_true", help=f"fetch it through data.gov.in's API ({KEY_VARIABLE})")
    parser.add_argument("--out", type=Path, default=DATA, help="where to write the kept pairs")
    args = parser.parse_args(argv)
    if (args.source is None) == (not args.api):
        parser.error("give a downloaded CSV, or --api, but not both")
    read = _from_api if args.api else _from_file(args.source)
    try:
        pairs, rows, skipped, source = read()
    except (OSError, ValueError, csv.Error, ConfigError, ServiceError) as error:  # never the key: see _from_api
        print(f"{str(error).rstrip('.')}. Nothing was changed.")
        return 2
    return _keep(pairs, rows, skipped, source, args.out)


def _from_file(path: Path) -> Callable[[], tuple[set[tuple[str, str]], int, int, str]]:
    def read() -> tuple[set[tuple[str, str]], int, int, str]:
        if path.stat().st_size > MAX_DOWNLOAD_BYTES:
            raise ValueError(f"{path.name} is over {MAX_DOWNLOAD_BYTES // (1024 * 1024)} MB: not India Post's "
                             "directory.")
        data = path.read_bytes()
        pairs, rows, skipped = read_pairs(_text(data))
        return pairs, rows, skipped, f"{path.name} (SHA-256 {hashlib.sha256(data).hexdigest()})"
    return read


def _from_api() -> tuple[set[tuple[str, str]], int, int, str]:
    key = read_variables(None, {KEY_VARIABLE: HEADER_SAFE})[KEY_VARIABLE]
    if not key:
        raise ValueError(f"Put {KEY_VARIABLE} in .env first (data.gov.in > My Account > Generate API key).")
    with _client() as http:
        records, updated = fetch_records(http, key)
    pairs, rows, skipped = pairs_from(records)
    canonical = json.dumps(records, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    fingerprint = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return pairs, rows, skipped, f"data.gov.in's API, updated {updated or '(date not given)'} (SHA-256 {fingerprint})"


def _client() -> httpx.Client:
    return httpx.Client(headers={"User-Agent": "angatlo-pincodes"}, follow_redirects=False)


def fetch_records(http: httpx.Client, key: str,
                  sleep: Callable[[float], None] = time.sleep) -> tuple[list[Mapping[str, Any]], str]:
    """Every record of the directory, page by page, and the date data.gov.in last updated it. Pages that end
    before the total data.gov.in gives are a directory cut short: that raises, so the kept file stays as it was.
    Errors are the ports' errors, whose messages carry the HTTP status and never the request, so never the key."""
    records: list[Mapping[str, Any]] = []
    updated = ""
    for _ in range(MAX_PAGES):
        params = {"api-key": key, "format": "json", "offset": len(records), "limit": PAGE_SIZE}
        body = json_body(call(http, "GET", API_URL, service=SERVICE, params=params, max_bytes=MAX_PAGE_BYTES),
                         SERVICE)
        page = body.get("records")
        if not isinstance(page, list) or not all(isinstance(record, dict) for record in page):
            raise PermanentError(f"{SERVICE}: the reply has no list of records.")
        records.extend(page)
        updated = str(body.get("updated_date") or updated)
        total = _count(body.get("total"))
        if not page and total is not None and len(records) < total:
            raise PermanentError(f"{SERVICE}: its pages ended at {len(records)} of the {total} records it gives.")
        if not page or (len(records) >= total if total is not None else len(page) < PAGE_SIZE):
            return records, updated
        if total is not None and math.ceil(total / len(page)) > MAX_PAGES:
            raise PermanentError(f"{SERVICE}: it gives {len(page)} records a page, too few to fetch {total}.")
        sleep(PAUSE_SECONDS)
    raise PermanentError(f"{SERVICE}: more than {MAX_PAGES} pages, which is not India Post's directory.")


def read_pairs(text: str) -> tuple[set[tuple[str, str]], int, int]:
    """The pairs in a downloaded CSV (see pairs_from)."""
    reader = csv.DictReader(io.StringIO(text))
    if not {"pincode", "statename"} <= {name.strip().lower() for name in reader.fieldnames or ()}:
        raise ValueError("This file has no pincode and statename columns: it is not India Post's directory.")
    return pairs_from(reader)


def pairs_from(rows: Iterable[Mapping[Any, Any]]) -> tuple[set[tuple[str, str]], int, int]:
    """Each (state, PIN code) pair once, how many rows were read, and how many were skipped. Every way India
    Post writes one state ("&" or "and", an old name) becomes the spelling it uses most for that state."""
    found: list[tuple[str, str]] = []
    spellings: dict[str, Counter[str]] = defaultdict(Counter)
    read = skipped = 0
    for row in rows:
        read += 1
        values = {str(name).strip().lower(): value for name, value in row.items() if name is not None}
        code, state = str(values.get("pincode") or "").strip(), tidy_state(str(values.get("statename") or ""))
        if PIN_CODE.fullmatch(code) and _sound_state(state):
            found.append((state, code))
            spellings[state_key(state)][state] += 1
        else:
            skipped += 1
    usual = {key: counts.most_common(1)[0][0] for key, counts in spellings.items()}
    return {(usual[state_key(state)], code) for state, code in found}, read, skipped


def _keep(pairs: set[tuple[str, str]], rows: int, skipped: int, source: str, out: Path) -> int:
    """Write the pairs if they look like India Post's whole directory, and say what was kept."""
    states_per_code = Counter(code for _, code in pairs)
    states = {state for state, _ in pairs}
    if len(states) < MIN_STATES or len(states_per_code) < MIN_PIN_CODES:
        print(f"Only {len(states_per_code)} PIN codes in {len(states)} states: too few for India Post's whole "
              f"directory, so {out.name} was not changed. Fetch or download it again.")
        return 2
    try:
        write_pairs(pairs, out)
    except OSError as error:
        print(f"{out} could not be written ({error.strerror or type(error).__name__}), so it was not changed.")
        return 2
    shared = sum(1 for count in states_per_code.values() if count > 1)
    print(f"Read {rows} rows from {source}.")
    print(f"Kept {len(pairs)} state and PIN code pairs: {len(states_per_code)} PIN codes in {len(states)} states.")
    print(f"{shared} PIN code{' is' if shared == 1 else 's are'} listed under more than one state, so "
          f"{'it is' if shared == 1 else 'they are'} left out of every state's area.")
    print(f"Skipped {skipped} rows without a 6-digit PIN code or a state.")
    print(f"Wrote {out}.")
    return 0


def _count(value: Any) -> int | None:
    text = str(value).strip() if value is not None else ""
    return int(text) if text.isdigit() else None


def _sound_state(state: str) -> bool:
    """A state name worth keeping: not "NA" or the like, not too long, no control signs, no letter lost in
    decoding."""
    named = bool(state) and state.lower().rstrip(".") not in NO_STATE
    return named and len(state) <= MAX_STATE_LETTERS and state.isprintable() and "�" not in state


def tidy_state(name: str) -> str:
    """A state's name as people write it: "ANDHRA  PRADESH" becomes "Andhra Pradesh"; small words stay small."""
    words = name.split()
    return " ".join(word.capitalize() if index == 0 or word.lower() not in SMALL_WORDS else word.lower()
                    for index, word in enumerate(words))


def write_pairs(pairs: set[tuple[str, str]], out: Path) -> None:
    """Write the whole file beside the old one, then swap it in: areas.py never sees half a file."""
    out.parent.mkdir(parents=True, exist_ok=True)
    partial = out.with_name(f"{out.name}.partial")
    try:
        with partial.open("w", encoding="utf-8", newline="") as file:
            writer = csv.writer(file, lineterminator="\n")
            writer.writerow(("state", "pincode"))
            writer.writerows(sorted(pairs))
        os.replace(partial, out)
    finally:
        partial.unlink(missing_ok=True)


def _text(data: bytes) -> str:
    """The download as text: UTF-8 (with or without a byte order mark), else Windows' own encoding."""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


if __name__ == "__main__":
    sys.exit(main())

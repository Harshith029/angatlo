"""Where her listing may be delivered: her own state's PIN codes, until she has GST registration.

Selling to another state needs GST registration (CGST Act, section 24(i)), so her ONDC listing names her
state's PIN codes (serviceability type 11) instead of all of India. The codes come from India Post's All
India Pincode Directory on data.gov.in (Government Open Data Licence - India), kept by cli/pincodes.py as
india_post/state_pincodes.csv; india_post/README.md records the download. A code India Post lists under two states is
left out of both, so a listing can never reach another state.
"""
from __future__ import annotations

import csv
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from types import MappingProxyType

DATA = Path(__file__).parent / "india_post" / "state_pincodes.csv"
PIN_CODE = re.compile(r"[1-9][0-9]{5}")
ARMY_POST_PREFIX = "9"  # 90 to 99: Army Post Offices, which serve units, not places
RARE_PREFIX_CODES = 2  # see _likely_mistakes
RARE_PREFIX_SHARE = 0.02
# Old names and other spellings of one state, by their plain form (see _plain); the first is the key.
SAME_STATE = (
    ("odisha", "orissa"), ("puducherry", "pondicherry"), ("chhattisgarh", "chattisgarh"),
    ("uttarakhand", "uttaranchal"), ("delhi", "nct of delhi"),
    ("andaman and nicobar islands", "andaman and nicobar"),
    # one union territory since January 2020
    ("dadra and nagar haveli and daman and diu", "dadra and nagar haveli", "daman and diu"),
)
# The two-letter codes helpers may type: ISO 3166-2:IN, and TS and OD as people write them.
STATE_CODES = MappingProxyType({
    "ap": "andhra pradesh", "ar": "arunachal pradesh", "as": "assam", "br": "bihar", "ct": "chhattisgarh",
    "cg": "chhattisgarh", "ga": "goa", "gj": "gujarat", "hr": "haryana", "hp": "himachal pradesh",
    "jh": "jharkhand", "ka": "karnataka", "kl": "kerala", "mp": "madhya pradesh", "mh": "maharashtra",
    "mn": "manipur", "ml": "meghalaya", "mz": "mizoram", "nl": "nagaland", "od": "odisha", "pb": "punjab",
    "rj": "rajasthan", "sk": "sikkim", "tn": "tamil nadu", "tg": "telangana", "ts": "telangana", "tr": "tripura",
    "up": "uttar pradesh", "ut": "uttarakhand", "uk": "uttarakhand", "wb": "west bengal",
    "an": "andaman and nicobar islands", "ch": "chandigarh", "dh": "dadra and nagar haveli and daman and diu",
    "dl": "delhi", "jk": "jammu and kashmir", "la": "ladakh", "ld": "lakshadweep", "py": "puducherry",
})


@dataclass(frozen=True)
class Directory:
    states: tuple[str, ...]  # India Post's state names, sorted
    by_state: Mapping[str, tuple[str, ...]]  # each state's codes that no other state shares, sorted
    by_pin: Mapping[str, frozenset[str]]  # each code's states
    by_key: Mapping[str, str]  # each state's name, by state_key


@cache
def directory() -> Directory:
    """The bundled directory, read once. A row that is not a state and a 6-digit code stops it: the file is
    made by cli/pincodes.py, so a bad row means a damaged file, never one to read around."""
    states_of_pin: dict[str, set[str]] = defaultdict(set)
    with DATA.open(encoding="utf-8", newline="") as file:
        for line, row in enumerate(csv.DictReader(file), start=2):
            state, code = (row.get("state") or "").strip(), (row.get("pincode") or "").strip()
            if not state or not PIN_CODE.fullmatch(code):
                raise ValueError(f"{DATA.name}, line {line}: expected a state and a 6-digit PIN code")
            states_of_pin[code].add(state)
    codes_of_state: dict[str, list[str]] = defaultdict(list)
    for code, states in states_of_pin.items():
        if len(states) == 1:
            codes_of_state[next(iter(states))].append(code)
    for state, codes in codes_of_state.items():  # a likely mistake is no code at all, in any state's area
        for code in _likely_mistakes(codes):
            codes.remove(code)
            del states_of_pin[code]
    names = tuple(sorted({state for states in states_of_pin.values() for state in states}))
    by_key: dict[str, str] = {}
    for name in names:  # two spellings of one state would split its codes, so her area would be part of it
        if (other := by_key.setdefault(state_key(name), name)) != name:
            raise ValueError(f"{DATA.name}: {other} and {name} are one state; rebuild it with cli/pincodes.py")
    return Directory(
        states=names,
        by_state=MappingProxyType({name: tuple(sorted(codes_of_state.get(name, ()))) for name in names}),
        by_pin=MappingProxyType({code: frozenset(states) for code, states in states_of_pin.items()}),
        by_key=MappingProxyType(by_key),
    )


def _likely_mistakes(codes: list[str]) -> list[str]:
    """One state's codes that India Post most likely listed by mistake (2 Dec: Telangana had 799001, in Tripura).
    A code starting with 9 is an Army Post Office's, not a place's. Otherwise a code is a likely mistake when
    its first two digits are rare in its state: shared by at most RARE_PREFIX_CODES of its codes and under
    RARE_PREFIX_SHARE of them. Leaving one out only narrows her area; Mohali's six 160 codes in Punjab stay."""
    prefixes = Counter(code[:2] for code in codes)
    return [code for code in codes if code.startswith(ARMY_POST_PREFIX)
            or (prefixes[code[:2]] <= RARE_PREFIX_CODES and prefixes[code[:2]] / len(codes) < RARE_PREFIX_SHARE)]


def pincodes_in(state: str) -> tuple[str, ...]:
    """Her state's PIN codes that no other state shares; none for a name India Post does not use."""
    return directory().by_state.get(state, ())


def states_of(pin_code: str) -> frozenset[str]:
    """Every state India Post lists this PIN code under; none for a code it does not list."""
    return directory().by_pin.get(pin_code, frozenset())


def state_named(typed: str) -> str | None:
    """India Post's name for the state a helper typed, or None: a state is never guessed."""
    key = state_key(typed)
    return directory().by_key.get(key) if key else None


def state_key(name: str) -> str:
    """One key for every way of writing a state: its name in any case, with "&" or "and", an old name, or its
    two-letter code."""
    return _key(_plain(name))


def pin_ranges(codes: Iterable[str]) -> str:
    """The codes as ONDC's type-11 value, "522001-522003,522005": a range only joins codes that follow one
    another, so it never takes in a number that is not one of her codes."""
    runs: list[list[int]] = []
    for number in sorted({int(code) for code in codes}):
        if runs and number == runs[-1][1] + 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    return ",".join(str(first) if first == last else f"{first}-{last}" for first, last in runs)


def _plain(name: str) -> str:
    """A state's name in plain words: lower case, "&" as "and", no other signs, no leading "the"."""
    words = re.sub(r"[^a-z]+", " ", name.lower().replace("&", " and ")).split()
    return " ".join(words[1:] if words[:1] == ["the"] else words)


def _key(plain: str) -> str:
    plain = STATE_CODES.get(plain, plain)
    return next((group[0] for group in SAME_STATE if plain in group), plain)

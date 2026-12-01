"""Reading stored JSON exactly: each value must already be the kind it should be, never coerced or
guessed. A wrong one raises TypeError, which each codec turns into a refusal."""
from __future__ import annotations

from typing import Any


def as_mapping(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError("expected an object")
    return value


def as_items(value: object) -> list[Any]:
    if not isinstance(value, list):
        raise TypeError("expected a list")
    return value


def as_text(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("expected text")
    return value


def as_texts(value: object) -> tuple[str, ...]:
    return tuple(as_text(entry) for entry in as_items(value))


def as_maybe_text(value: object) -> str | None:
    return None if value is None else as_text(value)


def as_flag(value: object) -> bool:
    if not isinstance(value, bool):
        raise TypeError("expected true or false")
    return value


def as_count(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):  # JSON true would pass for 1
        raise TypeError("expected a whole number")
    return value

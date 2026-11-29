"""Plain data types shared by the rules, the agent and the adapters.

Every type is frozen: functions return new values instead of changing old ones.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Status(str, Enum):
    PRESENT = "present"
    MISSING = "missing"
    UNCLEAR = "unclear"
    NOT_NEEDED = "not_needed"


class FixKind(str, Enum):
    DRAFT = "draft"  # Angatlo can write it; she confirms
    HER_FACT = "her_fact"  # only she knows it
    LAB = "lab"  # needs a lab report or her own shelf-life trial
    HELPER = "helper"  # a JanAI Café helper checks the papers


@dataclass(frozen=True)
class Product:
    """What we know about the product, from the maker, before reading the label."""

    name: str
    # pickle, papad, snack, spice, spice_mix, curry_powder, herb,
    # sprinkler_masala, millet, flour or other
    category: str
    single_ingredient: bool = False
    processed: bool = True
    small_pack: bool = False  # largest surface 100 cm2 or less (Reg 8(1))
    tiny_pack: bool = False  # surface under 30 cm2 (Reg 8(1)(a))
    shelf_life_days: int | None = None


@dataclass(frozen=True)
class Additive:
    functional_class: str = ""  # e.g. "Preservative"
    name: str = ""  # e.g. "sodium benzoate"
    ins: str = ""  # e.g. "211"


@dataclass(frozen=True)
class LabelReading:
    """What the label reader copied from the photos. An empty field means it was not seen."""

    food_name_front: str = ""
    ingredients: tuple[str, ...] = ()
    ingredients_text: str = ""
    nutrition_text: str = ""
    nutrients: tuple[str, ...] = ()
    veg_mark: str = ""  # "veg", "non-veg" or ""
    additives: tuple[Additive, ...] = ()
    address_prefix: str = ""  # e.g. "Manufactured by"
    address_text: str = ""
    fssai_logo: bool = False
    fssai_number: str = ""
    net_quantity: str = ""
    mrp_text: str = ""
    consumer_care: str = ""
    batch: str = ""
    mfg_or_pack_date: str = ""
    use_by_or_expiry: str = ""
    best_before: str = ""
    storage: str = ""
    allergen_statement: str = ""  # e.g. "Contains: wheat, milk"
    languages: tuple[str, ...] = ()
    unreadable: tuple[str, ...] = ()  # item keys the reader could not read


@dataclass(frozen=True)
class Finding:
    """The rules engine's decision on one label item."""

    key: str
    label: str
    rule: str
    status: Status
    value: str = ""
    note: str = ""
    fix_kind: FixKind | None = None
    retake: bool = False  # the photo was unreadable here, so ask for a clearer one

    @property
    def is_gap(self) -> bool:
        return self.status in (Status.MISSING, Status.UNCLEAR)

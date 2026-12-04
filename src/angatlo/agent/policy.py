"""Tunable limits and assumptions for the agent, kept in one place and out of the logic."""
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Policy:
    consent_version: str = "2026-11-29"
    photo_debounce_seconds: int = 8  # WhatsApp sends one webhook per photo; wait for the burst
    burst_seconds: int = 10  # messages that do not move her case on, this close together, get one reply
    max_retakes: int = 2
    max_read_failures: int = 2
    max_misreads: int = 3
    validator_retry_seconds: int = 60
    max_validator_retries: int = 1
    # Assumptions until a seller app confirms its terms; shown to her in the price message.
    courier_per_unit: Decimal = Decimal("0")
    commission_pct: Decimal = Decimal("10")
    default_storage: str = "Store in a cool, dry place. Close the pack tightly after opening."  # a jar or a pouch


DEFAULT_POLICY = Policy()

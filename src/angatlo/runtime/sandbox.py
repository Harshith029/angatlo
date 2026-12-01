"""The test seller app: where her listing goes once she approves it at G3, until a real ONDC seller app takes
Angatlo on (audit, S3.4).

It does on this laptop what a seller app does with a new listing: it builds the on_search reply a buyer app
would be sent, checks it with ONDC's rules, keeps it, and answers with a reference. Nothing is sent to ONDC,
and every reference starts with TEST, so a test listing cannot pass for a live one.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime

from angatlo.catalogue import SearchRequest, validate_on_search
from angatlo.runtime.listing import SellerProfile, on_search_for, search_for
from angatlo.runtime.ports import PermanentError
from angatlo.runtime.sqlite_store import SqliteSubmissions


class SandboxSubmitter:
    """The ListingSubmitter port, on the test seller app. The same key always gets the same reference."""

    def __init__(self, profile_for: Callable[[str], SellerProfile | None], submissions: SqliteSubmissions,
                 search: SearchRequest, clock: Callable[[], datetime]) -> None:
        self._profile_for = profile_for
        self._submissions = submissions
        self._search = search
        self._clock = clock

    def submit(self, maker_id: str, idempotency_key: str, listing: Mapping[str, str]) -> str:
        kept = self._submissions.reference_for(idempotency_key, maker_id)
        if kept is not None:
            return kept  # a retry: what she approved is kept already, exactly as it was
        profile = self._profile_for(maker_id)
        if profile is None:
            raise PermanentError("the test seller app has no shop profile for her")
        try:
            on_search = on_search_for(listing, profile, search_for(self._search, profile), self._clock())
        except ValueError as error:
            raise PermanentError(f"the test seller app cannot list it without {error}") from error
        problems = validate_on_search(on_search)
        if problems:
            raise PermanentError("the test seller app refused it: " + ", ".join(issue.path for issue in problems))
        return self._submissions.add(idempotency_key, maker_id, listing, on_search)

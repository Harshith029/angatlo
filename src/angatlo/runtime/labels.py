"""Her corrected label, drawn once for each content and kept with her case: the LabelRenderer port.

The label's content hash names it (agent/planner.label_hash), so the label she approves at G1 is the one
she is sent and prints. The pages come from label_template; a browser draws them (adapters/render.py).
"""
from __future__ import annotations

import re
from collections.abc import Callable
from types import MappingProxyType

from angatlo.label_template import LABEL_VERSION, label_html, logo_bundled, sheet_html
from angatlo.models import LabelReading, Product
from angatlo.runtime.ports import LabelDrawer, Media, PermanentError
from angatlo.runtime.sqlite_store import KeptLabel, SqliteLabels

MEDIA_ID = re.compile(r"label-(?P<hash>[0-9a-f]{64})\.(?P<kind>png|pdf)")
MIME_TYPES = MappingProxyType({"png": "image/png", "pdf": "application/pdf"})


class LabelMaker:
    """The LabelRenderer port: her label drawn once per content hash, kept, and loaded again to send.

    A label is drawn again when the label design has changed since, or when it is a draft (drawn before the
    official FSSAI logo was bundled) and the logo is there now."""

    def __init__(self, drawer: LabelDrawer, labels: SqliteLabels, has_logo: Callable[[], bool] = logo_bundled,
                 version: int = LABEL_VERSION) -> None:
        self._drawer = drawer
        self._labels = labels
        self._has_logo = has_logo
        self._version = version

    def render(self, maker_id: str, reading: LabelReading, product: Product, label_hash: str) -> tuple[Media, Media]:
        logo = self._has_logo()
        kept = self._labels.get(maker_id, label_hash)
        if kept is None or kept.version != self._version or (kept.draft and logo):
            png, pdf = self._drawer.draw(label_html(reading, product, label_hash, logo),
                                         sheet_html(reading, product, label_hash, logo))
            if not self._labels.save(maker_id, label_hash, KeptLabel(png, pdf, draft=not logo, version=self._version)):
                raise PermanentError("her case is no longer here, so her label was not kept")
        return Media(f"label-{label_hash}.png", MIME_TYPES["png"]), Media(f"label-{label_hash}.pdf", MIME_TYPES["pdf"])

    def load(self, maker_id: str, media_id: str) -> Media:
        """A label kept for her, with its bytes; never another maker's."""
        found = MEDIA_ID.fullmatch(media_id)
        kept = self._labels.get(maker_id, found.group("hash")) if found else None
        if found is None or kept is None:
            raise PermanentError("no such label kept for her")
        kind = found.group("kind")
        return Media(media_id, MIME_TYPES[kind], kept.png if kind == "png" else kept.pdf)

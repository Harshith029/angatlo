"""The label readers' keys, for the team's own commands in this package and nowhere else.

They are kept out of angatlo.settings so that the live server can never pick up the Gemini test key.
On Google's free tier, what we send may be used to improve Google's products, and a maker's label
carries her name, address and phone number. tests/test_architecture.py keeps every module outside
angatlo.cli from loading the Gemini reader at all.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from angatlo.adapters.label_reader_gemini import MODEL_NAME, GeminiConfig
from angatlo.adapters.label_reader_sarvam import SarvamReaderConfig
from angatlo.settings import HEADER_SAFE, read_variables

VARIABLES = {
    "sarvam_api_key": "SARVAM_API_KEY",
    "gemini_test_api_key": "GEMINI_TEST_API_KEY",
    "gemini_model": "GEMINI_MODEL",
    "sarvam_doc_language": "SARVAM_DOC_LANGUAGE",
}
FORMATS = {
    "SARVAM_API_KEY": HEADER_SAFE,
    "GEMINI_TEST_API_KEY": HEADER_SAFE,
    "GEMINI_MODEL": MODEL_NAME,
    "SARVAM_DOC_LANGUAGE": re.compile(r"[a-z]{2}-IN|indic"),
}


@dataclass(frozen=True)
class ReaderKeys:
    """What the label readers need. All optional: the bake-off runs the readers that have a key."""

    sarvam_api_key: str = field(default="", repr=False)
    gemini_test_api_key: str = field(default="", repr=False)
    gemini_model: str = "gemini-3.6-flash"
    sarvam_doc_language: str = "en-IN"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> ReaderKeys:
        values = read_variables(env, FORMATS)
        return cls(**{name: values[variable] for name, variable in VARIABLES.items() if values[variable]})

    def gemini(self) -> GeminiConfig | None:
        return GeminiConfig(self.gemini_test_api_key, self.gemini_model) if self.gemini_test_api_key else None

    def sarvam(self) -> SarvamReaderConfig | None:
        if not self.sarvam_api_key:
            return None
        return SarvamReaderConfig(self.sarvam_api_key, language=self.sarvam_doc_language)

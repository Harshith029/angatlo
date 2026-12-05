"""Fixed messages in her language: translated and spoken once per language, then kept.

A fixed message is one of the catalogue's own texts (agent/messages.py) with nothing to fill in: the guide,
the consent question, set prompts and button titles. Its translation and its voice note are the same for
every maker, so each is paid for once and kept in SQLite (sqlite_store.SqlitePhrases). Opening a chat in
Kannada then costs Sarvam credit only the first time.

Her own words, and any message that carries her details (her product, her answers), go straight to Sarvam
and are never kept. Neither is a translation compose would not send (a number or a /command changed), so
the next chat asks Sarvam again. The kept phrases are only a saving: if the store fails, Sarvam makes the
reply as before.

A speaker of each language reviews them (cli/phrases.py): the store then answers with the team's correction
instead of Sarvam's translation, and its voice note is made once and kept the same way. After Sarvam changes
its translation model, the team can forget a language's kept translations, so each is made again.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from string import Formatter
from typing import Protocol, TypeVar

from angatlo.agent.messages import MESSAGES
from angatlo.runtime.compose import ENGLISH, keeps_fixed
from angatlo.runtime.ports import Media, ServiceError, TextToSpeech, Translator

LOG = logging.getLogger(__name__)
T = TypeVar("T")
# The format a voice id ends in (SarvamConfig.voice_id is model/speaker/format), and the type its audio comes as.
VOICE_TYPES = {"opus": "audio/ogg", "mp3": "audio/mpeg"}


def _fills_in(template: str) -> bool:
    """True if compose fills a {field} of it, with her details."""
    return any(name is not None for _, name, _, _ in Formatter().parse(template))


FIXED_TEXTS = frozenset(text for text in MESSAGES.values() if not _fills_in(text))


class PhraseStore(Protocol):
    def translation(self, english: str, language: str) -> str | None: ...

    def keep_translation(self, english: str, language: str, translated: str) -> None: ...

    def is_translation(self, text: str, language: str) -> bool: ...

    def voice(self, text: str, language: str, voice: str) -> Media | None: ...

    def keep_voice(self, text: str, language: str, voice: str, audio: Media) -> None: ...


class KeptPhrases:
    """The Translator and TextToSpeech ports: fixed messages from the store, everything else from Sarvam.

    `voice` names the voice replies are made in (model, speaker and format, SarvamConfig.voice_id): a voice
    note kept in one is never sent for another, so WhatsApp's Ogg never reaches the web chat. Audio that came
    back in another format (Sarvam's opus falling back to mp3) is sent but not kept under it."""

    def __init__(self, translator: Translator, tts: TextToSpeech, store: PhraseStore, voice: str,
                 fixed: frozenset[str] = FIXED_TEXTS) -> None:
        self._translator = translator
        self._tts = tts
        self._store = store
        self._voice = voice
        self._voice_type = VOICE_TYPES.get(voice.rpartition("/")[2])  # None for a format it does not know: kept never
        self._fixed = fixed

    def translate(self, text: str, source: str, target: str) -> str:
        if source != ENGLISH or target == source or text not in self._fixed:
            return self._translator.translate(text, source, target)
        kept = _best_effort("read", lambda: self._store.translation(text, target))
        if kept:
            return kept
        translated = self._translator.translate(text, source, target).strip()
        if translated and keeps_fixed(text, translated):
            _best_effort("keep", lambda: self._store.keep_translation(text, target, translated))
        return translated

    def speak(self, text: str, language: str) -> Media:
        if not _best_effort("read", lambda: self._store.is_translation(text, language)):
            return self._tts.speak(text, language)  # not a fixed message in her language: never kept
        kept = _best_effort("read", lambda: self._store.voice(text, language, self._voice))
        if kept is not None and kept.mime_type == self._voice_type:
            return kept  # one kept in another format (before 5 Dec, Sarvam's opus fallback) is made again
        audio = self._tts.speak(text, language)
        if audio.mime_type == self._voice_type:
            _best_effort("keep", lambda: self._store.keep_voice(text, language, self._voice, audio))
        return audio


def _best_effort(step: str, action: Callable[[], T]) -> T | None:
    """The store's answer, or None if it failed: a kept phrase is a saving, never a reason to lose a reply."""
    try:
        return action()
    except ServiceError as error:
        LOG.warning("a kept phrase could not be used", extra={"step": step, "error": type(error).__name__})
        return None

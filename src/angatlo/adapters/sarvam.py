"""Sarvam AI: speech to text, text to speech and translation, for the runtime's voice ports.

Shapes follow docs.sarvam.ai:
- POST /speech-to-text (multipart): saaras:v4 with mode=translate returns English, which the
  answer parser reads; language_code=unknown detects her language, and the reply then uses it.
  The real-time endpoint takes at most 30 seconds of audio.
- POST /text-to-speech (JSON): bulbul:v3, at most 2,500 characters, base64 audio in `audios`.
  WhatsApp plays OGG/Opus as a voice note, so we ask for opus at 16 kHz (Sarvam refuses opus at
  its default 22.05 kHz). If that opus ever comes back outside an Ogg container, replies switch
  to mp3 for good: WhatsApp still plays mp3, as an audio file rather than a voice note.
  The web chat asks for mp3 from the start (SarvamConfig.voice_codec): every phone browser plays it.
- POST /translate (JSON): mayura:v1, at most 1,000 characters, digits kept as 0-9.
Each limit is checked before any request, by check_audio, check_speech and check_translation; the spend
guard asks the same three first, so a call Sarvam would refuse is not charged (runtime/spend.py). One gap:
check_audio can time an Ogg voice note (WhatsApp's), but not a WebM or MP4 one (the web chat's). The chat's
page stops recording at 28 seconds, so only a script sends a longer one; it is charged, then refused, and
the web chat counts it against its network address's spend (webchat.py).
"""
from __future__ import annotations

import base64
import json
import logging
import struct
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from angatlo.adapters.http import Sleep, base_type, call, json_body
from angatlo.runtime.ports import Media, PermanentError, Transcript

LOG = logging.getLogger(__name__)
SARVAM = "https://api.sarvam.ai"
TIMEOUT = httpx.Timeout(20.0, connect=5.0)
SUPPORTED_LANGUAGES = frozenset({"bn-IN", "en-IN", "gu-IN", "hi-IN", "kn-IN", "ml-IN", "mr-IN", "od-IN", "pa-IN",
                                 "ta-IN", "te-IN"})
MAX_SPEECH_SECONDS = 30
MAX_SPEAK_CHARACTERS = 2500
MAX_TRANSLATE_CHARACTERS = 1000
MAX_AUDIO_REPLY_BYTES = 20 * 1024 * 1024  # a 2,500-character reply is a few megabytes of base64
OPUS_SAMPLE_RATE = 16_000
OGG_OPUS_GRANULE_RATE = 48_000  # Ogg Opus counts granule positions in 48 kHz samples, whatever the input rate
AUDIO_FILE_NAMES = {"audio/ogg": "voice.ogg", "audio/opus": "voice.opus", "audio/mpeg": "voice.mp3",
                    "audio/mp4": "voice.m4a", "audio/aac": "voice.aac", "audio/amr": "voice.amr",
                    "audio/wav": "voice.wav", "audio/webm": "voice.webm"}
VOICE_CODECS = ("opus", "mp3")  # opus for WhatsApp's voice notes, mp3 for the web chat


@dataclass(frozen=True)
class SarvamConfig:
    api_key: str = field(repr=False)
    speech_model: str = "saaras:v4"
    voice_model: str = "bulbul:v3"
    translate_model: str = "mayura:v1"
    speaker: str = "priya"  # a bulbul:v3 voice
    keyterms: tuple[str, ...] = ("FSSAI", "ONDC", "GST", "Angatlo")  # words the recogniser should expect
    voice_codec: str = "opus"  # the format a reply is first asked for, one of VOICE_CODECS

    def __post_init__(self) -> None:
        if self.voice_codec not in VOICE_CODECS:
            raise ValueError(f"voice_codec must be one of {', '.join(VOICE_CODECS)}, not {self.voice_codec!r}")

    @property
    def voice_id(self) -> str:
        """The voice a reply is made in. Kept voice notes are filed under it (runtime/phrases.py), so one made
        in another voice or format is never sent."""
        return f"{self.voice_model}/{self.speaker}/{self.voice_codec}"


class SarvamClient:
    """SpeechToText, TextToSpeech and Translator in one client, sharing one HTTP connection pool.

    Safe to share between threads. Its one piece of state, the voice codec, only ever changes from
    opus to mp3; two threads finding that out at once both make the same change, which is harmless.
    """

    def __init__(self, config: SarvamConfig, http: httpx.Client | None = None, sleep: Sleep = time.sleep) -> None:
        self._config = config
        self._owns_http = http is None
        self._http = http or httpx.Client()
        self._sleep = sleep
        self._auth = {"api-subscription-key": config.api_key}
        self._codec = config.voice_codec

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    @staticmethod
    def check_audio(audio: Media) -> None:
        """Raises PermanentError for a voice note Sarvam would refuse, before anything is paid for or sent: an
        empty one, or an Ogg one over 30 seconds. A WebM or MP4 one's length is not read (see above)."""
        if not audio.data:
            raise PermanentError("Sarvam STT: the voice note is empty")
        seconds = ogg_duration_seconds(audio.data)
        if seconds is not None and seconds > MAX_SPEECH_SECONDS:
            raise PermanentError(f"Sarvam STT: {seconds:.0f} s is over the {MAX_SPEECH_SECONDS} s limit")

    @staticmethod
    def check_speech(text: str, language: str) -> None:
        """Raises PermanentError for a reply Sarvam would refuse to speak."""
        if language not in SUPPORTED_LANGUAGES:
            raise PermanentError(f"Sarvam TTS: cannot speak {language or 'an unknown language'}")
        if not text.strip() or len(text) > MAX_SPEAK_CHARACTERS:
            raise PermanentError(f"Sarvam TTS: the text must be 1 to {MAX_SPEAK_CHARACTERS} characters")

    @staticmethod
    def check_translation(text: str, source: str, target: str) -> None:
        """Raises PermanentError for a translation Sarvam would refuse. Into the same language nothing is
        sent, so then only the languages are checked."""
        for language in (source, target):
            if language not in SUPPORTED_LANGUAGES:
                raise PermanentError(f"Sarvam translate: {language or 'no language'} is not supported")
        if source != target and (not text.strip() or len(text) > MAX_TRANSLATE_CHARACTERS):
            raise PermanentError(f"Sarvam translate: the text must be 1 to {MAX_TRANSLATE_CHARACTERS} characters")

    def transcribe(self, audio: Media) -> Transcript:
        """Her voice note in English, with the language she spoke ("" when Sarvam could not tell)."""
        self.check_audio(audio)
        mime = base_type(audio.mime_type) or "application/octet-stream"
        form = {"model": self._config.speech_model, "mode": "translate", "language_code": "unknown"}
        if self._config.keyterms:
            form["keyterms"] = json.dumps(list(self._config.keyterms))
        reply = json_body(self._call("POST", "/speech-to-text", "Sarvam STT", data=form,
                                     files={"file": (AUDIO_FILE_NAMES.get(mime, "voice"), audio.data, mime)}),
                          "Sarvam STT")
        language = _text(reply.get("language_code"))
        return Transcript(text="", language=language if language in SUPPORTED_LANGUAGES else "",
                          english=_text(reply.get("transcript")).strip())

    def speak(self, text: str, language: str) -> Media:
        """A reply as audio/ogg (a WhatsApp voice note), or as audio/mpeg: for the web chat, or once opus has
        failed us."""
        self.check_speech(text, language)
        if self._codec == "opus":
            audio = self._synthesise(text, language, "opus")
            if audio.startswith(b"OggS"):
                return Media("", "audio/ogg", audio)
            LOG.warning("Sarvam opus audio is not in an Ogg container; voice replies switch to mp3")
            self._codec = "mp3"
        return Media("", "audio/mpeg", self._synthesise(text, language, "mp3"))

    def translate(self, text: str, source: str, target: str) -> str:
        self.check_translation(text, source, target)
        if source == target:
            return text
        request = {"input": text, "source_language_code": source, "target_language_code": target,
                   "model": self._config.translate_model, "mode": "modern-colloquial",
                   "numerals_format": "international"}
        reply = json_body(self._call("POST", "/translate", "Sarvam translate", json=request), "Sarvam translate")
        translated = _text(reply.get("translated_text"))
        if not translated.strip():
            raise PermanentError("Sarvam translate: the translation came back empty")
        return translated

    def _synthesise(self, text: str, language: str, codec: str) -> bytes:
        """The audio bytes, never empty: an empty or broken reply is an error, not a sign to change codec."""
        request: dict[str, object] = {"text": text, "language_code": language, "model": self._config.voice_model,
                                      "output_audio_codec": codec}
        if self._config.speaker:
            request["speaker"] = self._config.speaker
        if codec == "opus":
            request["speech_sample_rate"] = OPUS_SAMPLE_RATE
        reply = json_body(self._call("POST", "/text-to-speech", "Sarvam TTS", json=request,
                                     max_bytes=MAX_AUDIO_REPLY_BYTES), "Sarvam TTS")
        audios = reply.get("audios")
        if not isinstance(audios, list) or not audios or not isinstance(audios[0], str):
            raise PermanentError("Sarvam TTS: the reply had no audio")
        try:
            audio = base64.b64decode(audios[0], validate=True)
        except ValueError as error:  # binascii.Error, or text that is not ASCII at all
            raise PermanentError("Sarvam TTS: the audio was not valid base64") from error
        if not audio:
            raise PermanentError("Sarvam TTS: the reply had no audio")
        return audio

    def _call(self, method: str, path: str, service: str, **request: Any) -> httpx.Response:
        options = {"timeout": TIMEOUT, "headers": self._auth} | request
        return call(self._http, method, f"{SARVAM}{path}", service=service, sleep=self._sleep, billed=True,
                    **options)


def ogg_duration_seconds(data: bytes) -> float | None:
    """How long an Ogg Opus recording is, from its last page's granule position; None if it is not Ogg.

    Pages are walked by their headers (27 bytes, then a segment table that gives the body size), so
    audio bytes that happen to read "OggS" are never taken for a page. The OpusHead pre-skip (the
    encoder's start-up samples) is subtracted.
    """
    offset, granule, pre_skip = 0, -1, 0
    while offset + 27 <= len(data) and data.startswith(b"OggS", offset):
        body = offset + 27 + data[offset + 26]  # byte 26 is the number of segments
        end = body + sum(data[offset + 27:body])
        if end > len(data):  # a page cut off part-way: stop at the last whole one
            break
        page_granule = struct.unpack_from("<q", data, offset + 6)[0]
        if page_granule >= 0:  # -1 marks a page on which no packet ends
            granule = page_granule
        if data.startswith(b"OpusHead", body) and body + 12 <= end:
            pre_skip = struct.unpack_from("<H", data, body + 10)[0]
        offset = end
    if offset == 0:
        return None
    return max(granule - pre_skip, 0) / OGG_OPUS_GRANULE_RATE


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""

"""The web chat's routes: her page, her messages in, and her chat and her files out (WebChat keeps them).

The tunnel makes these routes public, so each one keeps these rules:
- Who she is: a random secret in her cookie (__Host-angatlo: HttpOnly, Secure, SameSite=Lax, 30 days,
  renewed at each visit). Her maker id is a hash of it, so neither the database nor a log line can open
  her chat. The secret itself is never kept or logged.
- Only her own page may post. The Origin must be this site, read from the Host header, and Sec-Fetch-Site,
  which only a browser sets, must say same-origin when it is sent. Uploads also carry a header of their
  own, so a browser asks this site first before sending one from another site, and this site never says
  yes. Reads of her chat and her files are refused when the browser says another site asked for them.
- Only the host names on the list are served, so a stranger's domain pointed at this laptop (DNS
  rebinding) gets nothing. A Host header that is not plainly a name, with or without a port, is refused
  first: the list's check reads only a name's start and end.
- Limits for one network address (the tunnel's CF-Connecting-IP; for an IPv6 phone, its whole /64):
  messages and reads a minute, new chats an hour, uploaded bytes an hour and a day, and what its messages
  may cost on Sarvam in an hour. Each message is counted at that cost before the bot takes it, counted
  high: its reply in her language, and her words translated, her voice note heard or her photo read. Every
  new chat is a new maker with limits of her own, so the address's spend is what stops a script from using
  up the day's Sarvam cap for every maker. Her own limit is the intake's, as on WhatsApp. Her words stop at
  what one translation takes; photos and voice notes at their sizes, checked while they are read.
- Photos and voice notes only after she has agreed to start: the agent promises that a photo sent before
  that is not kept.
- A file's type comes from its first bytes, never from what the browser says. Each photo is saved again
  from its pixels alone (photo_check.resave), so its hidden data, such as where it was taken, is gone.
- Her line is written first, so it shows before the reply. Then her message passes the same steps as one
  from WhatsApp (server.create_app's admit). One the bot does not take comes back out of her chat, so the
  page can offer to send it again. One sent again is admitted again: the intake and the inbox skip a repeat,
  which costs nothing more. One taken before her chat was deleted (her "Yes, delete") stays out of it.
- One request at a time for each maker, so a message sent again never races its first try.
- Her files are hers alone (anyone else gets a 404), served in the byte ranges an iPhone asks for, and
  never cached.
- Every answer carries the safety headers: a Content-Security-Policy for this site alone, no frames, no
  sniffing, no referrer. Her page runs only its own script, loaded from this site.
- Her page's own files (its script, its style and the logo) come from a fixed list, with their types set
  here; nothing else is served.
- Logs hold event names, error types and status codes only: never her words, her id, her cookie or a file.
- Reached at a public name (the tunnel's), her page carries a QR code of its own address, for a laptop screen
  to show: "Scan to open on your phone". It holds the address alone, never her cookie, so a phone that scans
  it starts a chat of its own. This laptop's own names get none, since a phone cannot open them. The page
  counts as a read, as drawing a code for each new name takes a little work.

A refused request gets {"error": code}, which her page reads: no_cookie (401), not_this_site (403),
bad_request (400), not_json (415), not_yet (409, she has not agreed), too_large (413), not_a_photo and
not_a_voice_note (415), limited and her_uploads (429), full (507), busy (503) and not_found (404). A message
taken gets {"line": id}, her line in her chat; 0 when there is none, because her chat was deleted since.
Her page itself, refused over the limit, says so in words, in every language.
"""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import logging
import math
import re
import secrets
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import Any, TypeVar

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from starlette.datastructures import Headers, MutableHeaders
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from angatlo.adapters.label_reader_sarvam import ATTEMPTS as READ_JOBS
from angatlo.adapters.sarvam import MAX_SPEECH_SECONDS, MAX_TRANSLATE_CHARACTERS
from angatlo.adapters.webchat import BUTTONS, FILE, MEDIA_ID, TAP, TEXT, Line, UploadRefused, WebChat
from angatlo.agent import progress
from angatlo.client_address import forwarded_client
from angatlo.agent.messages import FIRST_MESSAGES
from angatlo.intake import Admission, Admit, Budget, RateLimit, SlowBody, Taken, read_capped
from angatlo.qr import qr_svg
from angatlo.runtime.compose import ENGLISH
from angatlo.runtime.engine import BEFORE_CONSENT
from angatlo.runtime.ports import WEB_MAKER, CaseStore, Inbound, InboundKind, Media, OutgoingButton, ServiceError
from angatlo.runtime.spend import (
    DOC_AI_PAISE_PER_PAGE,
    STT_PAISE_PER_CALL,
    TRANSLATE_PAISE_PER_1000_CHARACTERS,
    TTS_PAISE_PER_1000_CHARACTERS,
)
from angatlo.web_fonts import WEB_FONTS, WOFF_TYPE
from angatlo.webchat_words import NAMES, ORDER, OTHER_FIRST_MESSAGES, OTHER_LANGUAGES, WORDS, language_rows

LOG = logging.getLogger(__name__)
T = TypeVar("T")

COOKIE = "__Host-angatlo"  # the __Host- prefix: Secure, for this host alone, for the whole site
SECRET = re.compile(r"[A-Za-z0-9_-]{43}")  # secrets.token_urlsafe(32)
COOKIE_SECONDS = 30 * 24 * 60 * 60
CLIENT_ID = re.compile(r"[A-Za-z0-9-]{8,64}")  # the page's id for a message, the same each time it sends it
UPLOAD_HEADER = "x-angatlo-message"  # an upload's message id
MAX_JSON_BYTES = 16_000  # her 1000 letters even when escaped (an emoji is 12 bytes), and the rest
JSON_SECONDS = 20.0  # for a typed message or a tap, at most 16 KB, to come in whole
MAX_BUTTON_ID, MAX_TITLE = 256, 100
HEALTH_PATH = "/health"  # server.py; answered to any Host (_HostList)
LOCAL_NAMES = ("127.0.0.1", "localhost")  # this laptop, over plain http
DEFAULT_HOSTS = (*LOCAL_NAMES, "*.trycloudflare.com")  # and the quick tunnel's names, over https
HOST_FORM = re.compile(r"[a-z0-9-]{1,63}(?:\.[a-z0-9-]{1,63})*(?::[0-9]{1,5})?", re.IGNORECASE)  # a name, a port
MAX_HOST = 253 + len(":65535")  # the longest name DNS allows, and a port
PAGE_WAIT = "\n".join(WORDS[language]["wait"] for language in ORDER)  # her page refused over the limit: her language unknown
HERE = Path(__file__).parent
TEMPLATES = HERE / "templates"
LOGO = HERE / "whatsapp_assets" / "angatlo-logo.svg"  # Angatlo's one logo, as on WhatsApp and the printed guide
# Her page's own files, with their types: set here, never by the laptop's registry, which can call a script
# text/plain, and with nosniff a browser would then refuse to run it.
PAGE_FILES = MappingProxyType({
    "chat.css": (HERE / "static" / "chat.css", "text/css; charset=utf-8"),
    "welcome.css": (HERE / "static" / "welcome.css", "text/css; charset=utf-8"),
    "sheets.css": (HERE / "static" / "sheets.css", "text/css; charset=utf-8"),
    "chat-words.js": (HERE / "static" / "chat-words.js", "text/javascript; charset=utf-8"),
    "chat-sheets.js": (HERE / "static" / "chat-sheets.js", "text/javascript; charset=utf-8"),
    "chat.js": (HERE / "static" / "chat.js", "text/javascript; charset=utf-8"),
    "angatlo-logo.svg": (LOGO, "image/svg+xml"),
    "chat-pattern.svg": (HERE / "static" / "chat-pattern.svg", "image/svg+xml"),
    **{font.file: (HERE / "static" / font.file, WOFF_TYPE) for font in WEB_FONTS},  # Noto Sans, one per script, and the headline's
})
RECORD_SECONDS = MAX_SPEECH_SECONDS - 2  # her page stops recording here, inside what speech to text takes
POLICY = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob:; media-src 'self' blob:; "
          "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
SAFETY_HEADERS = {
    "content-security-policy": POLICY,
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "permissions-policy": "camera=(self), microphone=(self), geolocation=()",
    "x-frame-options": "DENY",
    "cross-origin-opener-policy": "same-origin",
    "cross-origin-resource-policy": "same-origin",
}
IPV6_BLOCK = 64  # a phone on IPv6 holds a whole /64, so its limits count by the block
_RANGE = re.compile(r"bytes=(\d{0,15})-(\d{0,15})")  # one range; a list of them gets the whole file
# What one of her messages may make the bot spend on Sarvam, estimated from runtime/spend.py's prices: the
# reply in her language, and her words translated into English, her voice note heard or her photo read. It is an
# estimate for the hourly limit below, not a bill: a reply longer than REPLY_CHARACTERS costs more than counted,
# though over a whole case the estimate comes out above the cost. The money itself is capped by the spend guard
# (runtime/spend.py), which charges each Sarvam call before it is made.
REPLY_CHARACTERS = 100  # a reply's words, translated and spoken; a kept fixed message (runtime/phrases.py) is free
REPLY_PAISE = math.ceil(REPLY_CHARACTERS * (TRANSLATE_PAISE_PER_1000_CHARACTERS + TTS_PAISE_PER_1000_CHARACTERS) / 1000)
VOICE_PAISE = STT_PAISE_PER_CALL
PHOTO_PAISE = DOC_AI_PAISE_PER_PAGE * READ_JOBS  # a read may need a second job (ADR 0001)


def text_paise(words: str) -> int:
    """What her typed words may cost: the reply, and their translation into English."""
    return REPLY_PAISE + math.ceil(len(words) * TRANSLATE_PAISE_PER_1000_CHARACTERS / 1000)


@dataclass(frozen=True)
class WebLimits:
    """What one network address may send and read, and how big each message may be."""
    messages_per_minute: int = 120
    reads_per_minute: int = 600  # her page asks every 2 seconds while she chats, and fetches her files
    new_chats_per_hour: int = 20
    # Rs 100 of Sarvam, about five full cases at what each message may cost. Makers on one café's Wi-Fi share it, so
    # it stays this high (ADR 0004); since 15 Dec ANGATLO_ADDRESS_RUPEES_PER_HOUR changes it, and each case has a limit.
    spend_paise_per_hour: int = 10_000
    upload_bytes_per_hour: int = 100 * 1024**2
    upload_bytes_per_day: int = 300 * 1024**2
    text_characters: int = MAX_TRANSLATE_CHARACTERS  # what one translation takes
    photo_bytes: int = 5 * 1024**2  # the page sends each photo at 3072 pixels, or 2048 if that is too big
    voice_bytes: int = 2 * 1024**2  # the page stops recording at 28 seconds
    upload_seconds: float = 120.0  # for one file to come in whole: a 1 MB photo then needs only 9 KB a second


def _not_started(maker_id: str) -> int:
    return progress.NOT_STARTED


def _no_chat_yet(maker_id: str) -> str:
    return ""


@dataclass(frozen=True)
class WebChatSetup:
    """What the routes need from the bot (app.web_chat_for builds it)."""
    chat: WebChat
    agreed: Callable[[str], bool]  # whether she has agreed to start (has_agreed); called in a thread
    clean_photo: Callable[[bytes], bytes | None]  # photo_check.resave; called in a thread
    step: Callable[[str], int] = _not_started  # the step her case is on (progress_of); called in a thread
    language: Callable[[str], str] = _no_chat_yet  # the language she is answered in (language_of); called in a thread
    hosts: tuple[str, ...] = DEFAULT_HOSTS  # the names the chat may be reached at; "*.name" for any under it
    limits: WebLimits = field(default_factory=WebLimits)
    clock: Callable[[], float] = time.monotonic
    trust_forwarded: bool = False  # behind Render's proxies: her address from X-Forwarded-For (client_address.py)


def maker_for(secret: str) -> str:
    """Her maker id: a hash of her cookie's secret, so neither the database nor a log can open her chat."""
    return WEB_MAKER + hashlib.sha256(secret.encode()).hexdigest()[:24]


def message_id(maker_id: str, client_id: str) -> str:
    """The bot's id for one of her messages. Her maker id is not in it, since message ids can reach a log."""
    return "web-" + hashlib.sha256(f"{maker_id}|{client_id}".encode()).hexdigest()[:32]


def has_agreed(cases: CaseStore, maker_id: str) -> bool:
    """Whether she has agreed to start, so her photos and voice notes may be kept."""
    case = cases.load(maker_id)
    return case is not None and case.stage not in BEFORE_CONSENT


def progress_of(cases: CaseStore, maker_id: str) -> int:
    """The step her case is on, for the bar above her chat (agent/progress.py)."""
    return progress.step(cases.load(maker_id))


def language_of(cases: CaseStore, maker_id: str) -> str:
    """The language she is answered in, by Sarvam's code, for the top of her page; "" before her chat has begun."""
    case = cases.load(maker_id)
    return (case.language or ENGLISH) if case is not None else ""


def photo_type(data: bytes) -> str:
    """A photo's type from its first bytes: JPEG, PNG or WebP; "" for anything else."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return ""


def voice_type(data: bytes) -> str:
    """A recording's type from its first bytes: WebM (Android's browsers), MP4 (an iPhone's) or Ogg; "" for
    anything else."""
    if data.startswith(b"\x1a\x45\xdf\xa3"):
        return "audio/webm"
    if data[4:8] == b"ftyp":
        return "audio/mp4"
    if data.startswith(b"OggS"):
        return "audio/ogg"
    return ""


def add_web_chat(app: FastAPI, setup: WebChatSetup, admit: Admit) -> None:
    """The chat's routes and rules on the bot's server, in web mode (server.create_app)."""
    routes = _Routes(setup, admit)
    app.add_middleware(_HostList, allowed_hosts=list(setup.hosts))
    app.add_middleware(_WellFormedHost)  # added after the host check, so it runs before it
    app.add_middleware(_SafetyHeaders)  # added last, so it runs first: the host checks' refusals carry them too
    app.add_exception_handler(_Refused, _refusal)
    app.add_exception_handler(Exception, _crashed)
    app.add_api_route("/", routes.page, methods=["GET"])
    app.add_api_route("/static/{name}", routes.page_file, methods=["GET"])
    app.add_api_route("/chat/text", routes.text, methods=["POST"])
    app.add_api_route("/chat/button", routes.button, methods=["POST"])
    app.add_api_route("/chat/photo", routes.photo, methods=["POST"])
    app.add_api_route("/chat/voice", routes.voice, methods=["POST"])
    app.add_api_route("/chat/lines", routes.lines, methods=["GET"])
    app.add_api_route("/chat/media/{media_id}", routes.media, methods=["GET"])


class _Refused(Exception):
    """A request refused: its status, and the code her page reads."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


async def _crashed(request: Request, error: Exception) -> Response:
    """The answer to a fault in the code. Starlette's error middleware sends it outside _SafetyHeaders, so it
    carries the headers itself. The server still logs the error, with its traceback, as for any crash."""
    return PlainTextResponse("Internal Server Error", status_code=500,
                             headers=SAFETY_HEADERS | {"cache-control": "no-store"})


async def _refusal(request: Request, error: Exception) -> Response:
    refused = error if isinstance(error, _Refused) else _Refused(500, "error")
    LOG.log(logging.WARNING if refused.status >= 500 else logging.INFO, "web chat request refused",
            extra={"why": refused.code, "status": refused.status})
    if refused.status == 429 and request.url.path == "/":  # her page itself: words she can read, not code
        return PlainTextResponse(PAGE_WAIT, status_code=429)
    return JSONResponse({"error": refused.code}, status_code=refused.status)


@dataclass(frozen=True)
class _Message:
    """One of her messages, as the routes deliver it."""
    kind: str  # her line's kind: TEXT, TAP or FILE
    text: str  # her line's words: what she typed, or the title of the button she tapped
    paise: int  # what it may cost on Sarvam, estimated (see REPLY_CHARACTERS)
    inbound: Callable[[str, Line], Inbound]  # the bot's message, from its id and her line
    upload: Media | None = None
    tapped: OutgoingButton | None = None  # for a tap, the button, which her line keeps


class _Routes:
    def __init__(self, setup: WebChatSetup, admit: Admit) -> None:
        self._setup = setup
        self._admit = admit
        self._chat = setup.chat
        self._limits = limits = setup.limits
        self._messages = RateLimit(limits.messages_per_minute, 60.0, setup.clock)
        self._reads = RateLimit(limits.reads_per_minute, 60.0, setup.clock)
        self._new_chats = RateLimit(limits.new_chats_per_hour, 3600.0, setup.clock)
        self._spend = Budget(limits.spend_paise_per_hour, 3600.0, setup.clock)
        self._uploads = Budget(limits.upload_bytes_per_hour, 3600.0, setup.clock)
        self._uploads_today = Budget(limits.upload_bytes_per_day, 24 * 3600.0, setup.clock)
        self._turns = _Turns()
        self._templates = Jinja2Templates(directory=str(TEMPLATES))  # auto-escaping is on for .html
        self._page = _page_context(setup.limits)
        self._files = _page_files()

    def page(self, request: Request) -> Response:
        """Her page, and her cookie, kept or new, for 30 more days. Nothing is stored until she sends something,
        so a link preview or a crawler costs nothing."""
        self._read(request)
        secret = request.cookies.get(COOKIE, "")
        if not SECRET.fullmatch(secret):
            secret = secrets.token_urlsafe(32)
        context = dict(self._page) | {"scan": _scan(request.headers.get("host", ""))}
        page = self._templates.TemplateResponse(request, "chat.html", context)  # it adds the request
        page.set_cookie(COOKIE, secret, max_age=COOKIE_SECONDS, path="/", secure=True, httponly=True,
                        samesite="lax")
        return page

    def page_file(self, request: Request, name: str) -> Response:
        """One of her page's own files. Her browser asks each time whether it has changed (no-cache) and gets
        a short 304 while it has not, so a fixed script reaches her phone at her next visit."""
        found = self._files.get(name)
        if found is None:
            raise _Refused(404, "not_found")
        headers = {"cache-control": "no-cache", "etag": found.etag}
        if found.etag in _etags(request.headers.get("if-none-match", "")):
            return Response(status_code=304, headers=headers)
        return Response(found.data, media_type=found.kind, headers=headers)

    async def text(self, request: Request) -> Response:
        """What she typed. The bot gets the words of her line, which a message sent again must repeat
        (`_same_message`)."""
        maker, address = self._caller(request)
        body = await _json(request)
        client_id = _client_id(body.get("id"))
        words = self._words(body.get("text"))
        return await self._deliver(maker, address, client_id, _Message(
            TEXT, words, text_paise(words), lambda mid, line: Inbound(mid, maker, InboundKind.TEXT, text=line.text)))

    async def button(self, request: Request) -> Response:
        """One of Angatlo's buttons, tapped: the bot gets its id, her chat shows its title. Her line keeps the
        button, which a tap sent again must repeat (`_same_message`)."""
        maker, address = self._caller(request)
        body = await _json(request)
        client_id = _client_id(body.get("id"))
        tapped = OutgoingButton(_plain(body.get("button"), MAX_BUTTON_ID), _plain(body.get("title"), MAX_TITLE))
        return await self._deliver(maker, address, client_id, _Message(
            TAP, tapped.title, REPLY_PAISE,
            lambda mid, line: Inbound(mid, maker, InboundKind.BUTTON, button_id=_button_of(line, tapped)),
            tapped=tapped))

    async def photo(self, request: Request) -> Response:
        """A photo she took or chose, saved again without its hidden data."""
        maker, address, client_id = await self._upload_caller(request)
        data = await self._file(request, address, self._limits.photo_bytes)
        cleaned = await asyncio.to_thread(self._setup.clean_photo, data) if photo_type(data) else None
        if cleaned is None:
            raise _Refused(415, "not_a_photo")
        return await self._deliver(maker, address, client_id, _Message(
            FILE, "", REPLY_PAISE + PHOTO_PAISE,
            lambda mid, line: Inbound(mid, maker, InboundKind.IMAGE, media_id=line.media_id),
            Media("", "image/jpeg", cleaned)))

    async def voice(self, request: Request) -> Response:
        """A voice note she recorded, kept as her phone made it."""
        maker, address, client_id = await self._upload_caller(request)
        data = await self._file(request, address, self._limits.voice_bytes)
        kind = voice_type(data)
        if not kind:
            raise _Refused(415, "not_a_voice_note")
        return await self._deliver(maker, address, client_id, _Message(
            FILE, "", REPLY_PAISE + VOICE_PAISE,
            lambda mid, line: Inbound(mid, maker, InboundKind.AUDIO, media_id=line.media_id), Media("", kind, data)))

    async def lines(self, request: Request) -> Response:
        """Her lines after line `after`, her chat's first line (a new one means it was deleted), whether she has
        agreed to start, which shows her the mic and the camera, and the step her case is on and the language she is
        answered in, for the top of her page."""
        _not_from_another_site(request, opened_by_her=False)
        self._read(request)
        maker = _maker(request)
        after = _after(request.query_params.get("after", "0"))
        chat = await self._stored(self._chat.lines, maker, after)
        agreed = await self._stored(self._setup.agreed, maker)
        step = await self._stored(self._setup.step, maker)
        language = await self._stored(self._setup.language, maker)
        return JSONResponse({"first": chat.first, "more": chat.more, "agreed": agreed, "step": step,
                             "language": language, "lines": [_shown(line) for line in chat.lines]})

    async def media(self, request: Request, media_id: str) -> Response:
        """One of her files, whole or in the byte range asked for; a 404 for any file not hers."""
        _not_from_another_site(request, opened_by_her=True)
        self._read(request)
        maker = _maker(request)
        if not MEDIA_ID.fullmatch(media_id):
            raise _Refused(404, "not_found")
        found = await self._stored(self._chat.media, maker, media_id)
        if found is None:
            raise _Refused(404, "not_found")
        return _file_response(found, request.headers.get("range", ""))

    # ---------- the steps ----------

    def _caller(self, request: Request) -> tuple[str, str]:
        """Her maker id and her network address, for a post from her own page within its address's limit."""
        _from_this_page(request)
        maker = _maker(request)
        address = _address(request, self._setup.trust_forwarded)
        if not self._messages.allow(address):
            raise _Refused(429, "limited")
        return maker, address

    def _read(self, request: Request) -> None:
        """A read of her chat or her files, within its address's limit."""
        if not self._reads.allow(_address(request, self._setup.trust_forwarded)):
            raise _Refused(429, "limited")

    async def _upload_caller(self, request: Request) -> tuple[str, str, str]:
        """As _caller, with the upload's message id, once she has agreed to start."""
        maker, address = self._caller(request)
        client_id = _client_id(request.headers.get(UPLOAD_HEADER))
        if not await self._stored(self._setup.agreed, maker):
            raise _Refused(409, "not_yet")
        return maker, address, client_id

    async def _file(self, request: Request, address: str, limit: int) -> bytes:
        """The upload's bytes, `limit` at most, within its address's bytes for the day and for the hour. A file
        refused by one takes nothing from the other."""
        try:
            data = await read_capped(request, limit, self._setup.limits.upload_seconds)
        except SlowBody:
            raise _Refused(408, "too_slow") from None
        if data is None:
            raise _Refused(413, "too_large")
        if not data:
            raise _Refused(400, "bad_request")
        today = self._uploads_today.take(address, len(data))
        if today is None:
            raise _Refused(429, "limited")
        if self._uploads.take(address, len(data)) is None:
            self._uploads_today.give_back(today)
            raise _Refused(429, "limited")
        return data

    def _words(self, value: object) -> str:
        if not isinstance(value, str) or not _clean(value) or not value.strip():
            raise _Refused(400, "bad_request")
        words = value.strip()
        if len(words) > self._limits.text_characters:
            raise _Refused(413, "too_large")
        return words

    async def _deliver(self, maker: str, address: str, client_id: str, message: _Message) -> Response:
        """Her line into her chat, then her message to the bot. It counts against its address's spend, and a
        chat's first message against its new chats, unless the bot did not take it, or had taken it before."""
        mid = message_id(maker, client_id)
        async with self._turns.of(maker):
            first = not await self._stored(self._chat.started, maker)
            spent = self._count(address, first, message.paise)
            try:
                line, again = await self._write_and_admit(maker, mid, message)
            except Exception:
                self._uncount(address, first, spent)  # not taken: it costs nothing and starts no chat
                raise
            if again:
                self._uncount(address, first, spent)  # the bot runs it once, so it counts once
        return JSONResponse({"line": line.id if line else 0})

    def _count(self, address: str, first: bool, paise: int) -> Taken:
        """The message against its address's spend, and a chat's first one against its new chats."""
        if first and not self._new_chats.allow(address):
            raise _Refused(429, "limited")
        spent = self._spend.take(address, paise)
        if spent is None:
            if first:
                self._new_chats.refund(address)
            raise _Refused(429, "limited")
        return spent

    def _uncount(self, address: str, first: bool, spent: Taken) -> None:
        self._spend.give_back(spent)
        if first:
            self._new_chats.refund(address)

    async def _write_and_admit(self, maker: str, mid: str, message: _Message) -> tuple[Line | None, bool]:
        """Her line, written (or found, when the page sent it again), and her message admitted: the line, and
        whether the bot had taken the message before. A line found that is not this message is refused (409). When
        the bot does not take it, the line comes back out, so the page can offer to send it again. One taken before
        her chat was deleted (it was her "Yes, delete") comes back out too: her chat keeps only the goodbye, and there
        is no line (None)."""
        written = await self._stored(self._chat.add_line, maker, mid, message.kind, message.text, message.upload,
                                     message.tapped)
        if not written.new and not _same_message(written.line, message):
            raise _Refused(409, "another_message")
        if message.upload is not None and written.new:
            await self._still_agreed(maker, mid)
        admission = await self._admit(message.inbound(mid, written.line))
        if admission is Admission.TAKEN:
            return written.line, False
        if written.new:
            await self._take_back(maker, mid)
        if admission is Admission.REPEAT:
            return (None if written.new else written.line), True
        if admission is Admission.BUSY:
            raise _Refused(503, "busy")
        raise _Refused(429, "limited")

    async def _still_agreed(self, maker: str, mid: str) -> None:
        """Her file is kept only if she still agrees once it is written: her consent was checked before it came in,
        and a delete that finished meanwhile would leave it behind (CodeRabbit, 5 Dec). Written first, then
        checked, so a delete at any moment either wipes it or is seen here, and it is taken back."""
        try:
            agreed = await self._stored(self._setup.agreed, maker)
        except _Refused:
            await self._take_back(maker, mid)
            raise
        if not agreed:
            await self._take_back(maker, mid)
            raise _Refused(409, "not_yet")

    async def _take_back(self, maker: str, mid: str) -> None:
        try:
            await asyncio.to_thread(self._chat.take_back, maker, mid)
        except ServiceError as error:  # her line stays; sent again, it is admitted again
            LOG.warning("web chat line not taken back", extra={"error": type(error).__name__})

    async def _stored(self, work: Callable[..., T], *args: Any) -> T:
        """Work on her chat in a thread, so a slow disk never holds up the server. A store that fails is busy."""
        try:
            return await asyncio.to_thread(work, *args)
        except UploadRefused as refused:
            if refused.why == "her_uploads":
                raise _Refused(429, "her_uploads") from None
            raise _Refused(507, "full") from None
        except ServiceError as error:
            LOG.warning("web chat store failed", extra={"error": type(error).__name__})
            raise _Refused(503, "busy") from None


@dataclass(frozen=True)
class _PageFile:
    data: bytes
    kind: str  # its content type
    etag: str  # a hash of it, so her browser can ask whether it changed


def _page_files() -> dict[str, _PageFile]:
    """Her page's files, read once, when the server starts."""
    found = {}
    for name, (path, kind) in PAGE_FILES.items():
        data = path.read_bytes()
        found[name] = _PageFile(data, kind, '"' + hashlib.sha256(data).hexdigest()[:16] + '"')
    return found


def _page_context(limits: WebLimits) -> dict[str, Any]:
    """What her page is drawn from: the languages she can pick, the page's English words, and for its script its
    words in every language it is written in and the limits it checks before sending."""
    checks = {"text": limits.text_characters, "photo": limits.photo_bytes, "voice": limits.voice_bytes,
              "record_seconds": RECORD_SECONDS}
    data = {"words": {language: dict(words) for language, words in WORDS.items()}, "order": list(ORDER),
            "limits": checks}
    return {"languages": language_rows(NAMES, FIRST_MESSAGES),
            "more_languages": language_rows(OTHER_LANGUAGES, OTHER_FIRST_MESSAGES),
            "english": WORDS["en-IN"], "limits": checks, "page_data": data}


@dataclass(frozen=True)
class _Scan:
    """The QR code that opens her page on a phone, and the name it opens."""
    code: Markup  # inline SVG (qr.qr_svg), drawn on her page as it is
    host: str


def _scan(host: str) -> _Scan | None:
    """The QR code of her page's own address, at a public name only: a phone cannot open this laptop's names.
    The host is plainly a name and one on the list, as the host checks have passed (add_web_chat)."""
    if not host or host.split(":")[0] in LOCAL_NAMES:
        return None
    return _scan_of(host)


@lru_cache(maxsize=8)  # the tunnel's one name, kept; a few others at most
def _scan_of(host: str) -> _Scan:
    return _Scan(Markup(qr_svg(_origin_of(host) + "/")), host)


class _Turns:
    """One request at a time for each maker: a lock each, dropped once no request holds or waits for it."""

    def __init__(self) -> None:
        self._held: dict[str, tuple[asyncio.Lock, int]] = {}

    @asynccontextmanager
    async def of(self, maker: str) -> AsyncIterator[None]:
        lock, users = self._held.get(maker, (asyncio.Lock(), 0))
        self._held[maker] = (lock, users + 1)
        try:
            async with lock:
                yield
        finally:
            lock, users = self._held[maker]
            if users == 1:
                del self._held[maker]
            else:
                self._held[maker] = (lock, users - 1)


class _HostList(TrustedHostMiddleware):
    """The host check, except for /health: Render's health check may call it by any Host, and a refused check would
    restart the service. /health answers {"status": "ok"} and nothing else, so any name may ask for it."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] == HEALTH_PATH:
            await self.app(scope, receive, send)
            return
        await super().__call__(scope, receive, send)


class _WellFormedHost:
    """Refuses a Host header that is not plainly a name, with or without a port, before the host check reads it.
    That check reads only what comes before the first ":" and the name's end, so "x.trycloudflare.com:@evil.example"
    passed it, and her page then drew a QR code of an address elsewhere (security review, 4 Dec)."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (scope["type"] == "http" and scope["path"] != HEALTH_PATH
                and not _well_formed(Headers(scope=scope).get("host", ""))):
            await PlainTextResponse("Invalid host header", status_code=400)(scope, receive, send)
            return
        await self._app(scope, receive, send)


def _well_formed(host: str) -> bool:
    return len(host) <= MAX_HOST and HOST_FORM.fullmatch(host) is not None


class _SafetyHeaders:
    """The safety headers on every answer, and no-store on her page and her chat."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        private = scope["path"] == "/" or scope["path"].startswith("/chat/")

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                headers = MutableHeaders(scope=message)
                for name, value in SAFETY_HEADERS.items():
                    headers[name] = value
                if private:
                    headers["cache-control"] = "no-store"
            await send(message)

        await self._app(scope, receive, with_headers)


# ---------- reading a request ----------

def _from_this_page(request: Request) -> None:
    """A post from her own page. Sec-Fetch-Site, which only a browser sets, must say same-origin when it is
    sent; the Origin must be this site, or "null" when the browser hides it from a same-origin request."""
    expected = _origin_of(request.headers.get("host", ""))
    origin = request.headers.get("origin")
    site = request.headers.get("sec-fetch-site")
    if site is None:  # an older browser
        allowed = origin == expected
    else:
        allowed = site == "same-origin" and origin in (None, "null", expected)
    if not allowed:
        raise _Refused(403, "not_this_site")


def _not_from_another_site(request: Request, opened_by_her: bool) -> None:
    """A read of her chat or her files, refused when the browser says another site asked for it. A file may
    also be opened by her own hand (Sec-Fetch-Site none), as from its link copied into a new tab."""
    site = request.headers.get("sec-fetch-site")
    if site is not None and site != "same-origin" and not (opened_by_her and site == "none"):
        raise _Refused(403, "not_this_site")


def _origin_of(host: str) -> str:
    """This site's origin, from the Host header: plain http on this laptop, https through the tunnel."""
    scheme = "http" if host.split(":")[0] in LOCAL_NAMES else "https"
    return f"{scheme}://{host}"


def _maker(request: Request) -> str:
    secret = request.cookies.get(COOKIE, "")
    if not SECRET.fullmatch(secret):
        raise _Refused(401, "no_cookie")
    return maker_for(secret)


def _address(request: Request, trust_forwarded: bool = False) -> str:
    """Her network address, for the limits: the tunnel's CF-Connecting-IP (Cloudflare sets it, and only this
    laptop reaches the server otherwise), else the connection's own. Behind Render (`trust_forwarded`) a visitor
    could write that header herself, so it is ignored: her address is read from the proxies' X-Forwarded-For."""
    peer = request.client.host if request.client else "unknown"
    if trust_forwarded:
        given = forwarded_client(",".join(request.headers.getlist("x-forwarded-for")), peer)
    else:
        given = request.headers.get("cf-connecting-ip", "")
    try:
        address = ipaddress.ip_address(given)
    except ValueError:
        return peer
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:  # an IPv4 address written the IPv6 way: itself, not a shared /64
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network(f"{address}/{IPV6_BLOCK}", strict=False))
    return str(address)


async def _json(request: Request) -> dict[str, Any]:
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise _Refused(415, "not_json")
    try:
        body = await read_capped(request, MAX_JSON_BYTES, JSON_SECONDS)
    except SlowBody:
        raise _Refused(408, "too_slow") from None
    if body is None:
        raise _Refused(413, "too_large")
    try:
        parsed = json.loads(body)
    except (ValueError, RecursionError):
        raise _Refused(400, "bad_request") from None
    if not isinstance(parsed, dict):
        raise _Refused(400, "bad_request")
    return parsed


def _client_id(value: object) -> str:
    if not isinstance(value, str) or not CLIENT_ID.fullmatch(value):
        raise _Refused(400, "bad_request")
    return value


def _plain(value: object, longest: int) -> str:
    """A button's id or its title: some plain text, `longest` characters at most."""
    if not isinstance(value, str) or not value.strip() or len(value) > longest or not _clean(value):
        raise _Refused(400, "bad_request")
    return value


def _clean(text: str) -> bool:
    """No NUL, and whole letters only: a lone surrogate (half a letter) can be neither stored nor translated."""
    if "\x00" in text:
        return False
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _etags(header: str) -> set[str]:
    """The tags in an If-None-Match header; a weak one matches as a strong one would, as for any GET."""
    return {tag.strip().removeprefix("W/") for tag in header.split(",")}


def _after(value: str) -> int:
    if not (value.isascii() and value.isdigit()) or len(value) > 18:
        raise _Refused(400, "bad_request")
    return int(value)


# ---------- answering ----------

def _shown(line: Line) -> dict[str, Any]:
    """A line as her page reads it. Only Angatlo's choices are buttons there. Her tap's line has the id of the one she
    tapped, so that her page ticks it: as a button she could tap it again."""
    choices = line.buttons if line.kind == BUTTONS else ()
    tapped = line.buttons[0].id if line.kind == TAP and line.buttons else ""
    return {"id": line.id, "side": line.side, "kind": line.kind, "text": line.text, "tapped": tapped,
            "buttons": [{"id": button.id, "title": button.title} for button in choices],
            "file": f"/chat/media/{line.media_id}" if line.media_id else "", "type": line.mime_type,
            "at": line.written_at}


def _same_message(line: Line, message: _Message) -> bool:
    """Whether her line, found under this request's id, is the message it sends: the same words, the same button, or
    for a file the same kind of file. Her page sends a message again only as it first was, so any other is a page
    changed by hand: her chat would show one message, the bot be given another, and the cost counted against her
    address be for a third (CodeRabbit's re-checks of a522eed and a7b35b1). A tap line from before taps kept their
    button has only its title to compare."""
    if line.kind != message.kind:
        return False
    if message.upload is not None:
        return line.mime_type.partition("/")[0] == message.upload.mime_type.partition("/")[0]
    kept = line.buttons[0] if line.buttons else message.tapped
    return line.text == message.text and kept == message.tapped


def _button_of(line: Line, sent: OutgoingButton) -> str:
    """The id of the button her tap's line keeps. A line written before taps kept theirs has none, so the one sent:
    only a page changed by hand would send another button under its id, and only for a line from before this version."""
    return line.buttons[0].id if line.buttons else sent.id


def _file_response(media: Media, wanted: str) -> Response:
    """Her file whole, or the one byte range asked for: iPhones play audio only from servers that answer these."""
    size = len(media.data)
    headers = {"accept-ranges": "bytes", "content-disposition": _disposition(media.mime_type)}
    span = _span(wanted, size)
    if span is None:
        return Response(media.data, media_type=media.mime_type, headers=headers)
    start, end = span
    if start > end:  # none of the file is in the range asked for
        return Response(status_code=416, headers=headers | {"content-range": f"bytes */{size}"})
    return Response(media.data[start:end + 1], status_code=206, media_type=media.mime_type,
                    headers=headers | {"content-range": f"bytes {start}-{end}/{size}"})


def _span(wanted: str, size: int) -> tuple[int, int] | None:
    """The first and last byte of the one range asked for (first past last when none of the file is in it),
    or None to send the whole file: no range, or one this does not take, such as several at once."""
    asked = _RANGE.fullmatch(wanted.strip())
    if asked is None:
        return None
    first, last = asked.groups()
    if first:
        start = int(first)
        if last and int(last) < start:
            return None  # not a valid range, so the header is ignored
        return start, min(int(last), size - 1) if last else size - 1
    if last:  # the last N bytes; N of 0 is none of the file
        return max(size - int(last), 0), size - 1
    return None


def _disposition(mime_type: str) -> str:
    """Her print sheet downloads as a file; her photos, her label and the voice notes open in her page."""
    return 'attachment; filename="angatlo-label.pdf"' if mime_type == "application/pdf" else "inline"

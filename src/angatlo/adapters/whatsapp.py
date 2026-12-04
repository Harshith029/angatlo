"""WhatsApp Cloud API: the webhook (Meta's verify handshake, the signature check, parsing) and the
Messenger port.

Shapes follow Meta's Cloud API reference (Graph v26.0):
- the webhook carries entry[].changes[].value.messages[]; statuses[] are delivery receipts, read only for
  a reply that failed, and only for Meta's reason (failed_deliveries);
- a maker is `from` (her wa_id, all digits), or `from_user_id` when she uses a WhatsApp username and
  shares no number (a business-scoped user id like "IN.1349..."); replies go to `to` or `recipient`;
- sends go to POST /{phone-number-id}/messages; media is uploaded to POST /{phone-number-id}/media
  and then sent by its id;
- a file she sent takes two calls: GET /{media-id} for a short-lived URL, then GET on that URL with
  the same token;
- reply buttons: at most 3, titles of at most 20 characters, ids of at most 256;
- some outages and throttles come back as HTTP 400 with a known error code, and those are retried.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx

from angatlo.adapters.http import Sleep, base_type, call, json_body, one_line
from angatlo.runtime.ports import WEB_MAKER, Inbound, InboundKind, Media, OutgoingButton, PermanentError

SERVICE = "WhatsApp"
GRAPH = "https://graph.facebook.com"
TIMEOUT = httpx.Timeout(10.0, connect=5.0)  # Meta answers a send in well under a second
DOWNLOAD_TIMEOUT = httpx.Timeout(30.0, connect=5.0)
# Meta's codes for outages and throttling: 1 and 2 (unknown or overloaded API), 4 (app call limit),
# 80007 (account rate limit), 130429 (throughput limit), 131000 (something went wrong), 131016
# (service unavailable), 131056 (too many messages to one person), 133004 (server unavailable).
TRANSIENT_CODES = frozenset({"1", "2", "4", "80007", "130429", "131000", "131016", "131056", "133004"})
MAX_TEXT = 4096
MAX_BUTTONS = 3
MAX_BUTTON_BODY = 1024
MAX_BUTTON_TITLE = 20
MAX_BUTTON_ID = 256
MAX_DOWNLOAD_BYTES = 16 * 1024 * 1024  # WhatsApp's own limit for audio; photos are smaller
MEDIA_HOSTS = (".fbsbx.com", ".whatsapp.net")  # where Meta serves media; downloads carry our token
_MEDIA_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
IGNORED_TYPES = frozenset({"reaction", "system"})  # not something she said to us
MAX_REASON = 300  # Meta's reason for a failed delivery, as much of it as a log line needs
# What we can send, by MIME type: the WhatsApp message type and the file name it travels under.
SENDABLE = {
    "audio/ogg": ("audio", "voice.ogg"),
    "audio/mpeg": ("audio", "reply.mp3"),
    "image/png": ("image", "label.png"),
    "image/jpeg": ("image", "photo.jpg"),
    "application/pdf": ("document", "label.pdf"),
}


@dataclass(frozen=True)
class WhatsAppConfig:
    phone_number_id: str
    access_token: str = field(repr=False)
    graph_version: str = "v26.0"


def verify_subscription(params: Mapping[str, str], verify_token: str) -> str | None:
    """Meta's GET handshake: the challenge to echo back, or None when the token does not match."""
    if not verify_token or params.get("hub.mode") != "subscribe":
        return None
    offered = params.get("hub.verify_token", "")
    if not hmac.compare_digest(offered.encode(), verify_token.encode()):
        return None
    return params.get("hub.challenge") or None


def valid_signature(body: bytes, header: str | None, app_secret: str) -> bool:
    """True when X-Hub-Signature-256 is the HMAC-SHA256 of the raw body under the App Secret."""
    if not app_secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(header.removeprefix("sha256=").encode(), expected.encode())


@dataclass(frozen=True)
class DeliveryFailure:
    """A reply Meta took but could not deliver: Meta's error code and its words for why. Her number and the
    message stay out, so it can be logged."""
    code: int
    title: str
    details: str = ""


def parse_webhook(payload: object, phone_number_id: str = "") -> tuple[Inbound, ...]:
    """The makers' messages in one webhook call; delivery receipts and other events give none. Given
    our phone number ID, messages sent to any other number of the same business account are left out."""
    found = (_inbound(message) for value in _values(payload, phone_number_id)
             for message in _objects(value.get("messages")))
    return tuple(inbound for inbound in found if inbound is not None)


def failed_deliveries(payload: object, phone_number_id: str = "") -> tuple[DeliveryFailure, ...]:
    """Replies Meta could not deliver, from the delivery receipts in one webhook call. A failed send is
    otherwise silent: Meta took it, and it never reaches her."""
    failed = (receipt for value in _values(payload, phone_number_id) for receipt in _objects(value.get("statuses"))
              if receipt.get("status") == "failed")
    return tuple(_failure(error) for receipt in failed for error in _objects(receipt.get("errors")) or [{}])


def _values(payload: object, phone_number_id: str) -> list[dict[str, Any]]:
    """The `value` of each messages change in one webhook call, for our number alone when it is given."""
    if not isinstance(payload, dict) or payload.get("object") != "whatsapp_business_account":
        return []
    changes = (change for entry in _objects(payload.get("entry")) for change in _objects(entry.get("changes"))
               if change.get("field") == "messages")
    values = (_part(change, "value") for change in changes)
    return [value for value in values
            if not phone_number_id or _text(_part(value, "metadata").get("phone_number_id")) == phone_number_id]


def _failure(error: dict[str, Any]) -> DeliveryFailure:
    code = error.get("code")
    return DeliveryFailure(code if isinstance(code, int) and not isinstance(code, bool) else 0,
                           one_line(error.get("title"), MAX_REASON),
                           one_line(_part(error, "error_data").get("details"), MAX_REASON))


def _inbound(message: dict[str, Any]) -> Inbound | None:
    message_id = _text(message.get("id"))
    maker_id = _text(message.get("from")) or _text(message.get("from_user_id"))
    kind = _text(message.get("type"))
    if not message_id or not maker_id or kind in IGNORED_TYPES:
        return None
    if kind == "text":
        return Inbound(message_id, maker_id, InboundKind.TEXT, text=_text(_part(message, "text").get("body")))
    media = _media_part(message, kind)
    if media is not None:
        media_kind, media_id = media
        return Inbound(message_id, maker_id, media_kind, media_id=media_id)
    if kind == "interactive":
        interactive = _part(message, "interactive")
        reply = _part(interactive, "button_reply") or _part(interactive, "list_reply")
        return Inbound(message_id, maker_id, InboundKind.BUTTON, button_id=_text(reply.get("id")))
    if kind == "button":  # a quick-reply button on a template message
        payload = _text(_part(message, "button").get("payload"))
        return Inbound(message_id, maker_id, InboundKind.BUTTON, button_id=payload)
    # A sticker, a video or a location, or a button or text that came without its content: the
    # agent cannot use it, so it asks her again (an unknown button repeats the current step).
    return Inbound(message_id, maker_id, InboundKind.TEXT)


def _media_part(message: dict[str, Any], kind: str) -> tuple[InboundKind, str] | None:
    """Voice notes and photos; a photo sent as a document (to keep its full quality) counts as a photo."""
    part = _part(message, kind)
    media_id = _text(part.get("id"))
    if not media_id:
        return None
    if kind == "audio":
        return InboundKind.AUDIO, media_id
    if kind == "image" or (kind == "document" and _text(part.get("mime_type")).startswith("image/")):
        return InboundKind.IMAGE, media_id
    return None


class WhatsAppClient:
    """The Messenger port. Each call has a timeout and retries temporary failures (adapters.http).

    The Cloud API has no idempotency key, so a send that timed out after delivery can, rarely,
    reach her twice. One repeated message is better than one lost. The client is safe to share
    between threads.
    """

    def __init__(self, config: WhatsAppConfig, http: httpx.Client | None = None, sleep: Sleep = time.sleep) -> None:
        self._config = config
        self._owns_http = http is None
        self._http = http or httpx.Client()
        self._sleep = sleep
        self._api = f"{GRAPH}/{config.graph_version}"
        self._auth = {"Authorization": f"Bearer {config.access_token}"}

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def reaches(self, maker_id: str) -> bool:
        """Every maker who wrote on WhatsApp, by her number or her username's id; never a web chat maker."""
        return bool(maker_id.strip()) and not maker_id.startswith(WEB_MAKER)

    def send_text(self, to: str, text: str) -> str:
        address = _recipient(to)
        if not text or len(text) > MAX_TEXT:
            raise PermanentError(f"{SERVICE}: a text must be 1 to {MAX_TEXT} characters")
        return self._send(address, "text", {"body": text})

    def send_buttons(self, to: str, body: str, buttons: Sequence[OutgoingButton]) -> str:
        address = _recipient(to)
        _check_buttons(body, buttons)
        replies = [{"type": "reply", "reply": {"id": b.id, "title": b.title}} for b in buttons]
        return self._send(address, "interactive",
                          {"type": "button", "body": {"text": body}, "action": {"buttons": replies}})

    def send_media(self, to: str, media: Media, caption: str = "") -> str:
        """Bytes are uploaded first; a media id without bytes is sent as it is."""
        address = _recipient(to)
        mime = base_type(media.mime_type)
        if mime not in SENDABLE:
            raise PermanentError(f"{SERVICE}: cannot send {mime or 'a file with no type'}")
        kind, filename = SENDABLE[mime]
        media_id = self._upload(media.data, mime, filename) if media.data else media.media_id
        if not media_id:
            raise PermanentError(f"{SERVICE}: nothing to send, no bytes and no media id")
        content: dict[str, object] = {"id": media_id}
        if mime == "audio/ogg":
            content["voice"] = True  # a voice note with a play button, not an audio file
        if kind == "document":
            content["filename"] = filename
        if caption and kind in ("image", "document"):
            content["caption"] = caption
        return self._send(address, kind, content)

    def fetch_media(self, media_id: str) -> Media:
        if not _MEDIA_ID.fullmatch(media_id):
            raise PermanentError(f"{SERVICE}: not a media id")
        about = json_body(self._call("GET", f"{self._api}/{media_id}"), SERVICE)
        size = about.get("file_size")
        if isinstance(size, int) and size > MAX_DOWNLOAD_BYTES:
            raise PermanentError(f"{SERVICE}: the file is too large ({size} bytes)")
        url = _text(about.get("url"))
        if not _is_meta_url(url):
            raise PermanentError(f"{SERVICE}: the media URL is not on a Meta media host")
        download = self._call("GET", url, timeout=DOWNLOAD_TIMEOUT, max_bytes=MAX_DOWNLOAD_BYTES)
        return Media(media_id, _text(about.get("mime_type")) or "application/octet-stream", download.content)

    def _send(self, address: Mapping[str, str], kind: str, content: Mapping[str, object]) -> str:
        message = {"messaging_product": "whatsapp", "recipient_type": "individual", **address, "type": kind,
                   kind: content}
        reply = json_body(self._call("POST", f"{self._api}/{self._config.phone_number_id}/messages", json=message),
                          SERVICE)
        sent = _objects(reply.get("messages"))
        return _text(sent[0].get("id")) if sent else ""

    def _upload(self, data: bytes, mime: str, filename: str) -> str:
        reply = json_body(self._call("POST", f"{self._api}/{self._config.phone_number_id}/media",
                                     data={"messaging_product": "whatsapp", "type": mime},
                                     files={"file": (filename, data, mime)}), SERVICE)
        media_id = _text(reply.get("id"))
        if not media_id:
            raise PermanentError(f"{SERVICE}: the upload returned no media id")
        return media_id

    def _call(self, method: str, url: str, **request: Any) -> httpx.Response:
        options = {"timeout": TIMEOUT, "headers": self._auth} | request
        return call(self._http, method, url, service=SERVICE, sleep=self._sleep, transient_codes=TRANSIENT_CODES,
                    **options)


def _recipient(to: str) -> dict[str, str]:
    """A phone number goes in `to`; a username's business-scoped id (like "IN.1349...") in `recipient`."""
    address = to.strip()
    number = address.removeprefix("+")
    if number.isascii() and number.isdigit():
        return {"to": number}
    if not number:
        raise PermanentError(f"{SERVICE}: a message needs a recipient")
    return {"recipient": address}


def _check_buttons(body: str, buttons: Sequence[OutgoingButton]) -> None:
    """WhatsApp's limits for reply buttons, checked before any call so a bad message never leaves."""
    if not 1 <= len(buttons) <= MAX_BUTTONS:
        raise PermanentError(f"{SERVICE}: a message takes 1 to {MAX_BUTTONS} reply buttons")
    if not body or len(body) > MAX_BUTTON_BODY:
        raise PermanentError(f"{SERVICE}: a button message must be 1 to {MAX_BUTTON_BODY} characters")
    for button in buttons:
        if not 1 <= len(button.title) <= MAX_BUTTON_TITLE or not 1 <= len(button.id) <= MAX_BUTTON_ID:
            raise PermanentError(f"{SERVICE}: a button title takes 1 to {MAX_BUTTON_TITLE} characters, "
                                 f"its id 1 to {MAX_BUTTON_ID}")


def _is_meta_url(url: str) -> bool:
    """Downloads carry our access token, so they go only to Meta's media hosts, over HTTPS."""
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL:
        return False
    return parsed.scheme == "https" and parsed.host.endswith(MEDIA_HOSTS)


def _objects(value: object) -> list[dict[str, Any]]:
    """The JSON objects in a JSON list; anything else counts as empty."""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _part(message: Mapping[str, Any], key: str) -> dict[str, Any]:
    value = message.get(key)
    return value if isinstance(value, dict) else {}


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""

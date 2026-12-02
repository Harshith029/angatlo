"""Angatlo's business profile and chat start-up on WhatsApp, through Meta's Cloud API.

Shapes follow Meta's references (Graph v26.0):
- GET and POST /{phone-number-id}/whatsapp_business_profile: the About text, the description, the category
  ("vertical") and the profile picture, which is set by a handle from Meta's Resumable Upload API;
- the upload: the id of the app the token belongs to, from GET /app; then POST /{app-id}/uploads for a
  session, then POST /upload:{session} with the bytes, the token sent as "OAuth" and file_offset 0, which
  gives the handle;
- GET /{phone-number-id}?fields=conversational_automation and POST /{phone-number-id}/conversational_automation:
  the suggested first messages ("prompts") and the commands she sees when she types "/". Meta removed
  welcome messages from it in March 2026.
The token is never logged or printed.
"""
from __future__ import annotations

import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import httpx

from angatlo.adapters.http import Sleep, call, json_body
from angatlo.adapters.whatsapp import GRAPH, TIMEOUT, TRANSIENT_CODES, WhatsAppConfig
from angatlo.runtime.ports import PermanentError

SERVICE = "WhatsApp profile"
PROFILE_FIELDS = "about,description,vertical,profile_picture_url"
NUMBER_FIELDS = "display_phone_number,verified_name,name_status"
UPLOAD_TIMEOUT = httpx.Timeout(60.0, connect=5.0)
_APP_ID = re.compile(r"\d{1,32}")
_UPLOAD_SESSION = re.compile(r"upload:[A-Za-z0-9_\-=:?&.%+]{1,1024}")  # Meta's id can carry its own ?sig=


@dataclass(frozen=True)
class Command:
    name: str  # typed after "/"
    description: str  # the hint WhatsApp shows beside it


@dataclass(frozen=True)
class Profile:
    about: str
    description: str
    vertical: str
    prompts: tuple[str, ...]
    commands: tuple[Command, ...]
    picture_url: str = ""  # Meta's link to the picture it holds; empty in what we set


@dataclass(frozen=True)
class Number:
    display_number: str
    verified_name: str  # the display name WhatsApp shows, once Meta has approved it
    name_status: str


class ProfileClient:
    """Reads and sets the profile of the number WhatsAppConfig names. Each call retries temporary failures."""

    def __init__(self, config: WhatsAppConfig, http: httpx.Client | None = None, sleep: Sleep = time.sleep) -> None:
        self._config = config
        self._owns_http = http is None
        self._http = http or httpx.Client()
        self._sleep = sleep
        self._api = f"{GRAPH}/{config.graph_version}"
        self._number = f"{self._api}/{config.phone_number_id}"

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def number(self) -> Number:
        reply = self._json("GET", self._number, params={"fields": NUMBER_FIELDS})
        return Number(_text(reply.get("display_phone_number")), _text(reply.get("verified_name")),
                      _text(reply.get("name_status")))

    def read(self) -> Profile:
        rows = self._json("GET", f"{self._number}/whatsapp_business_profile", params={"fields": PROFILE_FIELDS})
        profile = next(iter(_objects(rows.get("data"))), {})
        automation = _part(self._json("GET", self._number, params={"fields": "conversational_automation"}),
                           "conversational_automation")
        commands = tuple(Command(_text(c.get("command_name")), _text(c.get("command_description")))
                         for c in _objects(automation.get("commands")))
        listed = automation.get("prompts")
        prompts = tuple(p for p in listed if isinstance(p, str)) if isinstance(listed, list) else ()
        return Profile(_text(profile.get("about")), _text(profile.get("description")), _text(profile.get("vertical")),
                       prompts, commands, _text(profile.get("profile_picture_url")))

    def upload_picture(self, data: bytes, mime_type: str, file_name: str) -> str:
        """The handle Meta gives for the picture, to set it with set_profile."""
        # The token travels only in the Authorization header, never in a URL a log could keep.
        app_id = _text(self._json("GET", f"{self._api}/app", params={"fields": "id"}).get("id"))
        if not _APP_ID.fullmatch(app_id):
            raise PermanentError(f"{SERVICE}: Meta did not say which app the token belongs to")
        session = _text(self._json("POST", f"{self._api}/{app_id}/uploads", params={
            "file_name": file_name, "file_length": str(len(data)), "file_type": mime_type}).get("id"))
        if not _UPLOAD_SESSION.fullmatch(session):
            raise PermanentError(f"{SERVICE}: the upload session id was not in the form Meta documents")
        uploaded = self._json("POST", f"{self._api}/{session}", content=data, timeout=UPLOAD_TIMEOUT,
                              headers={"Authorization": f"OAuth {self._config.access_token}", "file_offset": "0"})
        handle = _text(uploaded.get("h"))
        if not handle:
            raise PermanentError(f"{SERVICE}: the upload gave no file handle")
        return handle

    def set_profile(self, profile: Profile, picture_handle: str = "") -> None:
        body: dict[str, Any] = {"messaging_product": "whatsapp", "about": profile.about,
                                "description": profile.description, "vertical": profile.vertical}
        if picture_handle:
            body["profile_picture_handle"] = picture_handle
        self._succeed(f"{self._number}/whatsapp_business_profile", body)

    def set_automation(self, prompts: Sequence[str], commands: Sequence[Command]) -> None:
        self._succeed(f"{self._number}/conversational_automation", {
            "prompts": list(prompts),
            "commands": [{"command_name": c.name, "command_description": c.description} for c in commands]})

    def _succeed(self, url: str, body: dict[str, Any]) -> None:
        if self._json("POST", url, json=body).get("success") is not True:
            raise PermanentError(f"{SERVICE}: Meta did not confirm the change")

    def _json(self, method: str, url: str, **request: Any) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._config.access_token}"} | request.pop("headers", {})
        options = {"timeout": TIMEOUT, "headers": headers} | request
        return json_body(call(self._http, method, url, service=SERVICE, sleep=self._sleep,
                              transient_codes=TRANSIENT_CODES, **options), SERVICE)


def _objects(value: object) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _part(value: dict[str, Any], key: str) -> dict[str, Any]:
    found = value.get(key)
    return found if isinstance(found, dict) else {}


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""

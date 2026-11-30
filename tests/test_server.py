"""The webhook server: Meta's handshake, signature checks, intake limits and handing messages to the
runtime; and the settings it starts from."""
import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from test_whatsapp import MAKER, TEXT, signed, webhook

from angatlo.adapters.whatsapp import WhatsAppConfig
from angatlo.intake import RateLimit
from angatlo.runtime.fakes import FakeWorld
from angatlo.server import create_app
from angatlo.settings import ConfigError, Settings

NOW = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
SETTINGS = Settings(whatsapp_token="t", phone_number_id="1234567890", app_secret="app-secret",
                    verify_token="verify-me", sarvam_api_key="k")
FULL_ENV = {"WHATSAPP_TOKEN": "t", "WHATSAPP_PHONE_NUMBER_ID": "1234567890", "WHATSAPP_APP_SECRET": "app-secret",
            "WHATSAPP_VERIFY_TOKEN": "verify-me", "SARVAM_API_KEY": "k"}
WELL_FORMED_BUT_WRONG = "sha256=" + "0" * 64


class RunNow:
    """Runs each message at once, so tests see its effects."""

    def submit(self, key, task):
        task()
        return True


class Full:
    """A worker with no room left."""

    def submit(self, key, task):
        return False


class Broken:
    def handle(self, inbound):
        raise RuntimeError("boom")


def server(limiter=None) -> tuple[TestClient, FakeWorld]:
    world = FakeWorld(clock=lambda: NOW)
    return TestClient(create_app(SETTINGS, world.runtime, worker=RunNow(), limiter=limiter)), world


def post(client: TestClient, body: bytes, signature: str | None):
    headers = {"Content-Type": "application/json"} | ({"X-Hub-Signature-256": signature} if signature else {})
    return client.post("/webhook", content=body, headers=headers)


def events(world: FakeWorld) -> list[str]:
    return [name for _, kind, name in world.audit.rows if kind == "event"]


def test_meta_can_verify_the_webhook():
    client, _ = server()
    reply = client.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "verify-me",
                                           "hub.challenge": "42"})
    assert reply.status_code == 200 and reply.text == "42"


def test_a_wrong_verify_token_is_forbidden():
    client, _ = server()
    reply = client.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "nope", "hub.challenge": "42"})
    assert reply.status_code == 403


@pytest.mark.parametrize("signature", [None, "sha256=abc", "sha1=" + "0" * 40, WELL_FORMED_BUT_WRONG])
def test_unsigned_or_wrongly_signed_messages_are_refused_and_never_handled(signature):
    client, world = server()
    assert post(client, json.dumps(webhook(TEXT)).encode(), signature).status_code == 401
    assert world.store.load(MAKER) is None


def test_a_signed_message_reaches_the_runtime():
    client, world = server()
    body = json.dumps(webhook(TEXT)).encode()
    assert post(client, body, signed(body)).status_code == 200
    assert world.audit.said(world.case(MAKER).case_id) == ["welcome_consent"]


@pytest.mark.parametrize("body", [b"{not json", b"[" * 100_000, b"\xff\xfe"],
                         ids=["not-json", "nested-100k-deep", "not-utf8"])  # short ids: Windows caps env vars
def test_a_signed_body_that_is_not_json_is_a_bad_request_not_a_crash(body):
    client, _ = server()
    assert post(client, body, signed(body)).status_code == 400


def test_health():
    client, _ = server()
    assert client.get("/health").json() == {"status": "ok"}


def test_api_docs_are_not_exposed_through_the_tunnel():
    client, _ = server()
    assert client.get("/docs").status_code == 404 and client.get("/openapi.json").status_code == 404


def test_a_body_over_a_megabyte_is_refused_before_it_is_checked():
    client, world = server()
    body = b"x" * 1_000_001
    assert post(client, body, signed(body)).status_code == 413
    assert world.store.load(MAKER) is None


def test_a_streamed_body_with_no_length_is_cut_off_at_the_limit():
    client, _ = server()
    chunks = iter([b"x" * 600_000, b"x" * 600_000])
    reply = client.post("/webhook", content=chunks, headers={"X-Hub-Signature-256": WELL_FORMED_BUT_WRONG})
    assert reply.status_code == 413


def test_delivery_receipts_are_acknowledged_and_ignored():
    client, world = server()
    payload = webhook()
    payload["entry"][0]["changes"][0]["value"] = {"statuses": [{"id": "wamid.OUT", "status": "read"}]}
    body = json.dumps(payload).encode()
    assert post(client, body, signed(body)).status_code == 200
    assert world.store.load(MAKER) is None


def test_messages_past_a_makers_rate_limit_are_dropped():
    client, world = server(limiter=RateLimit(limit=1))
    body = json.dumps(webhook(TEXT, TEXT | {"id": "wamid.T2"})).encode()
    assert post(client, body, signed(body)).status_code == 200
    assert events(world) == ["TextIn"]  # the second "hi" never reached the runtime


def test_when_too_much_is_waiting_meta_is_asked_to_deliver_again():
    client = TestClient(create_app(SETTINGS, Broken(), worker=Full()))
    body = json.dumps(webhook(TEXT)).encode()
    assert post(client, body, signed(body)).status_code == 503


def test_a_message_that_fails_in_the_background_is_logged_and_meta_still_gets_200(caplog):
    client = TestClient(create_app(SETTINGS, Broken(), worker=RunNow()))
    body = json.dumps(webhook(TEXT)).encode()
    assert post(client, body, signed(body)).status_code == 200
    assert "background message failed" in caplog.text


def test_the_real_worker_handles_the_message_before_the_server_stops():
    world = FakeWorld(clock=lambda: NOW)
    body = json.dumps(webhook(TEXT)).encode()
    with TestClient(create_app(SETTINGS, world.runtime)) as client:
        assert post(client, body, signed(body)).status_code == 200
    assert world.audit.said(world.case(MAKER).case_id) == ["welcome_consent"]


def test_settings_name_every_missing_variable():
    with pytest.raises(ConfigError) as caught:
        Settings.from_env({"WHATSAPP_TOKEN": "t"})
    assert "WHATSAPP_APP_SECRET" in str(caught.value) and "SARVAM_API_KEY" in str(caught.value)


def test_settings_from_the_environment_never_print_secrets():
    settings = Settings.from_env(FULL_ENV)
    assert settings.graph_version == "v26.0"
    assert "app-secret" not in repr(settings) and "verify-me" not in repr(settings)


def test_settings_build_the_adapter_configs_and_take_optional_overrides():
    settings = Settings.from_env(FULL_ENV | {"WHATSAPP_GRAPH_VERSION": "v27.0", "SARVAM_SPEAKER": " ritu "})
    assert settings.whatsapp() == WhatsAppConfig("1234567890", "t", "v27.0")
    assert settings.sarvam().speaker == "ritu" and settings.sarvam().api_key == "k"
    assert "test-token" not in repr(settings.whatsapp()) and "'k'" not in repr(settings.sarvam())


@pytest.mark.parametrize("variable, value", [
    ("WHATSAPP_TOKEN", "tokén"), ("WHATSAPP_TOKEN", "two words"), ("SARVAM_API_KEY", "key”"),
    ("WHATSAPP_PHONE_NUMBER_ID", "12ab"), ("WHATSAPP_GRAPH_VERSION", "26"), ("SARVAM_SPEAKER", "Priya!"),
])
def test_settings_in_the_wrong_form_are_named_without_their_values(variable, value):
    with pytest.raises(ConfigError) as caught:
        Settings.from_env(FULL_ENV | {variable: value})
    assert variable in str(caught.value) and value not in str(caught.value)

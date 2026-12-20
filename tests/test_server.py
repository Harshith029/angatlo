"""The webhook server: Meta's handshake, signature checks, intake limits and handing messages to the
runtime; and the settings it starts from. The webhook exists in WhatsApp mode only."""
import asyncio
import hashlib
import hmac
import json
import logging
import threading
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from test_whatsapp import MAKER, TEXT, receipt, signed, webhook

from angatlo.adapters.whatsapp import WhatsAppConfig
from angatlo.intake import RateLimit, SlowBody
from angatlo.runtime.fakes import FakeWorld
from angatlo.runtime.ports import WEB_MAKER, Inbound, InboundKind, PermanentError, TemporaryError
from angatlo.server import create_app
from angatlo.settings import ConfigError, Settings

NOW = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
SETTINGS = Settings(channel="whatsapp", whatsapp_token="t", phone_number_id="1234567890", app_secret="app-secret",
                    verify_token="verify-me", sarvam_api_key="k")
FULL_ENV = {"ANGATLO_CHANNEL": "whatsapp", "WHATSAPP_TOKEN": "t", "WHATSAPP_PHONE_NUMBER_ID": "1234567890",
            "WHATSAPP_APP_SECRET": "app-secret", "WHATSAPP_VERIFY_TOKEN": "verify-me", "SARVAM_API_KEY": "k"}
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


class Flaky:
    """A runtime that fails `failures` times with `error`, then works; it notes the messages given up."""

    def __init__(self, failures: int, error: Exception | None = None) -> None:
        self.failures, self.error = failures, error or TemporaryError("Sarvam: HTTP 503")
        self.calls, self.given_up = 0, []

    def handle(self, inbound):
        self.calls += 1
        if self.calls <= self.failures:
            raise self.error

    def give_up(self, inbound):
        self.given_up.append(inbound.message_id)


class Broken(Flaky):
    def __init__(self) -> None:
        super().__init__(failures=10**6, error=RuntimeError("boom"))


class FullOnce:
    """Has no room for the second message it is given, then room for everything."""

    def __init__(self) -> None:
        self.offered = 0

    def submit(self, key, task):
        self.offered += 1
        if self.offered == 2:
            return False
        task()
        return True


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
    assert world.audit.said(world.case(MAKER).case_id) == ["guide", "welcome_consent"]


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


def test_a_body_too_slow_to_arrive_is_refused_unread(monkeypatch):
    async def too_slow(request, limit, seconds):
        raise SlowBody(f"over {seconds} s")

    monkeypatch.setattr("angatlo.server.read_capped", too_slow)
    client, world = server()
    body = json.dumps(webhook(TEXT)).encode()
    assert post(client, body, signed(body)).status_code == 408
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


def test_a_reply_meta_could_not_deliver_is_logged_with_its_reason_but_not_her_number(caplog):
    client, world = server()
    body = json.dumps(receipt({"code": 131026, "title": "Message undeliverable"})).encode()
    with caplog.at_level(logging.WARNING):
        assert post(client, body, signed(body)).status_code == 200
    record = next(r for r in caplog.records if r.getMessage() == "WhatsApp could not deliver a reply")
    assert (record.code, record.title) == (131026, "Message undeliverable")
    assert MAKER not in caplog.text and events(world) == []


def test_a_message_that_fails_in_the_background_is_logged_and_meta_still_gets_200(caplog):
    runtime = Broken()
    client = TestClient(create_app(SETTINGS, runtime, worker=RunNow(), sleep=lambda _: None))
    body = json.dumps(webhook(TEXT)).encode()
    assert post(client, body, signed(body)).status_code == 200
    assert "background message failed" in caplog.text
    assert runtime.calls == 1 and runtime.given_up == [TEXT["id"]]  # a bug fails the same way again: no retry


def test_a_message_that_fails_for_a_moment_is_run_again():
    runtime, pauses = Flaky(failures=2), []
    client = TestClient(create_app(SETTINGS, runtime, worker=RunNow(), sleep=pauses.append))
    body = json.dumps(webhook(TEXT)).encode()
    assert post(client, body, signed(body)).status_code == 200
    assert runtime.calls == 3 and pauses == [2.0, 8.0] and runtime.given_up == []


def test_a_message_that_keeps_failing_is_given_up_so_she_is_asked_to_send_it_again():
    runtime = Flaky(failures=10)
    client = TestClient(create_app(SETTINGS, runtime, worker=RunNow(), sleep=lambda _: None))
    body = json.dumps(webhook(TEXT)).encode()
    assert post(client, body, signed(body)).status_code == 200
    assert runtime.calls == 3 and runtime.given_up == [TEXT["id"]]


@pytest.mark.parametrize(("failure", "said", "pauses"), [
    (TemporaryError("SQLite: SQLITE_BUSY"), ["guide", "welcome_consent"], [2.0]),  # passing: it runs again
    (PermanentError("SQLite: SQLITE_CORRUPT"), ["try_again"], []),  # it would fail again: she is asked to resend it
])
def test_a_message_whose_claim_could_not_be_let_go_is_never_dropped_unseen(failure, said, pauses, monkeypatch,
                                                                           caplog):
    """Her message failed, and then its inbox claim could not be let go (SQLite busy). The error from letting go went
    up in place of the real failure. So the server ran her message again whatever had failed, and the claim made that
    run look like a repeat: it was dropped, and she heard nothing. Now the real failure goes up, so the server runs her
    message again or asks her to send it again, and the run again goes ahead despite the claim."""
    world, waited = FakeWorld(clock=lambda: NOW), []
    load, release = world.store.load, world.inbox.release
    failing, stuck = [failure], [TemporaryError("SQLite: SQLITE_BUSY")]

    def load_once(maker_id):
        if failing:
            raise failing.pop()
        return load(maker_id)

    def release_once(message_id):
        if stuck:
            raise stuck.pop()
        release(message_id)

    monkeypatch.setattr(world.store, "load", load_once)
    monkeypatch.setattr(world.inbox, "release", release_once)
    client = TestClient(create_app(SETTINGS, world.runtime, worker=RunNow(), sleep=waited.append))
    body = json.dumps(webhook(TEXT)).encode()
    assert post(client, body, signed(body)).status_code == 200
    assert [name for _, kind, name in world.audit.rows if kind == "say"] == said
    assert waited == pauses
    assert "could not be let go" in caplog.text


class InThreads:
    """Runs each message in a thread of its own, as the bot's workers do, so two can fail at once."""

    def __init__(self) -> None:
        self.threads: list[threading.Thread] = []

    def submit(self, key, task):
        thread = threading.Thread(target=task)
        self.threads.append(thread)
        thread.start()
        return True


class StaysBusy(Flaky):
    """Fails every time for a passing reason (Sarvam is down), noting how often each message ran, and says when one
    is given up."""

    def __init__(self) -> None:
        super().__init__(failures=10**6)
        self.runs: dict[str, int] = {}
        self.gave_up = threading.Event()

    def handle(self, inbound):
        self.runs[inbound.message_id] = self.runs.get(inbound.message_id, 0) + 1
        super().handle(inbound)

    def give_up(self, inbound):
        super().give_up(inbound)
        self.gave_up.set()


def test_only_one_message_waits_to_run_again_at_a_time():
    """CodeRabbit on #9: a message that failed for a passing reason waits in its worker before it runs again, so in a
    long Sarvam outage voice notes from several makers could hold every worker, and nothing else ran. Only one waits
    at a time now: while it does, another that fails is given up at once, and she is asked to send it again."""
    runtime, worker, pauses, first_waits = StaysBusy(), InThreads(), [], threading.Event()

    def sleep(seconds):
        pauses.append(seconds)
        if len(pauses) == 1:  # the first message waits here until the second is dealt with
            first_waits.set()
            runtime.gave_up.wait(5)

    client = TestClient(create_app(SETTINGS, runtime, worker=worker, sleep=sleep))
    first = json.dumps(webhook(TEXT)).encode()
    second = json.dumps(webhook(TEXT | {"id": "wamid.T2", "from": "919800000002"})).encode()  # another maker
    try:
        assert post(client, first, signed(first)).status_code == 200
        assert first_waits.wait(5)
        assert post(client, second, signed(second)).status_code == 200
        assert runtime.gave_up.wait(5)
    finally:
        runtime.gave_up.set()
        for thread in worker.threads:
            thread.join(5)
    assert runtime.runs == {TEXT["id"]: 3, "wamid.T2": 1}
    assert runtime.given_up == ["wamid.T2", TEXT["id"]] and pauses == [2.0, 8.0]


def test_when_even_telling_her_fails_the_failure_is_logged(caplog):
    class Mute(Broken):
        def give_up(self, inbound):
            raise TemporaryError("WhatsApp: HTTP 503")

    client = TestClient(create_app(SETTINGS, Mute(), worker=RunNow(), sleep=lambda _: None))
    body = json.dumps(webhook(TEXT)).encode()
    assert post(client, body, signed(body)).status_code == 200
    assert "could not ask her to send it again" in caplog.text


def test_giving_up_tells_her_to_send_her_message_again():
    world = FakeWorld(clock=lambda: NOW)
    world.runtime.handle(Inbound("wamid.T1", MAKER, InboundKind.TEXT, text="hi"))
    world.runtime.give_up(Inbound("wamid.T2", MAKER, InboundKind.TEXT, text="hello"))
    assert world.audit.said(world.case(MAKER).case_id) == ["guide", "welcome_consent", "try_again"]


def test_when_she_cannot_be_told_a_helper_is_asked_to_reach_her():
    world = FakeWorld(clock=lambda: NOW)
    world.runtime.handle(Inbound("wamid.T1", MAKER, InboundKind.TEXT, text="hi"))
    world.messenger.fail_sends_with = TemporaryError("WhatsApp: HTTP 503")
    world.runtime.give_up(Inbound("wamid.T2", MAKER, InboundKind.TEXT, text="hello"))
    case_id = world.case(MAKER).case_id
    assert [kind for opened, kind, _ in world.handoffs.opened if opened == case_id] == ["message_lost"]


def test_a_first_message_that_is_lost_still_tells_the_helper_whom_to_reach():
    world = FakeWorld(clock=lambda: NOW)
    world.messenger.fail_sends_with = TemporaryError("WhatsApp: HTTP 503")
    world.runtime.give_up(Inbound("wamid.T1", MAKER, InboundKind.TEXT, text="hi"))  # she has no case yet
    [(_, kind, detail)] = world.handoffs.opened
    assert kind == "message_lost" and detail["maker_id"] == MAKER


def test_a_deferred_delivery_does_not_use_up_her_rate_limit_or_run_twice():
    world = FakeWorld(clock=lambda: NOW)
    client = TestClient(create_app(SETTINGS, world.runtime, worker=FullOnce(), limiter=RateLimit(limit=2)))
    body = json.dumps(webhook(TEXT, TEXT | {"id": "wamid.T2"})).encode()
    assert post(client, body, signed(body)).status_code == 503  # the second message found no room
    assert post(client, body, signed(body)).status_code == 200  # Meta's second delivery of the same batch
    assert events(world) == ["TextIn", "TextIn"]


def test_messages_for_another_business_number_are_ignored():
    client, world = server()
    payload = webhook(TEXT)
    payload["entry"][0]["changes"][0]["value"]["metadata"]["phone_number_id"] = "9999999999"
    body = json.dumps(payload).encode()
    assert post(client, body, signed(body)).status_code == 200
    assert events(world) == []


def test_the_real_worker_handles_the_message_before_the_server_stops():
    world = FakeWorld(clock=lambda: NOW)
    body = json.dumps(webhook(TEXT)).encode()
    with TestClient(create_app(SETTINGS, world.runtime)) as client:
        assert post(client, body, signed(body)).status_code == 200
    assert world.audit.said(world.case(MAKER).case_id) == ["guide", "welcome_consent"]


def test_settings_name_every_missing_variable():
    with pytest.raises(ConfigError) as caught:
        Settings.from_env({"ANGATLO_CHANNEL": "whatsapp", "WHATSAPP_TOKEN": "t"})
    assert "WHATSAPP_APP_SECRET" in str(caught.value) and "SARVAM_API_KEY" in str(caught.value)


def test_the_web_chat_needs_only_the_sarvam_key():
    settings = Settings.from_env({"SARVAM_API_KEY": "k"})
    assert (settings.channel, settings.whatsapp_token, settings.app_secret, settings.public_host) == ("web", "", "", "")


def test_whatsapp_needs_metas_four_keys_as_well():
    with pytest.raises(ConfigError) as caught:
        Settings.from_env({"ANGATLO_CHANNEL": "whatsapp", "SARVAM_API_KEY": "k"})
    assert all(name in str(caught.value) for name in ("WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID",
                                                       "WHATSAPP_APP_SECRET", "WHATSAPP_VERIFY_TOKEN"))


@pytest.mark.parametrize("made", [
    lambda: Settings(sarvam_api_key="k", channel="sms"),
    lambda: Settings(sarvam_api_key="k", channel="whatsapp"),
    lambda: Settings(sarvam_api_key=""),
], ids=["unknown-channel", "whatsapp-without-metas-keys", "no-sarvam-key"])
def test_settings_made_in_code_are_checked_as_the_env_is(made):
    with pytest.raises(ConfigError):
        made()


def test_the_web_chat_may_name_its_own_address():
    settings = Settings.from_env({"SARVAM_API_KEY": "k", "ANGATLO_PUBLIC_HOST": "chat.angatlo.in"})
    assert settings.public_host == "chat.angatlo.in"


def test_in_web_mode_there_is_no_webhook():
    """Meta's keys are not needed in web mode, and a webhook without an app secret would take forged messages."""
    world = FakeWorld(clock=lambda: NOW)
    client = TestClient(create_app(Settings(sarvam_api_key="k"), world.runtime, worker=RunNow()))
    body = json.dumps(webhook(TEXT)).encode()
    forged = "sha256=" + hmac.new(b"", body, hashlib.sha256).hexdigest()  # signed with the empty secret
    assert post(client, body, forged).status_code in (404, 405) and events(world) == []
    assert client.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "",
                                          "hub.challenge": "1"}).status_code in (404, 405)
    assert client.get("/health").status_code == 200


def test_settings_from_the_environment_never_print_secrets():
    settings = Settings.from_env(FULL_ENV)
    assert settings.graph_version == "v26.0"
    assert "app-secret" not in repr(settings) and "verify-me" not in repr(settings)


def test_settings_build_the_adapter_configs_and_take_optional_overrides():
    settings = Settings.from_env(FULL_ENV | {"WHATSAPP_GRAPH_VERSION": "v27.0", "SARVAM_SPEAKER": " ritu "})
    assert settings.whatsapp() == WhatsAppConfig("1234567890", "t", "v27.0")
    assert settings.sarvam().speaker == "ritu" and settings.sarvam().api_key == "k"
    assert "test-token" not in repr(settings.whatsapp()) and "'k'" not in repr(settings.sarvam())


def test_voice_replies_are_mp3_on_the_web_chat_and_voice_notes_on_whatsapp():
    """Every phone browser plays mp3, while Ogg on iPhone Safari is uncertain; WhatsApp plays Ogg Opus as a
    voice note. The format is part of the kept voices' key, so one channel's never reach the other."""
    web, whatsapp = Settings(sarvam_api_key="k").sarvam(), Settings.from_env(FULL_ENV).sarvam()
    assert (web.voice_codec, whatsapp.voice_codec) == ("mp3", "opus")
    assert web.voice_id != whatsapp.voice_id


@pytest.mark.parametrize("variable, value", [
    ("WHATSAPP_TOKEN", "tokén"), ("WHATSAPP_TOKEN", "two words"), ("SARVAM_API_KEY", "key”"),
    ("WHATSAPP_PHONE_NUMBER_ID", "12ab"), ("WHATSAPP_GRAPH_VERSION", "26"), ("SARVAM_SPEAKER", "Priya!"),
    ("ANGATLO_PORT", "80"), ("ANGATLO_PORT", "70000"), ("SARVAM_DAILY_RUPEES", "-5"), ("SARVAM_DAILY_RUPEES", "lots"),
    ("ANGATLO_CONSOLE_PORT", "81"), ("ANGATLO_CONSOLE_PORT", "99999"), ("ANGATLO_CHANNEL", "telegram"),
    ("ANGATLO_PUBLIC_HOST", "https://chat.angatlo.in/"), ("ANGATLO_PUBLIC_HOST", "Chat.Angatlo.in"),
    ("ANGATLO_PUBLIC_HOST", "localhost"),
])
def test_settings_in_the_wrong_form_are_named_without_their_values(variable, value):
    with pytest.raises(ConfigError) as caught:
        Settings.from_env(FULL_ENV | {variable: value})
    assert variable in str(caught.value) and value not in str(caught.value)


class MemoryJournal:
    """Keeps messages like the SQLite intake journal does; can fail, or start with leftovers."""

    def __init__(self, unfinished=(), fail_with: Exception | None = None) -> None:
        self.kept: dict[str, Inbound] = {inbound.message_id: inbound for inbound in unfinished}
        self.fail_with = fail_with
        self.added: list[str] = []

    def add(self, inbound):
        if self.fail_with is not None:
            raise self.fail_with
        if inbound.message_id in self.kept:
            return False
        self.kept[inbound.message_id] = inbound
        self.added.append(inbound.message_id)
        return True

    def replace(self, inbound):
        if inbound.message_id in self.kept:
            self.kept[inbound.message_id] = inbound  # in its place, as she sent it

    def done(self, message_id):
        self.kept.pop(message_id, None)

    def unfinished(self):
        return list(self.kept.values())


class Watching(Flaky):
    """A runtime that notes which messages the journal held while each one ran."""

    def __init__(self, journal: MemoryJournal, failures: int = 0) -> None:
        super().__init__(failures=failures)
        self.journal, self.kept_while_running = journal, []

    def handle(self, inbound):
        self.kept_while_running.append(sorted(self.journal.kept))
        super().handle(inbound)


def test_a_message_is_kept_on_disk_until_it_has_been_handled():
    journal = MemoryJournal()
    runtime = Watching(journal)
    client = TestClient(create_app(SETTINGS, runtime, worker=RunNow(), journal=journal))
    body = json.dumps(webhook(TEXT)).encode()
    assert post(client, body, signed(body)).status_code == 200
    assert runtime.kept_while_running == [[TEXT["id"]]] and journal.kept == {}


def test_a_message_given_up_on_is_removed_too():
    journal = MemoryJournal()
    runtime = Broken()
    client = TestClient(create_app(SETTINGS, runtime, worker=RunNow(), journal=journal, sleep=lambda _: None))
    body = json.dumps(webhook(TEXT)).encode()
    assert post(client, body, signed(body)).status_code == 200
    assert runtime.given_up == [TEXT["id"]] and journal.kept == {}


def test_a_message_that_could_not_be_stored_is_refused_so_meta_delivers_it_again():
    journal = MemoryJournal(fail_with=TemporaryError("SQLite: SQLITE_BUSY"))
    runtime, limiter = Flaky(failures=0), RateLimit(limit=1)
    client = TestClient(create_app(SETTINGS, runtime, worker=RunNow(), limiter=limiter, journal=journal))
    body = json.dumps(webhook(TEXT)).encode()
    assert post(client, body, signed(body)).status_code == 503
    assert runtime.calls == 0
    journal.fail_with = None
    assert post(client, body, signed(body)).status_code == 200  # her one message was not counted against her
    assert runtime.calls == 1


def test_a_message_queued_at_the_start_is_not_queued_again_when_meta_delivers_it_again():
    left = Inbound(TEXT["id"], MAKER, InboundKind.TEXT, text="hi")
    journal, runtime = MemoryJournal(unfinished=[left]), Flaky(failures=0)
    body = json.dumps(webhook(TEXT)).encode()
    with TestClient(create_app(SETTINGS, runtime, worker=RunNow(), journal=journal)) as client:
        assert post(client, body, signed(body)).status_code == 200
    assert runtime.calls == 1


def test_a_kept_message_that_found_no_room_at_the_start_runs_when_meta_delivers_it_again():
    left = [Inbound("wamid.L1", MAKER, InboundKind.TEXT, text="hi"), Inbound(TEXT["id"], MAKER, InboundKind.TEXT)]
    journal, order = MemoryJournal(unfinished=left), []

    class Recording(Flaky):
        def handle(self, inbound):
            order.append(inbound.message_id)

    body = json.dumps(webhook(TEXT)).encode()
    with TestClient(create_app(SETTINGS, Recording(failures=0), worker=FullOnce(), journal=journal)) as client:
        assert order == ["wamid.L1"]  # the second found no room at the start
        assert post(client, body, signed(body)).status_code == 200
    assert order == ["wamid.L1", TEXT["id"]] and journal.kept == {}


def test_a_message_that_found_no_room_is_not_kept():
    journal = MemoryJournal()
    client = TestClient(create_app(SETTINGS, Broken(), worker=Full(), journal=journal))
    body = json.dumps(webhook(TEXT)).encode()
    assert post(client, body, signed(body)).status_code == 503
    assert journal.added == [TEXT["id"]] and journal.kept == {}


class Later:
    """Takes each message and runs none of them, as when the laptop stops before they run."""

    def __init__(self) -> None:
        self.tasks: list = []

    def submit(self, key, task):
        self.tasks.append(task)
        return True


EARLIER = Inbound(TEXT["id"], MAKER, InboundKind.TEXT, text="as an earlier delivery brought it")


def test_a_kept_message_is_kept_from_then_on_as_the_delivery_queued_brought_it():
    """CodeRabbit on #8, 5 Dec: the journal kept a message as an earlier delivery brought it while the server queued
    a later one. A web chat photo sent again after its first try was taken back is a new file: a restart before it
    ran would have run a file that is gone."""
    journal = MemoryJournal(unfinished=[EARLIER])
    client = TestClient(create_app(SETTINGS, Flaky(failures=0), worker=Later(), journal=journal))
    body = json.dumps(webhook(TEXT)).encode()
    assert post(client, body, signed(body)).status_code == 200
    assert journal.kept[TEXT["id"]].text == TEXT["text"]["body"]


def test_a_delivery_that_finds_no_room_leaves_a_kept_message_as_it_was():
    """The code review of 5 Dec: a refused delivery that replaced it, and was then taken back (as a web chat photo
    is), would leave the journal naming a file that is gone."""
    journal = MemoryJournal(unfinished=[EARLIER])
    client = TestClient(create_app(SETTINGS, Broken(), worker=Full(), journal=journal))
    body = json.dumps(webhook(TEXT)).encode()
    assert post(client, body, signed(body)).status_code == 503
    assert journal.kept == {TEXT["id"]: EARLIER}


HEAD_START = 0.5  # seconds the second delivery may run on while the first is written; it needs far less


class SlowFirstWrite(MemoryJournal):
    """The first delivery's write is slow: it ends only when the test lets it."""

    def __init__(self) -> None:
        super().__init__()
        self.writing, self.finish = threading.Event(), threading.Event()

    def add(self, inbound):
        written = super().add(inbound)
        if written and not self.finish.is_set():
            self.writing.set()
            self.finish.wait(5)
        return written


def twice_at_once(queue) -> tuple[httpx.Response, httpx.Response, SlowFirstWrite]:
    """Meta delivers one message twice at once: the second comes while the first is still being written, and goes
    as far as it can before that write ends."""
    journal = SlowFirstWrite()
    app = create_app(SETTINGS, Broken(), worker=queue, journal=journal)
    body = json.dumps(webhook(TEXT)).encode()
    headers = {"Content-Type": "application/json", "X-Hub-Signature-256": signed(body)}

    async def deliver():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            first = asyncio.create_task(client.post("/webhook", content=body, headers=headers))
            assert await asyncio.to_thread(journal.writing.wait, 5)
            second = asyncio.create_task(client.post("/webhook", content=body, headers=headers))
            await asyncio.wait({second}, timeout=HEAD_START)
            journal.finish.set()
            return await first, await second

    first, second = asyncio.run(deliver())
    return first, second, journal


def test_one_message_delivered_twice_at_once_stays_kept_for_the_delivery_that_was_queued():
    """CodeRabbit, 5 Dec: both deliveries passed the seen check while the first was being written. The second found
    it kept, then no room, and cleared the journal entry the first one's queued work needed: a crash before that
    work ran would have lost her message. Now the second waits its turn: the first finds no room and clears only
    its own entry, and the second is then kept and queued."""

    class NoRoomForTheFirstOffer:
        def __init__(self) -> None:
            self.offered, self.queued = 0, []

        def submit(self, key, task):
            self.offered += 1
            if self.offered == 1:
                return False
            self.queued.append(task)
            return True

    queue = NoRoomForTheFirstOffer()
    first, second, journal = twice_at_once(queue)
    assert (first.status_code, second.status_code) == (503, 200)
    assert len(queue.queued) == 1 and TEXT["id"] in journal.kept  # kept until its queued work has run


def test_a_delivery_refused_after_another_was_queued_leaves_her_message_kept():
    """CodeRabbit on #8, 5 Dec: the other order. The second delivery found the message kept and was queued; then the
    first, whose write had been slow, found no room and cleared the journal entry that queued work needed. The
    deliveries of one message now take turns, so the second finds the first queued: a repeat."""

    class RoomForOne:
        def __init__(self) -> None:
            self.queued = []

        def submit(self, key, task):
            if self.queued:
                return False
            self.queued.append(task)
            return True

    queue = RoomForOne()
    first, second, journal = twice_at_once(queue)
    assert (first.status_code, second.status_code) == (200, 200)
    assert len(queue.queued) == 1 and TEXT["id"] in journal.kept  # kept until its queued work has run


def test_messages_left_unfinished_at_the_last_stop_run_when_the_server_starts():
    left = [Inbound("wamid.L1", MAKER, InboundKind.TEXT, text="hi"), Inbound("wamid.L2", MAKER, InboundKind.TEXT)]
    journal, order = MemoryJournal(unfinished=left), []

    class Recording(Flaky):
        def handle(self, inbound):
            order.append(inbound.message_id)

    class Ticker:
        def start(self):
            order.append("timers started")

        def stop(self):
            order.append("timers stopped")

    app = create_app(SETTINGS, Recording(failures=0), worker=RunNow(), journal=journal, background=(Ticker(),))
    with TestClient(app):
        assert order == ["wamid.L1", "wamid.L2", "timers started"]  # her messages before any timer
    assert order[-1] == "timers stopped" and journal.kept == {}


def test_messages_left_for_the_other_channel_stay_kept_until_it_is_back(caplog):
    """A WhatsApp maker's unfinished message when the server starts as the web chat: it is neither run (no
    reply could reach her) nor dropped, so switching back to WhatsApp runs it."""
    web_maker = f"{WEB_MAKER}0123456789abcdef01234567"
    left = [Inbound("wamid.L1", MAKER, InboundKind.TEXT, text="hi"), Inbound("web-1", web_maker, InboundKind.TEXT)]
    journal, order = MemoryJournal(unfinished=left), []

    class Recording(Flaky):
        def handle(self, inbound):
            order.append(inbound.message_id)

    caplog.set_level(logging.INFO, logger="angatlo.server")
    app = create_app(Settings(sarvam_api_key="k"), Recording(failures=0), worker=RunNow(), journal=journal,
                     reaches=lambda maker: maker.startswith(WEB_MAKER))
    with TestClient(app):
        assert order == ["web-1"]
    assert list(journal.kept) == ["wamid.L1"]
    assert [record.count for record in caplog.records
            if record.getMessage() == "unfinished messages kept for the other channel"] == [1]


def test_settings_take_the_port_and_the_daily_sarvam_cap_with_safe_defaults():
    settings = Settings.from_env(FULL_ENV | {"ANGATLO_PORT": "8100", "SARVAM_DAILY_RUPEES": "12.50"})
    assert (settings.port, settings.sarvam_daily_rupees) == (8100, Decimal("12.50"))
    defaults = Settings.from_env(FULL_ENV)
    assert (defaults.port, defaults.sarvam_daily_rupees) == (8000, Decimal("25"))


def test_the_helper_console_gets_its_own_port_never_the_bots():
    assert Settings.from_env(FULL_ENV).console_port == 8001
    assert Settings.from_env(FULL_ENV | {"ANGATLO_CONSOLE_PORT": "8101"}).console_port == 8101
    with pytest.raises(ConfigError, match="ANGATLO_CONSOLE_PORT"):
        Settings.from_env(FULL_ENV | {"ANGATLO_PORT": "8100", "ANGATLO_CONSOLE_PORT": "8100"})


def test_when_a_background_job_cannot_start_the_ones_already_started_are_stopped():
    events = []

    class Job:
        def __init__(self, name: str, fails: bool = False) -> None:
            self.name, self.fails = name, fails

        def start(self):
            events.append(f"{self.name} started")
            if self.fails:
                raise RuntimeError("the port is in use")

        def stop(self):
            events.append(f"{self.name} stopped")

    app = create_app(SETTINGS, Flaky(failures=0), worker=RunNow(), background=(Job("timers"), Job("console", True)))
    with pytest.raises(RuntimeError, match="port"), TestClient(app):
        pass
    assert events == ["timers started", "console started", "timers stopped"]

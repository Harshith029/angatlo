"""The shared HTTP call: which failures are retried, how long it waits, and what callers see."""
import httpx
import pytest
from mock_http import Recorder

from angatlo.adapters.http import MAX_WAIT_SECONDS, backoff, base_type, call, json_body, one_line, retry_after
from angatlo.runtime.ports import PermanentError, TemporaryError

URL = "https://api.example.test/thing"


def calling(recorder: Recorder, attempts: int = 3) -> tuple[httpx.Response, list[float]]:
    waits: list[float] = []
    response = call(recorder.client(), "GET", URL, service="Svc", sleep=waits.append, attempts=attempts)
    return response, waits


def raising(error: type[httpx.HTTPError]) -> tuple[httpx.Client, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        raise error("failed", request=request)
    return httpx.Client(transport=httpx.MockTransport(handler)), seen


def test_a_success_returns_at_once():
    response, waits = calling(Recorder(httpx.Response(200, json={"ok": True})))
    assert response.json() == {"ok": True} and waits == []


def test_the_servers_retry_after_is_honoured():
    recorder = Recorder(httpx.Response(429, headers={"Retry-After": "2"}), httpx.Response(200))
    _, waits = calling(recorder)
    assert waits == [2.0] and len(recorder.requests) == 2


def test_a_long_retry_after_is_capped():
    _, waits = calling(Recorder(httpx.Response(503, headers={"Retry-After": "600"}), httpx.Response(200)))
    assert waits == [MAX_WAIT_SECONDS]


@pytest.mark.parametrize("value", ["", "soon", "-1", "nan", "inf", "Wed, 21 Oct 2026 07:28:00 GMT"])
def test_an_unusable_retry_after_falls_back_to_backoff(value):
    assert retry_after(httpx.Response(503, headers={"Retry-After": value})) is None


def test_backoff_grows_with_each_attempt_and_is_capped():
    for attempt in range(1, 10):
        assert 0 <= backoff(attempt) <= min(MAX_WAIT_SECONDS, 2 ** (attempt - 1))


def test_timeouts_are_retried_then_reported_as_temporary():
    client, seen = raising(httpx.ReadTimeout)
    with pytest.raises(TemporaryError, match="timed out") as caught:
        call(client, "GET", URL, service="Svc", sleep=lambda seconds: None)
    assert len(seen) == 3 and isinstance(caught.value.__cause__, httpx.ReadTimeout)


def test_a_dropped_connection_is_temporary():
    client, seen = raising(httpx.ConnectError)
    with pytest.raises(TemporaryError, match="connection failed"):
        call(client, "GET", URL, service="Svc", sleep=lambda seconds: None)
    assert len(seen) == 3


def test_a_request_that_cannot_work_fails_at_once():
    client, seen = raising(httpx.UnsupportedProtocol)
    with pytest.raises(PermanentError):
        call(client, "GET", URL, service="Svc", sleep=lambda seconds: None)
    assert len(seen) == 1


def test_the_services_error_code_is_kept_but_never_its_message():
    meta = {"error": {"code": 131030, "message": "Recipient phone number not in allowed list"}}
    with pytest.raises(PermanentError) as caught:
        calling(Recorder(httpx.Response(400, json=meta)))
    assert str(caught.value) == "Svc: HTTP 400 (code 131030)"


@pytest.mark.parametrize("error", [{"code": "she said namaste"}, {"code": True}, "plain text", {"code": None}])
def test_an_error_code_that_is_not_a_plain_code_is_dropped(error):
    with pytest.raises(PermanentError) as caught:
        calling(Recorder(httpx.Response(400, json={"error": error})))
    assert str(caught.value) == "Svc: HTTP 400"


@pytest.mark.parametrize("body, named", [
    ({"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED"}}, "RESOURCE_EXHAUSTED"),
    ({"type": "about:blank", "title": "Conflict", "status": 409, "code": "RESULTS_NOT_READY"}, "RESULTS_NOT_READY"),
    ({"title": "Bad", "errors": [{"code": "MODEL_INVALID", "detail": "her words"}]}, "MODEL_INVALID"),
])
def test_each_services_own_name_for_the_problem_is_kept(body, named):
    with pytest.raises(PermanentError) as caught:
        calling(Recorder(httpx.Response(400, json=body)))
    assert str(caught.value) == f"Svc: HTTP 400 (code {named})"


def test_a_reply_that_is_not_a_json_object_is_permanent():
    with pytest.raises(PermanentError):
        json_body(httpx.Response(200, content=b"<html>"), "Svc")
    with pytest.raises(PermanentError):
        json_body(httpx.Response(200, json=[1, 2]), "Svc")


def test_base_type_drops_parameters():
    assert base_type("Audio/OGG; codecs=opus") == "audio/ogg"


def test_deeply_nested_json_is_a_permanent_error_not_a_crash():
    with pytest.raises(PermanentError):
        json_body(httpx.Response(200, content=b"[" * 100_000), "Svc")


def test_a_retry_after_of_zero_retries_at_once():
    _, waits = calling(Recorder(httpx.Response(503, headers={"Retry-After": "0"}), httpx.Response(200)))
    assert waits == [0.0]


def test_one_attempt_means_no_retry():
    recorder = Recorder(httpx.Response(503))
    with pytest.raises(TemporaryError):
        calling(recorder, attempts=1)
    assert len(recorder.requests) == 1


def test_every_call_has_a_timeout_even_if_the_adapter_sets_none():
    recorder = Recorder(httpx.Response(200))
    calling(recorder)
    assert recorder.requests[0].extensions["timeout"]["read"] == 30.0


def test_an_error_code_named_transient_is_retried_even_on_http_400():
    recorder = Recorder(httpx.Response(400, json={"error": {"code": 131000}}))
    with pytest.raises(TemporaryError, match="131000"):
        call(recorder.client(), "GET", URL, service="Svc", sleep=lambda seconds: None,
             transient_codes=frozenset({"131000"}))
    assert len(recorder.requests) == 3


def test_a_reply_that_declares_itself_too_large_is_refused():
    recorder = Recorder(httpx.Response(200, content=b"x" * 20))
    with pytest.raises(PermanentError, match="over 10 bytes"):
        call(recorder.client(), "GET", URL, service="Svc", max_bytes=10)
    assert len(recorder.requests) == 1


def test_a_reply_with_no_length_is_stopped_once_it_grows_too_large():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=iter([b"x" * 6, b"x" * 6, b"x" * 6]))
    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(PermanentError, match="over 10 bytes"):
        call(client, "GET", URL, service="Svc", max_bytes=10)


def test_a_capped_reply_keeps_its_body_and_the_headers_a_retry_needs():
    recorder = Recorder(httpx.Response(429, headers={"Retry-After": "1"}, json={}), httpx.Response(200, json={"ok": 1}))
    waits: list[float] = []
    response = call(recorder.client(), "GET", URL, service="Svc", sleep=waits.append, max_bytes=100)
    assert response.json() == {"ok": 1} and waits == [1.0]


@pytest.mark.parametrize(("said", "shown"), [
    ("Card declined.\n\nAdd a new card.", "Card declined. Add a new card."),
    ("Undeliverable\n10:00:01 ERROR angatlo: forged", "Undeliverable 10:00:01 ERROR angatlo: forged"),
    ("Card\x1b[2J declined\x00", "Card[2J declined"),
    ("left‮right", "leftright"),
    ("ನಮಸ್ಕಾರ", "ನಮಸ್ಕಾರ"),
    (None, ""), (["Card declined"], ""), (131026, ""),
], ids=["one-line", "no-forged-log-line", "no-terminal-codes", "no-direction-override", "kannada-kept", "none",
        "a-list", "a-number"])
def test_a_services_own_words_become_one_plain_line(said, shown):
    assert one_line(said, 300) == shown


def test_a_services_own_words_are_cut_after_they_are_cleaned():
    assert one_line("\x1b" * 50 + "x" * 500, 300) == "x" * 300


# ---------- code review, 6 Dec: a billed call is sent again only when the service surely did no work ----------

def billed_call(client: httpx.Client) -> httpx.Response:
    return call(client, "POST", URL, service="Svc", sleep=lambda seconds: None, billed=True)


@pytest.mark.parametrize("error", [httpx.ReadTimeout, httpx.RemoteProtocolError, httpx.ReadError])
def test_a_billed_call_that_may_have_been_worked_on_is_not_sent_again(error):
    """Sarvam charges for each speech or translation request it works on, and these take no idempotency key."""
    client, seen = raising(error)
    with pytest.raises(TemporaryError):
        billed_call(client)
    assert len(seen) == 1


@pytest.mark.parametrize("status", [500, 502, 504])
def test_a_billed_call_is_not_sent_again_after_a_server_error(status):
    recorder = Recorder(httpx.Response(status), httpx.Response(200))
    with pytest.raises(TemporaryError):
        billed_call(recorder.client())
    assert len(recorder.requests) == 1


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout])
def test_a_billed_call_that_never_reached_the_service_is_sent_again(error):
    client, seen = raising(error)
    with pytest.raises(TemporaryError):
        billed_call(client)
    assert len(seen) == 3


@pytest.mark.parametrize("status", [408, 425, 429, 503])
def test_a_billed_call_the_service_turned_away_unworked_is_sent_again(status):
    recorder = Recorder(httpx.Response(status), httpx.Response(200, json={"ok": True}))
    assert billed_call(recorder.client()).json() == {"ok": True}
    assert len(recorder.requests) == 2

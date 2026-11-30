"""Contract tests for the Gemini label reader, using request and reply shapes from ai.google.dev."""
import base64
import json

import httpx
import pytest
from mock_http import Recorder
from test_label_reader import SAMBAR_REPLY

from angatlo.adapters.label_reader import INSTRUCTIONS, reading_schema
from angatlo.adapters.label_reader_gemini import GeminiConfig, GeminiLabelReader
from angatlo.runtime.ports import Media, PermanentError, TemporaryError

CONFIG = GeminiConfig(api_key="test-key", model="gemini-3.6-flash")
FRONT, BACK = Media("p1", "image/jpeg", b"\xff\xd8front"), Media("p2", "image/png", b"\x89PNGback")


def reply(*texts: str, finish: str = "STOP") -> httpx.Response:
    parts = [{"text": text} for text in texts]
    return httpx.Response(200, json={"candidates": [{"content": {"parts": parts, "role": "model"},
                                                     "finishReason": finish}]})


def gemini(*responses: httpx.Response) -> tuple[GeminiLabelReader, Recorder]:
    recorder = Recorder(*responses)
    return GeminiLabelReader(CONFIG, http=recorder.client(), sleep=lambda seconds: None), recorder


def test_the_photos_and_instructions_go_to_generate_content_with_the_key_in_a_header():
    reader, recorder = gemini(reply(json.dumps(SAMBAR_REPLY)))
    reader.read([FRONT, BACK])
    request = recorder.requests[0]
    assert str(request.url) == "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.6-flash:generateContent"
    assert request.headers["x-goog-api-key"] == "test-key" and "key=" not in str(request.url)
    parts = json.loads(request.content)["contents"][0]["parts"]
    assert [p["inlineData"] for p in parts[:2]] == [
        {"mimeType": "image/jpeg", "data": base64.b64encode(FRONT.data).decode()},
        {"mimeType": "image/png", "data": base64.b64encode(BACK.data).decode()}]
    assert all(p["mediaResolution"] == {"level": "media_resolution_high"} for p in parts[:2])
    assert parts[2] == {"text": INSTRUCTIONS}


def test_the_reply_must_follow_the_shared_schema_as_json():
    reader, recorder = gemini(reply(json.dumps(SAMBAR_REPLY)))
    reader.read([FRONT])
    config = json.loads(recorder.requests[0].content)["generationConfig"]
    assert config["responseFormat"] == {"text": {"mimeType": "APPLICATION_JSON", "schema": reading_schema()}}
    assert "temperature" not in config  # Google advises keeping Gemini 3's default


def test_a_reply_becomes_a_reading_and_thought_parts_are_skipped():
    text = json.dumps(SAMBAR_REPLY)
    thinking = httpx.Response(200, json={"candidates": [{"finishReason": "STOP", "content": {"parts": [
        {"text": "Let me look at the back first...", "thought": True}, {"text": text[:40]}, {"text": text[40:]}]}}]})
    reader, _ = gemini(thinking)
    reading = reader.read([FRONT])
    assert reading.fssai_number == "20123456789012" and reading.food_name_front == "Sambar Powder"


@pytest.mark.parametrize("bad", [reply("not json at all"), reply("[1, 2]"),
                                 reply(json.dumps(SAMBAR_REPLY), finish="MAX_TOKENS"),
                                 httpx.Response(200, json={"candidates": []})],
                         ids=["not-json", "not-an-object", "cut-off", "no-candidate"])
def test_an_unusable_reply_is_asked_for_once_more(bad):
    reader, recorder = gemini(bad, reply(json.dumps(SAMBAR_REPLY)))
    assert reader.read([FRONT]).batch == "B-12"
    assert len(recorder.requests) == 2


def test_two_unusable_replies_hand_the_label_to_a_helper():
    reader, recorder = gemini(reply("nope"))
    with pytest.raises(PermanentError, match="no usable reading"):
        reader.read([FRONT])
    assert len(recorder.requests) == 2


def test_blocked_photos_are_not_tried_again():
    blocked = httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}})
    reader, recorder = gemini(blocked)
    with pytest.raises(PermanentError, match="SAFETY"):
        reader.read([FRONT])
    assert len(recorder.requests) == 1


def test_photos_gemini_cannot_read_are_refused_before_any_call():
    reader, recorder = gemini(reply("{}"))
    with pytest.raises(PermanentError):
        reader.read([Media("g", "image/gif", b"GIF89a")])
    assert recorder.requests == []


def test_photos_too_large_to_send_together_are_refused_before_any_call(monkeypatch):
    monkeypatch.setattr("angatlo.adapters.label_reader_gemini.MAX_INLINE_BYTES", 10)
    reader, recorder = gemini(reply("{}"))
    with pytest.raises(PermanentError, match="too large"):
        reader.read([FRONT, BACK])
    assert recorder.requests == []


def test_a_busy_service_is_retried_then_reported_as_temporary():
    busy = httpx.Response(429, json={"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED"}})
    reader, recorder = gemini(busy)
    with pytest.raises(TemporaryError, match="RESOURCE_EXHAUSTED"):
        reader.read([FRONT])
    assert len(recorder.requests) == 3


@pytest.mark.parametrize("model", ["../models/x", "gemini 3", "", "Gemini-3.6-Flash?key=1"])
def test_a_model_name_that_could_change_the_url_is_refused(model):
    with pytest.raises(ValueError):
        GeminiLabelReader(GeminiConfig(api_key="k", model=model))


def test_the_key_never_shows_in_the_config_repr():
    assert "test-key" not in repr(CONFIG)


def test_closing_leaves_a_borrowed_http_client_open():
    borrowed = Recorder(reply("{}")).client()
    GeminiLabelReader(CONFIG, http=borrowed).close()
    assert not borrowed.is_closed
    GeminiLabelReader(CONFIG).close()

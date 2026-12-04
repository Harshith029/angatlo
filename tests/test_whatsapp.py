"""Contract tests for the WhatsApp adapter, using payload shapes from Meta's Cloud API docs."""
import hashlib
import hmac
import json

import httpx
import pytest
from mock_http import Recorder

from angatlo.adapters.whatsapp import (
    MAX_REASON,
    DeliveryFailure,
    WhatsAppClient,
    WhatsAppConfig,
    failed_deliveries,
    parse_webhook,
    valid_signature,
    verify_subscription,
)
from angatlo.runtime.ports import WEB_MAKER, InboundKind, Media, OutgoingButton, PermanentError, TemporaryError

CONFIG = WhatsAppConfig(phone_number_id="1234567890", access_token="test-token", graph_version="v26.0")
SECRET = "app-secret"
MAKER = "919800000001"

TEXT = {"from": MAKER, "id": "wamid.T1", "timestamp": "1764400000", "type": "text", "text": {"body": "hi"}}
AUDIO = {"from": MAKER, "id": "wamid.A1", "timestamp": "1764400001", "type": "audio",
         "audio": {"id": "MEDIA_A", "mime_type": "audio/ogg; codecs=opus", "sha256": "x", "voice": True}}
IMAGE = {"from": MAKER, "id": "wamid.I1", "timestamp": "1764400002", "type": "image",
         "image": {"id": "MEDIA_I", "mime_type": "image/jpeg", "sha256": "y"}}
BUTTON = {"from": MAKER, "id": "wamid.B1", "timestamp": "1764400003", "type": "interactive",
          "context": {"from": "15550001111", "id": "wamid.OUT"},
          "interactive": {"type": "button_reply", "button_reply": {"id": "G0:yes:2026-11-29", "title": "Yes"}}}
SENT = httpx.Response(200, json={"messaging_product": "whatsapp", "contacts": [{"input": MAKER, "wa_id": MAKER}],
                                 "messages": [{"id": "wamid.OUT1"}]})


def signed(body: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def webhook(*messages: dict) -> dict:
    value = {"messaging_product": "whatsapp",
             "metadata": {"display_phone_number": "15550001111", "phone_number_id": "1234567890"},
             "contacts": [{"profile": {"name": "Savitri"}, "wa_id": MAKER}], "messages": list(messages)}
    return {"object": "whatsapp_business_account",
            "entry": [{"id": "WABA_ID", "changes": [{"field": "messages", "value": value}]}]}


def whatsapp(*responses: httpx.Response) -> tuple[WhatsAppClient, Recorder]:
    recorder = Recorder(*responses)
    return WhatsAppClient(CONFIG, http=recorder.client(), sleep=lambda seconds: None), recorder


def test_subscription_check_returns_the_challenge_for_the_right_token():
    params = {"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "1158201444"}
    assert verify_subscription(params, "verify-me") == "1158201444"


def test_subscription_check_refuses_a_wrong_token():
    params = {"hub.mode": "subscribe", "hub.verify_token": "guess", "hub.challenge": "1158201444"}
    assert verify_subscription(params, "verify-me") is None


def test_signature_matches_the_raw_body():
    body = b'{"a":1}'
    assert valid_signature(body, signed(body), SECRET)


@pytest.mark.parametrize("header", [None, "", "sha1=abc", signed(b"another body")])
def test_bad_or_missing_signatures_are_refused(header):
    assert not valid_signature(b'{"a":1}', header, SECRET)


def test_without_an_app_secret_nothing_is_trusted():
    assert not valid_signature(b"{}", signed(b"{}", ""), "")


def test_webhook_messages_become_inbound_events():
    inbound = parse_webhook(webhook(TEXT, AUDIO, IMAGE, BUTTON))
    assert [(i.message_id, i.kind) for i in inbound] == [
        ("wamid.T1", InboundKind.TEXT), ("wamid.A1", InboundKind.AUDIO),
        ("wamid.I1", InboundKind.IMAGE), ("wamid.B1", InboundKind.BUTTON)]
    assert inbound[0].text == "hi"
    assert inbound[1].media_id == "MEDIA_A" and inbound[2].media_id == "MEDIA_I"
    assert inbound[3].button_id == "G0:yes:2026-11-29"
    assert {i.maker_id for i in inbound} == {MAKER}


def test_delivery_status_updates_are_ignored():
    payload = webhook()
    payload["entry"][0]["changes"][0]["value"] = {"messaging_product": "whatsapp",
                                                  "statuses": [{"id": "wamid.OUT", "status": "delivered"}]}
    assert parse_webhook(payload) == ()


def receipt(*errors: dict, status: str = "failed") -> dict:
    """Meta's delivery receipt for one of our replies, as the webhook carries it."""
    payload = webhook()
    payload["entry"][0]["changes"][0]["value"] = {
        "messaging_product": "whatsapp", "metadata": {"display_phone_number": "15550001111",
                                                      "phone_number_id": "1234567890"},
        "statuses": [{"id": "wamid.OUT", "status": status, "timestamp": "1764400009", "recipient_id": MAKER,
                      "errors": list(errors)}]}
    return payload


def test_a_reply_meta_could_not_deliver_gives_its_reason_and_nothing_of_hers():
    """Live run, 2 Dec: Meta took a reply, and it never reached her phone. Its receipt says why, and was
    dropped unread."""
    payload = receipt({"code": 131026, "title": "Message undeliverable", "message": "Message undeliverable",
                       "error_data": {"details": "Message Undeliverable."}})
    assert failed_deliveries(payload, "1234567890") == (
        DeliveryFailure(131026, "Message undeliverable", "Message Undeliverable."),)
    assert MAKER not in repr(failed_deliveries(payload)) and parse_webhook(payload) == ()


def test_only_failed_deliveries_to_our_own_number_are_reported():
    assert failed_deliveries(receipt(status="delivered")) == ()
    assert failed_deliveries(receipt({"code": 131026, "title": "Message undeliverable"}), "999") == ()
    assert failed_deliveries(receipt()) == (DeliveryFailure(0, "", ""),)  # failed, with no reason given
    assert failed_deliveries(receipt({"code": "131026", "title": ["x"]})) == (DeliveryFailure(0, "", ""),)
    assert failed_deliveries({"object": "page"}) == ()


def test_metas_words_in_a_receipt_reach_the_log_as_one_short_plain_line():
    """The console log prints them as they are, so a newline or a terminal code in them would forge a log line."""
    payload = receipt({"code": 131026, "title": "Undeliverable\n10:00:01 ERROR angatlo: forged\x1b[2J",
                       "error_data": {"details": "x" * 5000}})
    assert failed_deliveries(payload) == (
        DeliveryFailure(131026, "Undeliverable 10:00:01 ERROR angatlo: forged[2J", "x" * MAX_REASON),)


def test_a_receipt_in_an_odd_shape_is_read_safely():
    statuses_not_a_list, errors_not_a_list = receipt(), receipt()
    statuses_not_a_list["entry"][0]["changes"][0]["value"]["statuses"] = "failed"
    errors_not_a_list["entry"][0]["changes"][0]["value"]["statuses"][0]["errors"] = "Message undeliverable"
    assert failed_deliveries(statuses_not_a_list) == () and failed_deliveries(["not", "a", "payload"]) == ()
    assert failed_deliveries(errors_not_a_list) == (DeliveryFailure(0, "", ""),)  # it failed; no reason to read


def test_a_maker_with_a_whatsapp_username_is_known_by_user_id():
    message = {k: v for k, v in TEXT.items() if k != "from"} | {"from_user_id": "IN.123456"}
    assert parse_webhook(webhook(message))[0].maker_id == "IN.123456"


def test_unsupported_message_types_arrive_as_empty_text():
    sticker = {"from": MAKER, "id": "wamid.S1", "type": "sticker", "sticker": {"id": "MEDIA_S"}}
    (inbound,) = parse_webhook(webhook(sticker))
    assert inbound.kind == InboundKind.TEXT and inbound.text == ""


def test_a_payload_that_is_not_a_webhook_gives_no_messages():
    assert parse_webhook({"object": "page"}) == ()
    assert parse_webhook([]) == ()


def test_text_goes_to_the_phone_number_endpoint_with_the_token():
    client, recorder = whatsapp(SENT)
    assert client.send_text(MAKER, "Namaste") == "wamid.OUT1"
    request = recorder.requests[0]
    assert str(request.url) == "https://graph.facebook.com/v26.0/1234567890/messages"
    assert request.headers["authorization"] == "Bearer test-token"
    assert json.loads(request.content) == {"messaging_product": "whatsapp", "recipient_type": "individual",
                                           "to": MAKER, "type": "text", "text": {"body": "Namaste"}}


def test_a_maker_known_only_by_username_is_answered_through_recipient():
    client, recorder = whatsapp(SENT)
    client.send_text("IN.13491208655302741918", "Namaste")
    sent = json.loads(recorder.requests[0].content)
    assert sent["recipient"] == "IN.13491208655302741918" and "to" not in sent


def test_whatsapp_reaches_her_number_or_username_but_never_a_web_chat_maker():
    """So in WhatsApp mode a web maker's waiting timers and messages are left for the web chat, and nothing
    is spent on a reply Meta would refuse."""
    client, recorder = whatsapp()
    assert client.reaches(MAKER) and client.reaches("IN.13491208655302741918")
    assert not client.reaches(f"{WEB_MAKER}0123456789abcdef01234567") and not client.reaches("")
    assert recorder.requests == []


def test_reply_buttons_use_the_interactive_button_shape():
    client, recorder = whatsapp(SENT)
    buttons = [OutgoingButton("G0:yes:2026-11-29", "Yes"), OutgoingButton("G0:no", "No")]
    client.send_buttons(MAKER, "Shall we start?", buttons)
    interactive = json.loads(recorder.requests[0].content)["interactive"]
    assert interactive["type"] == "button"
    assert interactive["body"] == {"text": "Shall we start?"}
    first = interactive["action"]["buttons"][0]
    assert first == {"type": "reply", "reply": {"id": "G0:yes:2026-11-29", "title": "Yes"}}


def test_more_than_three_buttons_is_refused_before_calling_whatsapp():
    client, recorder = whatsapp(SENT)
    with pytest.raises(PermanentError):
        client.send_buttons(MAKER, "Pick one", [OutgoingButton(str(n), str(n)) for n in range(4)])
    assert recorder.requests == []


def test_a_voice_note_is_uploaded_then_sent_as_voice():
    client, recorder = whatsapp(httpx.Response(200, json={"id": "MEDIA_UP"}), SENT)
    client.send_media(MAKER, Media("", "audio/ogg", b"OggS-voice"))
    upload, message = recorder.requests
    assert upload.url.path == "/v26.0/1234567890/media"
    assert b'name="messaging_product"' in upload.content and b"OggS-voice" in upload.content
    assert json.loads(message.content)["audio"] == {"id": "MEDIA_UP", "voice": True}


def test_an_mp3_reply_is_sent_as_plain_audio():
    client, recorder = whatsapp(httpx.Response(200, json={"id": "MEDIA_MP3"}), SENT)
    client.send_media(MAKER, Media("", "audio/mpeg", b"ID3-mp3"))
    assert json.loads(recorder.requests[1].content)["audio"] == {"id": "MEDIA_MP3"}


def test_a_pdf_label_is_sent_as_a_named_document():
    client, recorder = whatsapp(SENT)
    client.send_media(MAKER, Media("MEDIA_PDF", "application/pdf"))
    sent = json.loads(recorder.requests[0].content)
    assert sent["type"] == "document"
    assert sent["document"]["id"] == "MEDIA_PDF" and sent["document"]["filename"].endswith(".pdf")


def test_an_unknown_media_type_is_refused():
    client, _ = whatsapp(SENT)
    with pytest.raises(PermanentError):
        client.send_media(MAKER, Media("X", "application/zip"))


def test_media_is_fetched_in_two_steps():
    meta = httpx.Response(200, json={"url": "https://lookaside.fbsbx.com/whatsapp_business/attachments/?mid=1",
                                     "mime_type": "image/jpeg", "id": "MEDIA_I"})
    client, recorder = whatsapp(meta, httpx.Response(200, content=b"\xff\xd8jpeg"))
    assert client.fetch_media("MEDIA_I") == Media("MEDIA_I", "image/jpeg", b"\xff\xd8jpeg")
    assert recorder.requests[0].url.path == "/v26.0/MEDIA_I"
    assert recorder.requests[1].headers["authorization"] == "Bearer test-token"


def test_server_errors_are_retried_then_reported_as_temporary():
    client, recorder = whatsapp(httpx.Response(503))
    with pytest.raises(TemporaryError):
        client.send_text(MAKER, "hi")
    assert len(recorder.requests) == 3


def test_a_rejected_request_is_permanent_and_not_retried():
    client, recorder = whatsapp(httpx.Response(400, json={"error": {"message": "Invalid parameter"}}))
    with pytest.raises(PermanentError):
        client.send_text(MAKER, "hi")
    assert len(recorder.requests) == 1


def test_errors_never_carry_her_message_text():
    client, _ = whatsapp(httpx.Response(400, json={"error": {"message": "bad text: Namaste"}}))
    with pytest.raises(PermanentError) as caught:
        client.send_text(MAKER, "Namaste")
    assert "Namaste" not in str(caught.value)


def test_reactions_and_system_notices_are_not_messages():
    reaction = {"from": MAKER, "id": "wamid.R1", "type": "reaction",
                "reaction": {"message_id": "wamid.OUT", "emoji": "👍"}}
    system = {"from": MAKER, "id": "wamid.Y1", "type": "system", "system": {"body": "changed number"}}
    assert parse_webhook(webhook(reaction, system)) == ()


def test_a_photo_sent_as_a_document_counts_as_a_photo():
    document = {"from": MAKER, "id": "wamid.D1", "type": "document",
                "document": {"id": "MEDIA_D", "mime_type": "image/jpeg", "filename": "label.jpg"}}
    pdf = {"from": MAKER, "id": "wamid.D2", "type": "document",
           "document": {"id": "MEDIA_P", "mime_type": "application/pdf"}}
    photo, other = parse_webhook(webhook(document, pdf))
    assert (photo.kind, photo.media_id) == (InboundKind.IMAGE, "MEDIA_D")
    assert (other.kind, other.text) == (InboundKind.TEXT, "")


def test_a_voice_note_without_a_media_id_is_asked_again():
    broken = {"from": MAKER, "id": "wamid.A2", "type": "audio", "audio": {}}
    (inbound,) = parse_webhook(webhook(broken))
    assert inbound.kind == InboundKind.TEXT and inbound.media_id == ""


@pytest.mark.parametrize("message", [
    {"type": "button", "button": {"payload": "G0:yes:2026-11-29", "text": "Yes"}},
    {"type": "interactive",
     "interactive": {"type": "list_reply", "list_reply": {"id": "G0:yes:2026-11-29", "title": "Yes"}}},
])
def test_template_quick_replies_and_list_picks_are_buttons(message):
    (inbound,) = parse_webhook(webhook({"from": MAKER, "id": "wamid.Q1"} | message))
    assert inbound.kind == InboundKind.BUTTON and inbound.button_id == "G0:yes:2026-11-29"


def test_messages_without_an_id_or_sender_are_dropped():
    assert parse_webhook(webhook({"id": "wamid.X", "type": "text", "text": {"body": "hi"}},
                                 {"from": MAKER, "type": "text", "text": {"body": "hi"}})) == ()


def test_media_on_a_host_that_is_not_meta_is_never_downloaded():
    meta = httpx.Response(200, json={"url": "https://attacker.example/steal", "mime_type": "image/jpeg"})
    client, recorder = whatsapp(meta)
    with pytest.raises(PermanentError):
        client.fetch_media("MEDIA_I")
    assert len(recorder.requests) == 1  # only the lookup; the token never went to the other host


def test_a_file_over_the_size_limit_is_not_downloaded():
    meta = httpx.Response(200, json={"url": "https://lookaside.fbsbx.com/x", "mime_type": "audio/ogg",
                                     "file_size": 50 * 1024 * 1024})
    client, recorder = whatsapp(meta)
    with pytest.raises(PermanentError):
        client.fetch_media("MEDIA_A")
    assert len(recorder.requests) == 1


@pytest.mark.parametrize("media_id", ["", "../me", "123/messages", "1?fields=x"])
def test_a_media_id_that_could_reach_another_endpoint_is_refused(media_id):
    client, recorder = whatsapp(SENT)
    with pytest.raises(PermanentError):
        client.fetch_media(media_id)
    assert recorder.requests == []


@pytest.mark.parametrize("button", [OutgoingButton("ok", "A title over twenty chars"), OutgoingButton("", "Yes")])
def test_buttons_over_whatsapps_limits_are_refused_before_calling(button):
    client, recorder = whatsapp(SENT)
    with pytest.raises(PermanentError):
        client.send_buttons(MAKER, "Pick one", [button])
    assert recorder.requests == []


def test_a_photo_carries_its_caption_and_audio_does_not():
    client, recorder = whatsapp(SENT)
    client.send_media(MAKER, Media("MEDIA_PNG", "image/png"), caption="Your new label")
    client.send_media(MAKER, Media("MEDIA_V", "audio/ogg"), caption="ignored")
    photo, voice = (json.loads(r.content) for r in recorder.requests)
    assert photo["image"] == {"id": "MEDIA_PNG", "caption": "Your new label"}
    assert voice["audio"] == {"id": "MEDIA_V", "voice": True}


def test_media_with_neither_bytes_nor_an_id_is_refused():
    client, recorder = whatsapp(SENT)
    with pytest.raises(PermanentError):
        client.send_media(MAKER, Media("", "image/png"))
    assert recorder.requests == []


@pytest.mark.parametrize("params, token", [
    ({"hub.mode": "unsubscribe", "hub.verify_token": "verify-me", "hub.challenge": "1"}, "verify-me"),
    ({"hub.mode": "subscribe", "hub.verify_token": "", "hub.challenge": "1"}, ""),
])
def test_a_handshake_that_is_not_a_subscribe_with_our_token_is_refused(params, token):
    assert verify_subscription(params, token) is None


def test_changes_other_than_messages_are_ignored():
    payload = webhook(TEXT)
    payload["entry"][0]["changes"][0]["field"] = "message_template_status_update"
    assert parse_webhook(payload) == ()


@pytest.mark.parametrize("text", ["", "x" * 4097], ids=["empty", "4097-chars"])
def test_an_empty_or_over_long_text_is_refused_before_calling(text):
    client, recorder = whatsapp(SENT)
    with pytest.raises(PermanentError):
        client.send_text(MAKER, text)
    assert recorder.requests == []


@pytest.mark.parametrize("body", ["", "x" * 1025], ids=["empty", "1025-chars"])
def test_a_button_message_needs_a_body_of_1_to_1024_characters(body):
    client, recorder = whatsapp(SENT)
    with pytest.raises(PermanentError):
        client.send_buttons(MAKER, body, [OutgoingButton("G0:no", "No")])
    assert recorder.requests == []


def test_an_upload_that_returns_no_media_id_is_a_permanent_error():
    client, recorder = whatsapp(httpx.Response(200, json={}))
    with pytest.raises(PermanentError):
        client.send_media(MAKER, Media("", "audio/ogg", b"OggS-voice"))
    assert len(recorder.requests) == 1  # nothing was sent after the failed upload


def test_a_download_bigger_than_the_limit_is_refused(monkeypatch):
    monkeypatch.setattr("angatlo.adapters.whatsapp.MAX_DOWNLOAD_BYTES", 4)
    meta = httpx.Response(200, json={"url": "https://lookaside.fbsbx.com/x", "mime_type": "image/jpeg"})
    client, _ = whatsapp(meta, httpx.Response(200, content=b"\xff\xd8 more than four bytes"))
    with pytest.raises(PermanentError):
        client.fetch_media("MEDIA_I")


@pytest.mark.parametrize("url", ["https://[::1", "http://lookaside.fbsbx.com/x", "", "https://fbsbx.com.attacker.example/x",
                                 "https://graph.facebook.com/v26.0/me"])
def test_a_malformed_plain_http_or_look_alike_media_url_is_refused(url):
    client, recorder = whatsapp(httpx.Response(200, json={"url": url, "mime_type": "image/jpeg"}))
    with pytest.raises(PermanentError):
        client.fetch_media("MEDIA_I")
    assert len(recorder.requests) == 1


def test_media_on_whatsapps_own_media_host_is_downloaded():
    meta = httpx.Response(200, json={"url": "https://mmg.whatsapp.net/v/t62/voice", "mime_type": "audio/ogg"})
    client, recorder = whatsapp(meta, httpx.Response(200, content=b"OggS"))
    assert client.fetch_media("MEDIA_A").data == b"OggS"
    assert recorder.requests[1].url.host == "mmg.whatsapp.net"


def test_a_plus_before_the_number_is_dropped():
    client, recorder = whatsapp(SENT)
    client.send_text("+919800000001", "hi")
    assert json.loads(recorder.requests[0].content)["to"] == "919800000001"


@pytest.mark.parametrize("to", ["", "  ", "+"])
def test_a_message_without_a_recipient_is_refused_before_anything_is_sent(to):
    client, recorder = whatsapp(SENT)
    with pytest.raises(PermanentError):
        client.send_media(to, Media("", "audio/ogg", b"OggS-voice"))
    assert recorder.requests == []  # not even the upload


def test_metas_outage_codes_are_retried_even_when_they_come_as_http_400():
    outage = {"error": {"code": 131000, "message": "Something went wrong"}}
    client, recorder = whatsapp(httpx.Response(400, json=outage))
    with pytest.raises(TemporaryError, match="131000"):
        client.send_text(MAKER, "hi")
    assert len(recorder.requests) == 3


def test_closing_leaves_a_borrowed_http_client_open():
    recorder = Recorder(SENT)
    borrowed = recorder.client()
    WhatsAppClient(CONFIG, http=borrowed).close()
    assert not borrowed.is_closed
    WhatsAppClient(CONFIG).close()  # its own client: closed without error

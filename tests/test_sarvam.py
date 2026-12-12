"""Contract tests for the Sarvam adapter, using request and response shapes from docs.sarvam.ai."""
import base64
import json
import struct

import httpx
import pytest
from mock_http import Recorder

from angatlo.adapters.sarvam import SarvamClient, SarvamConfig, ogg_duration_seconds
from angatlo.runtime.ports import Media, PermanentError, TemporaryError

CONFIG = SarvamConfig(api_key="test-key")


def ogg_page(granule: int, payload: bytes) -> bytes:
    """One Ogg page: the 27-byte header, a one-entry segment table, then the payload."""
    return b"OggS" + bytes([0, 0]) + struct.pack("<qIIIB", granule, 1, 0, 0, 1) + bytes([len(payload)]) + payload


def ogg(seconds: float) -> bytes:
    """A minimal Ogg stream; the last page's granule position gives the Opus length at 48 kHz."""
    return ogg_page(0, b"head") + ogg_page(int(seconds * 48_000), b"opus-data")


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def sarvam(*responses: httpx.Response) -> tuple[SarvamClient, Recorder]:
    recorder = Recorder(*responses)
    return SarvamClient(CONFIG, http=recorder.client(), sleep=lambda seconds: None), recorder


def test_duration_comes_from_the_last_ogg_page():
    assert ogg_duration_seconds(ogg(12.5)) == pytest.approx(12.5)


def test_audio_that_is_not_ogg_has_no_known_duration():
    assert ogg_duration_seconds(b"ID3-mp3-data") is None


def test_speech_is_transcribed_and_translated_in_one_call():
    client, recorder = sarvam(httpx.Response(200, json={
        "request_id": "r1", "transcript": "My FSSAI number is 20123456789012", "language_code": "te-IN"}))
    transcript = client.transcribe(Media("MEDIA_A", "audio/ogg; codecs=opus", ogg(6)))
    assert transcript.language == "te-IN"
    assert transcript.english == "My FSSAI number is 20123456789012"
    request = recorder.requests[0]
    assert str(request.url) == "https://api.sarvam.ai/speech-to-text"
    assert request.headers["api-subscription-key"] == "test-key"
    for field, value in (("model", "saaras:v4"), ("mode", "translate"), ("language_code", "unknown")):
        assert f'name="{field}"\r\n\r\n{value}'.encode() in request.content
    assert b'filename="voice.ogg"' in request.content and b"Content-Type: audio/ogg" in request.content


def test_a_voice_note_over_thirty_seconds_is_refused_before_upload():
    client, recorder = sarvam(httpx.Response(200, json={}))
    with pytest.raises(PermanentError):
        client.transcribe(Media("MEDIA_A", "audio/ogg", ogg(45)))
    assert recorder.requests == []


def test_a_reply_is_spoken_as_an_ogg_voice_note():
    voice = ogg(3)
    client, recorder = sarvam(httpx.Response(200, json={"request_id": "r2", "audios": [b64(voice)]}))
    spoken = client.speak("Namaste", "te-IN")
    assert spoken.mime_type == "audio/ogg" and spoken.data == voice
    body = json.loads(recorder.requests[0].content)
    assert body["text"] == "Namaste" and body["language_code"] == "te-IN" and body["model"] == "bulbul:v3"
    assert body["output_audio_codec"] == "opus" and body["speech_sample_rate"] == 16000


def test_if_opus_is_not_ogg_the_voice_switches_to_mp3_for_good():
    mp3 = b"ID3-mp3"
    client, recorder = sarvam(httpx.Response(200, json={"audios": [b64(b"raw-opus-not-ogg")]}),
                              httpx.Response(200, json={"audios": [b64(mp3)]}))
    spoken = client.speak("Namaste", "te-IN")
    assert spoken.mime_type == "audio/mpeg" and spoken.data == mp3
    client.speak("Again", "te-IN")
    codecs = [json.loads(r.content)["output_audio_codec"] for r in recorder.requests]
    assert codecs == ["opus", "mp3", "mp3"]


def test_a_client_set_to_mp3_asks_for_mp3_from_the_first_reply():
    """The web chat's voice: MP3 plays in every phone browser, and Ogg on an iPhone may not."""
    recorder = Recorder(httpx.Response(200, json={"audios": [b64(b"ID3-mp3")]}))
    client = SarvamClient(SarvamConfig(api_key="test-key", voice_codec="mp3"), http=recorder.client())
    assert client.speak("Namaste", "te-IN") == Media("", "audio/mpeg", b"ID3-mp3")
    body = json.loads(recorder.requests[0].content)
    assert body["output_audio_codec"] == "mp3" and "speech_sample_rate" not in body


def test_the_voice_is_named_by_its_model_speaker_and_format():
    """Kept voice notes are filed under this name, so one made for WhatsApp is never sent to the web chat."""
    assert CONFIG.voice_id == "bulbul:v3/priya/opus"
    assert SarvamConfig(api_key="test-key", voice_codec="mp3").voice_id == "bulbul:v3/priya/mp3"


def test_a_voice_format_the_client_cannot_ask_for_is_refused_at_start():
    with pytest.raises(ValueError, match="voice_codec"):
        SarvamConfig(api_key="test-key", voice_codec="wav")


def test_speaking_an_unsupported_language_is_refused_without_a_call():
    client, recorder = sarvam(httpx.Response(200, json={}))
    with pytest.raises(PermanentError):
        client.speak("hello", "ur-IN")
    assert recorder.requests == []


def test_translation_request_and_reply():
    client, recorder = sarvam(httpx.Response(200, json={
        "request_id": "r3", "translated_text": "నమస్తే", "source_language_code": "en-IN"}))
    assert client.translate("Namaste", "en-IN", "te-IN") == "నమస్తే"
    assert json.loads(recorder.requests[0].content) == {
        "input": "Namaste", "source_language_code": "en-IN", "target_language_code": "te-IN",
        "model": "mayura:v1", "mode": "modern-colloquial", "numerals_format": "international"}


def test_text_over_the_translation_limit_is_refused():
    client, recorder = sarvam(httpx.Response(200, json={}))
    with pytest.raises(PermanentError):
        client.translate("x" * 1001, "en-IN", "te-IN")
    assert recorder.requests == []


def test_the_encoders_start_up_samples_are_not_counted():
    head = b"OpusHead" + bytes([1, 1]) + struct.pack("<H", 312) + b"\x80\xbb\x00\x00\x00\x00\x00"
    assert ogg_duration_seconds(ogg_page(0, head) + ogg_page(2 * 48_000 + 312, b"opus")) == pytest.approx(2.0)


def test_a_cut_off_recording_is_measured_up_to_its_last_whole_page():
    whole = ogg(4) + ogg_page(9 * 48_000, b"tail")
    assert ogg_duration_seconds(whole[:-3]) == pytest.approx(4.0)


def test_the_domain_words_are_sent_as_hints():
    client, recorder = sarvam(httpx.Response(200, json={"transcript": "ok", "language_code": "hi-IN"}))
    client.transcribe(Media("MEDIA_A", "audio/ogg", ogg(2)))
    assert b'name="keyterms"\r\n\r\n["FSSAI", "ONDC", "GST", "Angatlo"]' in recorder.requests[0].content


def test_audio_that_is_not_ogg_is_still_transcribed():
    client, recorder = sarvam(httpx.Response(200, json={"transcript": "yes", "language_code": "hi-IN"}))
    assert client.transcribe(Media("MEDIA_M", "audio/mpeg", b"ID3-forwarded-mp3")).english == "yes"
    assert b'filename="voice.mp3"' in recorder.requests[0].content


def test_an_empty_voice_note_is_refused():
    client, recorder = sarvam(httpx.Response(200, json={}))
    with pytest.raises(PermanentError):
        client.transcribe(Media("MEDIA_A", "audio/ogg"))
    assert recorder.requests == []


@pytest.mark.parametrize("language", [None, "ur-IN", 7])
def test_a_language_sarvam_could_not_tell_or_we_cannot_speak_is_left_blank(language):
    client, _ = sarvam(httpx.Response(200, json={"transcript": "hello", "language_code": language}))
    assert client.transcribe(Media("MEDIA_A", "audio/ogg", ogg(2))).language == ""


@pytest.mark.parametrize("reply", [{"audios": ["%%not-base64%%"]}, {"audios": ["été"]}, {"audios": [""]},
                                   {"audios": []}, {"audios": [3]}, {}])
def test_a_reply_without_usable_audio_is_a_permanent_error(reply):
    client, _ = sarvam(httpx.Response(200, json=reply))
    with pytest.raises(PermanentError):
        client.speak("Namaste", "te-IN")


def test_an_empty_reply_does_not_switch_voice_notes_off():
    client, recorder = sarvam(httpx.Response(200, json={"audios": [""]}),
                              httpx.Response(200, json={"audios": [b64(ogg(1))]}))
    with pytest.raises(PermanentError):
        client.speak("Namaste", "te-IN")
    assert client.speak("Namaste", "te-IN").mime_type == "audio/ogg"
    assert [json.loads(r.content)["output_audio_codec"] for r in recorder.requests] == ["opus", "opus"]


def test_translating_into_the_same_language_makes_no_call():
    client, recorder = sarvam(httpx.Response(200, json={}))
    assert client.translate("Namaste", "te-IN", "te-IN") == "Namaste"
    assert recorder.requests == []


def test_an_empty_translation_is_a_permanent_error():
    client, _ = sarvam(httpx.Response(200, json={"translated_text": "  "}))
    with pytest.raises(PermanentError):
        client.translate("Namaste", "en-IN", "te-IN")


@pytest.mark.parametrize("text", ["   ", "x" * 2501], ids=["blank", "2501-chars"])
def test_speaking_nothing_or_too_much_is_refused_without_a_call(text):
    client, recorder = sarvam(httpx.Response(200, json={}))
    with pytest.raises(PermanentError):
        client.speak(text, "te-IN")
    assert recorder.requests == []


@pytest.mark.parametrize("source, target", [("ur-IN", "te-IN"), ("en-IN", "")])
def test_translating_between_unsupported_languages_is_refused(source, target):
    client, recorder = sarvam(httpx.Response(200, json={}))
    with pytest.raises(PermanentError):
        client.translate("Namaste", source, target)
    assert recorder.requests == []


def test_closing_leaves_a_borrowed_http_client_open():
    borrowed = Recorder(httpx.Response(200, json={})).client()
    SarvamClient(CONFIG, http=borrowed).close()
    assert not borrowed.is_closed
    SarvamClient(CONFIG).close()


def test_a_rate_limit_is_retried_then_reported_as_temporary():
    client, recorder = sarvam(httpx.Response(429, json={"error": {"code": "rate_limit_exceeded_error"}}))
    with pytest.raises(TemporaryError, match="rate_limit_exceeded_error"):
        client.translate("Namaste", "en-IN", "te-IN")
    assert len(recorder.requests) == 3


@pytest.mark.parametrize("ask", [
    lambda client: client.transcribe(Media("MEDIA_A", "audio/ogg; codecs=opus", ogg(6))),
    lambda client: client.translate("Namaste", "en-IN", "te-IN"),
    lambda client: client.speak("Namaste", "te-IN"),
], ids=["speech to text", "translate", "text to speech"])
def test_a_call_sarvam_may_have_worked_on_is_not_sent_again(ask):
    """Code review, 6 Dec: these were sent up to three times after an HTTP 500 or a timeout, so Sarvam could
    bill each one while the spend guard counted one."""
    client, recorder = sarvam(httpx.Response(500), httpx.Response(200, json={}))
    with pytest.raises(TemporaryError):
        ask(client)
    assert len(recorder.requests) == 1

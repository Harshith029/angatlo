"""The live smoke test, against a stand-in for Sarvam's API as its docs describe it: nothing here is sent anywhere."""
import base64
import json
import math
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from test_label_reader import SAMBAR_REPLY

from angatlo.adapters.label_reader_sarvam import ATTEMPTS
from angatlo.cli.smoke import FSSAI_NUMBER, TO_SPEAK, TO_TRANSLATE, drawn_label, main, misread
from angatlo.models import LabelReading
from angatlo.runtime.spend import (
    DOC_AI_PAISE_PER_PAGE,
    STT_PAISE_PER_CALL,
    TRANSLATE_PAISE_PER_1000_CHARACTERS,
    TTS_PAISE_PER_1000_CHARACTERS,
    start_of_indian_day,
)
from angatlo.runtime.sqlite_store import Database, SqliteSpend

NOW = datetime(2026, 12, 5, 4, 30, tzinfo=UTC)  # 10:00 in India
KEY = "sk_smoke_0123456789abcdef"
WEB = {"SARVAM_API_KEY": KEY}
WHATSAPP = WEB | {"ANGATLO_CHANNEL": "whatsapp", "WHATSAPP_TOKEN": "t", "WHATSAPP_PHONE_NUMBER_ID": "1234567890",
                  "WHATSAPP_APP_SECRET": "s", "WHATSAPP_VERIFY_TOKEN": "v"}
MP3 = b"ID3\x04" + bytes(2048)  # how an mp3 from Sarvam begins
OGG = b"OggS" + bytes(2048)
TELUGU = "మీ కొత్త లేబుల్ ముద్రించడానికి సిద్ధంగా ఉంది."
CHECKS = ("Translate into Telugu", "Speak Telugu", "Hear it back", "Read a test label")
EVERY_SERVICE = frozenset({"translate", "text-to-speech", "speech-to-text", "extract"})


class Sarvam:
    """Sarvam's API as its docs describe it. The services a test names in `refuse` answer as for a bad key."""

    def __init__(self, label: dict | None = None, refuse: frozenset[str] = frozenset()) -> None:
        self.requests: list[httpx.Request] = []
        self.label = SAMBAR_REPLY if label is None else label
        self.refuse = refuse

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path.rsplit("/", 1)[-1] in self.refuse:
            return httpx.Response(403, json={"error": {"message": "Invalid API key", "code": "invalid_api_key"}})
        if path == "/translate":
            return httpx.Response(200, json={"translated_text": TELUGU})
        if path == "/text-to-speech":
            audio = OGG if json.loads(request.content)["output_audio_codec"] == "opus" else MP3
            return httpx.Response(200, json={"audios": [base64.b64encode(audio).decode()]})
        if path == "/speech-to-text":
            return httpx.Response(200, json={"transcript": "Check my food label.", "language_code": "te-IN"})
        if path.endswith("/job/extract"):
            return httpx.Response(200, json={"job_id": "job-1", "status": "pending"})
        if path.endswith("/status"):
            return httpx.Response(200, json={"status": "completed"})
        if path.endswith("/results"):
            sure = {name: {"confidence": 0.95, "sources": []} for name in self.label if name != "unreadable"}
            return httpx.Response(200, json={"result": self.label, "annotations": sure})
        return httpx.Response(404, json={"error": "not scripted"})

    def asked(self, service: str) -> list[httpx.Request]:
        """The requests to one of Sarvam's services, named by the last part of its path."""
        return [request for request in self.requests if request.url.path.rsplit("/", 1)[-1] == service]


def smoke(tmp_path, sarvam: Sarvam, env=WEB) -> int:
    http = httpx.Client(transport=httpx.MockTransport(sarvam))
    return main(["--db", str(tmp_path / "angatlo.db")], env=env, http=http, now=lambda: NOW)


def status(out: str, check: str) -> str:
    """The first word of the line that names a check: ok, FAILED or skipped."""
    [line] = [line for line in out.splitlines() if check in line]
    return line.split()[0]


def spent_today(tmp_path) -> int:
    database = Database(tmp_path / "angatlo.db")
    try:
        return SqliteSpend(database).spent_since(start_of_indian_day(NOW))
    finally:
        database.close()


def test_each_paid_service_is_called_once_and_charged_to_the_bots_own_ledger(tmp_path, capsys):
    sarvam = Sarvam()
    assert smoke(tmp_path, sarvam) == 0
    out = capsys.readouterr().out
    assert [status(out, check) for check in CHECKS] == ["ok"] * 4
    [translated] = sarvam.asked("translate")
    asked = json.loads(translated.content)
    assert (asked["input"], asked["source_language_code"], asked["target_language_code"]) == (TO_TRANSLATE,
                                                                                              "en-IN", "te-IN")
    [spoken] = sarvam.asked("text-to-speech")
    asked = json.loads(spoken.content)
    assert (asked["text"], asked["language_code"], asked["output_audio_codec"]) == (TO_SPEAK, "te-IN", "mp3")
    [heard] = sarvam.asked("speech-to-text")
    assert MP3 in heard.content  # it hears the voice it made
    assert len(sarvam.asked("extract")) == 1
    paise = (math.ceil(len(TO_TRANSLATE) * TRANSLATE_PAISE_PER_1000_CHARACTERS / 1000)
             + math.ceil(len(TO_SPEAK) * TTS_PAISE_PER_1000_CHARACTERS / 1000)
             + STT_PAISE_PER_CALL + DOC_AI_PAISE_PER_PAGE * ATTEMPTS)
    assert spent_today(tmp_path) == paise
    assert f"this test: Rs {paise / 100:.2f}" in out and "All 4 checks passed" in out
    assert "an mp3" in out and "heard as Telugu: 'Check my food label.'" in out


def test_a_refused_key_fails_each_check_and_is_never_printed(tmp_path, capsys):
    sarvam = Sarvam(refuse=EVERY_SERVICE)
    assert smoke(tmp_path, sarvam) == 1
    printed = capsys.readouterr()
    assert [status(printed.out, check) for check in CHECKS] == ["FAILED", "FAILED", "skipped", "FAILED"]
    assert "PermanentError" in printed.out and sarvam.asked("speech-to-text") == []
    assert KEY not in printed.out + printed.err


def test_a_misread_label_fails_and_says_what_was_read(tmp_path, capsys):
    label = SAMBAR_REPLY | {"fssai_number": "20123456789018", "net_quantity": "Net Wt. 250 g"}
    assert smoke(tmp_path, Sarvam(label=label)) == 1
    out = capsys.readouterr().out
    assert [status(out, check) for check in CHECKS] == ["ok", "ok", "ok", "FAILED"]
    assert "'20123456789018', not '20123456789012'" in out and "'Net Wt. 250 g', not '200 g'" in out


@pytest.mark.parametrize("read", ["200 g", "200g", "Net Wt. 200 g", "NET WT: 200 G", "200 gm"])
def test_the_net_quantity_reads_right_with_or_without_its_space(read):
    assert misread(LabelReading(fssai_number=FSSAI_NUMBER, net_quantity=read)) == []


@pytest.mark.parametrize("read", ["1200 g", "1,200 g", "200 kg", "20 g"])
def test_a_net_quantity_that_only_holds_the_right_digits_is_misread(read):
    """Review, 5 Dec (CodeRabbit): "1200 g" passed, because "200 g" is inside it."""
    assert misread(LabelReading(fssai_number=FSSAI_NUMBER, net_quantity=read)) == [
        f"net quantity read as {read!r}, not '200 g'"]


def test_once_the_days_cap_is_reached_nothing_is_sent(tmp_path, capsys):
    database = Database(tmp_path / "angatlo.db")
    SqliteSpend(database, clock=lambda: NOW).charge("sarvam_tts", 2500)  # the bot spent the whole Rs 25
    database.close()
    sarvam = Sarvam()
    assert smoke(tmp_path, sarvam) == 1
    out = capsys.readouterr().out
    assert sarvam.requests == []
    assert [status(out, check) for check in CHECKS] == ["FAILED", "FAILED", "skipped", "FAILED"]
    assert "SARVAM_DAILY_RUPEES" in out and spent_today(tmp_path) == 2500


def test_without_sarvams_key_it_names_the_setting_and_sends_nothing(tmp_path, capsys):
    sarvam = Sarvam()
    assert smoke(tmp_path, sarvam, env={}) == 1
    assert "SARVAM_API_KEY" in capsys.readouterr().err and sarvam.requests == []


def test_in_whatsapp_mode_the_voice_is_ogg_and_it_asks_for_a_message_from_a_phone(tmp_path, capsys):
    sarvam = Sarvam()
    assert smoke(tmp_path, sarvam, env=WHATSAPP) == 0
    out = capsys.readouterr().out
    assert json.loads(sarvam.asked("text-to-speech")[0].content)["output_audio_codec"] == "opus"
    assert "an Ogg Opus voice note" in out and "from a phone" in out


def test_each_test_label_is_drawn_anew_so_document_ai_reads_it_afresh():
    first, second = drawn_label(NOW), drawn_label(NOW + timedelta(seconds=1))
    assert first.mime_type == "image/png" and first.data.startswith(b"\x89PNG")
    assert first.data != second.data

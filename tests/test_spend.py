"""The spend guard: each paid Sarvam call is priced and charged before it is made, and refused past the day's cap.
A call Sarvam itself would refuse is never charged."""
import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from mock_http import Recorder
from test_sarvam import ogg

from angatlo.adapters.http import MAX_ATTEMPTS
from angatlo.adapters.sarvam import MAX_SPEAK_CHARACTERS, MAX_TRANSLATE_CHARACTERS, SarvamClient, SarvamConfig
from angatlo.runtime.ports import Media, PermanentError, TemporaryError, Transcript
from angatlo.runtime.spend import STT_PAISE_PER_CALL, GuardedReader, GuardedVoice, SpendGuard, start_of_indian_day
from angatlo.runtime.sqlite_store import Database, SqliteSpend
from angatlo.server import RETRY_PAUSES

NOON_IST = datetime(2026, 12, 3, 6, 30, tzinfo=UTC)
PHOTO = Media("p1", "image/jpeg", b"\xff\xd8photo")
VOICE = Media("v1", "audio/ogg", b"OggS")


class Clock:
    def __init__(self, now: datetime = NOON_IST) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class FakeSarvam:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def transcribe(self, audio: Media) -> Transcript:
        self.calls.append("stt")
        return Transcript(text="", language="te-IN", english="yes")

    def speak(self, text: str, language: str) -> Media:
        self.calls.append("tts")
        return Media("", "audio/ogg", b"OggS")

    def translate(self, text: str, source: str, target: str) -> str:
        self.calls.append("translate")
        return text

    # Sarvam's own limits, which the guard asks about first: this stand-in takes everything
    def check_audio(self, audio: Media) -> None: ...

    def check_speech(self, text: str, language: str) -> None: ...

    def check_translation(self, text: str, source: str, target: str) -> None: ...


class FakeReader:
    def __init__(self) -> None:
        self.calls = 0

    def read(self, photos):
        self.calls += 1
        return None


@pytest.fixture
def database(tmp_path):
    opened = Database(tmp_path / "angatlo.db")
    yield opened
    opened.close()


def guard_for(database: Database, rupees: str, clock: Clock | None = None) -> SpendGuard:
    clock = clock or Clock()
    return SpendGuard(SqliteSpend(database, clock=clock), Decimal(rupees), clock=clock)


def test_each_call_is_charged_at_sarvams_price_before_it_is_made(database):
    guard = guard_for(database, "25")
    voice = GuardedVoice(FakeSarvam(), guard)
    voice.transcribe(VOICE)  # at most 30 s at Rs 0.49 a minute: 25 paise
    voice.translate("x" * 300, "en-IN", "te-IN")  # Rs 2 per 1,000 characters: 60 paise
    voice.speak("x" * 301, "te-IN")  # Rs 3 per 1,000 characters, rounded up: 91 paise
    GuardedReader(FakeReader(), guard, jobs_per_read=2).read([PHOTO] * 3)  # Rs 1 a page, two jobs at most
    assert guard.spent_today() == 25 + 60 + 91 + 600


def sarvam_on(recorder: Recorder) -> SarvamClient:
    return SarvamClient(SarvamConfig(api_key="test-key"), http=recorder.client(), sleep=lambda seconds: None)


@pytest.mark.parametrize("call", [
    lambda voice: voice.translate("ಅ" * 4096, "kn-IN", "en-IN"),  # her longest WhatsApp message: was Rs 8.20
    lambda voice: voice.translate("   ", "en-IN", "kn-IN"),
    lambda voice: voice.translate("Hello", "en-IN", "fr-FR"),
    lambda voice: voice.speak("x" * (MAX_SPEAK_CHARACTERS + 1), "kn-IN"),
    lambda voice: voice.speak("Hello", "xx-IN"),
    lambda voice: voice.transcribe(Media("v1", "audio/ogg", b"")),
    lambda voice: voice.transcribe(Media("v1", "audio/ogg", ogg(45))),
], ids=["translate-too-long", "translate-nothing", "translate-unknown-language", "speak-too-long",
        "speak-unknown-language", "transcribe-nothing", "transcribe-over-30-s"])
def test_a_call_sarvam_would_refuse_is_never_charged(database, call):
    """Sarvam's client refuses these before any request. The guard used to charge them first."""
    guard, recorder = guard_for(database, "25"), Recorder(httpx.Response(200, json={}))
    with pytest.raises(PermanentError):
        call(GuardedVoice(sarvam_on(recorder), guard))
    assert guard.spent_today() == 0 and recorder.requests == []


def test_a_call_at_sarvams_limit_is_charged_and_made(database):
    guard, recorder = guard_for(database, "25"), Recorder(httpx.Response(200, json={"translated_text": "ನಮಸ್ಕಾರ"}))
    GuardedVoice(sarvam_on(recorder), guard).translate("x" * MAX_TRANSLATE_CHARACTERS, "en-IN", "kn-IN")
    assert guard.spent_today() == 200 and len(recorder.requests) == 1


@pytest.mark.parametrize(("status", "sends_a_run"), [(500, 1), (503, MAX_ATTEMPTS)], ids=["may-have-worked", "turned-away"])
def test_each_run_of_a_voice_note_sarvam_did_not_answer_is_charged(database, status, sends_a_run):
    """CodeRabbit on #9: after a 500 a billed call is not sent again within that call, but the server runs her message
    again (server.RETRY_PAUSES), and each run sends her voice note once more. Each run is charged before it is sent,
    so the guard never counts fewer calls than Sarvam may bill, as long as Sarvam bills nothing for a request it
    turned away (adapters/http.py). A 503, which Sarvam did no work on, is sent again within the run, for that run's
    one charge."""
    guard, recorder = guard_for(database, "25"), Recorder(httpx.Response(status))
    voice, runs = GuardedVoice(sarvam_on(recorder), guard), 1 + len(RETRY_PAUSES)
    for _ in range(runs):
        with pytest.raises(TemporaryError):
            voice.transcribe(Media("v1", "audio/ogg", ogg(5)))
    assert len(recorder.requests) == runs * sends_a_run
    assert guard.spent_today() == runs * STT_PAISE_PER_CALL


def test_a_translation_into_the_same_language_costs_nothing(database):
    guard, sarvam = guard_for(database, "25"), FakeSarvam()
    assert GuardedVoice(sarvam, guard).translate("Hello", "en-IN", "en-IN") == "Hello"
    assert guard.spent_today() == 0


def test_a_call_that_would_pass_the_cap_is_refused_and_never_made(database):
    guard, sarvam, reader = guard_for(database, "1.50"), FakeSarvam(), FakeReader()
    with pytest.raises(PermanentError, match="daily Sarvam spend cap"):
        GuardedReader(reader, guard, jobs_per_read=2).read([PHOTO])  # 200 paise is over 150
    assert reader.calls == 0
    GuardedVoice(sarvam, guard).transcribe(VOICE)  # a cheaper call still fits
    assert guard.spent_today() == 25
    for _ in range(5):
        GuardedVoice(sarvam, guard).transcribe(VOICE)
    with pytest.raises(PermanentError):
        GuardedVoice(sarvam, guard).transcribe(VOICE)  # 7 x 25 = 175 paise would pass 150
    assert sarvam.calls == ["stt"] * 6


def test_the_cap_starts_again_at_midnight_in_india(database):
    clock = Clock(datetime(2026, 12, 3, 18, 29, tzinfo=UTC))  # 11:59 pm in India
    guard, sarvam = guard_for(database, "0.25", clock), FakeSarvam()
    GuardedVoice(sarvam, guard).transcribe(VOICE)
    with pytest.raises(PermanentError):
        GuardedVoice(sarvam, guard).transcribe(VOICE)
    clock.now += timedelta(minutes=1)  # midnight in India, still 3 Dec in UTC
    GuardedVoice(sarvam, guard).transcribe(VOICE)
    assert sarvam.calls == ["stt", "stt"]


def test_the_indian_day_starts_at_midnight_ist():
    assert start_of_indian_day(datetime(2026, 12, 3, 18, 29, tzinfo=UTC)) == datetime(2026, 12, 2, 18, 30, tzinfo=UTC)
    assert start_of_indian_day(datetime(2026, 12, 3, 18, 30, tzinfo=UTC)) == datetime(2026, 12, 3, 18, 30, tzinfo=UTC)


def test_workers_spending_at_once_cannot_pass_the_cap_together(database):
    guard, start, allowed = guard_for(database, "1"), threading.Barrier(10), []

    def spend() -> None:
        start.wait()
        try:
            guard.charge("sarvam_tts", 30)
            allowed.append(True)
        except PermanentError:
            pass

    workers = [threading.Thread(target=spend) for _ in range(10)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    assert len(allowed) == 3 and guard.spent_today() == 90

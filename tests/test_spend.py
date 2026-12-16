"""The spend guard: each paid Sarvam call is priced and charged before it is made, and refused past the day's cap or
past her case's own limit. A call Sarvam itself would refuse is never charged."""
import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from mock_http import Recorder
from test_sarvam import ogg

from angatlo.adapters.http import MAX_ATTEMPTS
from angatlo.adapters.sarvam import MAX_SPEAK_CHARACTERS, MAX_TRANSLATE_CHARACTERS, SarvamClient, SarvamConfig
from angatlo.runtime.ports import CASE_LIMIT, DAY_LIMIT, BudgetReached, Media, PermanentError, TemporaryError, Transcript
from angatlo.runtime.spend import (
    DOC_AI_PAISE_PER_PAGE,
    STT_PAISE_PER_CALL,
    GuardedVoice,
    ReadCharge,
    SpendGuard,
    start_of_indian_day,
)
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


@pytest.fixture
def database(tmp_path):
    opened = Database(tmp_path / "angatlo.db")
    yield opened
    opened.close()


def guard_for(database: Database, rupees: str, clock: Clock | None = None, case_rupees: str | None = None) -> SpendGuard:
    clock = clock or Clock()
    return SpendGuard(SqliteSpend(database, clock=clock), Decimal(rupees), clock=clock,
                      case_rupees=None if case_rupees is None else Decimal(case_rupees))


def test_each_call_is_charged_at_sarvams_price_before_it_is_made(database):
    guard = guard_for(database, "25")
    voice = GuardedVoice(FakeSarvam(), guard)
    voice.transcribe(VOICE)  # at most 30 s at Rs 0.49 a minute: 25 paise
    voice.translate("x" * 300, "en-IN", "te-IN")  # Rs 2 per 1,000 characters: 60 paise
    voice.speak("x" * 301, "te-IN")  # Rs 3 per 1,000 characters, rounded up: 91 paise
    ReadCharge(guard)(3)  # one Document AI job for three photos: Rs 1 a page
    assert guard.spent_today() == 25 + 60 + 91 + 300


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
    guard, sarvam = guard_for(database, "1.50"), FakeSarvam()
    with pytest.raises(BudgetReached, match="daily Sarvam spend cap") as refused:
        ReadCharge(guard)(2)  # a job for two photos, 200 paise, is over 150
    assert refused.value.limit == DAY_LIMIT and isinstance(refused.value, PermanentError)
    assert guard.spent_today() == 0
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


def test_a_case_spends_up_to_its_own_limit_and_other_cases_go_on(database):
    """A maker who chats for hours, or switches language again and again, cannot cost more than her case's limit."""
    guard, sarvam = guard_for(database, "25", case_rupees="1"), FakeSarvam()
    voice = GuardedVoice(sarvam, guard)
    with guard.for_case("case-1"):
        for _ in range(4):
            voice.transcribe(VOICE)  # 4 x 25 paise: the case's whole Rs 1
        with pytest.raises(BudgetReached, match="case's Sarvam spend limit") as refused:
            voice.transcribe(VOICE)
    assert refused.value.limit == CASE_LIMIT
    with guard.for_case("case-2"):
        voice.transcribe(VOICE)  # another maker's case has its own limit
    voice.transcribe(VOICE)  # and a call made for no case counts only to the day
    assert sarvam.calls == ["stt"] * 6 and guard.spent_today() == 6 * STT_PAISE_PER_CALL


def test_a_refused_call_charges_neither_the_day_nor_the_case(database):
    guard, sarvam = guard_for(database, "25", case_rupees="0.50"), FakeSarvam()
    with guard.for_case("case-1"):
        with pytest.raises(BudgetReached):
            ReadCharge(guard)(1)  # 100 paise is over the case's 50
        GuardedVoice(sarvam, guard).transcribe(VOICE)  # 25 paise still fits
    assert guard.spent_today() == STT_PAISE_PER_CALL and sarvam.calls == ["stt"]


def test_a_cases_limit_lasts_past_midnight_while_the_day_starts_again(database):
    clock = Clock(datetime(2026, 12, 3, 18, 29, tzinfo=UTC))  # 11:59 pm in India
    guard, sarvam = guard_for(database, "0.25", clock, case_rupees="0.25"), FakeSarvam()
    voice = GuardedVoice(sarvam, guard)
    with guard.for_case("case-1"):
        voice.transcribe(VOICE)
    clock.now += timedelta(minutes=1)  # a new day in India: the day's cap starts again, her case's limit does not
    with guard.for_case("case-1"), pytest.raises(BudgetReached) as refused:
        voice.transcribe(VOICE)
    assert refused.value.limit == CASE_LIMIT
    with guard.for_case("case-2"):
        voice.transcribe(VOICE)
    assert sarvam.calls == ["stt", "stt"]


def test_the_day_cap_still_holds_inside_a_case(database):
    guard = guard_for(database, "0.25", case_rupees="25")
    with guard.for_case("case-1"):
        GuardedVoice(FakeSarvam(), guard).transcribe(VOICE)
        with pytest.raises(BudgetReached) as refused:
            GuardedVoice(FakeSarvam(), guard).transcribe(VOICE)
    assert refused.value.limit == DAY_LIMIT


def test_without_a_case_limit_a_case_spends_up_to_the_days_cap(database):
    guard = guard_for(database, "0.50")
    with guard.for_case("case-1"):
        for _ in range(2):
            GuardedVoice(FakeSarvam(), guard).transcribe(VOICE)
    assert guard.spent_today() == 2 * STT_PAISE_PER_CALL


def test_the_case_is_forgotten_when_her_turn_ends_even_on_a_failure(database):
    guard = guard_for(database, "25", case_rupees="0.25")
    with pytest.raises(RuntimeError), guard.for_case("case-1"):
        GuardedVoice(FakeSarvam(), guard).transcribe(VOICE)  # her case's whole limit
        raise RuntimeError("her turn failed")
    GuardedVoice(FakeSarvam(), guard).transcribe(VOICE)  # after it, a call is for no case: only the day counts
    assert guard.spent_today() == 2 * STT_PAISE_PER_CALL


def test_workers_handling_two_makers_at_once_each_charge_their_own_case(database):
    guard, start, refused = guard_for(database, "25", case_rupees="0.50"), threading.Barrier(2), []

    def turn(case_id: str) -> None:
        with guard.for_case(case_id):
            start.wait()
            for _ in range(3):
                try:
                    guard.charge("sarvam_stt", STT_PAISE_PER_CALL)
                except BudgetReached as error:
                    refused.append((case_id, error.limit))

    workers = [threading.Thread(target=turn, args=(case_id,)) for case_id in ("case-1", "case-2")]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    assert sorted(refused) == [("case-1", CASE_LIMIT), ("case-2", CASE_LIMIT)]  # each case: two calls, then its limit
    assert guard.spent_today() == 4 * STT_PAISE_PER_CALL


def test_the_ledger_keeps_each_cases_share_beside_the_days_total(database):
    ledger = SqliteSpend(database, clock=Clock())
    ledger.charge("sarvam_tts", 30, "case-1")
    ledger.charge("sarvam_tts", 20, "case-1")
    ledger.charge("sarvam_stt", 25, "case-2")
    ledger.charge("sarvam_translate", 10)  # for no case
    assert (ledger.spent_on_case("case-1"), ledger.spent_on_case("case-2"), ledger.spent_on_case("case-3")) == (50, 25, 0)
    assert ledger.spent_since(NOON_IST - timedelta(hours=1)) == 85


def test_a_read_is_charged_a_page_a_photo_for_each_job_it_sends(database):
    guard = guard_for(database, "25")
    charge = ReadCharge(guard)
    charge(2)
    charge(2)  # the reader's second job, sent only when the first result was unusable
    assert guard.spent_today() == 4 * DOC_AI_PAISE_PER_PAGE

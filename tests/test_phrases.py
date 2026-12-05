"""Fixed messages are translated and spoken once per language, then kept. Nothing of hers is ever kept."""
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from angatlo.agent.events import Button, Say
from angatlo.agent.messages import GUIDE, MESSAGES
from angatlo.runtime.compose import compose
from angatlo.runtime.phrases import FIXED_TEXTS, KeptPhrases
from angatlo.runtime.ports import Media, PermanentError, TemporaryError
from angatlo.runtime.spend import GuardedVoice, SpendGuard
from angatlo.runtime.sqlite_store import Database, Forgotten, SqlitePhrases, SqliteSpend

MP3 = "bulbul:v3/priya/mp3"
NOON_IST = datetime(2026, 12, 3, 6, 30, tzinfo=UTC)
KANNADA_VEG = "ಇದು ಸಸ್ಯಾಹಾರಿ ಆಹಾರವೇ?"  # "Is this food vegetarian?", as the team writes it


class FakeSarvam:
    """Translates by tagging the text with the language, speaks it as bytes, and notes every paid call."""

    def __init__(self, translation=lambda text, target: f"[{target}] {text}", voice_type: str = "audio/mpeg") -> None:
        self.translations: list[tuple[str, str]] = []
        self.voices: list[tuple[str, str]] = []
        self._translation = translation
        self._voice_type = voice_type

    def translate(self, text: str, source: str, target: str) -> str:
        if source == target:
            return text
        self.translations.append((text, target))
        return self._translation(text, target)

    def speak(self, text: str, language: str) -> Media:
        self.voices.append((text, language))
        return Media("", self._voice_type, f"{language}:{text}".encode())

    def transcribe(self, audio: Media):
        raise AssertionError("not used here")

    def check_audio(self, audio: Media) -> None: ...

    def check_speech(self, text: str, language: str) -> None: ...

    def check_translation(self, text: str, source: str, target: str) -> None: ...


class BrokenStore:
    """A store whose database is failing: every read and write raises."""

    def __getattr__(self, name):
        def fail(*args):
            raise TemporaryError("SQLite: database is locked")
        return fail


@pytest.fixture
def database(tmp_path):
    opened = Database(tmp_path / "angatlo.db")
    yield opened
    opened.close()


def kept_with(database: Database, sarvam, voice: str = MP3) -> KeptPhrases:
    return KeptPhrases(sarvam, sarvam, SqlitePhrases(database), voice=voice)


def count(database: Database, table: str) -> int:
    [(rows,)] = database.rows(f"SELECT COUNT(*) FROM {table}")
    return rows


def test_only_catalogue_texts_with_nothing_to_fill_in_are_fixed():
    assert MESSAGES[GUIDE] in FIXED_TEXTS and MESSAGES["welcome_consent"] in FIXED_TEXTS
    assert MESSAGES["btn_yes"] in FIXED_TEXTS  # button titles too
    assert MESSAGES["readback"] not in FIXED_TEXTS  # "{value}" is filled with her answer
    assert MESSAGES["helper_takes_over"] not in FIXED_TEXTS


def test_a_fixed_message_is_translated_once_for_each_language(database):
    sarvam = FakeSarvam()
    kept, guide = kept_with(database, sarvam), MESSAGES[GUIDE]
    assert kept.translate(guide, "en-IN", "kn-IN") == kept.translate(guide, "en-IN", "kn-IN") == f"[kn-IN] {guide}"
    kept.translate(guide, "en-IN", "te-IN")
    assert sarvam.translations == [(guide, "kn-IN"), (guide, "te-IN")]


def test_its_voice_note_is_made_once_for_each_language_and_voice(database):
    sarvam = FakeSarvam()
    kept = kept_with(database, sarvam)
    words = kept.translate(MESSAGES["ask_veg"], "en-IN", "kn-IN")
    assert kept.speak(words, "kn-IN") == kept.speak(words, "kn-IN") == Media("", "audio/mpeg",
                                                                             f"kn-IN:{words}".encode())
    assert sarvam.voices == [(words, "kn-IN")]
    kept_with(database, sarvam, voice="bulbul:v3/priya/opus").speak(words, "kn-IN")  # WhatsApp's voice: made anew
    assert len(sarvam.voices) == 2


def test_an_mp3_made_when_opus_was_asked_for_is_not_kept_under_the_opus_voice(database):
    """CodeRabbit, 5 Dec: Sarvam's opus can fall back to mp3 (adapters/sarvam.py). Kept under the opus voice, that mp3
    would go out in place of WhatsApp's voice note in every chat after, even once opus worked again."""
    sarvam = FakeSarvam()  # speaks mp3 only, as Sarvam does once its opus has failed
    kept = kept_with(database, sarvam, voice="bulbul:v3/priya/opus")
    words = kept.translate(MESSAGES["ask_veg"], "en-IN", "kn-IN")
    assert kept.speak(words, "kn-IN").mime_type == "audio/mpeg"  # she still hears it
    kept.speak(words, "kn-IN")
    assert len(sarvam.voices) == 2 and count(database, "phrase_voices") == 0


def test_an_mp3_kept_under_the_opus_voice_before_that_check_is_made_again_in_opus_and_replaced(database):
    """CodeRabbit on #8, 5 Dec: a voice note kept before the check above may be an mp3 under the opus voice, and it
    was still sent in every chat. It now counts as not kept: opus is made once more and takes its place."""
    opus, sarvam = "bulbul:v3/priya/opus", FakeSarvam(voice_type="audio/ogg")  # Sarvam's opus works again
    kept, store = kept_with(database, sarvam, voice=opus), SqlitePhrases(database)
    words = kept.translate(MESSAGES["ask_veg"], "en-IN", "kn-IN")
    store.keep_voice(words, "kn-IN", opus, Media("", "audio/mpeg", b"an mp3 kept before 5 Dec"))
    assert kept.speak(words, "kn-IN").mime_type == kept.speak(words, "kn-IN").mime_type == "audio/ogg"
    assert len(sarvam.voices) == 1  # made once, then kept in the old one's place
    assert store.voice(words, "kn-IN", opus).mime_type == "audio/ogg" and count(database, "phrase_voices") == 1


def test_kept_phrases_outlast_a_restart(tmp_path):
    sarvam = FakeSarvam()
    for _ in range(2):  # the second database is the bot after a restart
        database = Database(tmp_path / "angatlo.db")
        kept = kept_with(database, sarvam)
        kept.speak(kept.translate(MESSAGES["ask_veg"], "en-IN", "hi-IN"), "hi-IN")
        database.close()
    assert len(sarvam.translations) == len(sarvam.voices) == 1


def test_her_own_words_are_never_kept(database):
    sarvam = FakeSarvam()
    kept = kept_with(database, sarvam)
    for _ in range(2):
        kept.translate("ನನ್ನ ಮಾವಿನಕಾಯಿ ಉಪ್ಪಿನಕಾಯಿ", "kn-IN", "en-IN")
        kept.translate(MESSAGES["btn_yes"], "kn-IN", "en-IN")  # even a catalogue text, when it comes from her
    assert len(sarvam.translations) == 4 and count(database, "phrase_translations") == 0


def test_a_message_with_her_details_is_never_kept(database):
    sarvam = FakeSarvam()
    kept = kept_with(database, sarvam)
    readback = MESSAGES["readback"].format(value="Lakshmi's mango pickle, 200 g")
    for _ in range(2):
        kept.speak(kept.translate(readback, "en-IN", "kn-IN"), "kn-IN")
    assert len(sarvam.translations) == len(sarvam.voices) == 2
    assert count(database, "phrase_translations") == count(database, "phrase_voices") == 0


def test_a_translation_that_lost_a_number_or_a_command_is_not_kept(database):
    """compose sends the English instead (keeps_fixed), so the next chat asks Sarvam again."""
    sarvam = FakeSarvam(translation=lambda text, target: "ಸಹಾಯಕ್ಕಾಗಿ ಬರೆಯಿರಿ")  # no "/help", no 1. to 4.
    kept = kept_with(database, sarvam)
    for _ in range(2):
        kept.translate(MESSAGES[GUIDE], "en-IN", "kn-IN")
    assert len(sarvam.translations) == 2 and count(database, "phrase_translations") == 0


def test_a_failed_translation_keeps_nothing(database):
    class Down(FakeSarvam):
        def translate(self, text: str, source: str, target: str) -> str:
            raise PermanentError("Sarvam translate: refused")

    with pytest.raises(PermanentError):
        kept_with(database, Down()).translate(MESSAGES["ask_veg"], "en-IN", "kn-IN")
    assert count(database, "phrase_translations") == 0


def test_a_failing_store_never_stops_a_reply():
    sarvam = FakeSarvam()
    kept = KeptPhrases(sarvam, sarvam, BrokenStore(), voice=MP3)
    words = kept.translate(MESSAGES["ask_veg"], "en-IN", "kn-IN")
    assert words == f"[kn-IN] {MESSAGES['ask_veg']}"
    assert kept.speak(words, "kn-IN").data == f"kn-IN:{words}".encode()


def test_the_second_chat_pays_nothing_for_the_guide_and_the_consent_question(database):
    guard = SpendGuard(SqliteSpend(database, clock=lambda: NOON_IST), Decimal("25"), clock=lambda: NOON_IST)
    voice = GuardedVoice(FakeSarvam(), guard)
    kept = KeptPhrases(voice, voice, SqlitePhrases(database), voice=MP3)
    consent = Say("welcome_consent", buttons=(Button("CONSENT:yes", "btn_yes"), Button("CONSENT:no", "btn_no")))

    def first_messages() -> None:
        for say in (Say(GUIDE), consent):
            kept.speak(compose(say, "kn-IN", kept).body, "kn-IN")

    first_messages()
    first_chat = guard.spent_today()
    first_messages()
    assert first_chat > 0 and guard.spent_today() == first_chat


def test_the_teams_correction_is_sent_instead_of_sarvams_and_its_voice_note_is_made_once(database):
    """The team's language review (cli/phrases.py) corrects what Sarvam made; the bot sends the correction."""
    sarvam, veg = FakeSarvam(), MESSAGES["ask_veg"]
    kept = kept_with(database, sarvam)
    kept.translate(veg, "en-IN", "kn-IN")  # Sarvam's, kept
    SqlitePhrases(database).correct([(veg, "kn-IN", KANNADA_VEG)])
    assert compose(Say("ask_veg"), "kn-IN", kept).body == KANNADA_VEG
    for _ in range(2):
        kept.speak(KANNADA_VEG, "kn-IN")
    assert len(sarvam.translations) == 1 and sarvam.voices == [(KANNADA_VEG, "kn-IN")]


def test_a_message_corrected_again_takes_the_newer_words_in_that_language_only(database):
    store, veg = SqlitePhrases(database), MESSAGES["ask_veg"]
    store.correct([(veg, "kn-IN", "ಸಸ್ಯಾಹಾರಿ?")])
    store.correct([(veg, "kn-IN", KANNADA_VEG)])
    assert store.translation(veg, "kn-IN") == store.correction(veg, "kn-IN") == KANNADA_VEG
    assert store.translation(veg, "te-IN") is None and store.correction(veg, "te-IN") is None


def test_corrections_are_saved_all_together_or_not_at_all(database):
    store = SqlitePhrases(database)
    with pytest.raises(PermanentError):  # the second has no words: SQLite refuses it, and the first goes too
        store.correct([(MESSAGES["ask_veg"], "kn-IN", KANNADA_VEG), (MESSAGES["btn_yes"], "kn-IN", "")])
    assert count(database, "phrase_corrections") == 0


def test_forgetting_a_language_drops_sarvams_translations_and_voices_but_keeps_the_teams(database):
    """After Sarvam changes its translation model, say: each is asked for again the next time it is sent."""
    sarvam, store = FakeSarvam(), SqlitePhrases(database)
    kept = kept_with(database, sarvam)
    for language in ("kn-IN", "te-IN"):
        kept.speak(kept.translate(MESSAGES["ask_shelf_days"], "en-IN", language), language)
    store.correct([(MESSAGES["ask_veg"], "kn-IN", KANNADA_VEG)])
    kept.speak(KANNADA_VEG, "kn-IN")
    assert store.forget("kn-IN") == Forgotten(translations=1, voices=1, corrections=0)
    assert store.translation(MESSAGES["ask_shelf_days"], "kn-IN") is None
    assert store.translation(MESSAGES["ask_veg"], "kn-IN") == KANNADA_VEG and store.is_translation(KANNADA_VEG, "kn-IN")
    assert store.translation(MESSAGES["ask_shelf_days"], "te-IN") is not None  # another language's stay
    assert store.forget("kn-IN", corrections=True) == Forgotten(translations=0, voices=1, corrections=1)
    assert count(database, "phrase_voices") == 1  # the Telugu one

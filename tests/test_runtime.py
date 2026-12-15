"""The demo journey end to end: the real decision core, answer parser and ONDC listing check,
with every outside service (WhatsApp, Sarvam, the label reader, the renderer) replaced by a fake."""
import logging
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from label_photos import label_photo
from test_catalogue import (  # noqa: F401 (checked_validator_url is a pytest fixture)
    BUYER_SEARCH,
    ON_SEARCH_KEY,
    SAVITRI,
    SEARCH,
    SEARCH_KEY,
    SELLER_APP,
    checked_validator_url,
    load_json,
    post_to_validator,
)

from angatlo.adapters.photo_check import PhotoCheck
from angatlo.agent.draft import listing_facts
from angatlo.agent.hashing import short
from angatlo.agent.messages import GUIDE, LANGUAGE_HINTS, MESSAGES
from angatlo.agent.planner import price_key
from angatlo.agent.policy import DEFAULT_POLICY
from angatlo.agent.state import Case, Source, Stage, with_fact
from angatlo.catalogue import FoodMark, seller_code
from angatlo.models import LabelReading
from angatlo.runtime.fakes import FakeWorld
from angatlo.runtime.listing import InHouseListingChecker, SellerProfile, catalogue_item, on_search_for
from angatlo.runtime.ports import (
    CASE_LIMIT,
    DAY_LIMIT,
    BudgetReached,
    ConflictError,
    Inbound,
    InboundKind,
    Media,
    PermanentError,
    TemporaryError,
    Transcript,
)

NOW = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
MAKER = "919800000001"
CHECKED = {"fssai_verified": "yes", "fssai_checked": "20123456789012"}  # as the console closes her FSSAI check
SAMBAR = LabelReading(food_name_front="Sambar Podi",
                      ingredients=("Coriander", "Red chilli", "Toor dal", "Chana dal", "Cumin", "Asafoetida"),
                      veg_mark="veg", address_prefix="Manufactured by",
                      address_text="Savitri Home Masala, 7-3 Arundelpet 4th Line, Guntur 522002",
                      net_quantity="200 g", mrp_text="MRP Rs 90", storage="Store in a cool, dry place",
                      languages=("Telugu",))
PROFILE = SellerProfile(
    seller_app=SELLER_APP, shop=SAVITRI,
    image_urls=("https://example.org/angatlo/sambar-front.jpg", "https://example.org/angatlo/sambar-back.jpg"),
    care_name="Savitri Home Masala", care_email="savitri.masala@example.org",
    ean="9521234000013",  # GS1 prefix 952 is reserved for demos and examples, never a real product
)


class Phone:
    """Plays the maker's phone: each call is one WhatsApp message with a fresh message id."""

    def __init__(self, world: FakeWorld) -> None:
        self.world = world
        self.sent = 0

    def _send(self, kind: InboundKind, **fields: str) -> None:
        self.sent += 1
        self.world.runtime.handle(Inbound(message_id=f"wamid.{self.sent}", maker_id=MAKER, kind=kind, **fields))

    def text(self, text: str) -> None:
        self._send(InboundKind.TEXT, text=text)

    def tap(self, button_id: str) -> None:
        self._send(InboundKind.BUTTON, button_id=button_id)

    def photo(self, media_id: str) -> None:
        self._send(InboundKind.IMAGE, media_id=media_id)

    def voice(self, media_id: str, english: str) -> None:
        self.world.stt.will_hear(media_id, Transcript(text="(Telugu speech)", language="te-IN", english=english))
        self._send(InboundKind.AUDIO, media_id=media_id)

    def last_buttons(self) -> list[str]:
        return self.world.messenger.last_buttons(MAKER)


def make_world() -> FakeWorld:
    world = FakeWorld(clock=lambda: NOW, checker=InHouseListingChecker(lambda maker: PROFILE, SEARCH, clock=lambda: NOW))
    world.reader.will_return(SAMBAR)
    world.photo_quality.mark("p1", "blurry")
    return world


def run_demo(world: FakeWorld) -> Phone:
    phone = Phone(world)
    phone.text("hi")
    phone.tap(f"G0:yes:{DEFAULT_POLICY.consent_version}")
    phone.photo("p1")  # blurry: she is asked to retake it, and no AI ever sees it
    phone.photo("p2")
    phone.photo("p3")
    world.runtime.fire_timer(MAKER, "photos_settled")
    phone.tap("A:q_category:spice_mix")
    phone.voice("v0", english="umm")  # misheard once
    phone.voice("v1", english="My FSSAI number is 2012 3456 7890 12")
    phone.tap("RB:yes")
    phone.text("9876543211")
    phone.tap("RB:yes")
    phone.tap("A:q_batch:new")
    phone.text("1/12/2026")
    phone.tap("RB:yes")
    phone.tap("A:q_shelf_basis:own_trial")
    phone.text("120 days")
    phone.tap("RB:yes")
    return phone


def finish_demo(world: FakeWorld, phone: Phone) -> None:
    world.runtime.resolve_handoff(MAKER, "verify_fssai", CHECKED)
    phone.tap(phone.last_buttons()[0])  # G1: approve the label she was sent
    phone.text("40")
    phone.tap("RB:yes")
    phone.text("85")
    phone.tap("RB:yes")
    phone.tap(phone.last_buttons()[0])  # G2: use this price
    phone.voice("v2", english="about 3 lakh rupees a year")
    phone.tap("RB:yes")
    phone.tap("A:q_other_states:no")
    phone.tap("A:q_gst_registered:no")
    phone.tap(phone.last_buttons()[0])  # G3: submit


def test_demo_journey_goes_from_hi_to_a_submitted_listing():
    world = make_world()
    phone = run_demo(world)
    assert world.case(MAKER).stage == Stage.WAITING  # the café helper checks the FSSAI number first
    finish_demo(world, phone)
    case = world.case(MAKER)
    said = world.audit.said(case.case_id)
    assert case.stage == Stage.SUBMITTED
    assert case.submission_ref == "SANDBOX-1"
    assert said[:4] == ["guide", "welcome_consent", "ask_photos", "photo_problem"]
    assert "not_understood" in said and "listing_passes" in said
    assert said[-2:] == ["submitted", "freshness"]
    assert world.batches.kept == [(MAKER, case.case_id, "SP-261203-1530", "2026-12-01", 120, case.label_hash)]
    assert world.reader.calls == [("p2", "p3")]
    assert [h[1] for h in world.handoffs.opened] == ["verify_fssai"]
    assert [k for k in world.messenger.media_kinds(MAKER) if k != "audio/ogg"] == ["image/png", "application/pdf"]
    assert world.meter.total("sarvam_stt", "calls") == 3
    assert case.language == "te-IN"


def test_a_label_that_could_not_be_sent_cannot_be_approved_and_goes_to_a_helper():
    """BUG-02: with both files undelivered she could still approve, and the case reached a submission."""
    world = make_world()
    phone = run_demo(world)
    world.messenger.fail_media_with = TemporaryError("whatsapp 503")
    world.runtime.resolve_handoff(MAKER, "verify_fssai", CHECKED)
    case = world.case(MAKER)
    assert case.stage == Stage.WAITING and "label_delivery" in case.open_handoffs
    assert "label_ready" not in world.audit.said(case.case_id)  # no approve button for a label she never got
    phone.tap(f"G1:{short(case.label_hash)}")  # the very approval that label would have had
    assert world.case(MAKER).stage == Stage.WAITING and world.batches.kept == []
    world.messenger.fail_media_with = None
    made_before = world.renderer.rendered
    world.runtime.resolve_handoff(MAKER, "label_delivery", {})
    assert world.renderer.rendered == made_before + 1  # marking it done makes her label again, then sends it
    assert world.case(MAKER).stage == Stage.LABEL_REVIEW
    assert [k for k in world.messenger.media_kinds(MAKER) if k != "audio/ogg"] == ["image/png", "application/pdf"]
    phone.tap(phone.last_buttons()[0])
    assert len(world.batches.kept) == 1


def test_a_batch_record_that_could_not_be_saved_keeps_the_label_waiting_for_approval():
    """BUG-03: the failed write was only logged, and the case went on to a submission with no batch kept."""
    world = make_world()
    phone = run_demo(world)
    world.runtime.resolve_handoff(MAKER, "verify_fssai", CHECKED)
    world.batches.fail_with = TemporaryError("disk busy")
    phone.tap(phone.last_buttons()[0])
    case = world.case(MAKER)
    said = world.audit.said(case.case_id)
    assert case.stage == Stage.LABEL_REVIEW and world.batches.kept == []
    assert said[-2:] == ["batch_not_saved", "label_ready"] and "ask_unit_cost" not in said
    world.batches.fail_with = None
    phone.tap(phone.last_buttons()[0])
    assert world.case(MAKER).stage == Stage.ASKING and len(world.batches.kept) == 1


def test_a_helper_task_that_could_not_be_opened_does_not_leave_her_waiting_for_nobody():
    """BUG-04: the case moved to waiting on a helper nobody was asked."""
    world = make_world()
    phone = run_demo(world)  # reaches the FSSAI check, whose task is opened
    before = world.case(MAKER)
    world.handoffs.fail_with = TemporaryError("db busy")
    with pytest.raises(TemporaryError):
        world.runtime.resolve_handoff(MAKER, "verify_fssai", {**CHECKED, "fssai_verified": "no"})
    assert world.case(MAKER) == before  # nothing was saved, so the same step can be run again
    world.handoffs.fail_with = None
    world.runtime.resolve_handoff(MAKER, "verify_fssai", {**CHECKED, "fssai_verified": "no"})
    assert [h[1] for h in world.handoffs.opened][-1] == "register_fssai" and phone.sent


def test_a_photo_timer_that_could_not_be_set_is_tried_again_not_lost():
    world = make_world()
    phone = Phone(world)
    phone.text("hi")
    phone.tap(f"G0:yes:{DEFAULT_POLICY.consent_version}")
    world.timers.fail_with = TemporaryError("scheduler down")
    with pytest.raises(TemporaryError):
        phone.photo("p2")
    world.timers.fail_with = None
    world.runtime.handle(Inbound(message_id="wamid.3", maker_id=MAKER, kind=InboundKind.IMAGE, media_id="p2"))
    assert world.timers.scheduled and world.case(MAKER).photo_ids == ("p2",)


def test_a_helper_she_asked_for_before_her_approval_is_not_forgotten_when_her_batch_is_not_saved():
    """Code review of #14, 14 Dec: every open task was dropped with the approval, so nobody waited for her helper."""
    world = make_world()
    phone = run_demo(world)
    world.runtime.resolve_handoff(MAKER, "verify_fssai", CHECKED)
    approve = phone.last_buttons()[0]
    phone.text("helper")
    world.batches.fail_with = TemporaryError("disk busy")
    phone.tap(approve)
    case = world.case(MAKER)
    assert case.stage == Stage.LABEL_REVIEW and case.open_handoffs == {"maker_asked"}
    world.batches.fail_with = None
    phone.tap(approve)
    assert world.case(MAKER).stage == Stage.WAITING and len(world.batches.kept) == 1
    world.runtime.resolve_handoff(MAKER, "maker_asked", {})
    assert world.case(MAKER).pending == "q_unit_cost"


def test_a_task_that_never_went_out_because_her_batch_was_not_saved_is_not_left_open():
    """The step after her approval would open a task for her licence. It is skipped, so no helper will ever close it."""
    world = make_world()
    phone = run_demo(world)
    world.runtime.resolve_handoff(MAKER, "verify_fssai", CHECKED)
    case = world.case(MAKER)
    for name, value in (("unit_cost", "50"), ("selling_price", "85"), ("annual_sales", "30000000"),
                        ("sells_other_states", "no"), ("gst_registered", "yes")):
        case = with_fact(case, name, value, Source.MAKER)
    world.store.save(replace(case, approvals=case.approvals | {f"G2:{price_key(case)}"}), case.version)
    world.batches.fail_with = TemporaryError("disk busy")
    phone.tap(phone.last_buttons()[0])
    case = world.case(MAKER)
    assert case.stage == Stage.LABEL_REVIEW and case.open_handoffs == frozenset()
    world.batches.fail_with = None
    phone.tap(phone.last_buttons()[0])
    assert world.case(MAKER).open_handoffs == {"fssai_licence"}


def test_she_can_answer_a_read_back_by_voice():
    """Live run, 4 Dec: a spoken "Yes, that is correct." to the read-back of her FSSAI number was not understood,
    and she was asked for the number again."""
    world = make_world()
    phone = Phone(world)
    phone.text("hi")
    phone.tap(f"G0:yes:{DEFAULT_POLICY.consent_version}")
    phone.photo("p2")
    world.runtime.fire_timer(MAKER, "photos_settled")
    phone.tap("A:q_category:spice_mix")
    phone.voice("v1", english="My FSSAI number is 2012 3456 7890 12")
    phone.voice("v2", english="Yes, that is correct.")
    case = world.case(MAKER)
    assert case.facts["fssai_number"].value == "20123456789012"
    assert "not_understood" not in world.audit.said(case.case_id)


def test_correct_it_said_at_a_read_back_asks_again_and_saves_nothing():
    """Review, 4 Dec: a spoken "Correct it." counted as a yes, so the number she asked to change was saved."""
    world = make_world()
    phone = Phone(world)
    phone.text("hi")
    phone.tap(f"G0:yes:{DEFAULT_POLICY.consent_version}")
    phone.photo("p2")
    world.runtime.fire_timer(MAKER, "photos_settled")
    phone.tap("A:q_category:spice_mix")
    phone.voice("v1", english="My FSSAI number is 2012 3456 7890 12")
    phone.voice("v2", english="Correct it.")
    case = world.case(MAKER)
    assert ("fssai_number" in case.facts, case.pending, case.proposed) == (False, "q_fssai", None)


def test_her_own_yes_counts_when_its_translation_is_odd():
    """Her typed "ಹೌದು" can come back from translation in words the parser does not know. Her own word still
    says yes."""
    world = make_world()
    world.translator.will_translate("ಹೌದು", "It is so")
    phone = Phone(world)
    phone.text("ನಮಸ್ಕಾರ")
    phone.tap(f"G0:yes:{DEFAULT_POLICY.consent_version}")
    phone.photo("p2")
    world.runtime.fire_timer(MAKER, "photos_settled")
    phone.tap("A:q_category:spice_mix")
    phone.text("20123456789012")
    phone.text("ಹೌದು")
    assert world.case(MAKER).facts["fssai_number"].value == "20123456789012"


def test_a_confirmed_answer_leaves_no_read_back_waiting():
    """Review, 4 Dec: her confirmed price stayed waiting for a yes at the price review. So the engine went on
    reading her replies as a yes or no to a read-back that was long gone."""
    world = make_world()
    phone = run_demo(world)
    world.runtime.resolve_handoff(MAKER, "verify_fssai", CHECKED)
    phone.tap(phone.last_buttons()[0])  # G1: approve the label she was sent
    phone.text("40")
    phone.tap("RB:yes")
    phone.text("85")
    phone.tap("RB:yes")
    case = world.case(MAKER)
    assert (case.stage, case.proposed) == (Stage.PRICE_REVIEW, None)


@pytest.mark.ondc_live
def test_official_ondc_validator_accepts_the_listing_the_conversation_built(checked_validator_url):  # noqa: F811
    """The headline claim, end to end: run the whole demo conversation, then post the listing it
    produced to ONDC's official log-validation-utility (opt-in: pytest -m ondc_live)."""
    world = make_world()
    finish_demo(world, run_demo(world))
    envelope = on_search_for(listing_facts(world.case(MAKER)), PROFILE, SEARCH, NOW)
    reply = post_to_validator(checked_validator_url, {SEARCH_KEY: load_json(BUYER_SEARCH), ON_SEARCH_KEY: envelope})
    assert reply.get("success") is True, reply
    assert reply["response"]["report"] == {}


def test_a_maker_who_writes_in_kannada_is_answered_in_kannada():
    """2 Dec: replies stayed English until her first voice note, and typing Kannada changed nothing; the
    presentation is in Bengaluru."""
    world = make_world()
    Phone(world).text("ನನ್ನ ಆಹಾರ ಲೇಬಲ್ ಪರಿಶೀಲಿಸಿ")  # the Kannada suggested first message
    assert world.case(MAKER).language == "kn-IN"
    assert {target for _, _, target in world.translator.calls} == {"kn-IN"}  # her welcome went out in Kannada
    assert world.tts.languages == {"kn-IN"}


def test_her_typed_kannada_is_read_through_translation_but_only_after_she_agrees():
    world = make_world()
    world.translator.will_translate("ಉಪ್ಪಿನಕಾಯಿ", "pickle")
    phone = Phone(world)
    phone.text("ನಮಸ್ಕಾರ")
    assert not [call for call in world.translator.calls if call[1] == "kn-IN"]  # none of her words left yet
    phone.tap(f"G0:yes:{DEFAULT_POLICY.consent_version}")
    phone.photo("p2")
    world.runtime.fire_timer(MAKER, "photos_settled")
    phone.text("ಉಪ್ಪಿನಕಾಯಿ")  # "pickle", typed in Kannada
    assert world.case(MAKER).fact("category") == "pickle"
    assert ("ಉಪ್ಪಿನಕಾಯಿ", "kn-IN", "en-IN") in world.translator.calls


def test_english_words_or_numbers_typed_in_a_kannada_chat_keep_it_in_kannada():
    world = make_world()
    phone = Phone(world)
    phone.text("ನಮಸ್ಕಾರ")
    phone.text("ok 200 g")
    assert world.case(MAKER).language == "kn-IN"


def test_a_maker_who_writes_in_marathi_is_answered_in_marathi_and_a_short_answer_keeps_it():
    """Marathi and Hindi share a script, and the web chat's "more languages" offers both."""
    world = make_world()
    phone = Phone(world)
    phone.text("माझे फूड लेबल तपासा")
    assert world.case(MAKER).language == "mr-IN"
    assert {target for _, _, target in world.translator.calls} == {"mr-IN"}
    phone.text("मसाला")  # the same word in Hindi and Marathi
    assert world.case(MAKER).language == "mr-IN"


def test_a_kannada_voice_note_sets_her_language_as_before():
    world = make_world()
    phone = Phone(world)
    phone.text("hi")
    phone.tap(f"G0:yes:{DEFAULT_POLICY.consent_version}")
    world.stt.will_hear("v-kn", Transcript(text="(Kannada speech)", language="kn-IN", english="hello"))
    phone._send(InboundKind.AUDIO, media_id="v-kn")
    assert world.case(MAKER).language == "kn-IN" and "kn-IN" in world.tts.languages


def test_her_first_message_gets_the_guide_with_a_line_in_each_language_then_the_consent_question():
    world = make_world()
    Phone(world).text("hi")
    guide, consent = world.messenger.texts(MAKER)
    assert guide.startswith(MESSAGES[GUIDE]) and all(line in guide for line in LANGUAGE_HINTS.values())
    assert consent == MESSAGES["welcome_consent"]


def test_help_in_a_kannada_chat_sends_the_guide_in_kannada_then_her_step():
    world = make_world()
    phone = Phone(world)
    phone.text("ನಮಸ್ಕಾರ")
    phone.tap(f"G0:yes:{DEFAULT_POLICY.consent_version}")
    phone.text("/help")
    case = world.case(MAKER)
    assert world.audit.said(case.case_id)[-2:] == ["guide", "ask_photos"]
    assert (MESSAGES[GUIDE], "en-IN", "kn-IN") in world.translator.calls
    assert (case.stage, case.language) == (Stage.PHOTOS, "kn-IN")


@pytest.mark.parametrize("command, reply, handoffs", [
    ("/delete", "confirm_delete", []), ("/helper", "human_requested", ["maker_asked"])])
def test_the_delete_and_helper_commands_work_as_the_words_do(command, reply, handoffs):
    world = make_world()
    phone = Phone(world)
    phone.text("hi")
    phone.tap(f"G0:yes:{DEFAULT_POLICY.consent_version}")
    phone.text(command)
    assert world.audit.said(world.case(MAKER).case_id)[-1] == reply
    assert [opened[1] for opened in world.handoffs.opened] == handoffs


def test_the_new_chat_command_deletes_nothing_on_whatsapp_where_no_page_has_asked_her_first():
    world = make_world()
    phone = Phone(world)
    phone.text("hi")
    phone.tap(f"G0:yes:{DEFAULT_POLICY.consent_version}")
    before = world.case(MAKER).case_id
    phone.text("/new")
    assert (world.case(MAKER).case_id, world.case(MAKER).stage) == (before, Stage.PHOTOS)


def test_the_language_command_works_on_whatsapp_too():
    world = make_world()
    phone = Phone(world)
    phone.text("ನಮಸ್ಕಾರ")
    phone.text("/language en-IN")
    assert world.case(MAKER).language == "en-IN"


def test_replies_after_a_voice_note_are_spoken_in_her_language():
    world = make_world()
    run_demo(world)
    assert "audio/ogg" in world.messenger.media_kinds(MAKER)
    assert world.tts.languages == {"te-IN"}


def test_the_same_webhook_message_twice_is_handled_once():
    world = make_world()
    message = Inbound(message_id="wamid.X", maker_id=MAKER, kind=InboundKind.TEXT, text="hi")
    world.runtime.handle(message)
    world.runtime.handle(message)
    assert world.audit.said(world.case(MAKER).case_id) == ["guide", "welcome_consent"]


def test_label_reader_failing_twice_hands_over_to_a_helper():
    world = make_world()
    world.reader.will_return(TemporaryError("timeout"), TemporaryError("timeout"))
    phone = Phone(world)
    phone.text("hi")
    phone.tap(f"G0:yes:{DEFAULT_POLICY.consent_version}")
    phone.photo("p2")
    world.runtime.fire_timer(MAKER, "photos_settled")
    assert world.case(MAKER).stage == Stage.WAITING
    assert [h[1] for h in world.handoffs.opened] == ["unreadable_label"]
    # CodeRabbit, 5 Dec: the guard charges each read before it runs, so a read that failed is metered too
    assert world.meter.total("label_reader", "photos") == 2


def test_photos_that_could_not_be_fetched_are_not_metered_as_read(monkeypatch):
    def gone(media_id: str) -> Media:
        raise TemporaryError("media expired")

    world = make_world()
    phone = Phone(world)
    phone.text("hi")
    phone.tap(f"G0:yes:{DEFAULT_POLICY.consent_version}")
    phone.photo("p2")
    monkeypatch.setattr(world.messenger, "fetch_media", gone)  # gone by the time it is read: nothing reached Sarvam
    world.runtime.fire_timer(MAKER, "photos_settled")
    assert [h[1] for h in world.handoffs.opened] == ["unreadable_label"]
    assert world.meter.total("label_reader", "photos") == 0


def test_a_voice_note_not_heard_for_a_passing_reason_runs_again_instead_of_not_understood(monkeypatch):
    """Code review, 6 Dec: Sarvam busy while hearing her voice note told her she was not understood, and the
    server's retry (run_or_give_up) never ran. The failure now goes up, so her message runs again."""
    world = make_world()
    phone = Phone(world)
    phone.text("hi")
    phone.tap(f"G0:yes:{DEFAULT_POLICY.consent_version}")
    world.stt.will_hear("v1", Transcript(text="(Telugu speech)", language="te-IN", english="hello"))
    hear, busy = world.stt.transcribe, [TemporaryError("Sarvam STT: HTTP 503")]

    def busy_once(audio: Media) -> Transcript:
        if busy:
            raise busy.pop()
        return hear(audio)

    monkeypatch.setattr(world.stt, "transcribe", busy_once)
    voice = Inbound(message_id="wamid.v1", maker_id=MAKER, kind=InboundKind.AUDIO, media_id="v1")
    with pytest.raises(TemporaryError):
        world.runtime.handle(voice)
    assert "not_understood" not in world.audit.said(world.case(MAKER).case_id)
    world.runtime.handle(voice)  # the server's next run: her message was let go, so it runs, once
    assert world.meter.total("sarvam_stt", "calls") == 1


@pytest.mark.parametrize("words", ["voice note", "typed Kannada"])
def test_a_meter_that_fails_after_sarvam_answered_keeps_her_words_and_pays_once(words, monkeypatch, caplog):
    """CodeRabbit on #9: once a read that failed for a passing reason ran her message again, a meter that failed after
    Sarvam had heard or translated her words (SQLite busy) ran her message again too, and paid Sarvam twice for the
    same words. That meter failure is now logged instead: her words are in hand, so her turn goes on."""
    world = make_world()
    world.translator.will_translate("ಉಪ್ಪಿನಕಾಯಿ", "pickle")
    phone = Phone(world)
    phone.text("hi")
    phone.tap(f"G0:yes:{DEFAULT_POLICY.consent_version}")
    phone.photo("p2")
    world.runtime.fire_timer(MAKER, "photos_settled")
    meter, busy = world.meter.record, ["sarvam_stt" if words == "voice note" else "sarvam_translate"]
    hear, heard = world.stt.transcribe, []

    def busy_once(case_id: str, service: str, unit: str, quantity: float) -> None:
        if service in busy:  # the first: her own words, before any reply is translated
            busy.remove(service)
            raise TemporaryError("SQLite: SQLITE_BUSY")
        meter(case_id, service, unit, quantity)

    def hearing(audio: Media) -> Transcript:
        heard.append(audio.media_id)
        return hear(audio)

    monkeypatch.setattr(world.meter, "record", busy_once)
    monkeypatch.setattr(world.stt, "transcribe", hearing)
    if words == "voice note":
        phone.voice("v1", english="pickle")  # it does not raise, so the server does not run it again
    else:
        phone.text("ಉಪ್ಪಿನಕಾಯಿ")
    assert world.case(MAKER).fact("category") == "pickle"
    paid = heard if words == "voice note" else [call for call in world.translator.calls if call[1] == "kn-IN"]
    assert len(paid) == 1
    [failed] = [record for record in caplog.records if record.getMessage() == "outside call failed"]
    assert (failed.call, failed.error) == ("meter", "TemporaryError")


def test_a_failed_whatsapp_send_does_not_lose_her_turn():
    world = make_world()
    world.messenger.fail_sends_with = TemporaryError("whatsapp 503")
    Phone(world).text("hi")
    case = world.case(MAKER)
    assert case.stage == Stage.CONSENT
    assert world.audit.rows[-1][1:] == ("say_failed", "welcome_consent")


def test_the_translation_meter_counts_every_character_given_to_translation():
    """CodeRabbit, 5 Dec: the meter took each reply's translated length, without its button titles, and nothing for a
    reply that then failed to send, while Sarvam charges for every English text it is given (runtime/spend.py)."""
    world = make_world()
    run_demo(world)  # in Telugu: her words, each reply and its buttons go to translation
    world.messenger.fail_sends_with = TemporaryError("WhatsApp: 503")
    world.runtime.resolve_handoff(MAKER, "verify_fssai", CHECKED)  # its replies are translated, then not sent
    assert world.audit.rows[-1][1] == "say_failed"
    given = sum(len(text) for text, _, _ in world.translator.calls)
    assert world.meter.total("sarvam_translate", "characters") == given > 0


def test_nothing_is_written_or_spent_for_a_maker_this_channel_cannot_reach():
    """A WhatsApp maker while the web chat runs, say. Whatever moves her case on (here a café helper closing
    her task), no reply is translated, spoken or sent, so none costs anything; her timeline says why."""
    world = make_world()
    run_demo(world)  # in Telugu, from her voice notes: each reply would be translated and spoken
    world.messenger.unreachable.add(MAKER)
    sent, translated, audited = len(world.messenger.outbox), len(world.translator.calls), len(world.audit.rows)
    spoken = world.meter.total("sarvam_tts", "characters")
    world.runtime.resolve_handoff(MAKER, "verify_fssai", CHECKED)
    assert world.case(MAKER).stage == Stage.LABEL_REVIEW  # her case moved on and her label was made...
    assert (len(world.messenger.outbox), len(world.translator.calls)) == (sent, translated)  # ...but not sent
    assert world.meter.total("sarvam_tts", "characters") == spoken
    assert {kind for _, kind, _ in world.audit.rows[audited:]} == {"event", "say_unreachable"}


def test_an_unexpected_failure_frees_the_message_for_a_retry():
    world = make_world()
    message = Inbound(message_id="wamid.R", maker_id=MAKER, kind=InboundKind.TEXT, text="hi")
    real_save = world.store.save

    def conflict(case, expected_version):
        raise ConflictError(case.case_id)

    world.store.save = conflict
    with pytest.raises(ConflictError):
        world.runtime.handle(message)
    world.store.save = real_save
    world.runtime.handle(message)  # the retry runs; it is not dropped as a duplicate
    assert world.case(MAKER).stage == Stage.CONSENT


def test_the_real_photo_check_sends_a_blurry_photo_back_before_any_ai_sees_it():
    world = FakeWorld(clock=lambda: NOW, photo_quality=PhotoCheck())
    world.reader.will_return(SAMBAR)
    world.messenger.media.update({"p1": Media("p1", "image/jpeg", label_photo(blur=3)),
                                  "p2": Media("p2", "image/jpeg", label_photo()),
                                  "p3": Media("p3", "image/jpeg", label_photo(1200, 1600, seed=2))})
    phone = Phone(world)
    phone.text("hi")
    phone.tap(f"G0:yes:{DEFAULT_POLICY.consent_version}")
    for photo in ("p1", "p2", "p3"):
        phone.photo(photo)
    world.runtime.fire_timer(MAKER, "photos_settled")
    assert world.audit.said(world.case(MAKER).case_id)[:4] == ["guide", "welcome_consent", "ask_photos",
                                                               "photo_problem"]
    assert world.messenger.texts(MAKER)[3].startswith("This photo is blurry.")
    assert world.reader.calls == [("p2", "p3")]  # only the sharp photos reach the label reader


def test_an_unexpected_failure_is_logged_by_type_and_place_never_with_her_words(caplog):
    world = make_world()

    def broken(case, expected_version):
        raise ValueError("invalid literal for int(): 'my secret recipe'")

    world.store.save = broken
    with pytest.raises(ValueError):
        world.runtime.handle(Inbound(message_id="wamid.L", maker_id=MAKER, kind=InboundKind.TEXT, text="hi"))
    record = next(r for r in caplog.records if r.getMessage() == "message failed")
    assert record.error == "ValueError" and "test_runtime.py" in record.where and record.exc_info is None
    assert "secret recipe" not in caplog.text


def test_a_voice_note_before_consent_is_never_transcribed():
    world = make_world()
    Phone(world).voice("v9", english="my name is Savitri")
    assert world.meter.total("sarvam_stt", "calls") == 0
    assert world.audit.said(world.case(MAKER).case_id) == ["guide", "welcome_consent"]


def test_after_she_says_no_nothing_she_sends_leaves_this_laptop():
    """Review, 2 Dec: "No" at the start leaves her case CLOSED, and she has still not agreed. Her next message
    gets the guide again; her voice is not transcribed and her Kannada is not sent to be translated."""
    world = make_world()
    phone = Phone(world)
    phone.text("hi")
    phone.tap("G0:no")
    phone.voice("v9", english="my name is Savitri")
    phone.tap("G0:no")
    phone.text("ನನ್ನ ಆಹಾರ ಲೇಬಲ್ ಪರಿಶೀಲಿಸಿ")
    assert world.meter.total("sarvam_stt", "calls") == 0
    assert not [call for call in world.translator.calls if call[1] == "kn-IN"]
    assert world.audit.said(world.case(MAKER).case_id) == ["guide", "welcome_consent", "goodbye"] * 2 + [
        "guide", "welcome_consent"]


def test_a_helper_resolving_twice_does_not_reset_her_case():
    world = make_world()
    run_demo(world)
    world.runtime.resolve_handoff(MAKER, "verify_fssai", CHECKED)
    stage = world.case(MAKER).stage
    world.runtime.resolve_handoff(MAKER, "verify_fssai", CHECKED)
    assert world.case(MAKER).stage == stage == Stage.LABEL_REVIEW


def test_her_non_veg_answer_reaches_the_ondc_listing():
    world = make_world()
    finish_demo(world, run_demo(world))
    facts = {**listing_facts(world.case(MAKER)), "veg_mark": "non-veg"}
    assert catalogue_item(facts, PROFILE).food_mark == FoodMark.NON_VEG


def test_a_maker_without_a_barcode_is_listed_with_a_seller_code():
    world = make_world()
    finish_demo(world, run_demo(world))
    no_barcode = replace(PROFILE, ean="")
    facts = listing_facts(world.case(MAKER))
    item = catalogue_item(facts, no_barcode)
    assert item.code == seller_code(item.item_id)
    assert InHouseListingChecker(lambda maker: no_barcode, SEARCH, clock=lambda: NOW).check(MAKER, facts) == ()


def test_a_listing_without_a_fact_names_the_fact_instead_of_crashing():
    checker = InHouseListingChecker(lambda maker: PROFILE, SEARCH, clock=lambda: NOW)
    assert checker.check(MAKER, {"name": "Sambar Podi 200 g"}) == ("common_name",)
    assert checker.check("unknown-maker", {}) in (("common_name",), ("name",))


def test_delete_removes_her_case_after_she_confirms():
    world = make_world()
    phone = Phone(world)
    phone.text("hi")
    phone.text("please delete my data")
    phone.tap("DEL:yes")
    assert world.store.load(MAKER) is None
    assert world.messenger.texts(MAKER)[-1].startswith("Done. Everything about your case is deleted")


def test_a_failed_label_read_is_logged_by_its_error_before_it_is_read_again(caplog):
    """Live test, 1 Dec: the first read failed after two minutes and was read again, and paid for twice,
    with nothing in the log to say so."""
    world = make_world()
    world.reader.will_return(TemporaryError("timeout"), SAMBAR)
    phone = Phone(world)
    phone.text("hi")
    phone.tap(f"G0:yes:{DEFAULT_POLICY.consent_version}")
    phone.photo("p2")
    with caplog.at_level(logging.WARNING, logger="angatlo.runtime.engine"):
        world.runtime.fire_timer(MAKER, "photos_settled")
    [line] = [record for record in caplog.records if record.getMessage() == "label read failed"]
    assert (line.error, line.photos) == ("TemporaryError", 1)
    assert world.reader.calls == [("p2",), ("p2",)]


def test_a_refused_submission_is_logged_by_its_error_and_handed_to_a_helper(caplog):
    world = make_world()
    world.submitter.fail_with = PermanentError("the test seller app refused it")
    phone = run_demo(world)
    with caplog.at_level(logging.WARNING, logger="angatlo.runtime.engine"):
        finish_demo(world, phone)
    [line] = [record for record in caplog.records if record.getMessage() == "listing submit failed"]
    assert line.error == "PermanentError"
    assert [handoff[1] for handoff in world.handoffs.opened] == ["verify_fssai", "listing_error"]
    assert world.case(MAKER).submission_ref is None


def test_today_means_indias_date_after_midnight_in_india():
    """At 1:30 am in India on 4 Dec it is still 3 Dec in UTC, the bot's clock: her "today" is 4 Dec."""
    world = FakeWorld(clock=lambda: datetime(2026, 12, 3, 20, 0, tzinfo=UTC))
    world.store.save(Case(case_id="c9", maker_id=MAKER, stage=Stage.ASKING, pending="q_packing_date"), 0)
    world.runtime.handle(Inbound("wamid.T", MAKER, InboundKind.TEXT, text="today"))
    assert world.case(MAKER).proposed == "2026-12-04"


def test_each_turn_logs_where_her_case_moved_by_names_only(caplog):
    world = make_world()
    with caplog.at_level(logging.INFO, logger="angatlo.runtime.engine"):
        world.runtime.handle(Inbound("wamid.1", MAKER, InboundKind.TEXT, text="hi, my number is 98765 43210"))
    [line] = [record for record in caplog.records if record.getMessage() == "case moved"]
    assert (line.event, line.stage) == ("TextIn", "consent")
    assert "98765" not in caplog.text


def test_every_paid_call_of_a_turn_is_made_for_her_case(monkeypatch):
    """The spend guard counts each paid call against her case's own limit (runtime/spend.py), so every way a turn
    starts (her message, a timer, a helper, a message given up on) opens her case around the calls it makes."""
    world = make_world()
    seen: list[tuple[str, str]] = []
    for service, name in ((world.stt, "transcribe"), (world.tts, "speak"), (world.translator, "translate"),
                          (world.reader, "read")):
        def spy(*args, _real=getattr(service, name), _name=name, **kwargs):
            seen.append((_name, world.spending.current))
            return _real(*args, **kwargs)
        monkeypatch.setattr(service, name, spy)
    phone = run_demo(world)  # her Telugu voice notes: heard, and answered in Telugu, in voice too
    world.runtime.resolve_handoff(MAKER, "verify_fssai", CHECKED)
    world.runtime.give_up(Inbound(message_id="wamid.lost", maker_id=MAKER, kind=InboundKind.TEXT, text="hi"))
    case_id = world.case(MAKER).case_id
    assert {name for name, _ in seen} == {"transcribe", "speak", "translate", "read"}
    assert {case for _, case in seen} == {case_id}
    assert world.spending.entered == [case_id] * (phone.sent + 3)  # her messages, the timer, the helper, the lost one
    assert world.spending.current == ""


def test_a_voice_note_a_spending_limit_refused_asks_her_to_type_instead(monkeypatch):
    def refused(audio: Media) -> Transcript:
        raise BudgetReached("sarvam_stt", CASE_LIMIT)

    world = make_world()
    phone = Phone(world)
    phone.text("hi")
    phone.tap(f"G0:yes:{DEFAULT_POLICY.consent_version}")
    monkeypatch.setattr(world.stt, "transcribe", refused)
    phone.voice("v1", english="my FSSAI number")
    assert world.audit.said(world.case(MAKER).case_id)[-1] == "voice_paused"  # not "say it again slowly"


@pytest.mark.parametrize("limit", [DAY_LIMIT, CASE_LIMIT])
def test_a_read_a_spending_limit_refused_goes_to_a_helper_at_once_and_she_hears_why(limit):
    world = make_world()
    world.reader.will_return(BudgetReached("sarvam_doc_ai", limit), SAMBAR)
    phone = Phone(world)
    phone.text("hi")
    phone.tap(f"G0:yes:{DEFAULT_POLICY.consent_version}")
    phone.photo("p2")
    world.runtime.fire_timer(MAKER, "photos_settled")
    case = world.case(MAKER)
    assert case.stage == Stage.WAITING and world.reader.calls == [("p2",)]  # never read again only to be refused
    assert [(kind, detail) for _, kind, detail in world.handoffs.opened] == [
        ("unreadable_label", {"photos": "1", "budget": limit})]
    assert world.audit.said(case.case_id)[-2:] == ["ai_budget_used", "helper_takes_over"]

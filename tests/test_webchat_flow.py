"""The web chat end to end, as a maker uses it: the real bot in web mode (app.build) on a real SQLite file,
reached through the chat's own routes over https as through the tunnel, with the helper console beside it
(app.console_app). Sarvam is a stand-in that answers as its docs describe, and Edge is a drawer that returns
fixed bytes; tests/test_webchat_page.py drives the page itself in Edge. No network.

Her case: she writes in Kannada, agrees, sends two photos of her sambar powder label, answers by tapping, by
voice and by typing, gets her corrected label, has a helper correct it, and deletes her data."""
import base64
import html
import io
import json
import re
import zipfile
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import partial

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import ExifTags, Image
from test_label_reader import SAMBAR_REPLY
from test_photo_check import phone_photo

from angatlo.agent.messages import FIRST_MESSAGES, MESSAGES
from angatlo.agent.policy import DEFAULT_POLICY
from angatlo.agent.progress import LABEL, LISTING, NOT_STARTED, PHOTOS, QUESTIONS
from angatlo.agent.state import Case, Stage
from angatlo.app import Bot, build, console_app, demo_helper_for, web_chat_for
from angatlo.demo_helper import DemoHelper, DemoNote
from angatlo.runtime.sqlite_store import Database, SqliteAudit
from angatlo.runtime.timers import TimerScheduler
from angatlo.server import create_app
from angatlo.settings import Settings
from angatlo.webchat import COOKIE, maker_for

SITE = "https://angatlo-demo.trycloudflare.com"  # a quick tunnel's name: her phone reaches the bot through it
FROM_THE_PAGE = {"Origin": SITE, "Sec-Fetch-Site": "same-origin"}
DESK = "http://127.0.0.1:8001"  # the helper console, on this laptop only
KANNADA = "kn-IN"
MARK = "ಕ "  # the stand-in's translations into Kannada begin with this, so a test can see each one
CONSENT = f"G0:yes:{DEFAULT_POLICY.consent_version}"
MP3 = b"ID3\x04" + bytes(200)  # how an mp3 from Sarvam begins
WEBM = b"\x1aE\xdf\xa3" + bytes(300)  # how a recording from Chrome on Android begins
PDF = b"%PDF-1.7\n% her label, four to an A4 sheet\n"
CARE = "9876543211"
WHATSAPP_MAKER = "919800000001"
# Her label as the reader copies it. The lines she must give herself are not on it, so she is asked for them.
HER_LABEL = SAMBAR_REPLY | {"fssai_number": "", "consumer_care": "", "batch": "", "mfg_or_pack_date": "",
                            "use_by_or_expiry": ""}
HER_ANSWERS = ["ask_category", "ask_fssai", "readback", "ask_care", "readback", "ask_batch", "batch_made",
               "ask_packing_date", "readback", "ask_shelf_basis", "ask_shelf_days", "readback"]


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 3, 6, 30, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


class Sarvam:
    """Sarvam's API as its docs describe it. A translation comes back marked, so a test can see it was asked
    for; a voice reply is a short mp3; speech to text hears what the test says she said; and Document AI
    reads her label."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.heard: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/translate":
            return httpx.Response(200, json={"translated_text": MARK + json.loads(request.content)["input"]})
        if path == "/text-to-speech":
            return httpx.Response(200, json={"audios": [base64.b64encode(MP3).decode()]})
        if path == "/speech-to-text":
            return httpx.Response(200, json={"transcript": self.heard.pop(0), "language_code": KANNADA})
        if path.endswith("/job/extract"):
            return httpx.Response(200, json={"job_id": "job-1", "status": "pending"})
        if path.endswith("/status"):
            return httpx.Response(200, json={"status": "completed"})
        if path.endswith("/results"):
            sure = {name: {"confidence": 0.95, "sources": []} for name in HER_LABEL if name != "unreadable"}
            return httpx.Response(200, json={"result": HER_LABEL, "annotations": sure})
        return httpx.Response(404, json={"error": "not scripted"})

    def asked(self, service: str) -> list[httpx.Request]:
        """The requests to one of Sarvam's services, named by the last part of its path."""
        return [request for request in self.requests if request.url.path.rsplit("/", 1)[-1] == service]


class Drawer:
    """Stands in for Edge: each label is drawn as a small PNG and a PDF, and its page is kept for the test."""

    def __init__(self) -> None:
        self.pages: list[str] = []

    def start(self) -> None:
        pass

    def close(self) -> None:
        pass

    def draw(self, label_page: str, sheet_page: str) -> tuple[bytes, bytes]:
        self.pages.append(label_page)
        picture = io.BytesIO()
        Image.new("RGB", (60, 40), "white").save(picture, "PNG")
        return picture.getvalue(), PDF


class RunNow:
    def submit(self, key, task):
        task()
        return True


class Web:
    """The bot in web mode on its database file, wired as app._serve wires it: the chat's routes, the timers
    and the helper console."""

    def __init__(self, tmp_path, monkeypatch, settings: Settings | None = None) -> None:
        self.clock, self.sarvam, self.drawer = Clock(), Sarvam(), Drawer()
        monkeypatch.setattr("angatlo.app.EdgeLabelDrawer", lambda **_: self.drawer)
        self.database = Database(tmp_path / "angatlo.db")
        settings = settings or Settings(sarvam_api_key="test-key")  # web mode, the default: no WhatsApp keys at all
        self.bot: Bot = build(settings, self.database, http=httpx.Client(transport=httpx.MockTransport(self.sarvam)),
                              clock=self.clock)
        self.app = create_app(settings, self.bot.runtime, worker=RunNow(), journal=self.bot.journal,
                              reaches=self.bot.messenger.reaches, web=web_chat_for(self.bot, settings))
        self.timers = TimerScheduler(self.bot.timers, RunNow(), fire=self.bot.runtime.fire_timer,
                                     reaches=self.bot.messenger.reaches)
        self.desk = TestClient(console_app(self.bot, settings, RunNow()), base_url=DESK)

    def wait(self, seconds: float) -> int:
        """Time passes and the timers that came due run; how many ran."""
        self.clock.now += timedelta(seconds=seconds)
        return self.timers.tick()

    def task(self, kind: str) -> int:
        [task] = [task for task in self.bot.handoffs.waiting() if task.kind == kind]
        return task.id

    def close_task(self, kind: str, answers: dict[str, str]) -> httpx.Response:
        """A helper closes her task on the console: the form as it opens, with the helper's answers."""
        task_id = self.task(kind)
        action = f"/handoffs/{task_id}/resolve"
        form = form_fields(self.desk.get(f"/handoffs/{task_id}").text, action)
        return self.desk.post(action, data=form | answers, follow_redirects=False)

    def write(self, kind: str, text: str) -> httpx.Response:
        """A helper writes to her from her task's page."""
        task_id = self.task(kind)
        action = f"/handoffs/{task_id}/write"
        form = form_fields(self.desk.get(f"/handoffs/{task_id}").text, action)
        return self.desk.post(action, data=form | {"text": text}, follow_redirects=False)

    def close(self) -> None:
        self.bot.close()
        self.database.close()


class Phone:
    """Her phone on the chat's page: one cookie, and a new id for each message, as the page makes them."""

    def __init__(self, web: Web) -> None:
        self.web, self.client, self.sent = web, TestClient(web.app, base_url=SITE), 0
        assert self.client.get("/").status_code == 200
        self.maker = maker_for(self.client.cookies[COOKIE])

    def say(self, text: str) -> None:
        self._sent(self.client.post("/chat/text", json={"id": self._next(), "text": text}, headers=FROM_THE_PAGE))

    def tap(self, button: str) -> None:
        """She taps the newest button in her chat that this names ("RB:yes" names each read-back's Correct, whose
        id ends in the answer it reads back); the page sends its id and the title she saw."""
        titles = {shown["id"]: shown["title"] for line in self.lines() for shown in line["buttons"]}
        named = [shown for shown in titles if shown == button or shown.startswith(f"{button}:")]
        assert named, f"no {button} button in her chat"
        self._sent(self.client.post("/chat/button", json={"id": self._next(), "button": named[-1],
                                                          "title": titles[named[-1]]}, headers=FROM_THE_PAGE))

    def upload(self, route: str, data: bytes) -> httpx.Response:
        return self.client.post(route, content=data, headers=FROM_THE_PAGE | {
            "X-Angatlo-Message": self._next(), "Content-Type": "application/octet-stream"})

    def photo(self) -> None:
        self._sent(self.upload("/chat/photo", phone_photo()))  # with the GPS position of her kitchen

    def voice(self, english: str) -> None:
        """A voice note, which speech to text hears as `english`."""
        self.web.sarvam.heard.append(english)
        self._sent(self.upload("/chat/voice", WEBM))

    def chat(self) -> dict:
        return self.client.get("/chat/lines").json()

    def lines(self) -> list[dict]:
        return self.chat()["lines"]

    def angatlo_said(self) -> list[str]:
        return [line["text"] for line in self.lines() if line["side"] == "angatlo" and line["text"]]

    def case(self) -> Case | None:
        return self.web.bot.cases.load(self.maker)

    def steps(self) -> list[str]:
        """The names of the messages she was sent, from her case's record."""
        return [name for kind, name in SqliteAudit(self.web.database).rows(self.case().case_id) if kind == "say"]

    def _next(self) -> str:
        self.sent += 1
        return f"msg-{self.sent:08d}"

    @staticmethod
    def _sent(reply: httpx.Response) -> None:
        assert reply.status_code == 200, reply.text


def form_fields(page: str, action: str) -> dict[str, str]:
    """One form on a console page as it opens: its hidden values, text boxes and text areas."""
    form = re.search(rf'<form method="post" action="{re.escape(action)}">(.*?)</form>', page, re.S).group(1)
    fields = dict(re.findall(r'<input type="(?:hidden|text)" name="(\w+)" value="([^"]*)"', form))
    fields |= dict(re.findall(r'<textarea name="(\w+)"[^>]*>([^<]*)</textarea>', form))
    return {name: html.unescape(value) for name, value in fields.items()}


def sent_photos(request: httpx.Request) -> list[Image.Image]:
    """The photos in the ZIP the label reader sent to Sarvam's Document AI."""
    boundary = request.headers["content-type"].split("boundary=")[1].encode()
    [part] = [part for part in request.content.split(b"--" + boundary) if b'name="file"' in part.split(b"\r\n\r\n")[0]]
    archive = zipfile.ZipFile(io.BytesIO(part.split(b"\r\n\r\n", 1)[1].removesuffix(b"\r\n")))
    return [Image.open(io.BytesIO(archive.read(name))) for name in archive.namelist()]


def no_hidden_data(photo: Image.Image) -> bool:
    """Neither the place it was taken, nor the phone, nor a comment."""
    exif = photo.getexif()
    return not exif.get_ifd(ExifTags.IFD.GPSInfo) and ExifTags.Base.Model not in exif and "comment" not in photo.info


def start(phone: Phone) -> None:
    """Her first message, from the page's Kannada button, then yes to start."""
    phone.say(FIRST_MESSAGES[KANNADA])
    phone.tap(CONSENT)


def send_her_label(phone: Phone) -> None:
    """Two photos of her label. Once she has stopped sending, it is read."""
    phone.photo()
    phone.photo()
    assert phone.web.wait(8) == 1


def answer(phone: Phone) -> None:
    """What her label does not say: tapped, said in a voice note, and typed."""
    phone.tap("A:q_category:spice_mix")
    phone.voice("My FSSAI number is 2012 3456 7890 12")
    phone.tap("RB:yes")
    phone.say(CARE)
    phone.tap("RB:yes")
    phone.tap("A:q_batch:new")
    phone.say("1/12/2026")
    phone.tap("RB:yes")
    phone.tap("A:q_shelf_basis:own_trial")
    phone.say("120 days")
    phone.tap("RB:yes")


def waiting_for_the_fssai_check(web: Web) -> Phone:
    phone = Phone(web)
    start(phone)
    send_her_label(phone)
    answer(phone)
    assert phone.case().open_handoffs == frozenset({"verify_fssai"})
    return phone


@pytest.fixture
def web(tmp_path, monkeypatch):
    running = Web(tmp_path, monkeypatch)
    yield running
    running.close()


def test_her_first_message_in_kannada_brings_the_guide_and_the_question_to_start_in_kannada_and_spoken(web):
    phone = Phone(web)
    phone.say(FIRST_MESSAGES[KANNADA])
    lines = phone.lines()
    assert [(line["side"], line["kind"], line["type"]) for line in lines] == [
        ("her", "text", ""), ("angatlo", "text", ""), ("angatlo", "file", "audio/mpeg"),
        ("angatlo", "buttons", ""), ("angatlo", "file", "audio/mpeg")]
    guide, consent = lines[1], lines[3]
    assert guide["text"].startswith(MARK) and consent["text"].startswith(MARK)
    assert "Menu" in guide["text"] and "/help" not in guide["text"]  # her page has no commands, but a Menu
    assert [(button["id"], button["title"][:2]) for button in consent["buttons"]] == [(CONSENT, MARK), ("G0:no", MARK)]
    spoken = [json.loads(request.content) for request in web.sarvam.asked("text-to-speech")]
    assert [(ask["language_code"], ask["output_audio_codec"]) for ask in spoken] == [(KANNADA, "mp3")] * 2
    voice = phone.client.get(lines[2]["file"])
    assert (voice.headers["content-type"], voice.content) == ("audio/mpeg", MP3)
    assert phone.case().language == KANNADA


def test_until_she_agrees_her_photos_are_refused_and_then_taken(web):
    phone = Phone(web)
    phone.say(FIRST_MESSAGES[KANNADA])
    refused = phone.upload("/chat/photo", phone_photo())
    before = phone.chat()
    assert (refused.status_code, refused.json(), before["agreed"], before["step"]) == (
        409, {"error": "not_yet"}, False, NOT_STARTED)
    phone.tap(CONSENT)
    after = phone.chat()
    assert (after["agreed"], after["step"]) == (True, PHOTOS)
    phone.photo()
    assert phone.case().stage == Stage.PHOTOS


def test_a_second_kannada_chat_opens_on_the_kept_words_and_voices_and_costs_nothing(web):
    first = Phone(web)
    first.say(FIRST_MESSAGES[KANNADA])
    paid, asked = web.bot.guard.spent_today(), len(web.sarvam.requests)
    assert paid > 0
    second = Phone(web)
    second.say(FIRST_MESSAGES[KANNADA])
    assert (web.bot.guard.spent_today(), len(web.sarvam.requests)) == (paid, asked)  # nothing paid, nothing asked
    assert [(line["kind"], line["text"]) for line in second.lines()] == [
        (line["kind"], line["text"]) for line in first.lines()]


def test_her_photos_are_kept_and_read_without_where_they_were_taken(web):
    phone = Phone(web)
    start(phone)
    send_her_label(phone)
    photos = [line for line in phone.lines() if line["side"] == "her" and line["kind"] == "file"]
    assert [line["type"] for line in photos] == ["image/jpeg"] * 2
    assert all(no_hidden_data(Image.open(io.BytesIO(phone.client.get(line["file"]).content))) for line in photos)
    [read] = web.sarvam.asked("extract")
    sent = sent_photos(read)
    assert len(sent) == 2 and all(no_hidden_data(photo) for photo in sent)
    assert phone.steps() == ["guide", "welcome_consent", "ask_photos", "reading", "summary", "ask_category"]


def test_she_answers_by_tapping_by_voice_and_by_typing_and_is_asked_each_question_in_kannada(web):
    phone = waiting_for_the_fssai_check(web)
    assert phone.steps()[5:] == [*HER_ANSWERS, "waiting"]
    assert phone.chat()["step"] == QUESTIONS  # a helper checks her FSSAI number before her label is drawn
    [heard] = web.sarvam.asked("speech-to-text")
    assert b'filename="voice.webm"' in heard.content and b"Content-Type: audio/webm" in heard.content
    assert f"{MARK}I understood: 20123456789012. Is that correct?" in phone.angatlo_said()
    assert all(text.startswith(MARK) for text in phone.angatlo_said())
    kept = " ".join(text for (text,) in web.database.rows("SELECT translated FROM phrase_translations"))
    assert "20123456789012" not in kept and CARE not in kept  # what carries her details is never kept


def test_her_label_and_its_print_sheet_land_in_her_chat_and_a_helpers_correction_draws_it_again(web):
    phone = waiting_for_the_fssai_check(web)
    assert web.close_task("verify_fssai", {"fssai_verified": "yes"}).status_code == 303
    files = {line["type"]: line["file"] for line in phone.lines() if line["side"] == "angatlo"}
    label, sheet = phone.client.get(files["image/png"]), phone.client.get(files["application/pdf"])
    assert label.headers["content-type"] == "image/png" and label.content.startswith(b"\x89PNG")
    assert sheet.content == PDF and sheet.headers["content-disposition"].startswith("attachment")
    first = phone.case().label_hash

    phone.tap("CHANGE:label")
    corrected = web.close_task("label_change", {"ingredients": "Coriander, Red chilli, Toor dal, Cumin"})
    assert corrected.status_code == 303
    case = phone.case()
    assert case.stage == Stage.LABEL_REVIEW and case.label_hash != first
    assert len(web.drawer.pages) == 2 and "Cumin" in web.drawer.pages[-1] and "Cumin" not in web.drawer.pages[0]
    approve = [shown["id"] for line in phone.lines() for shown in line["buttons"]][-2]
    assert approve.startswith("G1:") and approve == f"G1:{case.label_hash[:12]}"
    assert phone.chat()["step"] == LABEL
    phone.tap(approve)
    assert (phone.case().pending, phone.chat()["step"]) == ("q_unit_cost", LISTING)  # her price comes next


def test_a_helpers_words_land_in_her_chat_in_order(web):
    phone = waiting_for_the_fssai_check(web)
    words = "ನಮಸ್ಕಾರ! ನಿಮ್ಮ FSSAI ಸಂಖ್ಯೆಯನ್ನು ಈಗ ನೋಡುತ್ತಿದ್ದೇನೆ."
    task_id = web.task("verify_fssai")
    written = web.write("verify_fssai", words)
    assert (written.status_code, written.headers["location"]) == (303, f"/handoffs/{task_id}?written=1")
    page = web.desk.get(written.headers["location"]).text
    assert "Your message is in her chat." in page and f"<th>Helper</th><td>{words}</td>" in page
    assert web.close_task("verify_fssai", {"fssai_verified": "yes"}).status_code == 303
    order = [(line["side"], line["text"] or line["type"]) for line in phone.lines()]
    helper = order.index(("helper", words))
    before = [text for side, text in order[:helper] if side == "angatlo" and text.startswith(MARK)]
    assert "A helper is still working" in before[-1]  # after the message she was waiting on
    assert order.index(("angatlo", "image/png")) > helper  # and before her label


def test_delete_leaves_only_the_goodbye_and_her_page_sees_a_new_first_line(web):
    phone = Phone(web)
    start(phone)
    phone.photo()
    before = phone.chat()
    [photo] = [line["file"] for line in before["lines"] if line["type"] == "image/jpeg"]
    phone.say("delete")
    phone.tap("DEL:yes")
    after = phone.chat()
    assert after["first"] > before["first"]  # so her page clears and draws her chat again
    assert [(line["side"], line["kind"], line["type"]) for line in after["lines"]] == [
        ("angatlo", "text", ""), ("angatlo", "file", "audio/mpeg")]
    assert after["lines"][0]["text"].startswith(MARK)  # the goodbye, in Kannada
    assert phone.client.get(photo).status_code == 404
    assert (phone.case(), after["agreed"]) == (None, False)
    assert phone.upload("/chat/photo", phone_photo()).status_code == 409  # a new start needs her yes again


def test_in_web_mode_an_old_whatsapp_timer_neither_runs_nor_spends(web):
    """The live run of 2 Dec left WhatsApp makers' timers in the database. Running them would spend on
    replies no one can get; dropping them would lose her place when WhatsApp is back."""
    web.bot.cases.save(Case("c-whatsapp", WHATSAPP_MAKER, stage=Stage.PHOTOS), 0)
    web.bot.timers.schedule(WHATSAPP_MAKER, "photos_settled", 8)
    assert web.wait(60) == 0
    assert (web.sarvam.requests, web.bot.guard.spent_today()) == ([], 0)
    assert web.bot.cases.load(WHATSAPP_MAKER).stage == Stage.PHOTOS
    phone = Phone(web)
    start(phone)
    send_her_label(phone)  # a web maker's timer beside it runs
    assert [timer.maker_id for timer in web.bot.timers.due()] == [WHATSAPP_MAKER]  # kept for when WhatsApp is back


def test_a_wrong_language_is_changed_in_the_middle_of_her_chat_and_nothing_she_gave_is_lost(web):
    """The user, 15 Dec: "we cant go back ... if i have selected wrong language and started a chat"."""
    phone = Phone(web)
    start(phone)  # she tapped Kannada
    send_her_label(phone)
    phone.tap("A:q_category:pickle")
    assert phone.lines()[-2]["tapped"] == ""  # Angatlo's
    assert [line["tapped"] for line in phone.lines() if line["side"] == "her"][-1] == "A:q_category:pickle"
    before, asked_in_kannada = phone.case(), phone.angatlo_said()[-1]
    assert phone.chat()["language"] == KANNADA
    phone.say("/language en-IN")
    after = phone.case()
    assert after.language == "en-IN"
    assert (after.stage, after.pending, after.facts, after.photo_ids) == (
        before.stage, before.pending, before.facts, before.photo_ids)
    assert asked_in_kannada == MARK + phone.angatlo_said()[-1]  # the same question again, now in English
    phone.say("/language te-IN")
    assert (phone.case().language, phone.angatlo_said()[-1]) == ("te-IN", asked_in_kannada)
    assert phone.chat()["language"] == "te-IN"
    assert json.loads(web.sarvam.asked("translate")[-1].content)["target_language_code"] == "te-IN"


def test_a_wrong_language_is_changed_before_she_has_agreed_to_anything(web):
    phone = Phone(web)
    phone.say(FIRST_MESSAGES[KANNADA])
    phone.say("/language en-IN")
    assert phone.case().language == "en-IN"
    assert phone.angatlo_said()[-1].startswith("I keep your label photos")  # the question to start, in English
    phone.tap(CONSENT)
    assert phone.chat()["agreed"] is True


def test_a_new_chat_removes_the_old_one_with_no_goodbye_and_the_next_message_starts_afresh(web):
    """Her page asks her first, so nothing is left in her chat and her first screen comes back."""
    phone = Phone(web)
    start(phone)
    send_her_label(phone)
    old = phone.case()
    [photo, _] = [line["file"] for line in phone.lines() if line["type"] == "image/jpeg"]
    phone.say("/new")
    assert (phone.chat()["first"], phone.lines(), phone.case()) == (None, [], None)
    assert phone.chat()["language"] == ""
    assert phone.client.get(photo).status_code == 404
    assert SqliteAudit(web.database).rows(old.case_id) == []
    phone.say(FIRST_MESSAGES["en-IN"])
    assert (phone.case().language, phone.case().photo_ids) == ("", ())
    assert phone.case().case_id != old.case_id
    assert phone.angatlo_said()[0].startswith("Namaste! I am Angatlo")


def test_on_the_demo_her_photos_past_the_days_ai_budget_are_explained_and_asked_for_again(tmp_path, monkeypatch):
    """A judge whose photos come after the demo's AI budget for the day is used up is told so, and when it starts
    again, instead of waiting for a café helper the demo does not have (runtime/spend.py, demo_helper.py)."""
    web = Web(tmp_path, monkeypatch, Settings(sarvam_api_key="test-key", demo_helper=True,
                                              sarvam_daily_rupees=Decimal("1")))
    try:
        phone = Phone(web)
        phone.say("hi")  # in English: nothing to translate or speak
        phone.tap(CONSENT)
        send_her_label(phone)  # two photos: one job of two pages, Rs 2, is past the day's Rs 1
        assert web.sarvam.asked("extract") == [] and phone.case().stage == Stage.WAITING
        assert phone.steps()[-2:] == ["ai_budget_used", "helper_takes_over"]
        helper = DemoHelper(handoffs=web.bot.handoffs, cases=web.bot.cases, shops=web.bot.shops,
                            runtime=web.bot.runtime, queue=RunNow(), audit=web.bot.audit,
                            note=DemoNote(web.bot.messenger, web.bot.translator, web.bot.meter, web.bot.guard),
                            now=web.clock, reaches=web.bot.messenger.reaches, clock=lambda: 0.0, delay=0.0)
        helper.run_once()
        assert MESSAGES["demo_budget_day"] in phone.angatlo_said()
        assert phone.case().stage == Stage.PHOTOS and phone.steps()[-1] == "ask_photos"
        assert web.bot.handoffs.waiting() == []
    finally:
        web.close()


def test_on_the_demo_her_chats_own_ai_limit_holds_for_the_helpers_note_too(tmp_path, monkeypatch):
    """The demo helper as the app builds it: past her chat's own AI limit, its note to her is not translated on
    the day's budget either, so she reads it in English (code review, 15 Dec). Her limit is 1 paisa here, so
    every paid call for her chat is refused from the start."""
    settings = Settings(sarvam_api_key="test-key", demo_helper=True, sarvam_case_rupees=Decimal("0.01"))
    web = Web(tmp_path, monkeypatch, settings)
    monkeypatch.setattr("angatlo.app.DemoHelper", partial(DemoHelper, clock=lambda: 0.0, delay=0.0))
    try:
        phone = Phone(web)
        start(phone)  # in Kannada
        send_her_label(phone)
        assert [task.detail.get("budget") for task in web.bot.handoffs.waiting()] == ["case"]
        demo_helper_for(web.bot, settings, RunNow()).run_once()
        assert MESSAGES["demo_budget_case"] in phone.angatlo_said()
        assert web.sarvam.asked("translate") == [] and web.bot.handoffs.waiting() == []
    finally:
        web.close()


def test_on_the_demo_a_whatsapp_makers_task_is_left_for_her_own_channel(tmp_path, monkeypatch):
    """The demo helper as the app builds it closes only the tasks of makers the web chat can reach (code review,
    15 Dec)."""
    settings = Settings(sarvam_api_key="test-key", demo_helper=True)
    web = Web(tmp_path, monkeypatch, settings)
    monkeypatch.setattr("angatlo.app.DemoHelper", partial(DemoHelper, clock=lambda: 0.0, delay=0.0))
    try:
        web.bot.cases.save(Case("c-whatsapp", WHATSAPP_MAKER, stage=Stage.WAITING), 0)
        web.bot.handoffs.open("c-whatsapp", "unreadable_label", {"photos": "2", "budget": "case"})
        demo_helper_for(web.bot, settings, RunNow()).run_once()
        assert [task.case_id for task in web.bot.handoffs.waiting()] == ["c-whatsapp"]
    finally:
        web.close()

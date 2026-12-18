"""The chat page in Microsoft Edge, as she uses it: at phone size (390 x 844, touch) and on a laptop. The page's
own script, style and safety rules run against the real bot in web mode (test_webchat_flow.Web), served on
this laptop over plain http, and Edge's fake microphone records her voice note. Each test ends with no
console error (a refused Content-Security-Policy is one), no script error and no failed answer.

Tests marked "render" start the Edge installed on this laptop: run them with -m render."""
import io
import json
import re
import socket
import threading
import time
from pathlib import Path
from random import Random

import pytest
import uvicorn
from browser_channel import TEST_CHANNEL, browser_did_not_start, launch
from PIL import Image
from playwright.sync_api import Browser, ConsoleMessage, Error, Page, Response, expect, sync_playwright
from test_photo_check import phone_photo
from test_webchat_flow import CARE, KANNADA, MARK, PDF, Web, no_hidden_data

from angatlo.agent.messages import FIRST_MESSAGES
from angatlo.webchat import COOKIE, WebChatSetup, WebLimits, maker_for
from angatlo.webchat_words import ENGLISH_NAMES, NAMES, ORDER, OTHER_FIRST_MESSAGES, OTHER_LANGUAGES, WORDS

pytestmark = pytest.mark.render

PHONE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True, "device_scale_factor": 3}
NARROW = {**PHONE, "viewport": {"width": 320, "height": 568}}
LAPTOP = {"viewport": {"width": 1366, "height": 768}}
FAKE_MICROPHONE = ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"]
READ_MS = 15_000  # a line the page reads on its own comes within its 2-second poll; this allows a slow laptop
SPEAK_MS = 3_000
WEBM_START = b"\x1aE\xdf\xa3"
SLOW_MIC = """(() => {
  // her mic starts only when the test calls startMics(), so a tap can come while it is starting
  const devices = navigator.mediaDevices;
  const start = devices.getUserMedia.bind(devices);
  const waiting = [];
  window.micStreams = [];
  devices.getUserMedia = (constraints) => new Promise((resolve, reject) => waiting.push(() =>
    start(constraints).then((stream) => { window.micStreams.push(stream); resolve(stream); }, reject)));
  window.startMics = () => waiting.splice(0).map((go) => go()).length;
})();"""
MICS_OFF = ("() => micStreams.length > 0"
            " && micStreams.every((stream) => stream.getTracks().every((track) => track.readyState === 'ended'))")
LEAVE_PAGE = """() => {
  Object.defineProperty(document, "hidden", { value: true, configurable: true });
  document.dispatchEvent(new Event("visibilitychange"));
}"""
COME_BACK = """() => {
  delete document.hidden;
  document.dispatchEvent(new Event("visibilitychange"));
}"""


class Served:
    """The bot's app on a free port of this laptop, on a thread of its own, as uvicorn serves it."""

    def __init__(self, app) -> None:
        self._socket = socket.socket()
        self._socket.bind(("127.0.0.1", 0))
        self.address = f"http://127.0.0.1:{self._socket.getsockname()[1]}"
        self._server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
        self._thread = threading.Thread(target=self._server.run, kwargs={"sockets": [self._socket]}, daemon=True)
        self._thread.start()
        deadline = time.monotonic() + 10
        while not self._server.started:
            assert time.monotonic() < deadline, "the server did not start"
            time.sleep(0.02)

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=10)
        self._socket.close()


class Watched:
    """A page in a browser context of its own, keeping every problem it reports."""

    def __init__(self, browser: Browser, address: str, device: dict, before: str = "") -> None:
        self.address = address
        self.context = browser.new_context(**device)
        self.context.grant_permissions(["microphone"], origin=address)
        if before:
            self.context.add_init_script(before)  # runs in the page ahead of the page's own script
        self.page = self.context.new_page()
        self.page.set_default_timeout(READ_MS)
        self.problems: list[str] = []
        self.page.on("console", self._console)
        self.page.on("pageerror", lambda error: self.problems.append(f"script error: {error}"))
        self.page.on("response", self._response)
        self.page.goto(address)

    def maker(self) -> str:
        [secret] = [cookie["value"] for cookie in self.context.cookies() if cookie["name"] == COOKIE]
        return maker_for(secret)

    def fetch(self, path: str) -> bytes:
        """A file of her chat, fetched with her cookie."""
        return self.page.request.get(self.address + path).body()

    def close(self) -> list[str]:
        """Closes the page; the problems it reported."""
        self.context.close()
        return self.problems

    def _console(self, message: ConsoleMessage) -> None:
        if message.type == "error":
            self.problems.append(f"console: {message.text}")

    def _response(self, answer: Response) -> None:
        if answer.status >= 400:
            self.problems.append(f"{answer.status} {answer.url}")


@pytest.fixture(scope="module")
def edge():
    with sync_playwright() as playwright:
        try:
            browser = launch(playwright, FAKE_MICROPHONE)
        except Error as error:
            browser_did_not_start(f"The test browser ({TEST_CHANNEL}) did not start: {error.message.splitlines()[0]}")
        yield browser
        browser.close()


@pytest.fixture
def served(tmp_path, monkeypatch):
    web = Web(tmp_path, monkeypatch)
    server = Served(web.app)
    yield web, server.address
    server.stop()
    web.close()


def tap(page: Page, title: str) -> None:
    """She taps the newest button that still takes a tap and is titled exactly so."""
    page.locator("#log .chip:not([disabled])").filter(has_text=re.compile(rf"^{re.escape(title)}$")).last.click()


def angatlo_says(page: Page, words: str) -> None:
    expect(page.locator("#log .line-angatlo .words", has_text=words).last).to_be_visible()


def on_step(page: Page, number: int) -> None:
    """The bar above her chat shows her on step `number`, with the steps before it done."""
    expect(page.locator('#steps [aria-current="step"]')).to_have_attribute("data-step", str(number))
    expect(page.locator("#steps .step.done")).to_have_count(number - 1)


def type_and_send(page: Page, text: str) -> None:
    page.locator("#text").fill(text)
    page.locator("#send").click()
    expect(page.locator("#log .line-her .words", has_text=text).last).to_be_visible()


def fits_the_screen(page: Page) -> bool:
    return page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")


def fits_across(page: Page, part: str) -> bool:
    """That part of the page has nothing wider than itself."""
    return page.locator(part).evaluate("part => part.scrollWidth <= part.clientWidth")


def agree(page: Page) -> None:
    """In Kannada, from the page's own button: yes to start, which shows her the camera and the mic."""
    page.locator(f'.language[data-language="{KANNADA}"]').click()
    angatlo_says(page, f"{MARK}Namaste! I am Angatlo")
    tap(page, f"{MARK}Yes")
    expect(page.locator("#tools")).to_be_visible()


def agree_and_send_her_label(phone: Watched, web: Web) -> None:
    """She agrees (agree), then sends a photo from her gallery, which is read."""
    page = phone.page
    agree(page)
    on_step(page, 1)  # her label photos
    page.locator("#gallery-input").set_input_files(files=[{
        "name": "label.jpg", "mimeType": "image/jpeg", "buffer": phone_photo(width=4000, height=3000)}])
    expect(page.locator("#log .line-her .picture img")).to_have_count(1)
    assert web.wait(8) == 1  # she has stopped sending: her label is read
    angatlo_says(page, f"{MARK}What kind of product is this?")
    on_step(page, 2)  # the questions


def detailed_photo(width: int = 4000, height: int = 3000) -> bytes:
    """A photo with detail in every pixel, which JPEG cannot squeeze: about 4 MB at 3072 pixels, 1.5 MB at 2048."""
    noise = Image.frombytes("RGB", (width, height), Random(4).randbytes(width * height * 3))
    buffer = io.BytesIO()
    noise.save(buffer, "JPEG", quality=95)
    return buffer.getvalue()


def test_a_photo_over_the_limit_at_3072_pixels_goes_at_2048(tmp_path, monkeypatch, edge):
    """The page sends a photo at 3072 pixels, or at 2048 when it is over the limit at 3072. A phone photo stays
    under 5 MB at 3072, so the limit here is 3 MB."""
    made = WebChatSetup
    monkeypatch.setattr("angatlo.app.WebChatSetup",
                        lambda *args, **kwargs: made(*args, **kwargs, limits=WebLimits(photo_bytes=3 * 1024**2)))
    web = Web(tmp_path, monkeypatch)
    server = Served(web.app)
    try:
        phone = Watched(edge, server.address, PHONE)
        page = phone.page
        page.locator(f'.language[data-language="{KANNADA}"]').click()
        tap(page, f"{MARK}Yes")
        page.locator("#gallery-input").set_input_files(files=[{
            "name": "label.jpg", "mimeType": "image/jpeg", "buffer": detailed_photo()}])
        expect(page.locator("#log .line-her .picture img")).to_have_count(1, timeout=20_000)
        source = page.locator("#log .line-her .picture img").get_attribute("src")
        assert Image.open(io.BytesIO(phone.fetch(source))).size == (2048, 1536)
        assert phone.close() == []
    finally:
        server.stop()
        web.close()


def test_at_phone_size_she_starts_in_kannada_and_her_photo_goes_the_right_way_up_without_its_hidden_data(served, edge):
    web, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    expect(page.locator("#welcome .language")).to_have_count(4)
    expect(page.locator("#tools")).to_be_hidden()  # no camera and no microphone before she agrees
    expect(page.locator("#steps")).to_be_hidden()  # and no steps
    agree_and_send_her_label(phone, web)
    expect(page.locator("#welcome")).to_be_hidden()
    expect(page.locator("#log .line-her .words").first).to_have_text(FIRST_MESSAGES[KANNADA])
    expect(page.locator("#log .line-angatlo .chip").first).to_be_disabled()  # answered: no more taps
    source = page.locator("#log .line-her .picture img").get_attribute("src")
    photo = Image.open(io.BytesIO(phone.fetch(source)))
    assert photo.size == (2304, 3072)  # stood up as the phone held it, then made at most 3072 pixels
    assert no_hidden_data(photo)
    expect(page.locator("#text")).to_be_in_viewport()
    assert fits_the_screen(page)
    assert phone.close() == []


def test_at_phone_size_she_answers_by_voice_and_by_typing_and_downloads_her_label_to_print(served, edge):
    web, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    agree_and_send_her_label(phone, web)
    tap(page, f"{MARK}Masala / spice")
    angatlo_says(page, f"{MARK}Please tell me your 14-digit FSSAI number.")

    web.sarvam.heard.append("My FSSAI number is 2012 3456 7890 12")
    page.locator("#speak").click()
    expect(page.locator("#stop")).to_be_focused()  # Speak is gone: a keyboard or a screen reader goes on from here
    page.wait_for_timeout(SPEAK_MS)
    expect(page.locator("#timer")).to_have_text(re.compile(r"^0:(?!00)[0-5]\d / 0:\d\d$"))  # it runs, of how long she may
    page.locator("#stop").click()
    expect(page.locator("#speak")).to_be_focused()
    expect(page.locator("#log .line-her audio")).to_have_count(1)
    angatlo_says(page, f"{MARK}I understood: 20123456789012. Is that correct?")
    [heard] = web.sarvam.asked("speech-to-text")
    assert b"Content-Type: audio/webm\r\n\r\n" + WEBM_START in heard.content  # Edge's own recording, as it made it

    tap(page, f"{MARK}Correct")
    angatlo_says(page, f"{MARK}Which phone number or email should customers use for complaints?")
    type_and_send(page, CARE)
    expect(page.locator("#text")).to_have_value("")
    tap(page, f"{MARK}Correct")
    tap(page, f"{MARK}New batch")
    type_and_send(page, "1/12/2026")
    tap(page, f"{MARK}Correct")
    tap(page, f"{MARK}My own test")
    type_and_send(page, "120 days")
    tap(page, f"{MARK}Correct")
    angatlo_says(page, f"{MARK}A helper is still working on checking your FSSAI number.")

    assert web.close_task("verify_fssai", {"fssai_verified": "yes"}).status_code == 303
    label = page.locator("#log .line-angatlo .picture img").last
    expect(label).to_be_visible()
    on_step(page, 3)  # her new label
    label.scroll_into_view_if_needed()
    page.wait_for_function("(image) => image.complete && image.naturalWidth > 0", arg=label.element_handle())
    assert label.evaluate("(image) => [image.naturalWidth, image.naturalHeight]") == [60, 40]
    with page.expect_download() as download:
        page.locator("#log a.download").last.click()
    assert download.value.suggested_filename == "angatlo-label.pdf"
    assert Path(download.value.path()).read_bytes() == PDF
    expect(page.locator("#log .chip:not([disabled])")).to_have_count(2)  # approve her label, or change it
    assert phone.close() == []


def test_at_phone_size_delete_in_the_menu_clears_her_page_down_to_the_goodbye(served, edge):
    web, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    agree_and_send_her_label(phone, web)
    maker = phone.maker()
    page.locator("#menu-open").click()
    page.locator('#menu [data-command="/delete"]').click()
    expect(page.locator("#menu")).not_to_be_visible()
    tap(page, f"{MARK}Yes, delete")
    lines = page.locator("#log .line")
    expect(lines).to_have_count(2)  # the goodbye, written and spoken: nothing else of hers stays on the page
    expect(lines.first.locator(".words")).to_have_text(
        f"{MARK}Done. Everything about your case is deleted. Thank you for trying Angatlo.")
    expect(lines.last.locator("audio")).to_have_count(1)
    expect(page.locator("#outbox .line")).to_have_count(0)
    expect(page.locator("#tools")).to_be_hidden()  # a new start needs her yes again
    expect(page.locator("#steps")).to_be_hidden()
    assert web.bot.cases.load(maker) is None
    assert phone.close() == []


def test_on_a_phone_turned_sideways_she_scrolls_the_menu_down_to_its_last_button(served, edge):
    """The menu is taller than a sideways phone's screen, so it scrolls: her finger or wheel reaches the page
    languages and Close, which a menu that only clips would hide."""
    web, address = served
    sideways = {**PHONE, "viewport": {"width": 844, "height": 390}}
    phone = Watched(edge, address, sideways)
    page = phone.page
    page.locator('.language[data-language="en-IN"]').click()
    angatlo_says(page, "Namaste! I am Angatlo")
    page.locator("#menu-open").click()
    menu = page.locator("#menu")
    expect(menu).to_be_visible()
    assert menu.evaluate("menu => menu.scrollHeight > menu.clientHeight")  # more than the screen holds
    expect(page.locator("#menu-close")).not_to_be_in_viewport()
    box = menu.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.wheel(0, 2000)
    expect(page.locator("#menu-close")).to_be_in_viewport()
    assert phone.close() == []


def test_on_a_laptop_the_page_fits_and_enter_sends_what_she_typed(served, edge):
    web, address = served
    laptop = Watched(edge, address, LAPTOP)
    page = laptop.page
    page.locator('.language[data-language="en-IN"]').click()
    angatlo_says(page, "Namaste! I am Angatlo")
    page.locator("#text").fill("hello")
    page.locator("#text").press("Enter")  # a laptop's Enter sends; a phone's starts a new line
    expect(page.locator("#log .line-her .words", has_text="hello")).to_be_visible()
    expect(page.locator("#text")).to_have_value("")
    assert web.sarvam.asked("translate") == []  # English needs no translation
    assert fits_the_screen(page)
    assert laptop.close() == []


def test_at_phone_size_a_second_tap_on_the_mic_while_it_starts_opens_no_second_mic(served, edge):
    _, address = served
    phone = Watched(edge, address, PHONE, before=SLOW_MIC)
    page = phone.page
    agree(page)
    page.locator("#speak").click()
    page.locator("#speak").click()  # again, before her mic has started
    assert page.evaluate("startMics()") == 1  # the page asked the phone for her mic once
    expect(page.locator("#recording")).to_be_visible()
    page.locator("#cancel").click()
    page.wait_for_function(MICS_OFF)  # every mic the page opened is off: the phone's mic light goes out
    expect(page.locator("#tools")).to_be_visible()
    assert phone.close() == []


def test_at_phone_size_a_mic_that_starts_after_she_left_the_page_is_turned_off_at_once(served, edge):
    _, address = served
    phone = Watched(edge, address, PHONE, before=SLOW_MIC)
    page = phone.page
    agree(page)
    page.locator("#speak").click()
    page.evaluate(LEAVE_PAGE)  # another app, or the lock screen, before her mic has started
    assert page.evaluate("startMics()") == 1
    page.wait_for_function(MICS_OFF)  # it started after she left: it is off at once, and nothing is recorded
    page.evaluate(COME_BACK)
    expect(page.locator("#recording")).to_be_hidden()
    expect(page.locator("#tools")).to_be_visible()
    assert phone.close() == []


def test_at_phone_size_a_tap_the_bot_refuses_for_good_leaves_her_question_open(served, edge):
    _, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    page.locator(f'.language[data-language="{KANNADA}"]').click()
    angatlo_says(page, f"{MARK}Namaste! I am Angatlo")
    page.route("**/chat/button", lambda route: route.fulfill(status=400, json={"error": "bad_request"}))
    tap(page, f"{MARK}Yes")
    expect(page.locator("#log .line-her.dropped")).to_have_count(1)  # her tap stays, with why it was not sent
    expect(page.locator("#log .chip.chosen")).to_have_count(0)  # and none of the buttons is her answer
    page.unroute("**/chat/button")
    tap(page, f"{MARK}Yes")  # so the question still takes a tap
    expect(page.locator("#tools")).to_be_visible()
    assert sorted(phone.close()) == [  # the one refusal the test made, as the page and Edge report it
        f"400 {address}/chat/button",
        "console: Failed to load resource: the server responded with a status of 400 (Bad Request)"]


def test_her_first_screen_is_the_chat_window_itself_and_her_message_box_stays_where_it_was(served, edge):
    """Angatlo's logo and name on top, its first messages under them, and her message box at the foot of the
    screen, where it still is once she has started."""
    _, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    expect(page.locator("#welcome")).to_be_visible()
    logo = page.locator(".bar-logo")
    assert logo.get_attribute("src") == "/static/angatlo-logo.svg"  # the project's own, as on WhatsApp and the guide
    assert logo.evaluate("(image) => image.naturalWidth") > 0
    box = page.locator("#text").bounding_box()
    assert box["y"] > PHONE["viewport"]["height"] * 0.8
    page.locator("#begin").click()
    angatlo_says(page, "Shall we start?")
    assert page.locator("#text").bounding_box() == box
    assert phone.close() == []


def test_each_language_on_her_first_screen_stands_beside_its_english_name(served, edge):
    """So a helper, a relative or a judge can read the list too, and no script is there without its name."""
    _, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    for code in ORDER:
        button = page.locator(f'#welcome .language[data-language="{code}"]')
        expect(button).to_be_in_viewport(ratio=0.99)
        for name in {NAMES[code], ENGLISH_NAMES[code]}:
            assert button.get_by_text(name, exact=True).bounding_box()["width"] > 10, name  # shown, not only read out
    assert phone.close() == []


@pytest.mark.parametrize("device", [PHONE, LAPTOP], ids=["phone", "laptop"])
def test_her_steps_are_above_her_chat_on_a_phone_and_beside_it_on_a_laptop(served, edge, device):
    _, address = served
    watched = Watched(edge, address, device)
    page = watched.page
    agree(page)
    on_step(page, 1)
    steps, chat = page.locator("#steps").bounding_box(), page.locator("#chat").bounding_box()
    if device is PHONE:
        assert steps["y"] + steps["height"] <= chat["y"]
    else:
        assert steps["x"] + steps["width"] <= chat["x"]
    for name in page.locator("#steps .step-name").all():
        assert name.bounding_box()["width"] > 10  # each step says its name
    assert watched.close() == []


@pytest.mark.parametrize("device", [PHONE, LAPTOP], ids=["phone", "laptop"])
def test_the_picture_on_her_first_screen_comes_to_rest_within_five_seconds(served, edge, device):
    """WCAG 2.2.2: what moves by itself for longer needs a button to stop it."""
    _, address = served
    watched = Watched(edge, address, device)
    expect(watched.page.locator("#welcome")).to_be_visible()
    ends = watched.page.evaluate(
        "() => document.getAnimations().map((motion) => motion.effect.getComputedTiming().endTime)")
    assert max(ends, default=0) <= 5000  # milliseconds
    assert watched.close() == []


def test_her_first_screen_stays_at_its_top_on_a_phone_too_small_to_hold_it(served, edge):
    """Her chat keeps its newest line in view when its area shrinks. Her first screen has none: there it stays at
    the top, also when her keyboard takes half the screen."""
    _, address = served
    phone = Watched(edge, address, NARROW)
    page = phone.page
    expect(page.locator("#welcome")).to_be_visible()
    chat = page.locator("#chat")
    assert chat.evaluate("chat => chat.scrollHeight > chat.clientHeight")  # it is taller than this phone
    page.set_viewport_size({"width": 320, "height": 480})  # her keyboard opens
    page.evaluate("() => new Promise((drawn) => requestAnimationFrame(() => requestAnimationFrame(drawn)))")
    assert chat.evaluate("chat => chat.scrollTop") == 0
    expect(page.locator("#welcome h1")).to_be_in_viewport()
    assert phone.close() == []


def test_on_the_narrowest_phone_nothing_scrolls_sideways(served, edge):
    """320 pixels: the smallest phones, and WCAG 2.2's reflow rule (1.4.10), a laptop page zoomed to 400%."""
    web, address = served
    phone = Watched(edge, address, NARROW)
    page = phone.page
    for opens, sheet, closes in (("#more-open", "#more", "#more-close"), ("#menu-open", "#menu", "#menu-close")):
        page.locator(opens).click()
        expect(page.locator(sheet)).to_be_visible()
        assert fits_across(page, sheet), sheet
        page.locator(closes).click()
    agree_and_send_her_label(phone, web)
    assert fits_across(page, "#chat")
    assert fits_the_screen(page)
    assert phone.close() == []


def test_at_phone_size_a_tap_on_tamil_among_the_other_languages_starts_her_chat_in_tamil(served, edge):
    web, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    expect(page.locator("#more")).not_to_be_visible()  # her first screen shows four languages, not eleven scripts
    page.locator("#more-open").click()
    expect(page.locator("#more [data-first]")).to_have_count(len(OTHER_FIRST_MESSAGES))
    page.locator("#more [data-first]", has_text="Tamil").click()
    expect(page.locator("#more")).not_to_be_visible()
    first = page.locator("#log .line-her .words")
    expect(first).to_have_text(OTHER_FIRST_MESSAGES["ta-IN"])
    expect(first).to_have_attribute("lang", "ta")  # so a screen reader says it with its Tamil voice
    angatlo_says(page, "Namaste! I am Angatlo")
    assert {json.loads(asked.content)["target_language_code"] for asked in web.sarvam.asked("translate")} == {"ta-IN"}
    assert phone.close() == []


def test_at_phone_size_the_top_names_her_step_and_a_line_says_angatlo_is_writing(served, edge):
    web, address = served
    words = WORDS[KANNADA]
    phone = Watched(edge, address, PHONE)
    page = phone.page
    expect(page.locator("#status")).to_have_text(WORDS["en-IN"]["subtitle"])
    agree(page)
    expect(page.locator("#status")).to_have_text(words["step_now"].format(step=1, name=words["step_photos"]))
    page.locator("#gallery-input").set_input_files(files=[{
        "name": "label.jpg", "mimeType": "image/jpeg", "buffer": phone_photo(width=1200, height=900)}])
    expect(page.locator("#log .line-her .picture img")).to_have_count(1)
    expect(page.locator("#writing")).to_be_visible()  # her photo is with Angatlo, which has not answered yet
    assert web.wait(8) == 1
    angatlo_says(page, f"{MARK}What kind of product is this?")
    expect(page.locator("#writing")).to_be_hidden()
    expect(page.locator("#status")).to_have_text(words["step_now"].format(step=2, name=words["step_questions"]))
    assert phone.close() == []


def test_at_phone_size_the_checks_of_her_label_are_drawn_as_counts_and_still_read_as_written(served, edge):
    web, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    agree_and_send_her_label(phone, web)
    checks = page.locator("#log .line-angatlo .words").filter(has=page.locator(".counts"))
    expect(checks).to_have_count(1)
    expect(checks.locator(".count")).to_have_count(3)  # fine, missing, not clear
    signs = checks.locator(".count").evaluate_all("""counts => counts.map((count) =>
      [getComputedStyle(count, "::before").content, getComputedStyle(count, "::after").borderRightWidth].join(" "))""")
    assert len(set(signs)) == 3  # so red and green, which look alike to some, are not all that tells them apart
    [written] = [line["text"] for line in json.loads(phone.fetch("/chat/lines?after=0"))["lines"]
                 if "Missing:" in (line["text"] or "")]
    assert checks.evaluate("words => words.textContent") == written
    assert phone.close() == []


def test_at_phone_size_her_answer_is_still_ticked_when_she_opens_her_chat_again(served, edge):
    _, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    agree(page)
    expect(page.locator("#log .chip.chosen")).to_have_text(f"{MARK}Yes")
    page.reload()
    expect(page.locator("#log .chip.chosen")).to_have_text(f"{MARK}Yes")
    expect(page.locator('#log .chip[aria-pressed="true"]')).to_have_text(f"{MARK}Yes")  # the tick, said aloud
    expect(page.locator("#log .chip:not([disabled])")).to_have_count(0)  # answered: no more taps
    assert phone.close() == []


def test_at_phone_size_the_top_says_that_her_connection_is_lost_until_it_is_back(served, edge):
    _, address = served
    words = WORDS["en-IN"]
    phone = Watched(edge, address, PHONE)
    page = phone.page
    page.locator('.language[data-language="en-IN"]').click()
    angatlo_says(page, "Namaste! I am Angatlo")
    phone.context.set_offline(True)
    expect(page.locator("#status.offline")).to_have_text(words["offline"])
    phone.context.set_offline(False)
    expect(page.locator("#status.offline")).to_have_count(0)
    expect(page.locator("#status")).to_have_text(words["subtitle"])
    assert all("net::ERR_INTERNET_DISCONNECTED" in problem for problem in phone.close())


@pytest.mark.parametrize("width", [320, 360, 375])
def test_on_a_phone_the_top_keeps_its_height_as_its_line_changes(served, edge, width):
    """The line under the name turns from what Angatlo is into her step, or a lost connection. Were the top to grow
    with it, her chat would jump as she reads."""
    web, address = served
    phone = Watched(edge, address, PHONE | {"viewport": {"width": width, "height": 720}})
    page = phone.page

    def height() -> float:
        return page.locator(".bar").bounding_box()["height"]

    heights = [height()]
    agree_and_send_her_label(phone, web)
    for language, words in WORDS.items():
        page.locator("#menu-open").click()
        page.locator(f'[data-page-language="{language}"]').click()
        expect(page.locator("#menu")).not_to_be_visible()  # her step comes again behind it, in that language
        expect(page.locator("#status")).to_have_text(words["step_now"].format(step=2, name=words["step_questions"]))
        heights.append(height())
    phone.context.set_offline(True)
    expect(page.locator("#status.offline")).to_have_text(WORDS["hi-IN"]["offline"])
    heights.append(height())
    assert len(set(heights)) == 1, heights
    assert all("net::ERR_INTERNET_DISCONNECTED" in problem for problem in phone.close())


def test_at_phone_size_a_message_that_did_not_go_is_said_aloud_as_well_as_shown(served, edge):
    _, address = served
    words = WORDS["en-IN"]
    phone = Watched(edge, address, PHONE)
    page = phone.page
    page.locator('.language[data-language="en-IN"]').click()
    angatlo_says(page, "Namaste! I am Angatlo")
    expect(page.locator("#log")).to_have_attribute("aria-live", "polite")  # from now on: not her whole old chat
    page.route("**/chat/text", lambda route: route.abort())
    page.locator("#text").fill("my batch is 12")
    page.locator("#send").click()
    expect(page.locator("#outbox .line.failed .again")).to_be_in_viewport(ratio=0.99)  # not below her last line
    expect(page.locator("#spoken")).to_have_text(f"{words['not_sent']} {words['tap_again']}")
    page.unroute("**/chat/text")
    page.locator("#outbox .again").click()
    expect(page.locator("#log .line-her .words", has_text="my batch is 12")).to_be_visible()
    assert all("net::ERR_FAILED" in problem for problem in phone.close())


@pytest.mark.parametrize("width, height", [(320, 256), (740, 190)])
def test_zoomed_in_or_typing_on_a_phone_on_its_side_she_still_reaches_every_part(served, edge, width, height):
    """A laptop page at 400% is 320 by 256 pixels, and a phone on its side with its keyboard open is about as low.
    The chat keeps a height she can read in, and the page scrolls to what does not fit."""
    _, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    agree(page)
    page.set_viewport_size({"width": width, "height": height})
    assert page.locator("#chat").evaluate("chat => chat.clientHeight") >= 100
    for part in ("#menu-open", "#speak", "#text", "#send"):
        page.locator(part).scroll_into_view_if_needed()
        expect(page.locator(part)).to_be_in_viewport(ratio=0.99)
    assert fits_the_screen(page)
    assert phone.close() == []


def test_a_long_run_of_spaces_in_a_message_does_not_freeze_her_page(served, edge):
    """Looking for the three counts once took ten seconds on 4,000 spaces, which a label's text can bring."""
    _, address = served
    phone = Watched(edge, address, PHONE)
    took = phone.page.evaluate("""() => {
      const from = performance.now();
      AngatloWords.write(document.createElement("p"), "ab" + " ".repeat(3000) + "cd", true);
      return performance.now() - from;
    }""")
    assert took < 500  # milliseconds
    assert phone.close() == []


def test_the_example_is_local_and_leaves_her_message_alone(served, edge):
    """Trying the sample or reading the guide should not send even the first line of a chat."""
    web, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    page.locator("#text").fill("I make pickles")
    page.locator("#example-open").click(timeout=3000)
    example = page.locator("#example")
    expect(example).to_be_visible()
    expect(example.locator("[data-scene='1']")).to_be_visible()
    for step in (2, 1, 2, 3):
        page.locator("#example-back" if step == 1 else "#example-next").click()
        expect(example.locator(f'[data-scene="{step}"]')).to_be_visible()
    page.locator("#example-next").click()
    expect(example).to_be_hidden()
    expect(page.locator("#example-open")).to_be_focused()
    page.locator("#help-open").click()
    expect(page.locator("#guide")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("#text")).to_have_value("I make pickles")
    assert json.loads(phone.fetch("/chat/lines?after=0"))["lines"] == []
    assert web.sarvam.requests == []
    assert phone.close() == []


@pytest.mark.parametrize("device", [PHONE, LAPTOP], ids=["phone", "laptop"])
def test_one_tap_starts_the_check_but_no_media_before_consent(served, edge, device):
    _, address = served
    watched = Watched(edge, address, device)
    page = watched.page
    expect(page.locator("#begin")).to_be_in_viewport(ratio=0.99)
    expect(page.locator("#text")).to_be_in_viewport(ratio=0.99)
    expect(page.locator("#tools")).to_be_hidden()
    page.locator("#begin").click()
    expect(page.locator("#log .line-her")).to_have_count(1)
    expect(page.locator("#log .line-her .words")).to_have_text(FIRST_MESSAGES["en-IN"])
    angatlo_says(page, "Shall we start?")
    guide = page.locator("#log details")
    expect(guide.locator("summary")).to_be_visible()
    expect(guide.locator("ol")).to_be_hidden()
    guide.locator("summary").click()
    expect(guide.locator("li")).to_have_count(4)
    expect(guide.locator("li").last).to_contain_text("ONDC")
    guide.locator("summary").click()
    expect(page.locator("#tools")).to_be_hidden()
    expect(page.locator("#photo-tips")).to_be_hidden()
    tap(page, "Yes")
    expect(page.locator("#photo-tips")).to_be_in_viewport(ratio=0.99)
    for button in ("#camera", "#gallery", "#speak", "#text", "#send"):
        expect(page.locator(button)).to_be_in_viewport(ratio=0.99)
    assert watched.close() == []


def test_paging_back_never_loses_her_place_until_she_asks_for_the_latest_line(served, edge):
    web, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    agree_and_send_her_label(phone, web)
    expect(page.locator("#photo-tips")).to_be_hidden()
    page.locator("#chat").evaluate("(node) => { node.scrollTop = 0; }")
    expect(page.locator("#latest")).to_be_visible()
    web.bot.messenger.send_text(phone.maker(), "A later reply")
    angatlo_says(page, "A later reply")
    assert page.locator("#chat").evaluate("(node) => node.scrollTop") == 0
    page.locator("#latest").click()
    expect(page.locator("#latest")).to_be_hidden()
    expect(page.locator("#log .line").last).to_be_in_viewport(ratio=0.99)
    assert phone.close() == []


def test_reduced_motion_suppresses_entrances_and_the_example_scan(served, edge):
    _, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    page.emulate_media(reduced_motion="reduce")
    expect(page.locator("#welcome")).to_be_visible()
    assert page.evaluate("document.getAnimations().length") == 0
    page.locator("#example-open").click()
    assert page.evaluate("document.getAnimations().length") == 0
    assert phone.close() == []


def test_the_photo_opens_in_place_and_can_be_enlarged_by_keyboard(served, edge):
    web, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    agree_and_send_her_label(phone, web)
    photo = page.locator("#log .line-her a.picture")
    photo.focus()
    page.keyboard.press("Enter")
    expect(page.locator("#viewer")).to_be_visible()
    expect(page.locator("#zoom-photo")).to_have_attribute("src", photo.get_attribute("href"))
    page.locator("#rotate").press("Enter")
    expect(page.locator("#zoom-frame")).to_have_attribute("data-turn", "1")
    page.locator("#zoom").press("Space")
    expect(page.locator("#zoom")).to_have_attribute("aria-pressed", "true")
    assert page.locator("#zoom-frame").evaluate("(frame) => frame.scrollWidth > frame.clientWidth")
    page.locator("#rotate").press("Enter")
    page.keyboard.press("Enter")  # the button keeps the focus, so it turns again
    expect(page.locator("#zoom-frame")).to_have_attribute("data-turn", "3")
    page.keyboard.press("Escape")
    expect(page.locator("#viewer")).to_be_hidden()
    expect(photo).to_be_focused()
    expect(page.locator("#zoom-photo")).not_to_have_attribute("src", re.compile(".+"))
    photo.press("Enter")
    expect(page.locator("#zoom-frame")).to_have_attribute("data-turn", "0")
    expect(page.locator("#zoom")).to_have_attribute("aria-pressed", "false")
    page.locator("#viewer-close").click()
    assert phone.close() == []


def test_recording_uses_one_mic_and_releases_the_level_meter_on_cancel(served, edge):
    _, address = served
    phone = Watched(edge, address, PHONE, before=SLOW_MIC)
    page = phone.page
    agree(page)
    page.locator("#speak").click()
    assert page.evaluate("startMics()") == 1
    expect(page.locator("#levels")).to_be_visible()
    page.wait_for_function("""() => {
      const meter = document.getElementById("levels");
      return meter.getContext("2d").getImageData(0, 0, meter.width, meter.height).data.some(value => value > 0);
    }""")
    page.locator("#cancel").click()
    page.wait_for_function(MICS_OFF)
    expect(page.locator("#levels")).to_be_hidden()
    expect(page.locator("#log .line-her audio")).to_have_count(0)
    assert phone.close() == []


def test_a_browser_blocking_the_cookie_gets_one_reload_then_a_way_back(served, edge):
    _, address = served
    with edge.new_context(**PHONE) as context:
        page = context.new_page()
        requests = []

        def refuse(route):
            requests.append(route.request.url)
            route.fulfill(status=401, json={"error": "no_cookie"})

        page.route("**/chat/lines?*", refuse)
        page.goto(address)
        expect(page.locator("#cookie-error")).to_be_visible()
        expect(page.locator("#text")).to_be_hidden()
        assert len(requests) == 2
        page.unroute("**/chat/lines?*")
        page.locator("#cookie-retry").click()
        expect(page.locator("#welcome")).to_be_visible()
        expect(page.locator("#cookie-error")).to_be_hidden()


def test_at_phone_size_a_wrong_language_is_put_right_from_the_top_of_her_chat(served, edge):
    """The user, 15 Dec: there was no way back once she had picked the wrong language and started."""
    web, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    expect(page.locator("#language-open")).to_be_hidden()  # her first screen shows the languages themselves
    page.locator('.language[data-language="te-IN"]').click()
    angatlo_says(page, "Namaste! I am Angatlo")
    expect(page.locator("#menu-open")).to_contain_text(WORDS["te-IN"]["menu"])
    page.locator("#language-open").click()
    rows = page.locator("#more .row:visible")
    expect(rows).to_have_count(len(NAMES) + len(OTHER_LANGUAGES))
    for name in ("English", "Kannada", "Telugu", "Hindi", "Tamil"):  # readable to someone who cannot read Telugu
        expect(rows.filter(has_text=name)).to_have_count(1)
    rows.filter(has_text="English").click()
    expect(page.locator("#more")).not_to_be_visible()
    expect(page.locator("#log .line-her .words").last).to_have_text("English")  # not the command behind it
    newest = page.locator("#log .line-angatlo .words").last
    expect(newest).to_contain_text(re.compile("^I keep your label photos"))
    expect(page.locator("#menu-open")).to_contain_text("Menu")
    assert web.bot.cases.load(phone.maker()).language == "en-IN"
    assert phone.close() == []


def test_at_phone_size_the_menus_language_changes_her_chat_as_well_as_the_page(served, edge):
    web, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    agree(page)  # in Kannada
    page.locator("#menu-open").click()
    page.locator('#menu [data-page-language="hi-IN"]').click()
    expect(page.locator("#menu")).not_to_be_visible()
    expect(page.locator("#log .line-her .words").last).to_have_text(NAMES["hi-IN"])
    expect(page.locator("#log .line-her .words").last).to_have_attribute("lang", "hi")
    expect(page.locator("#speak")).to_contain_text(WORDS["hi-IN"]["speak"])
    expect(page.locator("#log .line").last).to_have_attribute("data-side", "angatlo")
    assert web.bot.cases.load(phone.maker()).language == "hi-IN"
    page.locator("#menu-open").click()
    page.locator("#menu-more").click()
    page.locator("#more .row:visible", has_text="Tamil").click()
    expect(page.locator("#log .line-her .words").last).to_have_text(OTHER_LANGUAGES["ta-IN"])
    expect(page.locator("#menu-open")).to_contain_text("Menu")  # the page has no Tamil words, so it turns to English
    assert phone.close() == []


def test_at_phone_size_a_new_chat_asks_first_and_then_brings_her_first_screen_back(served, edge):
    web, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    page.locator("#menu-open").click()
    expect(page.locator("#new-chat-open")).to_be_hidden()  # there is no chat to leave yet
    page.locator("#menu-close").click()
    agree_and_send_her_label(phone, web)
    maker, shown = phone.maker(), page.locator("#log .line").count()
    page.locator("#menu-open").click()
    page.locator("#new-chat-open").click()
    expect(page.locator("#menu")).not_to_be_visible()
    expect(page.locator("#new-chat")).to_be_visible()
    page.locator("#new-chat-close").click()  # keep this chat
    expect(page.locator("#log .line")).to_have_count(shown)
    assert web.bot.cases.load(maker) is not None
    page.locator("#text").fill("/new")  # typed by hand, it asks her first as well
    page.locator("#send").click()
    page.locator("#new-chat-yes").click()
    expect(page.locator("#welcome")).to_be_visible()
    expect(page.locator("#log .line, #outbox .line")).to_have_count(0)
    expect(page.locator("#steps")).to_be_hidden()
    assert web.bot.cases.load(maker) is None
    page.locator('.language[data-language="en-IN"]').click()
    angatlo_says(page, "Namaste! I am Angatlo")
    expect(page.locator("#log .line-angatlo .words").first).not_to_contain_text(MARK)
    assert phone.close() == []


def test_at_phone_size_a_new_chat_typed_on_the_first_screen_asks_her_first_too(served, edge):
    """CodeRabbit on #17: the first screen also shows while her saved chat is being read, or could not be read."""
    _, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    page.locator("#text").fill("/new")
    page.locator("#send").click()
    expect(page.locator("#new-chat")).to_be_visible()
    page.locator("#new-chat-close").click()
    expect(page.locator("#outbox .line, #log .line")).to_have_count(0)  # nothing was sent
    assert phone.close() == []


def test_at_phone_size_the_last_language_she_chooses_is_the_one_she_gets(served, edge):
    """CodeRabbit on #17: back to English at once after Hindi was dropped, as the page still showed English."""
    web, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    page.locator('.language[data-language="en-IN"]').click()
    angatlo_says(page, "Namaste! I am Angatlo")
    held, holding = [], [True]
    page.route("**/chat/lines?*", lambda route: held.append(route) if holding[0] else route.continue_())
    for name in ("Hindi", "English"):
        page.locator("#language-open").click()
        page.locator("#more .row:visible", has_text=name).click()
    expect(page.locator("#outbox .line")).to_have_count(2)
    holding[0] = False
    for route in held:
        route.continue_()
    expect(page.locator("#outbox .line")).to_have_count(0)
    expect(page.locator("#log .line-her .words").last).to_have_text("English")
    expect(page.locator("#log .line").last).to_have_attribute("data-side", "angatlo")
    assert web.bot.cases.load(phone.maker()).language == "en-IN"
    assert phone.close() == []


def test_at_phone_size_the_languages_close_when_her_chat_ends_under_them(served, edge):
    _, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    agree(page)
    page.locator("#menu-open").click()
    page.locator("#new-chat-open").click()
    page.route("**/chat/text", lambda route: (page.wait_for_timeout(600), route.continue_()), times=1)
    page.locator("#new-chat-yes").click()
    page.locator("#language-open").click()
    expect(page.locator("#welcome")).to_be_visible()
    expect(page.locator("#more")).not_to_be_visible()  # its rows were for the chat that is gone
    assert phone.close() == []


def test_at_phone_size_what_angatlo_said_in_hindi_is_still_read_as_hindi_after_marathi(served, edge):
    """Hindi and Marathi share their letters. After a reload, lines from before her change keep their language."""
    _, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    page.locator('.language[data-language="hi-IN"]').click()
    angatlo_says(page, "Namaste! I am Angatlo")
    page.locator("#language-open").click()
    page.locator("#more .row:visible", has_text="Marathi").click()
    expect(page.locator("#log .line").last).to_have_attribute("data-side", "angatlo")
    page.reload()
    expect(page.locator("#log .line-her .words").last).to_have_attribute("lang", "mr")
    expect(page.locator("#log .line-her .words").first).to_have_attribute("lang", "hi")
    assert phone.close() == []


def test_at_phone_size_a_language_she_types_takes_the_place_of_the_one_she_chose(served, edge):
    """CodeRabbit's re-check of #17: Hindi chosen, then Marathi typed, and Hindi could not be chosen again."""
    web, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    page.locator('.language[data-language="en-IN"]').click()
    angatlo_says(page, "Namaste! I am Angatlo")
    held, holding = [], [True]
    page.route("**/chat/lines?*", lambda route: held.append(route) if holding[0] else route.continue_())
    page.locator("#language-open").click()
    page.locator("#more .row:visible", has_text="Hindi").click()
    page.locator("#text").fill("/language mr-IN")
    page.locator("#send").click()
    expect(page.locator("#outbox .line")).to_have_count(2)
    holding[0] = False
    for route in held:
        route.continue_()
    expect(page.locator("#outbox .line")).to_have_count(0)
    page.locator("#language-open").click()
    page.locator("#more .row:visible", has_text="Hindi").click()
    expect(page.locator("#log .line-her")).to_have_count(4)  # her first message, and three choices
    expect(page.locator("#log .line").last).to_have_attribute("data-side", "angatlo")
    assert web.bot.cases.load(phone.maker()).language == "hi-IN"
    assert phone.close() == []


def test_at_phone_size_a_chat_begun_in_marathi_is_still_read_as_marathi_after_english(served, edge):
    """CodeRabbit's re-check of #17: her first change was to English, so a reload took her first lines for Hindi."""
    _, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    page.locator("#more-open").click()
    page.locator("#more [data-first]", has_text="Marathi").click()
    for count, name in enumerate(("English", "Marathi"), 2):
        expect(page.locator("#log .line").last).to_have_attribute("data-side", "angatlo")
        page.locator("#language-open").click()
        page.locator("#more .row:visible", has_text=name).click()
        expect(page.locator("#log .line-her")).to_have_count(count)
    page.reload()
    expect(page.locator("#log .line-her")).to_have_count(3)
    expect(page.locator("#log .line-her .words").first).to_have_attribute("lang", "mr")
    assert phone.close() == []


def test_at_phone_size_a_message_that_never_went_does_not_keep_her_in_the_old_chat(served, edge):
    web, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    agree(page)
    page.route("**/chat/text", lambda route: route.abort(), times=1)
    page.locator("#text").fill("200 g")
    page.locator("#send").click()
    expect(page.locator("#outbox .line.failed")).to_have_count(1)
    page.locator("#menu-open").click()
    page.locator("#new-chat-open").click()
    page.locator("#new-chat-yes").click()
    expect(page.locator("#welcome")).to_be_visible()
    assert web.bot.cases.load(phone.maker()) is None
    phone.close()  # the stopped request is an error on purpose


# ---------- the small points of CodeRabbit's review of PR #16 ----------

def test_at_phone_size_only_the_button_she_tapped_is_ticked_and_not_the_same_word_typed(served, edge):
    _, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    page.locator('.language[data-language="en-IN"]').click()
    angatlo_says(page, "Namaste! I am Angatlo")
    type_and_send(page, "Yes")
    questions = page.locator("#log .line-angatlo").filter(has=page.locator(".chip"))
    expect(questions).to_have_count(2)  # only a tap agrees to start, so she is asked again
    expect(questions.first.locator(".chip:not([disabled])")).to_have_count(0)
    expect(page.locator("#log .chip.chosen")).to_have_count(0)  # she tapped nothing
    tap(page, "Yes")
    expect(page.locator("#tools")).to_be_visible()
    expect(page.locator("#log .chip.chosen")).to_have_count(1)
    expect(questions.last.locator(".chip.chosen")).to_have_text("Yes")
    assert phone.close() == []


def test_at_phone_size_a_first_read_that_fails_still_offers_her_the_languages(served, edge):
    _, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    page.route("**/chat/lines*", lambda route: route.abort())
    page.reload()
    expect(page.locator("#status.offline")).to_be_visible()
    expect(page.locator("#welcome")).to_be_visible()
    page.unroute("**/chat/lines*")
    page.locator('.language[data-language="en-IN"]').click()
    angatlo_says(page, "Namaste! I am Angatlo")
    phone.close()  # the stopped reads are errors on purpose


def test_at_phone_size_she_can_write_while_her_chat_is_still_opening(served, edge):
    _, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    agree(page)
    held = []
    page.route("**/chat/lines*", lambda route: held.append(route))  # the server has not answered yet
    page.reload()
    expect(page.locator("#loading")).to_be_visible()
    expect(page.locator("#loading")).to_contain_text(WORDS[KANNADA]["loading"])
    page.locator("#text").fill("my batch is 12")
    page.locator("#send").click()
    expect(page.locator("#outbox .line")).to_have_count(1)
    held[-1].continue_()  # the one from before the reload was dropped with the page it came from
    page.unroute("**/chat/lines*")
    expect(page.locator("#log .line-her .words", has_text="my batch is 12")).to_be_visible()
    assert phone.close() == []


def test_at_phone_size_nothing_covers_the_button_that_brings_a_lost_chat_back(served, edge):
    _, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    page.evaluate("() => sessionStorage.setItem('angatlo-reloaded', '1')")  # it has tried a reload already
    page.locator("#help-open").click()
    page.route("**/chat/lines*", lambda route: route.fulfill(status=401, json={"error": "no_cookie"}))
    page.evaluate("() => window.dispatchEvent(new Event('online'))")  # the page reads her chat again
    expect(page.locator("#cookie-retry")).to_be_focused()
    expect(page.locator("dialog[open]")).to_have_count(0)
    phone.close()


def test_at_phone_size_the_photo_tips_come_back_when_her_first_photo_cannot_be_opened(served, edge):
    _, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    agree(page)
    expect(page.locator("#photo-tips")).to_be_visible()
    page.locator("#gallery-input").set_input_files(files=[{"name": "label.jpg", "mimeType": "image/jpeg", "buffer": b"not a photo"}])
    expect(page.locator("#log .line-her.dropped")).to_have_count(1)
    expect(page.locator("#photo-tips")).to_be_visible()
    phone.close()


def test_at_phone_size_a_marathi_chat_is_marked_as_marathi_for_a_screen_reader(served, edge):
    _, address = served
    phone = Watched(edge, address, PHONE)
    page = phone.page
    page.locator("#more-open").click()
    page.locator("#more [data-first]", has_text="Marathi").click()
    expect(page.locator("#log .line-her .words")).to_have_text(OTHER_FIRST_MESSAGES["mr-IN"])
    expect(page.locator("#log .line-her .words")).to_have_attribute("lang", "mr")  # Hindi has the same letters
    expect(page.locator("#language-now")).to_have_text(OTHER_LANGUAGES["mr-IN"])
    assert phone.close() == []


@pytest.mark.parametrize("width, height", [(390, 480), (1280, 800)])
def test_the_top_names_her_step_where_the_bar_below_cannot_and_the_name_stays_on_one_line(served, edge, width, height):
    web, address = served
    phone = Watched(edge, address, {"viewport": {"width": width, "height": height}})
    page = phone.page
    agree_and_send_her_label(phone, web)
    expect(page.locator("#status .status-name")).to_be_in_viewport()
    assert page.locator("#status .status-name").bounding_box()["width"] > 20  # shown, not only read aloud
    assert page.locator(".bar-name strong").bounding_box()["height"] < 32  # on one line
    assert phone.close() == []

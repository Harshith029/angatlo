"""The web chat's routes (webchat.py), over https as through the tunnel: her cookie, her messages in, her chat
and her files out, and the rules a public link needs. The bot here notes each message and answers it with one
line through the chat, as the engine would."""
import fnmatch
import json
import logging
import re
import tomllib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from label_photos import label_photo
from test_photo_check import gif, phone_photo

from angatlo.adapters.photo_check import resave
from angatlo.adapters.webchat import WebChat
from angatlo.agent.messages import FIRST_MESSAGES
from angatlo.agent.progress import LABEL, LISTING, NOT_STARTED, PHOTOS, QUESTIONS
from angatlo.intake import RateLimit, SlowBody
from angatlo.qr import qr_svg
from angatlo.runtime.ports import WEB_MAKER, Inbound, InboundKind, Media, OutgoingButton, TemporaryError
from angatlo.runtime.sqlite_store import Database, SqliteCaseStore, SqliteIntake
from angatlo.server import create_app
from angatlo.settings import Settings
from angatlo import webchat
from angatlo.web_fonts import WEB_FONTS
from angatlo.webchat import (
    COOKIE,
    DEFAULT_HOSTS,
    LOGO,
    PAGE_FILES,
    PHOTO_PAISE,
    POLICY,
    REPLY_PAISE,
    VOICE_PAISE,
    WebChatSetup,
    WebLimits,
    maker_for,
    message_id,
    text_paise,
)
from angatlo.webchat_words import ENGLISH_NAMES, NAMES, ORDER, OTHER_FIRST_MESSAGES, OTHER_LANGUAGES, WORDS, html_lang

SITE = "https://testserver"
FROM_THE_PAGE = {"Origin": SITE, "Sec-Fetch-Site": "same-origin"}
ELSEWHERE = {"CF-Connecting-IP": "203.0.113.9"}  # Cloudflare's word for a phone on another network
WEBM = b"\x1aE\xdf\xa3" + bytes(300)  # how a recording from Chrome on Android begins
MP4 = b"\x00\x00\x00\x1cftypM4A " + bytes(300)  # an iPhone's
OGG = b"OggS" + bytes(300)
WHATSAPP = Settings(channel="whatsapp", whatsapp_token="t", phone_number_id="1", app_secret="s", verify_token="v",
                    sarvam_api_key="k")


class RunNow:
    def submit(self, key, task):
        task()
        return True


class Full:
    def submit(self, key, task):
        return False


class Later:
    """Takes each message and runs none of them, as when the laptop stops before they run."""

    def __init__(self) -> None:
        self.tasks: list = []

    def submit(self, key, task):
        self.tasks.append(task)
        return True


class Bot:
    """Notes each message, and answers it with one line through the chat, as the engine would."""

    def __init__(self, chat: WebChat) -> None:
        self.chat, self.messages = chat, []

    def handle(self, inbound):
        self.messages.append(inbound)
        self.chat.send_text(inbound.maker_id, "Got it.")

    def give_up(self, inbound):
        return None


class DeletesHerChat(Bot):
    """As the engine does for her "Yes, delete": her case and her chat go, then the goodbye is written."""

    GOODBYE = "Done. Everything about your case is deleted."

    def __init__(self, chat: WebChat, cases: SqliteCaseStore) -> None:
        super().__init__(chat)
        self.cases = cases

    def handle(self, inbound):
        self.messages.append(inbound)
        self.cases.purge(inbound.maker_id)
        self.chat.send_text(inbound.maker_id, self.GOODBYE)


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class Site:
    """The web chat as she reaches it from her phone."""

    def __init__(self, chat: WebChat, worker=None, limiter=None, limits: WebLimits = WebLimits(), bot=None,
                 clock=None, hosts: tuple[str, ...] = ("testserver", "127.0.0.1"), journal=None) -> None:
        self.chat, self.bot, self.agreed, self.steps = chat, bot or Bot(chat), set(), {}
        timing = {"clock": clock} if clock else {}
        setup = WebChatSetup(chat, agreed=lambda maker: maker in self.agreed, clean_photo=resave,
                             step=lambda maker: self.steps.get(maker, NOT_STARTED),
                             hosts=hosts, limits=limits, **timing)
        self.app = create_app(Settings(sarvam_api_key="k"), self.bot, worker=worker or RunNow(), limiter=limiter,
                              journal=journal, web=setup)
        self.client = TestClient(self.app, base_url=SITE)

    def visit(self, client: TestClient | None = None) -> str:
        """She opens the page; her maker id, from the cookie it gave her."""
        reply = (client or self.client).get("/")
        assert reply.status_code == 200
        return maker_for(secret_in(reply))

    def phone(self) -> TestClient:
        """Another maker's phone, with its own cookies."""
        return TestClient(self.app, base_url=SITE)

    def lines(self, client: TestClient | None = None) -> list[dict]:
        return (client or self.client).get("/chat/lines").json()["lines"]


def secret_in(reply) -> str:
    return re.search(rf"{COOKIE}=([A-Za-z0-9_-]{{43}});", reply.headers["set-cookie"]).group(1)


def say(client, text, message="msg-0001", headers=FROM_THE_PAGE):
    return client.post("/chat/text", json={"id": message, "text": text}, headers=headers)


def tap(client, button, title, message="msg-0002"):
    return client.post("/chat/button", json={"id": message, "button": button, "title": title}, headers=FROM_THE_PAGE)


def send(client, route, data, message="msg-0003", headers=FROM_THE_PAGE):
    return client.post(route, content=data, headers=headers | {"X-Angatlo-Message": message,
                                                              "Content-Type": "application/octet-stream"})


@pytest.fixture
def database(tmp_path):
    opened = Database(tmp_path / "angatlo.db")
    yield opened
    opened.close()


@pytest.fixture
def chat(database):
    return WebChat(database)


# ---------- who she is ----------

def test_her_first_visit_gives_her_the_page_and_a_cookie_only_this_site_can_read(chat):
    reply = Site(chat).client.get("/")
    assert reply.status_code == 200 and reply.headers["content-type"].startswith("text/html") and "Angatlo" in reply.text
    cookie = reply.headers["set-cookie"].lower()
    assert all(flag in cookie for flag in ("httponly", "secure", "samesite=lax", "path=/", "max-age=2592000"))
    assert "domain" not in cookie  # a __Host- cookie belongs to this host alone
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", secret_in(reply))


def test_her_first_screen_asks_in_one_language_and_names_each_language_once_beside_its_english_name(chat):
    """The user, 14 Dec: a first screen that says the same thing in four scripts is noise to a reader of one."""
    page = Site(chat).client.get("/").text.split('<dialog id="menu"')[0]  # the menu changes the page's language later
    page = re.sub(r'<button [^>]* hidden>.*?</button>', "", page, flags=re.DOTALL)  # the list she changes it from in her chat
    for language in ORDER:
        assert page.count(WORDS[language]["pick"]) == (1 if language == "en-IN" else 0)
    for language, name in {**NAMES, **OTHER_LANGUAGES}.items():
        assert page.count(f'<span class="language-name" lang="{html_lang(language)}">{name}</span>') == 1
        assert language == "en-IN" or page.count(f'lang="en">{ENGLISH_NAMES[language]}</span>') == 1


def test_her_first_screen_offers_the_other_languages_behind_one_row_each_with_its_own_first_message(chat):
    page = Site(chat).client.get("/").text
    sheet = page[page.index('<dialog id="more"'):page.index('<dialog id="menu"')]
    assert WORDS["en-IN"]["more_languages"] in page and WORDS["en-IN"]["any_language"] in page
    assert all(f'data-first="{words}"' in sheet for words in OTHER_FIRST_MESSAGES.values())
    assert not any(name in page.replace(sheet, "") for name in OTHER_LANGUAGES.values())


def test_her_cookie_is_kept_and_renewed_at_each_visit_and_a_broken_one_is_replaced(chat):
    site = Site(chat)
    maker = site.visit()
    again = site.client.get("/")
    assert maker_for(secret_in(again)) == maker and "max-age=2592000" in again.headers["set-cookie"].lower()
    broken = site.phone().get("/", headers={"Cookie": f"{COOKIE}=not-a-secret"})
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", secret_in(broken))


def test_without_her_cookie_nothing_is_taken_or_shown(chat):
    site = Site(chat)
    reply = say(site.client, "hi")
    assert (reply.status_code, reply.json()) == (401, {"error": "no_cookie"})
    assert site.client.get("/chat/lines").status_code == 401
    assert site.client.get("/chat/media/" + "A" * 22).status_code == 401
    assert site.bot.messages == []


# ---------- her messages in ----------

def test_what_she_types_shows_in_her_chat_before_the_reply_and_reaches_the_bot(chat):
    site = Site(chat)
    maker = site.visit()
    reply = say(site.client, "ನಮಸ್ಕಾರ")
    assert reply.status_code == 200
    [inbound] = site.bot.messages
    assert (inbound.maker_id, inbound.kind, inbound.text) == (maker, InboundKind.TEXT, "ನಮಸ್ಕಾರ")
    assert inbound.message_id == message_id(maker, "msg-0001") and maker[len(WEB_MAKER):] not in inbound.message_id
    lines = site.lines()
    assert [(line["side"], line["kind"], line["text"]) for line in lines] == [
        ("her", "text", "ನಮಸ್ಕಾರ"), ("angatlo", "text", "Got it.")]
    assert reply.json() == {"line": lines[0]["id"]}


def test_a_message_the_page_sends_again_shows_once_and_runs_once(chat):
    site = Site(chat)
    site.visit()
    assert say(site.client, "hi").status_code == 200 and say(site.client, "hi").status_code == 200
    assert len(site.bot.messages) == 1 and [line["text"] for line in site.lines()] == ["hi", "Got it."]


def test_her_yes_to_delete_sent_again_after_a_lost_answer_leaves_only_the_goodbye(database):
    """The bot took her "Yes, delete", deleted her chat and wrote the goodbye, but the answer never reached her
    page, so she sends it again. It does not run again, and it does not come back into her chat: line 0 tells the
    page that nothing of it is there."""
    chat = WebChat(database)
    site = Site(chat, bot=DeletesHerChat(chat, SqliteCaseStore(database)))
    maker = site.visit()
    assert tap(site.client, "DEL:yes", "Yes, delete").status_code == 200
    again = tap(site.client, "DEL:yes", "Yes, delete")
    assert (again.status_code, again.json()) == (200, {"line": 0})
    assert [line.text for line in chat.lines(maker).lines] == [DeletesHerChat.GOODBYE]
    assert len(site.bot.messages) == 1


def test_a_line_left_by_an_earlier_try_runs_when_the_page_sends_it_again(chat):
    """A try wrote her line, then failed before the bot took it, and could not take the line back either: when
    the page sends it again, it runs, once."""
    site = Site(chat)
    maker = site.visit()
    chat.add_line(maker, message_id(maker, "msg-0001"), "text", "hi")
    assert say(site.client, "hi").status_code == 200
    assert [inbound.text for inbound in site.bot.messages] == ["hi"] and len(site.lines()) == 2


def test_a_tap_line_kept_before_taps_kept_their_button_runs_the_button_the_page_sends(chat):
    site = Site(chat)
    maker = site.visit()
    chat.add_line(maker, message_id(maker, "msg-0002"), "tap", "Yes")  # no button: written by an older version
    assert tap(site.client, "G0:yes:ab12", "Yes").status_code == 200
    assert [inbound.button_id for inbound in site.bot.messages] == ["G0:yes:ab12"]


def test_a_tap_shows_its_title_keeps_its_button_and_gives_the_bot_the_buttons_id(chat):
    site = Site(chat)
    maker = site.visit()
    assert tap(site.client, "G0:yes:ab12", "ಹೌದು").status_code == 200
    [inbound] = site.bot.messages
    assert (inbound.kind, inbound.button_id) == (InboundKind.BUTTON, "G0:yes:ab12")
    assert chat.lines(maker).lines[0].buttons == (OutgoingButton("G0:yes:ab12", "ಹೌದು"),)
    mine = site.lines()[0]
    assert (mine["kind"], mine["text"], mine["buttons"]) == ("tap", "ಹೌದು", [])  # no button on her page to tap again


def test_a_tap_must_carry_a_buttons_id_and_a_short_title(chat):
    site = Site(chat)
    site.visit()
    assert tap(site.client, "x" * 257, "Yes").status_code == 400
    assert tap(site.client, "G0:yes", "y" * 101).status_code == 400
    assert tap(site.client, "", "Yes").status_code == 400
    assert site.bot.messages == []


def test_her_words_come_as_json_only(chat):
    site = Site(chat)
    site.visit()
    form = site.client.post("/chat/text", data={"id": "msg-0001", "text": "hi"}, headers=FROM_THE_PAGE)
    plain = site.client.post("/chat/text", content=b'{"id": "msg-0001", "text": "hi"}',
                             headers=FROM_THE_PAGE | {"Content-Type": "text/plain"})
    assert form.status_code == plain.status_code == 415 and site.bot.messages == []


BAD_BODIES = {
    "not-json": b"{not json",
    "a-list": b'["hi"]',
    "no-id": b'{"text": "hi"}',
    "short-id": b'{"id": "m-1", "text": "hi"}',
    "id-with-markup": b'{"id": "msg-0001<b>", "text": "hi"}',
    "no-words": b'{"id": "msg-0001", "text": "   "}',
    "a-number": b'{"id": "msg-0001", "text": 5}',
    "a-nul": b'{"id": "msg-0001", "text": "a\\u0000b"}',
    "half-a-letter": b'{"id": "msg-0001", "text": "\\ud800"}',
    "not-utf8": b'{"id": "msg-0001", "text": "\xff"}',
}


@pytest.mark.parametrize("body", BAD_BODIES.values(), ids=BAD_BODIES.keys())
def test_a_malformed_message_is_a_bad_request_and_nothing_is_written(chat, body):
    site = Site(chat)
    maker = site.visit()
    reply = site.client.post("/chat/text", content=body, headers=FROM_THE_PAGE | {"Content-Type": "application/json"})
    assert (reply.status_code, reply.json()) == (400, {"error": "bad_request"})
    assert site.bot.messages == [] and chat.lines(maker).lines == ()


def test_her_words_stop_at_what_one_translation_takes(chat):
    site = Site(chat)
    site.visit()
    assert say(site.client, "ಅ" * 1001).status_code == 413
    assert say(site.client, "ಅ" * 1000, message="msg-0002").status_code == 200


def test_a_body_too_big_for_any_message_is_refused(chat):
    site = Site(chat)
    site.visit()
    reply = site.client.post("/chat/text", content=b"x" * 20_000,
                             headers=FROM_THE_PAGE | {"Content-Type": "application/json"})
    assert reply.status_code == 413 and site.bot.messages == []


# ---------- only her own page ----------

OTHER_SITES = {
    "another-site": {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
    "older-browser-on-another-site": {"Origin": "https://evil.example"},
    "no-origin-at-all": {},
    "a-sibling-tunnel": {"Origin": "https://other.trycloudflare.com", "Sec-Fetch-Site": "same-site"},
    "a-plain-http-copy": {"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"},
    "typed-into-the-address-bar": {"Sec-Fetch-Site": "none"},
}


@pytest.mark.parametrize("headers", OTHER_SITES.values(), ids=OTHER_SITES.keys())
def test_a_post_from_anywhere_but_her_own_page_is_refused(chat, headers):
    site = Site(chat)
    maker = site.visit()
    site.agreed.add(maker)
    assert say(site.client, "hi", headers=headers).status_code == 403
    assert send(site.client, "/chat/photo", label_photo(), headers=headers).status_code == 403
    assert site.bot.messages == [] and chat.lines(maker).lines == ()


def test_her_page_is_believed_when_the_browser_hides_its_origin(chat):
    """Under some referrer policies a browser sends Origin "null"; Sec-Fetch-Site, which only a browser sets,
    then decides."""
    site = Site(chat)
    site.visit()
    assert say(site.client, "hi", headers={"Origin": "null", "Sec-Fetch-Site": "same-origin"}).status_code == 200


def test_on_this_laptop_her_page_posts_over_plain_http(chat):
    site = Site(chat)
    laptop = TestClient(site.app, base_url="http://127.0.0.1:8010")
    secret = secret_in(laptop.get("/"))
    headers = {"Cookie": f"{COOKIE}={secret}", "Origin": "http://127.0.0.1:8010", "Sec-Fetch-Site": "same-origin"}
    assert say(laptop, "hi", headers=headers).status_code == 200
    assert [inbound.maker_id for inbound in site.bot.messages] == [maker_for(secret)]


def test_a_host_name_not_on_the_list_gets_nothing(chat):
    """A stranger's domain pointed at this laptop (DNS rebinding) is refused, the page included."""
    client = Site(chat).client
    assert client.get("/", headers={"Host": "rebound.example"}).status_code == 400
    assert client.get("/chat/lines", headers={"Host": "rebound.example"}).status_code == 400


@pytest.mark.parametrize("host", [
    "x.trycloudflare.com:@evil.example",
    "evil.example?.trycloudflare.com",
    "evil.example#.trycloudflare.com",
    "<b>.trycloudflare.com",
    "a" * 2500 + ".trycloudflare.com",
], ids=["at-sign", "query", "fragment", "markup", "too-long-for-a-qr-code"])
def test_a_host_that_is_not_plainly_a_name_and_port_is_refused_before_the_page(chat, host):
    """Security review, 4 Dec: Starlette's host check reads only what comes before the first ":" and the name's
    ending, so these passed it. The page then drew a QR code of an address elsewhere, or failed on one too long."""
    reply = Site(chat, hosts=DEFAULT_HOSTS).client.get("/", headers={"Host": host})
    assert reply.status_code == 400 and 'class="scan"' not in reply.text


def test_a_tunnel_name_still_gets_her_page_and_its_code(chat):
    reply = Site(chat, hosts=DEFAULT_HOSTS).client.get("/", headers={"Host": "quiet-river.trycloudflare.com"})
    assert reply.status_code == 200 and qr_svg("https://quiet-river.trycloudflare.com/") in reply.text


def test_reads_of_her_chat_from_another_site_are_refused(chat):
    site = Site(chat)
    maker = site.visit()
    chat.send_media(maker, Media("", "image/png", b"\x89PNG the label"))
    file = site.lines()[0]["file"]
    assert site.client.get("/chat/lines", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert site.client.get(file, headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
    assert site.client.get(file, headers={"Sec-Fetch-Site": "none"}).status_code == 200  # a link she opened herself


# ---------- her photos and voice notes ----------

def test_photos_and_voice_notes_wait_until_she_has_agreed_to_start(chat):
    site = Site(chat)
    maker = site.visit()
    early = send(site.client, "/chat/photo", label_photo())
    assert (early.status_code, early.json()) == (409, {"error": "not_yet"})
    assert send(site.client, "/chat/voice", WEBM).status_code == 409
    assert site.bot.messages == [] and chat.lines(maker).lines == () and chat.uploads(maker) == 0
    site.agreed.add(maker)
    assert send(site.client, "/chat/photo", label_photo()).status_code == 200


@pytest.mark.parametrize("route, data", [("/chat/photo", None), ("/chat/voice", WEBM)])
def test_a_file_still_coming_in_when_she_deletes_her_case_is_not_kept(chat, monkeypatch, route, data):
    """CodeRabbit, 5 Dec: her consent was checked before her file was read, so a delete that finished while it came
    in left the file stored after it, though deleting her case deletes her files."""
    site = Site(chat)
    maker = site.visit()
    site.agreed.add(maker)
    write = chat.add_line

    def deleted_meanwhile(*args):
        site.agreed.discard(maker)  # her "Yes, delete" finished while the file came in
        return write(*args)

    monkeypatch.setattr(chat, "add_line", deleted_meanwhile)
    reply = send(site.client, route, data or label_photo())
    assert (reply.status_code, reply.json()) == (409, {"error": "not_yet"})
    assert site.bot.messages == [] and chat.lines(maker).lines == () and chat.uploads(maker) == 0


def test_her_photo_reaches_the_bot_saved_again_without_where_it_was_taken(chat):
    site = Site(chat)
    maker = site.visit()
    site.agreed.add(maker)
    assert send(site.client, "/chat/photo", phone_photo()).status_code == 200
    [inbound] = site.bot.messages
    kept = chat.fetch_media(inbound.media_id)
    assert inbound.kind is InboundKind.IMAGE and kept.mime_type == "image/jpeg"
    assert b"Exif" not in kept.data and b"PhoneMaker" not in kept.data
    photo = site.lines()[0]
    assert (photo["side"], photo["kind"], photo["type"]) == ("her", "file", "image/jpeg")
    assert photo["file"] == f"/chat/media/{inbound.media_id}"
    served = site.client.get(photo["file"])
    assert (served.status_code, served.content, served.headers["content-type"]) == (200, kept.data, "image/jpeg")


def test_a_photo_sent_again_is_kept_for_a_restart_as_the_file_the_bot_was_given(database):
    """CodeRabbit on #8, 5 Dec: a try the bot did not take left its journal entry (clearing it failed) while its
    photo was taken back. The page sent the photo again, a new file, and it was queued while the journal still named
    the old one: a restart before it ran would have run a file that is gone."""
    chat, journal = WebChat(database), SqliteIntake(database)
    site = Site(chat, worker=Later(), journal=journal)
    maker = site.visit()
    site.agreed.add(maker)
    journal.add(Inbound(message_id(maker, "msg-0003"), maker, InboundKind.IMAGE, media_id="taken-back"))
    assert send(site.client, "/chat/photo", phone_photo()).status_code == 200
    [kept], [photo] = journal.unfinished(), site.lines()
    assert photo["file"] == f"/chat/media/{kept.media_id}" and chat.fetch_media(kept.media_id).data


def test_a_restart_runs_her_messages_in_the_order_she_sent_them_even_one_the_bot_took_again(database):
    """CodeRabbit's re-checks of #8, 5 Dec. Moving a message the bot took again behind the others (fcb96a4) put it
    behind a message the last run left with it and the bot had not taken yet: a restart would have run her later
    answer first, against the wrong question. Each message keeps its place, so a restart runs them as she sent them."""
    chat, journal = WebChat(database), SqliteIntake(database)
    site = Site(chat, worker=Later(), journal=journal)
    maker = site.visit()
    for message, text in (("msg-0001", "hi"), ("msg-0002", "yes")):  # left by the last run, not taken again yet
        journal.add(Inbound(message_id(maker, message), maker, InboundKind.TEXT, text=text))
    assert say(site.client, "no", message="msg-0003").status_code == 200  # a newer one
    assert say(site.client, "hi", message="msg-0001").status_code == 200  # the page sends the first again
    assert [kept.text for kept in journal.unfinished()] == ["hi", "yes", "no"]


def test_a_message_sent_again_with_other_words_is_refused_and_runs_as_her_chat_shows_it(database):
    """CodeRabbit's re-checks of a522eed and a7b35b1: the page sends a message again as it first was, but a page
    changed by hand could send other words under its id. Her chat and the journal keep the first words. Taken, the
    other words would be counted against the address's spend while the bot ran hers, so the request is refused, and
    sent again as it was, the message runs as her chat shows it."""
    chat, journal, later = WebChat(database), SqliteIntake(database), Later()
    site = Site(chat, worker=later, journal=journal)
    maker = site.visit()
    left = message_id(maker, "msg-0001")
    chat.add_line(maker, left, "text", "hi")  # the last run left her line and the message it kept
    journal.add(Inbound(left, maker, InboundKind.TEXT, text="hi"))
    reply = say(site.client, "bye")
    assert (reply.status_code, reply.json()) == (409, {"error": "another_message"})
    assert [kept.text for kept in journal.unfinished()] == ["hi"] and later.tasks == []
    reply = say(site.client, "hi")
    [line] = site.lines()
    assert (reply.status_code, reply.json(), line["text"]) == (200, {"line": line["id"]}, "hi")
    [task] = later.tasks
    task()
    assert [inbound.text for inbound in site.bot.messages] == ["hi"]


HER_LINE = {  # her line for msg-0001, as an earlier try wrote it
    "words": lambda chat, maker, mid: chat.add_line(maker, mid, "text", "hi"),
    "tap": lambda chat, maker, mid: chat.add_line(maker, mid, "tap", "Yes", tapped=OutgoingButton("A:q1:yes", "Yes")),
    "old tap": lambda chat, maker, mid: chat.add_line(maker, mid, "tap", "Yes"),  # from before taps kept their button
    "photo": lambda chat, maker, mid: chat.add_line(maker, mid, "file", upload=Media("", "image/jpeg", b"\xff\xd8\xff")),
}
SENT_AGAIN_AS = {  # msg-0001 sent again through a route
    "other words": lambda client: say(client, "bye"),
    "words": lambda client: say(client, "hi"),
    "tap": lambda client: tap(client, "A:q1:yes", "Yes", message="msg-0001"),
    "another button": lambda client: tap(client, "A:q1:no", "No", message="msg-0001"),
    "another id": lambda client: tap(client, "A:q1:no", "Yes", message="msg-0001"),  # the title her line shows
    "photo": lambda client: send(client, "/chat/photo", phone_photo(), message="msg-0001"),
    "voice": lambda client: send(client, "/chat/voice", WEBM, message="msg-0001"),
}


@pytest.mark.parametrize("kept, again", [
    ("words", "other words"), ("tap", "another button"), ("tap", "another id"), ("old tap", "another button"),
    ("words", "tap"), ("tap", "words"), ("photo", "words"), ("words", "photo"), ("photo", "voice")])
def test_a_message_sent_again_as_another_is_refused_and_never_reaches_the_bot(chat, kept, again):
    """CodeRabbit's re-checks of a522eed and a7b35b1, and the code review of a7b35b1: an id names one of her messages,
    whatever the route. A page changed by hand could send other words under it, another button, or another kind of
    message: her chat would show one message, the bot be given another, and the cost counted be for a third. So
    such a request is refused, and nothing is written."""
    site = Site(chat)
    maker = site.visit()
    site.agreed.add(maker)
    HER_LINE[kept](chat, maker, message_id(maker, "msg-0001"))
    reply = SENT_AGAIN_AS[again](site.client)
    assert (reply.status_code, reply.json()) == (409, {"error": "another_message"})
    assert site.bot.messages == [] and len(site.lines()) == 1 and chat.uploads(maker) == int(kept == "photo")


NOT_PHOTOS ={"words": lambda: b"just some words", "gif": gif, "a-jpeg-start-then-junk": lambda: b"\xff\xd8\xff" + bytes(500)}


@pytest.mark.parametrize("make", NOT_PHOTOS.values(), ids=NOT_PHOTOS.keys())
def test_what_is_not_a_photo_is_refused_and_nothing_is_kept(chat, make):
    site = Site(chat)
    maker = site.visit()
    site.agreed.add(maker)
    reply = send(site.client, "/chat/photo", make())
    assert (reply.status_code, reply.json()) == (415, {"error": "not_a_photo"})
    assert site.bot.messages == [] and chat.uploads(maker) == 0


@pytest.mark.parametrize("data, kind", [(WEBM, "audio/webm"), (MP4, "audio/mp4"), (OGG, "audio/ogg")],
                         ids=["android", "iphone", "ogg"])
def test_a_voice_note_is_known_by_its_first_bytes(chat, data, kind):
    site = Site(chat)
    maker = site.visit()
    site.agreed.add(maker)
    assert send(site.client, "/chat/voice", data).status_code == 200
    [inbound] = site.bot.messages
    assert inbound.kind is InboundKind.AUDIO and chat.fetch_media(inbound.media_id) == Media(inbound.media_id, kind, data)


def test_what_is_not_a_voice_note_is_refused(chat):
    site = Site(chat)
    maker = site.visit()
    site.agreed.add(maker)
    reply = send(site.client, "/chat/voice", label_photo())
    assert (reply.status_code, reply.json()) == (415, {"error": "not_a_voice_note"}) and chat.uploads(maker) == 0


def test_an_upload_over_its_size_is_refused_even_when_sent_with_no_length(chat):
    site = Site(chat, limits=WebLimits(photo_bytes=1000, voice_bytes=1000))
    maker = site.visit()
    site.agreed.add(maker)
    assert send(site.client, "/chat/voice", WEBM + bytes(1000)).status_code == 413
    streamed = site.client.post("/chat/photo", content=iter([b"\xff\xd8\xff" + bytes(600), bytes(600)]),
                                headers=FROM_THE_PAGE | {"X-Angatlo-Message": "msg-0003"})
    assert streamed.status_code == 413 and site.bot.messages == []


def test_an_upload_too_slow_to_arrive_is_refused_and_may_be_sent_again(chat, monkeypatch):
    async def too_slow(request, limit, seconds):
        raise SlowBody(f"over {seconds} s")

    monkeypatch.setattr("angatlo.webchat.read_capped", too_slow)
    site = Site(chat)
    maker = site.visit()
    site.agreed.add(maker)
    reply = send(site.client, "/chat/photo", label_photo())
    assert (reply.status_code, reply.json()) == (408, {"error": "too_slow"})
    assert site.bot.messages == [] and chat.uploads(maker) == 0


class BrokenChat(WebChat):
    """Her chat with a fault in the code: reading it raises an error no route expects."""

    def lines(self, maker_id, after=0, limit=50):
        raise RuntimeError("a fault in the code")


def test_a_crash_answers_with_the_safety_headers_too(database):
    site = Site(BrokenChat(database))
    phone = TestClient(site.app, base_url=SITE, raise_server_exceptions=False)
    site.visit(phone)
    reply = phone.get("/chat/lines")
    assert reply.status_code == 500
    assert reply.headers["content-security-policy"] == POLICY and reply.headers["x-frame-options"] == "DENY"
    assert reply.headers["cache-control"] == "no-store"


def test_an_upload_names_its_message(chat):
    site = Site(chat)
    maker = site.visit()
    site.agreed.add(maker)
    missing = site.client.post("/chat/photo", content=label_photo(), headers=FROM_THE_PAGE)
    broken = send(site.client, "/chat/photo", label_photo(), message="no spaces here")
    assert missing.status_code == broken.status_code == 400 and site.bot.messages == []


# ---------- her chat and her files out ----------

def test_her_chat_comes_a_page_at_a_time_with_its_first_line_and_whether_she_agreed(chat):
    site = Site(chat)
    maker = site.visit()
    for number in range(3):
        chat.send_text(maker, f"line {number}")
    first = site.client.get("/chat/lines").json()
    assert (first["first"], first["more"], first["agreed"]) == (first["lines"][0]["id"], False, False)
    later = site.client.get("/chat/lines", params={"after": first["lines"][1]["id"]}).json()
    assert [line["text"] for line in later["lines"]] == ["line 2"]
    site.agreed.add(maker)
    assert site.client.get("/chat/lines").json()["agreed"] is True
    assert site.client.get("/chat/lines", params={"after": "-1"}).status_code == 400
    assert site.client.get("/chat/lines", params={"after": "x"}).status_code == 400


def test_her_chat_says_which_of_the_four_steps_her_case_is_on(chat):
    """For the bar above her chat (agent/progress.py)."""
    site = Site(chat)
    maker = site.visit()
    assert site.client.get("/chat/lines").json()["step"] == NOT_STARTED
    site.steps[maker] = QUESTIONS
    assert site.client.get("/chat/lines").json()["step"] == QUESTIONS


def test_a_helpers_words_reach_her_page_as_the_helpers(chat):
    """Her page labels a helper's line as the JanAI Café helper's (static/chat.js)."""
    site = Site(chat)
    maker = site.visit()
    chat.send_from_helper(maker, "Namaste! I am checking your FSSAI number now.")
    [line] = site.lines()
    assert (line["side"], line["kind"], line["text"]) == ("helper", "text",
                                                         "Namaste! I am checking your FSSAI number now.")


def test_her_files_are_hers_alone(chat):
    site = Site(chat)
    maker = site.visit()
    site.agreed.add(maker)
    send(site.client, "/chat/photo", label_photo())
    file = site.lines()[0]["file"]
    other = site.phone()
    site.visit(other)
    refused = other.get(file)
    assert (refused.status_code, refused.json()) == (404, {"error": "not_found"})
    assert site.client.get("/chat/media/not-a-file-id").status_code == 404


def test_a_voice_reply_is_served_in_byte_ranges_as_iphones_ask(chat):
    site = Site(chat)
    maker = site.visit()
    voice = bytes(range(256)) * 4
    chat.send_media(maker, Media("", "audio/mpeg", voice))
    file = site.lines()[0]["file"]

    def get(wanted: str):
        return site.client.get(file, headers={"Range": wanted} if wanted else {})

    whole = get("")
    assert (whole.status_code, whole.content, whole.headers["accept-ranges"]) == (200, voice, "bytes")
    start = get("bytes=0-99")
    assert (start.status_code, start.content, start.headers["content-range"]) == (206, voice[:100], "bytes 0-99/1024")
    assert get("bytes=1000-").content == voice[1000:]
    assert get("bytes=-24").headers["content-range"] == "bytes 1000-1023/1024"
    assert get("bytes=1000-5000").headers["content-range"] == "bytes 1000-1023/1024"
    past = get("bytes=5000-")
    assert (past.status_code, past.headers["content-range"]) == (416, "bytes */1024")
    assert get("bytes=0-1,5-6").status_code == 200 and get("bytes=9-3").status_code == 200  # not one plain range


def test_her_label_sheet_downloads_as_a_file_and_her_label_opens_in_the_page(chat):
    site = Site(chat)
    maker = site.visit()
    chat.send_media(maker, Media("", "application/pdf", b"%PDF-1.7 the sheet"))
    chat.send_media(maker, Media("", "image/png", b"\x89PNG the label"))
    sheet, label = (site.client.get(line["file"]) for line in site.lines())
    assert sheet.headers["content-disposition"] == 'attachment; filename="angatlo-label.pdf"'
    assert label.headers["content-disposition"] == "inline"


# ---------- when the bot cannot take it ----------

def test_when_the_bot_is_too_busy_her_line_comes_back_out_so_she_can_send_it_again(chat):
    site = Site(chat, worker=Full())
    maker = site.visit()
    reply = say(site.client, "hi")
    assert (reply.status_code, reply.json()) == (503, {"error": "busy"}) and chat.lines(maker).lines == ()


def test_past_her_own_limit_her_line_comes_back_out(chat):
    site = Site(chat, limiter=RateLimit(limit=1))
    maker = site.visit()
    assert say(site.client, "hi").status_code == 200
    reply = say(site.client, "hello", message="msg-0002")
    assert (reply.status_code, reply.json()) == (429, {"error": "limited"})
    assert [line.text for line in chat.lines(maker).lines] == ["hi", "Got it."]


def test_a_store_that_fails_answers_busy_and_the_bot_is_given_nothing(database):
    class Locked(WebChat):
        def add_line(self, *args, **kwargs):
            raise TemporaryError("SQLite: database is locked")

    site = Site(Locked(database))
    site.visit()
    reply = say(site.client, "hi")
    assert (reply.status_code, reply.json()) == (503, {"error": "busy"}) and site.bot.messages == []


# ---------- limits ----------

def test_one_network_address_may_send_so_many_messages_a_minute(chat):
    site = Site(chat, limits=WebLimits(messages_per_minute=2))
    site.visit()
    assert [say(site.client, "hi", message=f"msg-000{number}").status_code for number in (1, 2, 3)] == [200, 200, 429]
    assert say(site.client, "hi", message="msg-0004", headers=FROM_THE_PAGE | ELSEWHERE).status_code == 200


def test_a_phone_on_ipv6_cannot_dodge_the_limits_by_changing_its_address(chat):
    """A phone holds a whole /64 of IPv6 addresses, so the limits count by the block."""
    site = Site(chat, limits=WebLimits(messages_per_minute=1))
    site.visit()

    def from_address(address, message):
        return say(site.client, "hi", message=message, headers=FROM_THE_PAGE | {"CF-Connecting-IP": address})

    assert from_address("2001:db8:1:2::a", "msg-0001").status_code == 200
    assert from_address("2001:db8:1:2:ffff::b", "msg-0002").status_code == 429  # the same /64
    assert from_address("2001:db8:1:3::a", "msg-0003").status_code == 200  # another phone's


def test_one_network_address_may_start_so_many_chats_an_hour(chat):
    site = Site(chat, limits=WebLimits(new_chats_per_hour=1))
    site.visit()
    assert say(site.client, "hi").status_code == 200
    second = site.phone()
    site.visit(second)
    assert say(second, "hi").status_code == 429
    assert say(site.client, "and again", message="msg-0002").status_code == 200  # the chat she started goes on
    assert say(second, "hi", headers=FROM_THE_PAGE | ELSEWHERE).status_code == 200


def test_one_network_address_may_upload_so_many_bytes_an_hour(chat):
    photo = label_photo()
    site = Site(chat, limits=WebLimits(upload_bytes_per_hour=len(photo) + 100))
    maker = site.visit()
    site.agreed.add(maker)
    assert send(site.client, "/chat/photo", photo).status_code == 200
    assert send(site.client, "/chat/photo", photo, message="msg-0004").status_code == 429
    assert send(site.client, "/chat/photo", photo, message="msg-0005", headers=FROM_THE_PAGE | ELSEWHERE).status_code == 200


def test_one_network_address_may_upload_so_many_bytes_a_day(chat):
    """Past the day's bytes nothing more is taken, even in a new hour; a file refused by one budget takes nothing
    from the other."""
    photo = label_photo()
    clock = Clock()
    site = Site(chat, limits=WebLimits(upload_bytes_per_day=2 * len(photo) + 100,
                                       upload_bytes_per_hour=len(photo) + 100), clock=clock)
    maker = site.visit()
    site.agreed.add(maker)
    assert send(site.client, "/chat/photo", photo).status_code == 200
    assert send(site.client, "/chat/photo", photo, message="msg-0004").status_code == 429  # this hour's are used
    clock.now = 3600.0
    assert send(site.client, "/chat/photo", photo, message="msg-0005").status_code == 200  # the refused one took nothing
    clock.now = 7200.0
    assert send(site.client, "/chat/photo", photo, message="msg-0006").status_code == 429  # today's are used
    assert send(site.client, "/chat/photo", photo, message="msg-0007", headers=FROM_THE_PAGE | ELSEWHERE).status_code == 200


def test_her_files_may_fill_so_many_bytes(database):
    """A maker's own share of the space, so a few chats cannot fill what every maker's files share."""
    site = Site(WebChat(database, bytes_per_maker=2 * len(WEBM)))
    maker = site.visit()
    site.agreed.add(maker)
    assert send(site.client, "/chat/voice", WEBM).status_code == 200
    assert send(site.client, "/chat/voice", WEBM, message="msg-0004").status_code == 200
    over = send(site.client, "/chat/voice", WEBM, message="msg-0005")
    assert (over.status_code, over.json()) == (429, {"error": "her_uploads"})


def test_each_message_is_counted_at_what_it_may_cost_on_sarvam():
    """Its reply in her language, and her words translated, her voice note heard or her photo read twice at most."""
    assert text_paise("hi") == REPLY_PAISE + 1 and text_paise("x" * 1000) == REPLY_PAISE + 200
    assert (VOICE_PAISE, PHOTO_PAISE) == (25, 200)


def test_one_network_address_may_make_the_bot_spend_so_much_an_hour(chat):
    """Every new chat is a new maker with limits of her own, so the address counts what its messages may cost:
    a script cannot use up the day's Sarvam cap for every maker."""
    site = Site(chat, limits=WebLimits(spend_paise_per_hour=2 * REPLY_PAISE))
    site.visit()
    taps = [tap(site.client, "G0:yes", "Yes", message=f"msg-000{number}") for number in (1, 2, 3)]
    assert [reply.status_code for reply in taps] == [200, 200, 429] and taps[2].json() == {"error": "limited"}
    assert tap(site.client, "G0:yes", "Yes", message="msg-0004").status_code == 429
    other = site.phone()
    site.visit(other)
    assert say(other, "hi", headers=FROM_THE_PAGE | ELSEWHERE).status_code == 200


def test_long_words_cost_more_than_short_ones(chat):
    site = Site(chat, limits=WebLimits(spend_paise_per_hour=text_paise("x" * 995)))
    site.visit()
    assert say(site.client, "x" * 1000).status_code == 429
    assert say(site.client, "x" * 995, message="msg-0002").status_code == 200


def test_a_message_the_bot_did_not_take_or_had_taken_already_costs_nothing_more(chat):
    site = Site(chat, limiter=RateLimit(limit=1), limits=WebLimits(spend_paise_per_hour=2 * text_paise("hi")))
    site.visit()
    assert say(site.client, "hi").status_code == 200
    assert say(site.client, "hi").status_code == 200  # sent again: the bot runs it once, so it counts once
    assert say(site.client, "hello", message="msg-0002").status_code == 429  # past her own limit: not taken
    other = site.phone()
    site.visit(other)
    assert say(other, "hi").status_code == 200  # the two above gave back what they took


def test_a_message_that_fails_gives_back_its_cost_and_its_new_chat(database):
    class FailsOnce(WebChat):
        failures = 1

        def add_line(self, *args, **kwargs):
            if self.failures:
                self.failures -= 1
                raise RuntimeError("a bug")
            return super().add_line(*args, **kwargs)

    site = Site(FailsOnce(database), limits=WebLimits(new_chats_per_hour=1, spend_paise_per_hour=text_paise("hi")))
    site.visit()
    with pytest.raises(RuntimeError):
        say(site.client, "hi")
    assert say(site.client, "hi", message="msg-0002").status_code == 200


def test_one_network_address_may_read_so_often_a_minute(chat):
    """Her page asks every 2 seconds while she chats; a flood of reads would hold up every maker's messages. The
    page itself counts too, since through the tunnel it draws a QR code."""
    site = Site(chat, limits=WebLimits(reads_per_minute=3))
    maker = site.visit()
    chat.send_media(maker, Media("", "audio/mpeg", b"ID3 her voice reply"))
    [line] = site.lines()
    assert site.client.get(line["file"]).status_code == 200
    lines, file, page = site.client.get("/chat/lines"), site.client.get(line["file"]), site.client.get("/")
    assert (lines.status_code, lines.json(), file.status_code, page.status_code) == (429, {"error": "limited"}, 429, 429)
    assert site.client.get("/chat/lines", headers=ELSEWHERE).status_code == 200


def test_over_the_limit_her_page_says_so_in_words_in_every_language(chat):
    """Code review, 4 Dec: a page refused over the limit showed {"error": "limited"}, code she cannot read."""
    site = Site(chat, limits=WebLimits(reads_per_minute=1))
    assert site.client.get("/").status_code == 200
    reply = site.client.get("/")
    assert (reply.status_code, reply.headers["content-type"]) == (429, "text/plain; charset=utf-8")
    assert reply.text.splitlines() == [WORDS[language]["wait"] for language in ORDER]


def test_an_ipv4_address_written_the_ipv6_way_counts_as_itself(chat):
    """Not as one /64 that every such address would share."""
    site = Site(chat, limits=WebLimits(messages_per_minute=1))
    site.visit()

    def from_address(address, message):
        return say(site.client, "hi", message=message, headers=FROM_THE_PAGE | {"CF-Connecting-IP": address})

    assert from_address("203.0.113.9", "msg-0001").status_code == 200
    assert from_address("::ffff:203.0.113.9", "msg-0002").status_code == 429
    assert from_address("::ffff:203.0.113.10", "msg-0003").status_code == 200


def test_her_share_of_uploads_and_the_web_chats_space_are_kept(database):
    shared = Site(WebChat(database, uploads_per_maker=1))
    maker = shared.visit()
    shared.agreed.add(maker)
    assert send(shared.client, "/chat/voice", WEBM).status_code == 200
    over = send(shared.client, "/chat/voice", WEBM, message="msg-0004")
    assert (over.status_code, over.json()) == (429, {"error": "her_uploads"})
    full = Site(WebChat(database, total_bytes=10))
    other = full.visit()
    full.agreed.add(other)
    reply = send(full.client, "/chat/voice", WEBM)
    assert (reply.status_code, reply.json()) == (507, {"error": "full"})


# ---------- her page and its files ----------

def page_data(page: str) -> dict:
    found = re.search(r'<script type="application/json" id="page-data">(.+?)</script>', page, re.S)
    return json.loads(found.group(1))


def test_her_page_offers_the_four_languages_each_with_its_first_message(chat):
    page = Site(chat).client.get("/").text
    for language in ORDER:
        assert NAMES[language] in page and FIRST_MESSAGES[language] in page
    data = page_data(page)
    assert data["words"] == {language: dict(words) for language, words in WORDS.items()}
    assert data["order"] == list(ORDER)
    assert data["limits"] == {"text": 1000, "photo": 5 * 1024**2, "voice": 2 * 1024**2, "record_seconds": 28}


def test_her_page_numbers_its_four_steps_as_her_case_counts_them_and_hides_them_until_she_starts(chat):
    page = Site(chat).client.get("/").text
    assert re.search(r'<ol id="steps"[^>]* hidden>', page)
    assert [int(number) for number in re.findall(r'data-step="(\d+)"', page)] == [PHOTOS, QUESTIONS, LABEL, LISTING]


def test_through_the_tunnel_her_page_shows_a_code_that_opens_it_on_a_phone(chat):
    """The code holds the page's address alone, never her cookie, so a phone that scans it starts a chat of its
    own. A laptop screen shows it; a phone's does not (chat.css)."""
    page = Site(chat).client.get("/").text
    assert 'class="scan"' in page and qr_svg("https://testserver/") in page


def test_on_this_laptop_her_page_shows_no_code_as_a_phone_cannot_open_that_address(chat):
    laptop = TestClient(Site(chat).app, base_url="http://127.0.0.1:8010")
    page = laptop.get("/").text
    assert "Angatlo" in page and 'class="scan"' not in page and 'class="segno"' not in page


def test_her_page_runs_no_inline_code_and_loads_nothing_from_elsewhere(chat):
    """The Content-Security-Policy would block either; this keeps the page from depending on them. Its pictures
    are drawn in the page, so some links lead to a drawing on the page itself."""
    page = Site(chat).client.get("/").text
    assert not re.search(r"<style|\sstyle=|\son[a-z]+=|javascript:", page, re.I)
    scripts = re.findall(r"<script([^>]*)>", page)
    assert scripts and all('src="/static/' in found or 'type="application/json"' in found for found in scripts)
    assert all(url.startswith(("/static/", "#")) for url in re.findall(r'(?:src|href)="([^"]*)"', page))
    assert set(re.findall(r'href="#([^"]*)"', page)) <= set(re.findall(r'\sid="([^"]*)"', page))


@pytest.mark.parametrize("name, kind", [("chat.js", "text/javascript"), ("chat.css", "text/css"),
                                        ("chat-words.js", "text/javascript"), ("welcome.css", "text/css"),
                                        ("chat-sheets.js", "text/javascript"),
                                        ("sheets.css", "text/css"),
                                        ("angatlo-logo.svg", "image/svg+xml"),
                                        ("chat-pattern.svg", "image/svg+xml"),
                                        *[(font.file, "font/woff") for font in WEB_FONTS]])
def test_the_pages_files_come_with_their_types_and_are_checked_before_reuse(chat, name, kind):
    """The types are the server's own, never the laptop's registry, which can call a script text/plain: with
    nosniff, a browser would then refuse to run it."""
    client = Site(chat).client
    first = client.get(f"/static/{name}")
    assert (first.status_code, first.headers["content-type"].split(";")[0]) == (200, kind) and first.content
    assert first.headers["cache-control"] == "no-cache" and first.headers["x-content-type-options"] == "nosniff"
    again = client.get(f"/static/{name}", headers={"If-None-Match": first.headers["etag"]})
    assert (again.status_code, again.content) == (304, b"")


def test_every_file_her_page_needs_ships_with_the_package():
    """pip installs only the files pyproject.toml's package-data names, and the bot reads every page file when
    it starts: one left out would stop an installed bot at once."""
    settings = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text("utf-8"))
    patterns = settings["tool"]["setuptools"]["package-data"]["angatlo"]
    package = Path(webchat.__file__).parent
    needed = [path for path, _kind in PAGE_FILES.values()] + sorted(webchat.TEMPLATES.glob("chat*.html"))
    unshipped = [path.relative_to(package).as_posix() for path in needed
                 if not any(fnmatch.fnmatch(path.relative_to(package).as_posix(), pattern) for pattern in patterns)]
    assert unshipped == []


def test_the_page_shows_angatlos_one_logo(chat):
    assert Site(chat).client.get("/static/angatlo-logo.svg").content == LOGO.read_bytes()


def test_no_other_file_is_served(chat):
    client = Site(chat).client
    for path in ("/static/chat.html", "/static/settings.py", "/static/..%2Fapp.py", "/static/"):
        assert client.get(path).status_code == 404, path


# ---------- headers, logs, and where it runs ----------

SAFETY = {"content-security-policy": "frame-ancestors 'none'", "x-content-type-options": "nosniff",
          "referrer-policy": "no-referrer", "permissions-policy": "microphone=(self)", "x-frame-options": "DENY"}


def test_every_answer_carries_the_safety_headers_and_her_chat_is_never_cached(chat):
    site = Site(chat)
    maker = site.visit()
    chat.send_media(maker, Media("", "image/png", b"\x89PNG the label"))
    answers = [site.client.get("/"), site.client.get("/chat/lines"), site.client.get(site.lines()[0]["file"]),
               say(site.client, "hi", headers={"Origin": "https://evil.example"}), site.client.get("/health")]
    for answer in answers:
        assert all(value in answer.headers.get(name, "") for name, value in SAFETY.items()), answer.request.url
    assert all(answer.headers["cache-control"] == "no-store" for answer in answers[:4])
    policy = answers[0].headers["content-security-policy"]
    assert "script-src 'self'" in policy and "unsafe-inline" not in policy


def test_the_logs_carry_none_of_her_words_her_id_or_her_cookie(chat, caplog):
    caplog.set_level(logging.DEBUG)
    site = Site(chat)
    secret = secret_in(site.client.get("/"))
    maker = maker_for(secret)
    say(site.client, "my secret recipe")
    say(site.client, "my secret recipe", message="msg-0002", headers={"Origin": "https://evil.example"})
    send(site.client, "/chat/photo", b"my secret recipe")  # before she agreed
    site.agreed.add(maker)
    send(site.client, "/chat/photo", b"my secret recipe", message="msg-0004")  # not a photo
    logged = " ".join(repr(vars(record)) for record in caplog.records)
    assert "web chat request refused" in logged
    assert not any(hidden in logged for hidden in ("my secret recipe", maker[len(WEB_MAKER):], secret))


def test_the_web_chat_runs_in_web_mode_only(chat):
    setup = WebChatSetup(chat, agreed=lambda maker: False, clean_photo=resave)
    with pytest.raises(ValueError, match="web"):
        create_app(WHATSAPP, Bot(chat), worker=RunNow(), web=setup)

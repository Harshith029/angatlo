"""The bot as it runs live: every real adapter, store and timer, with Meta and Sarvam answered by a
stand-in that follows their documented shapes. No network."""
import json
import logging
import sys
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from label_photos import label_photo
from test_label_reader import SAMBAR_REPLY
from test_shops import SAVED
from test_whatsapp import MAKER, signed, webhook

from angatlo.agent.policy import DEFAULT_POLICY
from angatlo.agent.progress import NOT_STARTED
from angatlo.agent.state import Case, Stage
from angatlo.app import (
    AlreadyRunning,
    Bot,
    DriverStopped,
    MAX_CONNECTIONS,
    InstanceLock,
    JsonLines,
    Plain,
    build,
    main,
    web_chat_for,
)
from angatlo.adapters.render import EdgeLabelDrawer
from angatlo.adapters.webchat import WebChat
from angatlo.adapters.whatsapp import WhatsAppClient
from angatlo.runtime.labels import LabelMaker
from angatlo.runtime.ports import WEB_MAKER, Inbound, InboundKind, PermanentError
from angatlo.runtime.shops import SAMPLE_LISTING
from angatlo.runtime.sqlite_store import (
    Database,
    SqliteAudit,
    SqliteCaseStore,
    SqliteHandoffs,
    SqliteInbox,
    SqliteIntake,
    SqliteSpend,
)
from angatlo.runtime.timers import SqliteTimers, TimerScheduler
from angatlo.server import create_app
from angatlo.settings import Settings

SETTINGS = Settings(channel="whatsapp", whatsapp_token="test-token", phone_number_id="1234567890",
                    app_secret="app-secret", verify_token="verify-me", sarvam_api_key="test-key")
ENV = {"ANGATLO_CHANNEL": "whatsapp", "WHATSAPP_TOKEN": "t", "WHATSAPP_PHONE_NUMBER_ID": "1234567890",
       "WHATSAPP_APP_SECRET": "s", "WHATSAPP_VERIFY_TOKEN": "v", "SARVAM_API_KEY": "k"}
PHOTO = label_photo()
CONSENT = f"G0:yes:{DEFAULT_POLICY.consent_version}"
WEB_SAVITRI = f"{WEB_MAKER}0123456789abcdef01234567"
WEB_LAKSHMI = f"{WEB_MAKER}89abcdef0123456701234567"


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 3, 6, 30, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


class RunNow:
    def submit(self, key, task):
        task()
        return True


class Outside:
    """Meta's Graph API, its media host and Sarvam's Document AI, answering as their docs describe."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.sent: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host, path = request.url.host, request.url.path
        if host == "graph.facebook.com" and path.endswith("/messages"):
            self.sent.append(json.loads(request.content))
            return httpx.Response(200, json={"messaging_product": "whatsapp",
                                             "messages": [{"id": f"wamid.OUT{len(self.sent)}"}]})
        if host == "graph.facebook.com":
            return httpx.Response(200, json={"url": "https://lookaside.fbsbx.com/whatsapp_business/attachments/?mid=1",
                                             "mime_type": "image/jpeg", "file_size": len(PHOTO), "id": "MEDIA1"})
        if host == "lookaside.fbsbx.com":
            return httpx.Response(200, content=PHOTO, headers={"content-type": "image/jpeg"})
        if host == "api.sarvam.ai" and path.endswith("/job/extract"):
            return httpx.Response(200, json={"job_id": "job-1", "status": "pending"})
        if host == "api.sarvam.ai" and path.endswith("/status"):
            return httpx.Response(200, json={"status": "completed"})
        if host == "api.sarvam.ai" and path.endswith("/results"):
            sure = {name: {"confidence": 0.95, "sources": []} for name in SAMBAR_REPLY if name != "unreadable"}
            return httpx.Response(200, json={"result": SAMBAR_REPLY, "annotations": sure})
        return httpx.Response(404, json={"error": "not scripted"})

    def to(self, host: str) -> list[httpx.Request]:
        return [request for request in self.requests if request.url.host == host]


class Live:
    """One run of the bot on a database file; `restart` stops it and starts a new run on the same file."""

    def __init__(self, tmp_path, settings: Settings = SETTINGS) -> None:
        self.path, self.settings, self.clock, self.outside = tmp_path / "angatlo.db", settings, Clock(), Outside()
        self.messages = 0
        self._start()

    def _start(self) -> None:
        self.database = Database(self.path)
        self.bot: Bot = build(self.settings, self.database, http=httpx.Client(transport=httpx.MockTransport(self.outside)),
                              clock=self.clock)
        self.app = create_app(self.settings, self.bot.runtime, worker=RunNow(), journal=self.bot.journal)
        self.client = TestClient(self.app)
        self.timers = TimerScheduler(self.bot.timers, RunNow(), fire=self.bot.runtime.fire_timer)

    def restart(self) -> None:
        self.bot.close()
        self.database.close()
        self._start()

    def send(self, kind: str, **content) -> None:
        self.messages += 1
        message = {"from": MAKER, "id": f"wamid.E{self.messages}", "timestamp": str(1764400000 + self.messages),
                   "type": kind} | content
        body = json.dumps(webhook(message)).encode()
        reply = self.client.post("/webhook", content=body,
                                 headers={"Content-Type": "application/json", "X-Hub-Signature-256": signed(body)})
        assert reply.status_code == 200

    def text(self, words: str) -> None:
        self.send("text", text={"body": words})

    def tap(self, button_id: str) -> None:
        self.send("interactive", interactive={"type": "button_reply", "button_reply": {"id": button_id, "title": "x"}})

    def photo(self) -> None:
        self.send("image", image={"id": "MEDIA1", "mime_type": "image/jpeg", "sha256": "x"})

    def wait(self, seconds: float) -> int:
        self.clock.now += timedelta(seconds=seconds)
        return self.timers.tick()

    def case(self):
        return SqliteCaseStore(self.database).load(MAKER)

    def said(self) -> list[str]:
        return [name for kind, name in SqliteAudit(self.database).rows(self.case().case_id) if kind == "say"]

    def close(self) -> None:
        self.bot.close()
        self.database.close()


@pytest.fixture
def live(tmp_path):
    running = Live(tmp_path)
    yield running
    running.close()


def test_a_maker_goes_from_hi_to_her_label_summary_on_every_real_part(live):
    live.text("hi")
    assert live.outside.sent[-1]["type"] == "interactive"  # the consent question, with its buttons
    live.tap(CONSENT)
    live.photo()  # fetched from Meta and passed by the real photo check
    assert live.case().stage == Stage.PHOTOS
    assert live.wait(7.5) == 0  # she may still be sending photos
    assert live.wait(0.5) == 1
    assert live.case().stage == Stage.ASKING
    assert live.said()[:5] == ["guide", "welcome_consent", "ask_photos", "reading", "summary"]
    assert [request.url.path.rsplit("/", 1)[-1] for request in live.outside.to("api.sarvam.ai")] == [
        "extract", "status", "results"]
    assert live.bot.guard.spent_today() == 100  # one page, one job: a second job is charged only if it is sent
    assert SqliteSpend(live.database).spent_on_case(live.case().case_id) == 100  # and it counts against her case
    assert live.database.rows("SELECT COUNT(*) FROM intake") == [(0,)]  # every message cleared once handled


def test_a_restart_before_the_photos_are_read_keeps_her_case_and_her_timer(live):
    live.text("hi")
    live.tap(CONSENT)
    live.photo()
    live.restart()
    assert live.wait(8) == 1
    assert live.case().stage == Stage.ASKING
    assert live.said()[:5] == ["guide", "welcome_consent", "ask_photos", "reading", "summary"]


def test_a_message_cut_off_by_a_crash_runs_first_at_the_next_start(live):
    stranded = Inbound("wamid.CRASH", MAKER, InboundKind.TEXT, text="hi")
    SqliteIntake(live.database).add(stranded)  # taken from Meta...
    SqliteInbox(live.database).accept(stranded.message_id)  # ...and claimed when the power went
    live.restart()
    with TestClient(live.app):  # the server starts
        pass
    assert live.said() == ["guide", "welcome_consent"]
    assert live.database.rows("SELECT COUNT(*) FROM intake") == [(0,)]


@pytest.mark.parametrize(("change", "limit"), [({"sarvam_daily_rupees": Decimal("0.50")}, "day"),
                                               ({"sarvam_case_rupees": Decimal("0.50")}, "case")])
def test_past_a_spending_limit_her_photos_go_to_a_helper_she_is_told_why_and_no_ai_is_called(tmp_path, change, limit):
    """A read of one photo is one Document AI job, Rs 1: past the day's cap, or past her case's own limit while the
    day still has room, it is refused before any call, and a person reads her label."""
    live = Live(tmp_path, settings=replace(SETTINGS, **change))
    try:
        live.text("hi")
        live.tap(CONSENT)
        live.photo()
        live.wait(8)
        assert live.case().stage == Stage.WAITING
        assert [(task.kind, task.detail.get("budget")) for task in SqliteHandoffs(live.database).waiting()] == [
            ("unreadable_label", limit)]
        assert live.said()[-2:] == ["ai_budget_used", "helper_takes_over"]
        assert live.outside.to("api.sarvam.ai") == []
        assert live.bot.guard.spent_today() == 0
    finally:
        live.close()


def test_the_bot_draws_labels_with_edge_and_stops_edge_with_itself(tmp_path):
    """Step 4: the stand-in that refused every label is gone. Building the bot starts no Edge."""
    database = Database(tmp_path / "angatlo.db")
    try:
        bot = build(SETTINGS, database, http=httpx.Client(transport=httpx.MockTransport(Outside())))
        try:
            assert isinstance(bot.renderer, LabelMaker) and isinstance(bot.drawer, EdgeLabelDrawer)
            assert bot.drawer.close in bot.closers
            with pytest.raises(PermanentError, match="no such label"):
                bot.renderer.load(MAKER, "label-unknown.png")
        finally:
            bot.close()
    finally:
        database.close()


def test_the_bot_keeps_each_approved_listing_in_the_test_seller_app(tmp_path):
    """Step 3: the stand-in that refused every submission is gone, and nothing goes to ONDC."""
    database = Database(tmp_path / "angatlo.db")
    try:
        bot = build(SETTINGS, database, http=httpx.Client(transport=httpx.MockTransport(Outside())), clock=Clock())
        try:
            with pytest.raises(PermanentError, match="shop profile"):
                bot.submitter.submit(MAKER, "key", SAMPLE_LISTING)
            bot.cases.save(Case("c1", MAKER), 0)  # her shop and her test listings are kept only with her case
            bot.shops.save(MAKER, "c1", SAVED)
            assert bot.submitter.submit(MAKER, "key", SAMPLE_LISTING) == "TEST-20261203-1"
            assert bot.submitter.submit(MAKER, "key", SAMPLE_LISTING) == "TEST-20261203-1"  # a retry
        finally:
            bot.close()
    finally:
        database.close()


def test_the_bot_checks_listings_against_the_shop_profiles_helpers_saved(tmp_path):
    """Step 2: the stand-in that answered "no shop profile" for every maker is gone."""
    database = Database(tmp_path / "angatlo.db")
    try:
        bot = build(SETTINGS, database, http=httpx.Client(transport=httpx.MockTransport(Outside())))
        try:
            assert bot.checker.check(MAKER, {}) == ("seller_profile",)
            bot.cases.save(Case("c1", MAKER), 0)  # a profile is saved only for her case
            bot.shops.save(MAKER, "c1", SAVED)
            assert bot.checker.check(MAKER, {}) == ("name",)  # her shop is on file, so her own facts are checked
        finally:
            bot.close()
    finally:
        database.close()


def test_log_lines_are_json_with_ids_and_error_types_never_message_text():
    try:
        raise ValueError("her words: my FSSAI number is 20123456789012")
    except ValueError:
        record = logging.makeLogRecord({"name": "angatlo.test", "levelno": logging.ERROR, "levelname": "ERROR",
                                        "msg": "message failed", "exc_info": sys.exc_info(), "kind": "text"})
    line = json.loads(JsonLines().format(record))
    assert (line["level"], line["message"], line["kind"], line["error"]) == ("ERROR", "message failed", "text",
                                                                             "ValueError")
    assert "test_app.py" in line["where"]
    assert "20123456789012" not in json.dumps(line)


def asyncio_error(message: str) -> logging.LogRecord:
    return logging.makeLogRecord({"name": "asyncio", "levelno": logging.ERROR, "levelname": "ERROR", "msg": message})


def test_playwrights_driver_stopping_with_the_bot_is_not_logged_as_an_error():
    """Live run, 4 Dec: Ctrl+C reaches Playwright's driver too, which stops first, so every stop of the bot logged
    "Future exception was never retrieved" as an ERROR, though nothing had failed."""
    record = asyncio_error("Future exception was never retrieved\nfuture: <Future finished exception="
                           "Exception('Connection closed while reading from the driver')>")
    assert DriverStopped().filter(record)
    assert (record.levelname, record.getMessage()) == ("INFO", "Playwright's driver stopped with the bot")


def test_any_other_asyncio_error_stays_an_error():
    record = asyncio_error("Task exception was never retrieved")
    assert DriverStopped().filter(record) and (record.levelname, record.levelno) == ("ERROR", logging.ERROR)


def test_the_bot_will_not_start_without_its_settings(capsys):
    assert main(env={"ANGATLO_CHANNEL": "whatsapp", "WHATSAPP_TOKEN": "t"}) == 2
    error = capsys.readouterr().err
    assert "WHATSAPP_APP_SECRET" in error and "Angatlo cannot start" in error
    assert main(env={}) == 2  # the web chat needs only Sarvam's key, and says so
    error = capsys.readouterr().err
    assert "SARVAM_API_KEY" in error and "WHATSAPP" not in error


def test_the_bot_serves_on_this_laptop_only_and_logs_without_access_lines(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    served: dict = {}

    def run(app, **options):
        served.update(options)
        with TestClient(app):  # the server starts and stops: unfinished messages, then the timers
            pass

    monkeypatch.setattr("angatlo.app.uvicorn.run", run)
    consoles: list = []

    class Console:
        """Stands in for the console's real listener, which would take a real port on this laptop."""

        def __init__(self, app, port):
            self.port, self.events = port, []
            consoles.append(self)

        def start(self):
            self.events.append("started")

        def stop(self):
            self.events.append("stopped")

    monkeypatch.setattr("angatlo.app.ConsoleServer", Console)
    root = logging.getLogger()
    saved = (root.handlers[:], root.level)
    try:
        assert main(env=ENV | {"ANGATLO_PORT": "8100", "ANGATLO_CONSOLE_PORT": "8101"}) == 0
    finally:
        for handler in root.handlers:
            handler.close()
        root.handlers[:], root.level = saved
    assert (served["host"], served["port"], served["access_log"]) == ("127.0.0.1", 8100, False)
    # Security review, 6 Dec: each upload is held whole until it ends, and nothing capped how many came at once
    assert served["limit_concurrency"] == MAX_CONNECTIONS
    [console] = consoles
    assert (console.port, console.events) == (8101, ["started", "stopped"])  # with the bot, never through the tunnel
    log = (tmp_path / "Angatlo" / "logs" / "angatlo.log").read_text(encoding="utf-8").splitlines()
    assert json.loads(log[0])["message"] == "Angatlo is starting"
    assert "Angatlo is starting" in capsys.readouterr().err
    assert (tmp_path / "Angatlo" / "angatlo.db").exists()
    InstanceLock(tmp_path / "Angatlo" / "angatlo.lock").close()  # the stopped bot let go of its lock


def test_the_bot_chats_on_the_web_unless_whatsapp_is_chosen(tmp_path):
    database = Database(tmp_path / "angatlo.db")
    web, whatsapp = build(Settings(sarvam_api_key="k"), database), build(SETTINGS, database)
    try:
        assert isinstance(web.messenger, WebChat) and web.messenger.reaches(WEB_SAVITRI)
        assert isinstance(whatsapp.messenger, WhatsAppClient) and whatsapp.messenger.reaches(MAKER)
    finally:
        web.close()
        whatsapp.close()
        database.close()


def test_in_web_mode_the_bot_serves_the_chat_at_its_own_names_only(monkeypatch, tmp_path):
    """The chat's page and routes start with the bot, for this laptop, the tunnel's names and
    ANGATLO_PUBLIC_HOST; a stranger's name pointed at this laptop gets nothing."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    answers: dict = {}

    def run(app, **options):
        with TestClient(app, base_url="http://127.0.0.1:8100") as laptop:
            page = laptop.get("/")
            cookie = page.headers["set-cookie"].split(";")[0]  # Secure: a browser sends it back to 127.0.0.1
            chat = laptop.get("/chat/lines", headers={"Cookie": cookie})
            answers.update(page=page.status_code, chat=(chat.status_code, chat.json()),
                           public=laptop.get("/", headers={"Host": "chat.example.org"}).status_code,
                           tunnel=laptop.get("/", headers={"Host": "quiet-river.trycloudflare.com"}).status_code,
                           stranger=laptop.get("/", headers={"Host": "rebound.example"}).status_code)

    monkeypatch.setattr("angatlo.app.uvicorn.run", run)
    monkeypatch.setattr("angatlo.app.ConsoleServer", Quiet)
    root = logging.getLogger()
    saved = (root.handlers[:], root.level)
    try:
        assert main(env={"SARVAM_API_KEY": "k", "ANGATLO_PORT": "8100", "ANGATLO_CONSOLE_PORT": "8101",
                         "ANGATLO_PUBLIC_HOST": "chat.example.org"}) == 0
    finally:
        for handler in root.handlers:
            handler.close()
        root.handlers[:], root.level = saved
    assert answers == {"page": 200, "chat": (200, {"first": None, "more": False, "agreed": False, "lines": [],
                                                   "step": NOT_STARTED, "language": ""}),
                       "public": 200, "tunnel": 200, "stranger": 400}


def test_in_web_mode_whatsapps_waiting_timers_and_messages_are_kept_not_run(monkeypatch, tmp_path):
    """Meta locked the WhatsApp business on 2 Dec with the live run's timers and messages still kept. The web
    chat neither runs them, which would spend on replies no one gets, nor drops them: switching back runs them."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = tmp_path / "Angatlo" / "angatlo.db"
    path.parent.mkdir()
    database = Database(path)
    for maker in (MAKER, WEB_SAVITRI):
        SqliteTimers(database, clock=lambda: 0.0).schedule(maker, "photos_settled", 8)  # long overdue
    SqliteIntake(database).add(Inbound("wamid.LEFT", MAKER, InboundKind.TEXT, text="hi"))
    SqliteIntake(database).add(Inbound("web-LEFT", WEB_SAVITRI, InboundKind.TEXT, text="hi"))
    database.close()

    def run(app, **options):
        with TestClient(app):  # her leftover message runs at the start; the timers, within half a second
            probe = Database(path)
            deadline = time.monotonic() + 10
            while any(t.maker_id == WEB_SAVITRI for t in SqliteTimers(probe).due()) and time.monotonic() < deadline:
                time.sleep(0.05)
            probe.close()

    monkeypatch.setattr("angatlo.app.uvicorn.run", run)
    monkeypatch.setattr("angatlo.app.ConsoleServer", Quiet)
    root = logging.getLogger()
    saved = (root.handlers[:], root.level)
    try:
        assert main(env={"SARVAM_API_KEY": "k"}) == 0
    finally:
        for handler in root.handlers:
            handler.close()
        root.handlers[:], root.level = saved
    database = Database(path)
    try:
        assert [timer.maker_id for timer in SqliteTimers(database).due()] == [MAKER]
        assert [inbound.message_id for inbound in SqliteIntake(database).unfinished()] == ["wamid.LEFT"]
        assert WebChat(database).lines(WEB_SAVITRI).lines  # hers ran: the guide is in her chat
    finally:
        database.close()


@pytest.mark.parametrize("env", [{"SARVAM_API_KEY": "k"}, ENV], ids=["web", "whatsapp"])
def test_the_bot_deletes_web_chats_left_idle_for_30_days_as_it_starts(monkeypatch, tmp_path, env):
    """Only those: a web chat with a line in the last 30 days stays, and a WhatsApp maker's case is never touched."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = tmp_path / "Angatlo" / "angatlo.db"
    path.parent.mkdir()
    database = Database(path)
    now = datetime.now(UTC)
    WebChat(database, clock=lambda: now - timedelta(days=31)).send_text(WEB_SAVITRI, "Namaste")
    WebChat(database, clock=lambda: now - timedelta(days=29)).send_text(WEB_LAKSHMI, "Namaste")
    SqliteCaseStore(database, clock=lambda: now - timedelta(days=90)).save(Case("c-whatsapp", MAKER), 0)
    database.close()

    def run(app, **options):
        with TestClient(app):  # the clean-up's first run starts with the bot, and deletes through her queue
            probe = Database(path)
            deadline = time.monotonic() + 10
            while WebChat(probe).started(WEB_SAVITRI) and time.monotonic() < deadline:
                time.sleep(0.05)
            probe.close()

    monkeypatch.setattr("angatlo.app.uvicorn.run", run)
    monkeypatch.setattr("angatlo.app.ConsoleServer", Quiet)
    root = logging.getLogger()
    saved = (root.handlers[:], root.level)
    try:
        assert main(env=env) == 0
    finally:
        for handler in root.handlers:
            handler.close()
        root.handlers[:], root.level = saved
    database = Database(path)
    try:
        assert not WebChat(database).started(WEB_SAVITRI)
        assert WebChat(database).started(WEB_LAKSHMI)
        assert SqliteCaseStore(database).load(MAKER) is not None
    finally:
        database.close()


class Quiet:
    """Stands in for the helper console's listener, which would take a real port on this laptop."""

    def __init__(self, app, port):
        self.port = port

    def start(self):
        return None

    def stop(self):
        return None


def test_only_one_bot_can_hold_the_lock_at_a_time(tmp_path):
    first = InstanceLock(tmp_path / "angatlo.lock")
    with pytest.raises(AlreadyRunning):
        InstanceLock(tmp_path / "angatlo.lock")
    first.close()
    InstanceLock(tmp_path / "angatlo.lock").close()


def test_a_second_bot_on_this_laptop_refuses_to_start(monkeypatch, tmp_path, capsys):
    """A starting bot runs again the messages the last run left unfinished, which would include the
    first bot's messages in flight: she would be answered twice."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    started = []
    monkeypatch.setattr("angatlo.app.uvicorn.run", lambda app, **options: started.append(options))
    holder = InstanceLock(tmp_path / "Angatlo" / "angatlo.lock")
    try:
        assert main(env=ENV) == 2
    finally:
        holder.close()
    assert started == [] and "already running" in capsys.readouterr().err
    assert not (tmp_path / "Angatlo" / "angatlo.db").exists()  # it stopped before touching the database


def test_log_lines_leave_out_uvicorns_coloured_copy_of_the_message():
    record = logging.makeLogRecord({"name": "uvicorn.error", "levelno": logging.INFO, "levelname": "INFO",
                                    "msg": "Started server process [%d]", "args": (7,),
                                    "color_message": "Started server process [%d]"})
    for formatter in (Plain(), JsonLines()):
        line = formatter.format(record)
        assert "color_message" not in line and "Started server process [7]" in line


def run_main(monkeypatch, tmp_path, env):
    """main() with uvicorn, the console, the demo helper and the label drawer replaced by recorders."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    seen: dict = {"helpers": [], "drawers": [], "served": {}}

    def run(app, **options):
        seen["served"].update(options)
        with TestClient(app):
            pass

    class Helper:
        def __init__(self, **parts):
            self.events = []
            seen["helpers"].append(self)

        def start(self):
            self.events.append("started")

        def stop(self):
            self.events.append("stopped")

    class Drawer:
        def __init__(self, channel="msedge", **options):
            self.channel = channel
            seen["drawers"].append(self)

        def start(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr("angatlo.app.uvicorn.run", run)
    monkeypatch.setattr("angatlo.app.ConsoleServer", Quiet)
    monkeypatch.setattr("angatlo.app.DemoHelper", Helper)
    monkeypatch.setattr("angatlo.app.EdgeLabelDrawer", Drawer)
    root = logging.getLogger()
    saved = (root.handlers[:], root.level)
    try:
        assert main(env={"SARVAM_API_KEY": "k", "ANGATLO_CONSOLE_PORT": "8101"} | env) == 0
    finally:
        for handler in root.handlers:
            handler.close()
        root.handlers[:], root.level = saved
    return seen


def test_in_the_container_the_chat_listens_on_renders_port_and_draws_with_chromium(monkeypatch, tmp_path):
    seen = run_main(monkeypatch, tmp_path, {"ANGATLO_HOST": "0.0.0.0", "PORT": "10000",
                                            "ANGATLO_BROWSER_CHANNEL": "chromium", "ANGATLO_DEMO_HELPER": "on",
                                            "RENDER_EXTERNAL_HOSTNAME": "angatlo.onrender.com"})
    assert (seen["served"]["host"], seen["served"]["port"]) == ("0.0.0.0", 10000)
    assert [drawer.channel for drawer in seen["drawers"]] == ["chromium"]
    [helper] = seen["helpers"]
    assert helper.events == ["started", "stopped"]  # with the bot's server


def test_by_default_it_is_todays_bot_with_no_demo_helper(monkeypatch, tmp_path):
    seen = run_main(monkeypatch, tmp_path, {"ANGATLO_PORT": "8100"})
    assert (seen["served"]["host"], seen["served"]["port"]) == ("127.0.0.1", 8100)
    assert [drawer.channel for drawer in seen["drawers"]] == ["msedge"] and seen["helpers"] == []


def test_the_chat_takes_renders_name_and_trusts_its_proxies_only_when_told_to(tmp_path):
    database = Database(tmp_path / "angatlo.db")
    bot = build(Settings(sarvam_api_key="k"), database)
    try:
        plain = web_chat_for(bot, Settings(sarvam_api_key="k"))
        render = web_chat_for(bot, Settings(sarvam_api_key="k", public_host="angatlo.onrender.com",
                                            trust_forwarded=True))
        assert (plain.trust_forwarded, render.trust_forwarded) == (False, True)
        assert "angatlo.onrender.com" in render.hosts and "angatlo.onrender.com" not in plain.hosts
        tight = web_chat_for(bot, Settings(sarvam_api_key="k", address_rupees_per_hour=Decimal("12.50")))
        assert (plain.limits.spend_paise_per_hour, tight.limits.spend_paise_per_hour) == (10_000, 1_250)
    finally:
        bot.close()
        database.close()

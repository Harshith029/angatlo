"""What is different on Render (ADR 0005): her address behind its proxies, the health check's Host, and a chat
after the free plan's disk was wiped."""
import re

import pytest
from fastapi.testclient import TestClient

from angatlo.adapters.photo_check import resave
from angatlo.adapters.webchat import WebChat
from angatlo.client_address import forwarded_client
from angatlo.runtime.sqlite_store import Database
from angatlo.server import create_app
from angatlo.settings import Settings
from angatlo.webchat import COOKIE, WebChatSetup, WebLimits

SITE = "https://angatlo.onrender.com"
FROM_THE_PAGE = {"Origin": SITE, "Sec-Fetch-Site": "same-origin"}


@pytest.mark.parametrize("chain, peer, expected", [
    ("49.37.10.9", "10.0.0.5", "49.37.10.9"),
    ("49.37.10.9, 104.16.1.1", "10.0.0.5", "49.37.10.9"),  # then Cloudflare's, which Render sits behind
    ("9.9.9.9, 49.37.10.9", "10.0.0.5", "49.37.10.9"),  # she wrote 9.9.9.9 herself; the proxy added the rest
    ("9.9.9.9, 8.8.8.8, 49.37.10.9, 172.64.0.1, 10.1.2.3", "10.0.0.5", "49.37.10.9"),
    ("2a01:4f8::7", "10.0.0.5", "2a01:4f8::7"),
    ("", "10.0.0.5", "10.0.0.5"),  # no header: the connection's own (a proxy) is all there is
    ("10.1.1.1, 104.16.1.1", "10.0.0.5", "10.0.0.5"),  # only proxies in the chain
    ("not-an-address", "10.0.0.5", "not-an-address"),  # a bad last entry is not skipped to find a better one
])
def test_her_address_is_the_last_one_no_trusted_proxy_added(chain, peer, expected):
    assert forwarded_client(chain, peer) == expected


class Bot:
    def handle(self, inbound):
        return None

    def give_up(self, inbound):
        return None


class RunNow:
    def submit(self, key, task):
        task()
        return True


def site(tmp_path, trust=True, hosts=("angatlo.onrender.com",), limits=WebLimits(messages_per_minute=1)):
    chat = WebChat(Database(tmp_path / "angatlo.db"))
    setup = WebChatSetup(chat, agreed=lambda maker: False, clean_photo=resave, hosts=hosts, limits=limits,
                         trust_forwarded=trust)
    app = create_app(Settings(sarvam_api_key="k"), Bot(), worker=RunNow(), web=setup)
    return app


def phone(app, **headers):
    return TestClient(app, base_url=SITE, headers=headers)


def say(client, message, **headers):
    return client.post("/chat/text", json={"id": message, "text": "hi"}, headers=FROM_THE_PAGE | headers)


def test_each_visitor_has_a_limit_of_her_own_and_cannot_escape_it_by_writing_headers(tmp_path):
    app = site(tmp_path)
    first, second = phone(app), phone(app)
    first.get("/"), second.get("/")
    assert say(first, "msg-0001", **{"X-Forwarded-For": "49.37.10.1"}).status_code == 200
    # the same visitor, now claiming other addresses on the left: Render's proxy still adds the real one
    assert say(first, "msg-0002", **{"X-Forwarded-For": "9.9.9.9, 49.37.10.1"}).status_code == 429
    # and another visitor, behind the same Cloudflare, is not held by hers
    assert say(second, "msg-0003", **{"X-Forwarded-For": "49.37.10.2, 104.16.1.1"}).status_code == 200


def test_cloudflares_own_header_is_not_trusted_on_render(tmp_path):
    """On Render a visitor could write CF-Connecting-IP herself; the proxy chain is what counts."""
    app = site(tmp_path)
    one, two = phone(app), phone(app)
    one.get("/"), two.get("/")
    assert say(one, "msg-0001", **{"X-Forwarded-For": "49.37.10.1", "CF-Connecting-IP": "198.51.100.1"}).status_code == 200
    assert say(two, "msg-0002", **{"X-Forwarded-For": "49.37.10.1", "CF-Connecting-IP": "198.51.100.2"}).status_code == 429


def test_without_the_setting_the_tunnels_header_still_counts(tmp_path):
    app = site(tmp_path, trust=False)
    one, two = phone(app), phone(app)
    one.get("/"), two.get("/")
    assert say(one, "msg-0001", **{"CF-Connecting-IP": "198.51.100.1"}).status_code == 200
    assert say(two, "msg-0002", **{"CF-Connecting-IP": "198.51.100.2"}).status_code == 200
    assert say(one, "msg-0003", **{"CF-Connecting-IP": "198.51.100.1", "X-Forwarded-For": "1.1.1.1"}).status_code == 429


def test_the_health_check_is_answered_whatever_host_it_sends_and_nothing_else_is(tmp_path):
    client = TestClient(site(tmp_path), base_url="http://10.1.2.3:10000")
    health = client.get("/health")
    assert (health.status_code, health.json()) == (200, {"status": "ok"})
    assert client.get("/").status_code == 400  # her page still answers only the names on the list
    assert client.get("/chat/lines").status_code == 400


def test_after_a_wipe_an_old_cookie_starts_a_fresh_empty_chat(tmp_path):
    (tmp_path / "before").mkdir()
    (tmp_path / "after").mkdir()  # the new instance's disk is empty
    reply = phone(site(tmp_path / "before")).get("/")
    secret = re.search(rf"{COOKIE}=([A-Za-z0-9_-]{{43}});", reply.headers["set-cookie"]).group(1)
    fresh = phone(site(tmp_path / "after"), Cookie=f"{COOKIE}={secret}")
    assert fresh.get("/").status_code == 200
    answer = fresh.get("/chat/lines")
    assert answer.status_code == 200 and answer.json()["lines"] == []

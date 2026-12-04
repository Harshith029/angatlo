"""The key check: each key's form, then one free call per service, and never a key on the screen.
WhatsApp gets a second free call: does Meta deliver what the bot sends?"""
import hashlib
import hmac

import httpx
import pytest

from angatlo.cli import check
from angatlo.cli.check import main

GOOD = {"ANGATLO_CHANNEL": "whatsapp",  # WhatsApp mode, which needs every key; web mode needs no Meta keys (WEB)
        "WHATSAPP_TOKEN": "EAAtoken123", "WHATSAPP_PHONE_NUMBER_ID": "1234567890",
        "WHATSAPP_APP_SECRET": "appsecret42", "WHATSAPP_VERIFY_TOKEN": "verify-me-please",
        "SARVAM_API_KEY": "sk_sarvam_999", "GEMINI_TEST_API_KEY": "AIzaGemini77"}
WEB = {"SARVAM_API_KEY": "sk_sarvam_999", "GEMINI_TEST_API_KEY": "AIzaGemini77"}  # web mode, the default
SECRETS = ("EAAtoken123", "appsecret42", "verify-me-please", "sk_sarvam_999", "AIzaGemini77")
DELIVERS = {"health_status": {"can_send_message": "AVAILABLE", "entities": [
    {"entity_type": "PHONE_NUMBER", "id": "1234567890", "can_send_message": "AVAILABLE"},
    {"entity_type": "WABA", "id": "2222222222", "can_send_message": "AVAILABLE"}]}, "id": "1234567890"}
# Meta's answer on 2 Dec, in its own words (the ids are made up). Every key worked, and Meta took each reply,
# then dropped it (131031): the account's payment method blocks it. The unverified business only limits it.
HELD_BACK = {"health_status": {"can_send_message": "BLOCKED", "entities": [
    {"entity_type": "PHONE_NUMBER", "id": "1234567890", "can_send_message": "AVAILABLE",
     "can_receive_call_sip": "BLOCKED",  # errors on a part that can send are about calls, not messages
     "errors": [{"error_code": 138024,
                 "error_description": "WhatsApp Business calling cannot use SIP because it is not enabled",
                 "possible_solution": "Configure SIP using {PHONE_NUMBER_ID}/settings API"}]},
    {"entity_type": "WABA", "id": "2222222222", "can_send_message": "BLOCKED",
     "errors": [{"error_code": 141006,
                 "error_description": "There is an error with the payment method. This will block business "
                                      "initiated conversations.",
                 "possible_solution": "There was an error with your payment method. Please add a new payment "
                                      "method to the account."}]},
    {"entity_type": "BUSINESS", "id": "3333333333", "can_send_message": "LIMITED",
     "errors": [{"error_code": 141010, "error_description": "The Business has not passed business verification.",
                 "possible_solution": "Visit business settings and start or resolve the business verification "
                                      "request."}]},
    {"entity_type": "APP", "id": "4444444444", "can_send_message": "AVAILABLE"}]}, "id": "1234567890"}


def services(*, graph=None, proof=None, bare=None, health=None, sarvam=None, gemini=None):
    """Meta, Sarvam and Google stand-ins that answer by host; each answers yes unless told otherwise.

    For Meta: `graph` answers every call (a refused token or number), `proof` the calls for the number's
    details that carry the app secret's proof, `bare` those without it, and `health` the question whether
    Meta delivers what the bot sends."""
    seen: list[httpx.Request] = []
    number = httpx.Response(200, json={"display_phone_number": "+1 555-010-0000", "id": "1234567890"})

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "graph.facebook.com":
            if graph is not None:
                return graph
            proven = "appsecret_proof" in request.url.params
            if proven:
                expected = hmac.new(b"appsecret42", b"EAAtoken123", hashlib.sha256).hexdigest()
                assert request.url.params["appsecret_proof"] == expected
            if request.url.params.get("fields") == "health_status":
                return health or httpx.Response(200, json=DELIVERS)
            return (proof if proven else bare) or number
        if request.url.host == "api.sarvam.ai":
            return sarvam or httpx.Response(200, json={"operations": ["split", "classify"]})
        return gemini or httpx.Response(200, json={"name": "models/gemini-3.6-flash"})

    return httpx.Client(transport=httpx.MockTransport(handler)), seen


def run(capsys, env, *args, **answers):
    client, seen = services(**answers)
    code = main(list(args), env=env, http=client)
    out = capsys.readouterr().out
    assert not any(secret in out for secret in SECRETS)  # a key never reaches the screen
    return code, out, seen


def test_a_complete_env_passes_every_check(capsys):
    code, out, seen = run(capsys, GOOD)
    assert code == 0 and "FIX" not in out and "Every key works" in out
    assert "+1 555-010-0000" in out and "it belongs to the app that made the token" in out
    assert "WhatsApp replies: Meta delivers them" in out
    assert [request.url.host for request in seen] == ["graph.facebook.com", "graph.facebook.com", "api.sarvam.ai",
                                                      "generativelanguage.googleapis.com"]
    assert "appsecret_proof" in seen[0].url.params  # one call proves the token, the number and the secret
    assert seen[1].url.params["fields"] == "health_status"  # the next asks whether Meta delivers replies


def test_a_pass_still_asks_for_one_message_from_a_phone(capsys):
    """On 3 Dec every key worked and Meta's health_status passed (a limit only), yet Meta dropped each reply
    (131031): it had restricted the business, which health_status does not show. So a pass is never "ready"."""
    code, out, _ = run(capsys, GOOD)
    assert code == 0 and "Everything is ready" not in out
    assert out.splitlines()[-1] == ("Every key works. Meta can still hold back replies in ways this check can't see "
                                    "(as on 2-3 Dec). Send one message from a phone to be sure.")
    assert out.isascii()  # a Windows console in any code page can show it


def test_an_app_that_requires_the_secret_gets_its_proof_on_every_call(capsys):
    required = httpx.Response(400, json={"error": {"code": 100, "message": "requires an appsecret_proof"}})
    code, out, seen = run(capsys, GOOD, bare=required)
    meta = [request for request in seen if request.url.host == "graph.facebook.com"]
    assert code == 0 and "Every key works" in out
    assert len(meta) == 2 and all("appsecret_proof" in request.url.params for request in meta)


def test_a_wrong_number_with_a_proof_asks_to_check_the_number_and_the_secret(capsys):
    unknown = httpx.Response(400, json={"error": {"code": 100, "message": "Unsupported get request"}})
    code, out, seen = run(capsys, GOOD, proof=unknown, bare=unknown)
    assert code == 1 and "phone number ID is wrong" in out and "app secret (WhatsApp point 8)" in out
    assert len([request for request in seen if request.url.host == "graph.facebook.com"]) == 2


def test_without_an_app_secret_the_token_is_still_checked(capsys):
    code, out, seen = run(capsys, GOOD | {"WHATSAPP_APP_SECRET": ""})
    assert code == 1 and "they work" in out and "WHATSAPP_APP_SECRET: empty" in out
    assert "appsecret_proof" not in seen[0].url.params


def test_each_key_goes_only_to_its_own_service(capsys):
    _, _, (number, health, sarvam, gemini) = run(capsys, GOOD)
    for meta in (number, health):
        assert meta.headers["authorization"] == "Bearer EAAtoken123" and "api-subscription-key" not in meta.headers
    assert sarvam.headers["api-subscription-key"] == "sk_sarvam_999" and "authorization" not in sarvam.headers
    assert gemini.headers["x-goog-api-key"] == "AIzaGemini77" and "key=" not in str(gemini.url)
    assert gemini.url.path == "/v1beta/models/gemini-3.6-flash"


def test_offline_only_checks_that_each_key_is_there_and_well_formed(capsys):
    code, out, seen = run(capsys, GOOD, "--offline")
    assert code == 0 and seen == []
    assert "Every key works" not in out  # nothing was tried, so it does not say they work
    assert out.splitlines()[-1] == ("Every key is there and in the right form. Run this again without --offline "
                                    "to try each one.")


def test_an_empty_key_is_named_with_where_to_get_it(capsys):
    code, out, _ = run(capsys, GOOD | {"WHATSAPP_APP_SECRET": ""}, "--offline")
    assert code == 1 and "WHATSAPP_APP_SECRET" in out and "App settings > Basic" in out


def test_a_badly_pasted_key_is_flagged_without_showing_it(capsys):
    code, out, _ = run(capsys, GOOD | {"SARVAM_API_KEY": "sk sarvam pasted twice"}, "--offline")
    assert code == 1 and "SARVAM_API_KEY" in out and "pasted twice" not in out


def test_a_refused_whatsapp_token_says_what_to_do_and_skips_the_secret(capsys):
    refused = httpx.Response(400, json={"error": {"code": 190, "message": "Invalid OAuth access token"}})
    code, out, seen = run(capsys, GOOD, graph=refused)
    assert code == 1 and "generate it again" in out and "WhatsApp replies" not in out  # nothing more to ask
    assert len([request for request in seen if request.url.host == "graph.facebook.com"]) == 1


def test_an_app_secret_from_another_app_is_caught(capsys):
    wrong = httpx.Response(400, json={"error": {"code": 100, "message": "Invalid appsecret_proof"}})
    code, out, seen = run(capsys, GOOD, proof=wrong)
    asked = [request for request in seen if request.url.params.get("fields") == "health_status"]
    assert code == 1 and "App settings > Basic" in out
    assert "Meta delivers them" in out and "appsecret_proof" not in asked[0].url.params  # asked the way that worked


def test_a_refused_sarvam_key_says_where_to_get_a_new_one(capsys):
    code, out, _ = run(capsys, GOOD, sarvam=httpx.Response(403, json={"error": {"code": "invalid_api_key_error"}}))
    assert code == 1 and "dashboard.sarvam.ai" in out


def test_a_gemini_model_that_does_not_exist_is_named(capsys):
    missing = httpx.Response(404, json={"error": {"code": 404, "status": "NOT_FOUND"}})
    code, out, _ = run(capsys, GOOD | {"GEMINI_MODEL": "gemini-9-flash"}, gemini=missing)
    assert code == 1 and "gemini-9-flash" in out


def test_a_service_that_does_not_answer_is_told_apart_from_a_refusal(capsys):
    code, out, _ = run(capsys, GOOD, sarvam=httpx.Response(503))
    assert code == 1 and "try again" in out


def test_no_service_is_called_with_a_missing_key(capsys):
    code, _, seen = run(capsys, GOOD | {"GEMINI_TEST_API_KEY": ""})
    assert code == 1 and not any(request.url.host == "generativelanguage.googleapis.com" for request in seen)


def test_an_optional_setting_in_the_wrong_form_is_flagged(capsys):
    code, out, _ = run(capsys, GOOD | {"GEMINI_MODEL": "../evil"}, "--offline")
    assert code == 1 and "GEMINI_MODEL" in out and "leave it empty" in out


def test_whatsapp_and_sarvam_are_not_called_without_their_keys(capsys):
    code, out, seen = run(capsys, GOOD | {"WHATSAPP_PHONE_NUMBER_ID": "", "SARVAM_API_KEY": ""})
    assert code == 1 and [request.url.host for request in seen] == ["generativelanguage.googleapis.com"]
    assert out.count("not tried") == 2


def test_an_env_file_that_cannot_be_read_is_reported(tmp_path, capsys, monkeypatch):
    def locked(path):
        raise PermissionError("locked by another program")

    monkeypatch.setattr(check, "find_env_file", lambda: tmp_path / ".env")
    monkeypatch.setattr(check, "read_env_file", locked)
    assert main([]) == 1 and "could not be read (PermissionError)" in capsys.readouterr().out


def test_without_an_env_file_it_points_to_step_one(capsys, monkeypatch):
    monkeypatch.setattr(check, "find_env_file", lambda: None)
    assert main([]) == 1
    assert "step 1" in capsys.readouterr().out


def test_broken_lines_in_the_env_file_are_reported_by_number(tmp_path, capsys, monkeypatch):
    path = tmp_path / ".env"
    path.write_text("\n".join(f"{name}={value}" for name, value in GOOD.items()) + "\nAIzaPastedAlone\n")
    monkeypatch.setattr(check, "find_env_file", lambda: path)
    for name in GOOD:
        monkeypatch.delenv(name, raising=False)
    client, _ = services()
    code = main([], http=client)
    out = capsys.readouterr().out
    assert code == 1 and f"line {len(GOOD) + 1} is not NAME=value" in out and "AIzaPastedAlone" not in out


def test_a_blocked_app_is_sent_to_metas_dashboard_before_a_new_token(capsys):
    """Meta also answers code 200 when it blocks an app's API access (subcode 5258005, seen on 30 Nov)."""
    blocked = httpx.Response(400, json={"error": {"code": 200, "error_subcode": 5258005,
                                                  "message": "API access blocked."}})
    code, out, _ = run(capsys, GOOD, graph=blocked)
    assert code == 1 and "Business Support Home" in out
    assert out.index("Business Support Home") < out.index("generate the token again")


def test_an_account_meta_holds_replies_back_for_is_named_with_metas_reason(capsys):
    """Every key can work while Meta drops each reply, as on 2 Dec. Only its health_status says so beforehand."""
    code, out, _ = run(capsys, GOOD, health=httpx.Response(200, json=HELD_BACK))
    blocked = next(line for line in out.splitlines() if "141006" in line)
    limited = next(line for line in out.splitlines() if "141010" in line)
    assert code == 1 and "1 thing(s) to fix" in out  # the block; the limit alone would not stop replies
    assert blocked.split()[0] == "FIX" and "The WhatsApp Business account" in blocked
    assert "add a new payment method" in blocked
    assert limited.split()[0] == "ok" and "business verification" in limited
    assert "138024" not in out and "SIP" not in out  # calls, not messages


@pytest.mark.parametrize("info", [["The business can start conversations with 250 customers a day."],
                                  "The business can start conversations with 250 customers a day."],
                         ids=["a-list", "one-text"])
def test_a_limited_account_passes_and_shows_its_limit(capsys, info):
    limited = {"health_status": {"can_send_message": "LIMITED", "entities": [
        {"entity_type": "BUSINESS", "id": "3333333333", "can_send_message": "LIMITED", "additional_info": info}]}}
    code, out, _ = run(capsys, GOOD, health=httpx.Response(200, json=limited))
    assert code == 0 and "Every key works" in out and "250 customers a day" in out


def test_when_meta_does_not_answer_about_delivery_it_says_to_try_again(capsys):
    code, out, _ = run(capsys, GOOD, health=httpx.Response(503))
    assert code == 1 and "whether it delivers them" in out and "try again" in out


@pytest.mark.parametrize("answer", [
    {"id": "1234567890"},
    {"health_status": {"can_send_message": ["BLOCKED"]}},
    {"health_status": {"can_send_message": "BLOCKED", "entities": "none"}},
    {"health_status": {"can_send_message": "BLOCKED",
                       "entities": [{"entity_type": ["WABA"], "can_send_message": "BLOCKED", "errors": "declined"}]}},
], ids=["no-health-status", "status-not-text", "parts-not-a-list", "part-without-reasons"])
def test_an_unclear_answer_about_delivery_never_passes(capsys, answer):
    code, out, _ = run(capsys, GOOD, health=httpx.Response(200, json=answer))
    assert code == 1 and "FIX  WhatsApp replies" in out


def test_metas_words_reach_the_screen_as_one_short_plain_line(capsys):
    noisy = {"health_status": {"can_send_message": "BLOCKED", "entities": [
        {"entity_type": "WABA", "can_send_message": "BLOCKED",
         "errors": [{"error_code": 141006, "error_description": "Card\x1b[2J declined.\n\nCall " + "x" * 5000}]}]}}
    code, out, _ = run(capsys, GOOD, health=httpx.Response(200, json=noisy))
    line = next(line for line in out.splitlines() if "141006" in line)
    assert code == 1 and "\x1b" not in out and "Card[2J declined. Call x" in line and len(line) < 600


def test_in_web_mode_meta_is_neither_needed_nor_called(capsys):
    """The web chat runs without Meta's keys: Meta restricted the WhatsApp business on 2 Dec."""
    code, out, seen = run(capsys, WEB)
    assert code == 0 and "FIX" not in out and "WHATSAPP_" not in out
    assert out.splitlines()[0].split() == ["ok", "WhatsApp:", "off:", "the", "bot", "runs", "the", "web", "chat,",
                                           "so", "Meta's", "keys", "are", "not", "needed", "(ANGATLO_CHANNEL)"]
    assert [request.url.host for request in seen] == ["api.sarvam.ai", "generativelanguage.googleapis.com"]
    assert out.splitlines()[-1] == "Every key works. Start the bot and open the chat page to try it."
    assert out.isascii()  # a Windows console in any code page can show it


def test_web_mode_is_the_default_and_may_be_named(capsys):
    _, default, _ = run(capsys, WEB)
    _, named, _ = run(capsys, WEB | {"ANGATLO_CHANNEL": "web"})
    assert named == default


def test_in_web_mode_a_whatsapp_key_in_the_wrong_form_still_stops_the_bot(capsys):
    """The bot refuses any setting in the wrong form, whichever channel it runs (settings.read_variables)."""
    code, out, _ = run(capsys, WEB | {"WHATSAPP_TOKEN": "EAA token pasted twice"}, "--offline")
    assert code == 1 and "FIX  WHATSAPP_TOKEN: not in the right form" in out and "pasted twice" not in out


def test_a_channel_in_the_wrong_form_is_named_and_every_key_is_checked(capsys):
    code, out, seen = run(capsys, WEB | {"ANGATLO_CHANNEL": "telegram"}, "--offline")
    assert code == 1 and "FIX  ANGATLO_CHANNEL: not in the right form" in out and "telegram" not in out
    assert "WHATSAPP_TOKEN: empty" in out and seen == []  # checked as for WhatsApp, the mode that needs the most

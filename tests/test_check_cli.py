"""The key check: each key's form, then one free call per service, and never a key on the screen."""
import hashlib
import hmac

import httpx

from angatlo.cli import check
from angatlo.cli.check import main

GOOD = {"WHATSAPP_TOKEN": "EAAtoken123", "WHATSAPP_PHONE_NUMBER_ID": "1234567890",
        "WHATSAPP_APP_SECRET": "appsecret42", "WHATSAPP_VERIFY_TOKEN": "verify-me-please",
        "SARVAM_API_KEY": "sk_sarvam_999", "GEMINI_TEST_API_KEY": "AIzaGemini77"}
SECRETS = ("EAAtoken123", "appsecret42", "verify-me-please", "sk_sarvam_999", "AIzaGemini77")


def services(*, graph=None, proof=None, bare=None, sarvam=None, gemini=None):
    """Meta, Sarvam and Google stand-ins that answer by host; each answers yes unless told otherwise.

    For Meta: `graph` answers every call (a refused token or number), `proof` the calls that carry
    the app secret's proof, and `bare` the calls without it."""
    seen: list[httpx.Request] = []
    number = httpx.Response(200, json={"display_phone_number": "+1 555-010-0000", "id": "1234567890"})

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "graph.facebook.com":
            if graph is not None:
                return graph
            if "appsecret_proof" in request.url.params:
                expected = hmac.new(b"appsecret42", b"EAAtoken123", hashlib.sha256).hexdigest()
                assert request.url.params["appsecret_proof"] == expected
                return proof or number
            return bare or number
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
    assert code == 0 and "FIX" not in out and "Everything is ready" in out
    assert "+1 555-010-0000" in out and "it belongs to the app that made the token" in out
    assert [request.url.host for request in seen] == ["graph.facebook.com", "api.sarvam.ai",
                                                      "generativelanguage.googleapis.com"]
    assert "appsecret_proof" in seen[0].url.params  # one call proves the token, the number and the secret


def test_an_app_that_requires_the_secret_passes_on_the_first_call(capsys):
    required = httpx.Response(400, json={"error": {"code": 100, "message": "requires an appsecret_proof"}})
    code, out, seen = run(capsys, GOOD, bare=required)
    assert code == 0 and "Everything is ready" in out
    assert len([request for request in seen if request.url.host == "graph.facebook.com"]) == 1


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
    _, _, (meta, sarvam, gemini) = run(capsys, GOOD)
    assert meta.headers["authorization"] == "Bearer EAAtoken123" and "api-subscription-key" not in meta.headers
    assert sarvam.headers["api-subscription-key"] == "sk_sarvam_999" and "authorization" not in sarvam.headers
    assert gemini.headers["x-goog-api-key"] == "AIzaGemini77" and "key=" not in str(gemini.url)
    assert gemini.url.path == "/v1beta/models/gemini-3.6-flash"


def test_offline_only_checks_that_each_key_is_there_and_well_formed(capsys):
    code, _, seen = run(capsys, GOOD, "--offline")
    assert code == 0 and seen == []


def test_an_empty_key_is_named_with_where_to_get_it(capsys):
    code, out, _ = run(capsys, GOOD | {"WHATSAPP_APP_SECRET": ""}, "--offline")
    assert code == 1 and "WHATSAPP_APP_SECRET" in out and "App settings > Basic" in out


def test_a_badly_pasted_key_is_flagged_without_showing_it(capsys):
    code, out, _ = run(capsys, GOOD | {"SARVAM_API_KEY": "sk sarvam pasted twice"}, "--offline")
    assert code == 1 and "SARVAM_API_KEY" in out and "pasted twice" not in out


def test_a_refused_whatsapp_token_says_what_to_do_and_skips_the_secret(capsys):
    refused = httpx.Response(400, json={"error": {"code": 190, "message": "Invalid OAuth access token"}})
    code, out, seen = run(capsys, GOOD, graph=refused)
    assert code == 1 and "generate it again" in out
    assert len([request for request in seen if request.url.host == "graph.facebook.com"]) == 1


def test_an_app_secret_from_another_app_is_caught(capsys):
    wrong = httpx.Response(400, json={"error": {"code": 100, "message": "Invalid appsecret_proof"}})
    code, out, _ = run(capsys, GOOD, proof=wrong)
    assert code == 1 and "App settings > Basic" in out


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
    assert code == 1 and "line 7 is not NAME=value" in out and "AIzaPastedAlone" not in out


def test_a_blocked_app_is_sent_to_metas_dashboard_before_a_new_token(capsys):
    """Meta also answers code 200 when it blocks an app's API access (subcode 5258005, seen on 30 Nov)."""
    blocked = httpx.Response(400, json={"error": {"code": 200, "error_subcode": 5258005,
                                                  "message": "API access blocked."}})
    code, out, _ = run(capsys, GOOD, graph=blocked)
    assert code == 1 and "Business Support Home" in out
    assert out.index("Business Support Home") < out.index("generate the token again")

"""Check the keys in .env: is each one there, in the right form, and does it work?

    python -m angatlo.cli.check [--offline]

It never prints a key. First it says, for each one, whether it is filled in and well formed. Then it
asks each service one free question with it:
- WhatsApp: the test number's details, with a proof made from the app secret. That one call proves the
  token, the phone number ID and the secret, and works for an app set to require the proof. If Meta
  refuses it with code 100, the call is made again without the proof to tell which one is wrong;
- Sarvam: its Document AI capabilities, which only a valid key may see;
- Gemini: the model's details, which proves the key and the model name.
--offline skips those calls.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import httpx

from angatlo.adapters.http import call, json_body
from angatlo.cli.reader_keys import FORMATS as READER_FORMATS
from angatlo.cli.reader_keys import ReaderKeys
from angatlo.runtime.ports import ServiceError, TemporaryError
from angatlo.settings import FORMATS, environment, find_env_file, read_env_file

GRAPH = "https://graph.facebook.com"
SARVAM_CAPABILITIES = "https://api.sarvam.ai/doc-ai/v1/capabilities"
GEMINI_MODELS = "https://generativelanguage.googleapis.com/v1beta/models"
TIMEOUT = httpx.Timeout(15.0, connect=5.0)
ALL_FORMATS = FORMATS | READER_FORMATS
WHERE = {  # every key the setup needs, and where it comes from (the steps of the setup list)
    "WHATSAPP_TOKEN": "WhatsApp point 7, the system user's token",
    "WHATSAPP_PHONE_NUMBER_ID": "WhatsApp point 6, the test number's Phone number ID",
    "WHATSAPP_APP_SECRET": "WhatsApp point 8, App settings > Basic > App secret",
    "WHATSAPP_VERIFY_TOKEN": "WhatsApp point 9, about 30 letters and numbers you make up",
    "SARVAM_API_KEY": "Sarvam, dashboard.sarvam.ai > API Keys",
    "GEMINI_TEST_API_KEY": "Gemini, aistudio.google.com > Get API key",
}
OPTIONAL = ("WHATSAPP_GRAPH_VERSION", "SARVAM_SPEAKER", "GEMINI_MODEL", "SARVAM_DOC_LANGUAGE")
WHATSAPP_ADVICE = {
    "190": "the token is wrong or has expired: generate it again (WhatsApp point 7)",
    "100": "the phone number ID is wrong, or the token cannot see it: check both (WhatsApp points 6 and 7)",
    "200": "Meta refused the call (code 200). If the app dashboard or Business Support Home "
           "(business.facebook.com) shows a warning, Meta has blocked the app's API access: do what it asks there, "
           "or appeal. Otherwise the token lacks permission: give the system user full control of the app and the "
           "WhatsApp account, then generate the token again (WhatsApp point 7)",
    "10": "the token lacks permission: generate it again with all three permissions ticked (WhatsApp point 7)",
}
SARVAM_ADVICE = dict.fromkeys(("401", "403"), "the key was refused: copy it again, or make a new one at "
                                              "dashboard.sarvam.ai > API Keys")
_CODE = re.compile(r"\(code ([A-Za-z0-9_.-]+)\)")
_STATUS = re.compile(r"HTTP (\d{3})")


@dataclass(frozen=True)
class Result:
    ok: bool
    what: str
    detail: str  # plain words, and never a key's value


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None,
         http: httpx.Client | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m angatlo.cli.check", description="Check the keys in .env.")
    parser.add_argument("--offline", action="store_true", help="only check that each key is there and well formed")
    args = parser.parse_args(argv)
    results: list[Result] = []
    if env is None:
        path = find_env_file()
        if path is None:
            print("No .env file was found. Make one from .env.example (step 1 of the setup list), then run this again.")
            return 1
        try:
            results += [Result(False, ".env", problem) for problem in read_env_file(path).problems]
            env = environment(path)
        except OSError as error:
            print(f"{path} could not be read ({type(error).__name__}).")
            return 1
        print(f"Checking {path}")
    results += _filled(env)
    if not args.offline:
        results += _live(env, http)
    return _report(results)


def _filled(values: Mapping[str, str]) -> list[Result]:
    results = []
    for name, where in WHERE.items():
        value = values.get(name, "").strip()
        if not value:
            results.append(Result(False, name, f"empty; it comes from {where}"))
        elif not ALL_FORMATS[name].fullmatch(value):
            results.append(Result(False, name, "not in the right form; paste it again, "
                                               "with nothing before or after it"))
        else:
            results.append(Result(True, name, "filled in"))
    for name in OPTIONAL:
        value = values.get(name, "").strip()
        if value and not ALL_FORMATS[name].fullmatch(value):
            results.append(Result(False, name, "not in the right form; leave it empty to use the default"))
    return results


def _live(values: Mapping[str, str], http: httpx.Client | None) -> list[Result]:
    client = http or httpx.Client()
    try:
        return _whatsapp(values, client) + _sarvam(values, client) + _gemini(values, client)
    finally:
        if http is None:
            client.close()


def _whatsapp(values: Mapping[str, str], http: httpx.Client) -> list[Result]:
    token, number_id = _usable(values, "WHATSAPP_TOKEN"), _usable(values, "WHATSAPP_PHONE_NUMBER_ID")
    if not (token and number_id):
        return [Result(False, "WhatsApp", "not tried: fill in the token and the phone number ID first")]
    version = _usable(values, "WHATSAPP_GRAPH_VERSION") or "v26.0"
    url, auth = f"{GRAPH}/{version}/{number_id}", {"Authorization": f"Bearer {token}"}
    asked = {"fields": "display_phone_number,verified_name"}
    secret = _usable(values, "WHATSAPP_APP_SECRET")
    # An app set to "Require App Secret" refuses any call without the proof, so the first call carries it.
    proof = {"appsecret_proof": hmac.new(secret.encode(), token.encode(), hashlib.sha256).hexdigest()} if secret else {}
    try:
        reply = json_body(_ask(http, url, "WhatsApp", auth, asked | proof), "WhatsApp")
    except ServiceError as error:
        if proof and _code(error) == "100":  # the number, the token's reach, or the secret: ask without the proof
            return _whatsapp_without_proof(http, url, auth, asked)
        return [Result(False, "WhatsApp token and phone number ID", _advice(error, WHATSAPP_ADVICE, "WhatsApp"))]
    results = [_number_known(reply)]
    if proof:
        results.append(Result(True, "WhatsApp app secret", "it belongs to the app that made the token"))
    return results


def _whatsapp_without_proof(http: httpx.Client, url: str, auth: Mapping[str, str],
                            asked: Mapping[str, str]) -> list[Result]:
    """Meta refused the call with the secret's proof. If the same call works without it, the secret is wrong."""
    try:
        reply = json_body(_ask(http, url, "WhatsApp", auth, asked), "WhatsApp")
    except ServiceError as error:
        advice = {"100": WHATSAPP_ADVICE["100"] + ", and the app secret (WhatsApp point 8)"}
        return [Result(False, "WhatsApp token and phone number ID", _advice(error, WHATSAPP_ADVICE | advice,
                                                                           "WhatsApp"))]
    return [_number_known(reply), Result(False, "WhatsApp app secret", "Meta did not accept it for this token: copy "
                                                                     "it again from App settings > Basic "
                                                                     "(WhatsApp point 8)")]


def _number_known(reply: Mapping[str, object]) -> Result:
    number = reply.get("display_phone_number") if isinstance(reply.get("display_phone_number"), str) else "a number"
    return Result(True, "WhatsApp token and phone number ID", f"they work: Meta knows the test number {number}")


def _sarvam(values: Mapping[str, str], http: httpx.Client) -> list[Result]:
    key = _usable(values, "SARVAM_API_KEY")
    if not key:
        return [Result(False, "Sarvam", "not tried: fill in SARVAM_API_KEY first")]
    try:
        _ask(http, SARVAM_CAPABILITIES, "Sarvam", {"api-subscription-key": key})
    except ServiceError as error:
        return [Result(False, "Sarvam key", _advice(error, SARVAM_ADVICE, "Sarvam"))]
    return [Result(True, "Sarvam key", "it works, and Document AI answers it")]


def _gemini(values: Mapping[str, str], http: httpx.Client) -> list[Result]:
    key = _usable(values, "GEMINI_TEST_API_KEY")
    if not key:
        return [Result(False, "Gemini", "not tried: fill in GEMINI_TEST_API_KEY first")]
    model = _usable(values, "GEMINI_MODEL") or ReaderKeys().gemini_model
    refused = "the key was refused: copy it again from aistudio.google.com > Get API key"
    advice = {"INVALID_ARGUMENT": refused, "UNAUTHENTICATED": refused, "PERMISSION_DENIED": refused,
              "NOT_FOUND": f"there is no model called {model}: leave GEMINI_MODEL empty to use the default"}
    try:
        _ask(http, f"{GEMINI_MODELS}/{model}", "Gemini", {"x-goog-api-key": key})
    except ServiceError as error:
        return [Result(False, "Gemini key", _advice(error, advice, "Gemini"))]
    return [Result(True, "Gemini key", f"it works, and the model {model} is there")]


def _ask(http: httpx.Client, url: str, service: str, headers: Mapping[str, str],
         params: Mapping[str, str] | None = None) -> httpx.Response:
    """One GET, with no retry: a check should answer quickly."""
    return call(http, "GET", url, service=service, attempts=1, headers=dict(headers), params=dict(params or {}),
                timeout=TIMEOUT)


def _usable(values: Mapping[str, str], name: str) -> str:
    """The value, if it is filled in and well formed; only those are ever sent anywhere."""
    value = values.get(name, "").strip()
    return value if value and ALL_FORMATS[name].fullmatch(value) else ""


def _code(error: ServiceError) -> str:
    """The service's own error code, as the HTTP helper puts it in the message ("(code 190)")."""
    found = _CODE.search(str(error))
    return found.group(1) if found else ""


def _advice(error: ServiceError, by_code: Mapping[str, str], service: str) -> str:
    """What to do about a failed call. The error carries only a status and a code, never a key."""
    if isinstance(error, TemporaryError):
        return f"{service} did not answer ({error}); try again in a minute"
    text = str(error)
    for pattern in (_CODE, _STATUS):
        found = pattern.search(text)
        if found and found.group(1) in by_code:
            return by_code[found.group(1)]
    return f"{service} refused it ({text})"


def _report(results: Sequence[Result]) -> int:
    for result in results:
        print(f"  {'ok ' if result.ok else 'FIX'}  {result.what}: {result.detail}")
    fixes = sum(not result.ok for result in results)
    print("Everything is ready." if not fixes else f"{fixes} thing(s) to fix. Fix them, then run this again.")
    return 0 if not fixes else 1


if __name__ == "__main__":
    sys.exit(main())

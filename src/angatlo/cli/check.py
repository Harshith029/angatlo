"""Check the keys in .env: is each one there, in the right form, and does it work?

    python -m angatlo.cli.check [--offline]

It never prints a key. First it says, for each one, whether it is filled in and well formed. Then it
asks each service one free question with it:
- WhatsApp: the test number's details, with a proof made from the app secret. That one call proves the
  token, the phone number ID and the secret, and works for an app set to require the proof. If Meta
  refuses it with code 100, the call is made again without the proof to tell which one is wrong.
  Once the keys work, a second free question: will Meta deliver what the bot sends (the number's
  health_status)? Every key can work while Meta drops each reply, as it did on 2 Dec over the
  account's payment method, and only this question tells beforehand;
- Sarvam: its Document AI capabilities, which only a valid key may see;
- Gemini: the model's details, which proves the key and the model name.
--offline skips those calls.
In web mode (ANGATLO_CHANNEL empty or web) WhatsApp is off: Meta's four keys are not needed, and Meta is not
called. A key in the wrong form is still named in either mode, because the bot will not start with one.
Even a full pass is not proof that WhatsApp replies arrive: on 3 Dec health_status passed while Meta dropped each
reply, because it had restricted the business. So in WhatsApp mode a pass ends by asking for one message from a
phone.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import httpx

from angatlo.adapters.http import call, json_body, one_line
from angatlo.cli.reader_keys import FORMATS as READER_FORMATS
from angatlo.cli.reader_keys import ReaderKeys
from angatlo.runtime.ports import ServiceError, TemporaryError
from angatlo.settings import (DEFAULT_CHANNEL, FORMATS, REQUIRED, WHATSAPP_ONLY, environment, find_env_file,
                              read_env_file)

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
CHANNEL = "ANGATLO_CHANNEL"  # web (the default) or whatsapp: which keys the bot needs
META_KEYS = frozenset(REQUIRED[name] for name in WHATSAPP_ONLY)  # needed in WhatsApp mode only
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
DELIVERY = "WhatsApp replies"
HELD = {"BLOCKED": "Meta holds them back", "LIMITED": "Meta sends them, with a limit"}  # Meta's other states
STATES = ("AVAILABLE", *HELD)
PARTS = {"PHONE_NUMBER": "The number", "WABA": "The WhatsApp Business account", "BUSINESS": "The business portfolio",
         "APP": "The app"}  # the parts of the account Meta answers for
SUPPORT = "see Business Support Home (business.facebook.com)"
MAX_SAID = 300  # Meta's words for one reason, as much of them as a line needs
WORKS = ("Every key works. Meta can still hold back replies in ways this check can't see (as on 2-3 Dec). "
         "Send one message from a phone to be sure.")  # the last line when every call passed, in WhatsApp mode
WORKS_WEB = "Every key works. Start the bot and open the chat page to try it."  # the same, in web mode
WELL_FORMED = "Every key is there and in the right form. Run this again without --offline to try each one."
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
    channel, said = _channel(env)
    results += said + _filled(env, channel)
    if not args.offline:
        results += _live(env, http, channel)
    return _report(results, tried=not args.offline, channel=channel)


def _channel(values: Mapping[str, str]) -> tuple[str, list[Result]]:
    """The channel the bot will run, and what to say about it. A channel in the wrong form stops the bot, so it
    is named, and the keys are checked as for WhatsApp, the mode that needs the most."""
    value = values.get(CHANNEL, "").strip() or DEFAULT_CHANNEL
    if not ALL_FORMATS[CHANNEL].fullmatch(value):
        return "whatsapp", [Result(False, CHANNEL, "not in the right form: web or whatsapp, or leave it empty for web")]
    if value == "web":
        return value, [Result(True, "WhatsApp", "off: the bot runs the web chat, so Meta's keys are not needed "
                                                f"({CHANNEL})")]
    return value, []


def _filled(values: Mapping[str, str], channel: str) -> list[Result]:
    results = []
    for name, where in WHERE.items():
        value = values.get(name, "").strip()
        if value and not ALL_FORMATS[name].fullmatch(value):  # the bot will not start with it, in either mode
            results.append(Result(False, name, "not in the right form; paste it again, "
                                               "with nothing before or after it"))
        elif channel == "web" and name in META_KEYS:
            continue  # the web chat runs without Meta
        elif not value:
            results.append(Result(False, name, f"empty; it comes from {where}"))
        else:
            results.append(Result(True, name, "filled in"))
    for name in OPTIONAL:
        value = values.get(name, "").strip()
        if value and not ALL_FORMATS[name].fullmatch(value):
            results.append(Result(False, name, "not in the right form; leave it empty to use the default"))
    return results


def _live(values: Mapping[str, str], http: httpx.Client | None, channel: str) -> list[Result]:
    client = http or httpx.Client()
    try:
        meta = _whatsapp(values, client) if channel == "whatsapp" else []
        return meta + _sarvam(values, client) + _gemini(values, client)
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
    return results + _delivery(http, url, auth, proof)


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
                                                                     "(WhatsApp point 8)"),
            *_delivery(http, url, auth, {})]


def _number_known(reply: Mapping[str, object]) -> Result:
    number = reply.get("display_phone_number") if isinstance(reply.get("display_phone_number"), str) else "a number"
    return Result(True, "WhatsApp token and phone number ID", f"they work: Meta knows the test number {number}")


def _delivery(http: httpx.Client, url: str, auth: Mapping[str, str], proof: Mapping[str, str]) -> list[Result]:
    """Will Meta deliver what the bot sends? Asked the way the number's details were asked, with the proof or
    without, because Meta takes each reply and drops it later: only this question tells beforehand."""
    try:
        reply = json_body(_ask(http, url, "WhatsApp", auth, {"fields": "health_status", **proof}), "WhatsApp")
    except ServiceError as error:
        again = "; try again in a minute" if isinstance(error, TemporaryError) else ""
        return [Result(False, DELIVERY, f"Meta did not say whether it delivers them ({error}){again}")]
    return _health(reply.get("health_status"))


def _health(answer: object) -> list[Result]:
    """Meta's health_status: AVAILABLE, LIMITED or BLOCKED for the whole, and for each part (the number, the
    WhatsApp Business account, the business portfolio, the app) with Meta's reasons. A part that can send is
    left out: its errors are about other things, such as calls."""
    health = answer if isinstance(answer, dict) else {}
    overall = _state(health)
    if overall not in STATES:
        return [Result(False, DELIVERY, "Meta did not say whether it delivers them; run this again in a minute")]
    held = [_held(part) for part in _items(health.get("entities")) if _state(part) in HELD]
    if overall == "BLOCKED" and all(result.ok for result in held):
        return [*held, Result(False, DELIVERY, f"{HELD['BLOCKED']} and gave no reason: {SUPPORT}")]
    if held:
        return held
    said = "Meta delivers them" if overall == "AVAILABLE" else f"{HELD['LIMITED']} it did not explain"
    return [Result(True, DELIVERY, said)]


def _held(part: Mapping[str, Any]) -> Result:
    """A part Meta blocks (a thing to fix) or limits (worth knowing: replies still go), with Meta's reasons."""
    state, kind = _state(part), part.get("entity_type")
    who = PARTS.get(kind if isinstance(kind, str) else "", "Another part of the account")
    notes = (one_line(text, MAX_SAID) for text in _texts(part.get("additional_info")))
    reasons = [_reason(error) for error in _items(part.get("errors"))] + [f'"{note}"' for note in notes if note]
    why = " ".join(reason for reason in reasons if reason) or f"no reason given: {SUPPORT}"
    return Result(state != "BLOCKED", DELIVERY, f"{HELD[state]}. {who}: {why}")


def _reason(error: Mapping[str, Any]) -> str:
    """One of Meta's reasons, in its own words: what is wrong, what to do, and its code."""
    what, fix = one_line(error.get("error_description"), MAX_SAID), one_line(error.get("possible_solution"), MAX_SAID)
    code = error.get("error_code")
    words = (f'"{what}"' if what else "", f'To fix: "{fix}"' if fix else "",
             f"(code {code})" if isinstance(code, int) and not isinstance(code, bool) else "")
    return " ".join(word for word in words if word)


def _state(part: Mapping[str, Any]) -> str:
    """Meta's can_send_message for the whole or a part, if it is text; empty if not."""
    state = part.get("can_send_message")
    return state if isinstance(state, str) else ""


def _items(value: object) -> list[dict[str, Any]]:
    """The objects in a JSON list; none if it is not a list."""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _texts(value: object) -> list[str]:
    """Meta's extra notes on a limit: one text, or a list of them."""
    if isinstance(value, str):
        return [value]
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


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


def _report(results: Sequence[Result], *, tried: bool, channel: str) -> int:
    """Each result, then one last line. A pass says only what was proven: the keys' form, or that they work."""
    for result in results:
        print(f"  {'ok ' if result.ok else 'FIX'}  {result.what}: {result.detail}")
    fixes = sum(not result.ok for result in results)
    if fixes:
        print(f"{fixes} thing(s) to fix. Fix them, then run this again.")
        return 1
    if not tried:
        print(WELL_FORMED)
    else:
        print(WORKS if channel == "whatsapp" else WORKS_WEB)
    return 0


if __name__ == "__main__":
    sys.exit(main())

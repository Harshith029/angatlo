"""Angatlo's WhatsApp profile: Meta's shapes (adapters/whatsapp_profile.py) and the command that sets them
(cli/whatsapp_profile.py). No test reaches Meta or reads .env: every call goes to a recording stand-in."""
import io
import json
from dataclasses import replace

import httpx
import pytest
from browser_channel import TEST_CHANNEL
from mock_http import Recorder
from PIL import Image

from angatlo.adapters.edge_page import Drawn
from angatlo.adapters.whatsapp import WhatsAppConfig
from angatlo.adapters.whatsapp_profile import Command, Profile, ProfileClient
from angatlo.agent.events import Intent
from angatlo.cli.whatsapp_profile import COMMANDS, PROFILE, PROMPTS, draw_picture, main, problems
from angatlo.languages import SCRIPTS, script_language
from angatlo.runtime.answers import RuleAnswerParser
from angatlo.runtime.ports import PermanentError

TOKEN = "EAAG-test-token-never-shown"
NUMBER_ID = "1234567890"
APP_ID = "987654321"
SESSION = "upload:MTphdHRhY2htZW50?sig=ARZ"
HANDLE = "4::aW1hZ2UvanBlZw=="
ENV = {"WHATSAPP_TOKEN": TOKEN, "WHATSAPP_PHONE_NUMBER_ID": NUMBER_ID, "WHATSAPP_GRAPH_VERSION": "v26.0"}
PICTURE = b"\xff\xd8\xff\xe0 a drawn picture"
DEEP_GREEN = (0x15, 0x5E, 0x3B)
JPEG_TOLERANCE = 12


def ok(body: object) -> httpx.Response:
    return httpx.Response(200, json=body)


def refused(code: int = 100) -> httpx.Response:
    return httpx.Response(400, json={"error": {"message": "Invalid parameter", "type": "OAuthException", "code": code}})


def as_set(profile: Profile = PROFILE, picture_url: str = "https://pps.whatsapp.net/v/angatlo.jpg") -> list[httpx.Response]:
    """Meta reading back `profile`: the business profile, the chat start-up and the number, in that order."""
    commands = [{"command_name": command.name, "command_description": command.description}
                for command in profile.commands]
    return [
        ok({"data": [{"about": profile.about, "description": profile.description, "vertical": profile.vertical,
                      "profile_picture_url": picture_url, "messaging_product": "whatsapp"}]}),
        ok({"conversational_automation": {"prompts": list(profile.prompts), "commands": commands,
                                          "enable_welcome_message": False}, "id": NUMBER_ID}),
        ok({"display_phone_number": "+1 555-178-5711", "verified_name": "Test Number", "name_status": "APPROVED"}),
    ]


def applied() -> list[httpx.Response]:
    """Meta's replies, in order, to an --apply that goes well."""
    return [ok({"success": True}), ok({"id": APP_ID, "name": "Angatlo"}), ok({"id": SESSION}), ok({"h": HANDLE}),
            ok({"success": True}), *as_set()]


def run(recorder: Recorder, capsys: pytest.CaptureFixture[str], draw=lambda: PICTURE) -> tuple[int, str]:
    code = main(["--apply"], env=ENV, http=recorder.client(), draw=draw)
    return code, capsys.readouterr().out


def foreign_letters(text: str, language: str) -> set[str]:
    """Letters of an Indian script other than `language`'s own: a slip of the keyboard."""
    return {char for char in text for first, last, code in SCRIPTS if first <= ord(char) <= last and code != language}


def client(recorder: Recorder) -> ProfileClient:
    return ProfileClient(WhatsAppConfig(NUMBER_ID, TOKEN), recorder.client(), sleep=lambda seconds: None)


def test_the_profile_fits_whatsapps_limits_and_sets_every_command_the_guide_names():
    assert problems(PROFILE) == []


def test_each_limit_broken_is_named_before_anything_is_sent():
    broken = Profile("x" * 140, "y" * 513, "PROF_SERVICES", ("a", "b", "c", "d", "Check it \U0001F44D"),
                     (Command("Start Now", "z" * 257), Command("help", "")))
    found = "\n".join(problems(broken))
    for expected in ("About line is 140 characters", "description is 513 characters", "5 suggested first messages",
                     "'Check it \U0001F44D' has an emoji", "'Start Now' must be", "hint for /Start Now is 257",
                     "hint for /help is 0", "send /delete, /helper, which are not set"):
        assert expected in found


def test_each_suggested_message_is_in_its_own_language_and_script_alone():
    for language, prompt in PROMPTS.items():
        assert script_language(prompt) == ("" if language == "en-IN" else language), prompt
        assert not foreign_letters(prompt, language), prompt


def test_every_command_set_on_the_number_does_what_its_hint_says():
    parser = RuleAnswerParser()
    assert {f"/{command.name}": parser.intent(f"/{command.name}") for command in COMMANDS} == {
        "/start": Intent.START, "/help": Intent.HELP, "/helper": Intent.HUMAN, "/delete": Intent.DELETE}


def test_the_dry_run_shows_what_it_would_set_and_sends_nothing(capsys, monkeypatch):
    def no_network(*args, **kwargs):
        raise AssertionError("the dry run reached the network")

    monkeypatch.setattr(httpx.Client, "send", no_network)
    assert main([], draw=lambda: pytest.fail("the dry run drew the picture")) == 0
    out = capsys.readouterr().out
    for text in (PROFILE.about, *PROFILE.prompts, "/start", "/helper", "PROF_SERVICES", "Nothing was sent"):
        assert text in out
    assert PROFILE.description in " ".join(out.split())


def test_the_dry_run_can_write_the_picture_to_look_at(tmp_path, capsys):
    picture = tmp_path / "picture.jpg"
    assert main(["--picture-out", str(picture)], draw=lambda: PICTURE) == 0
    assert picture.read_bytes() == PICTURE
    assert "Nothing was sent" in capsys.readouterr().out


def test_apply_sets_the_start_up_then_the_picture_then_the_profile_and_reads_them_back(capsys):
    recorder = Recorder(*applied())
    code, out = run(recorder, capsys)
    assert code == 0, out
    assert [(request.method, request.url.path) for request in recorder.requests] == [
        ("POST", f"/v26.0/{NUMBER_ID}/conversational_automation"),
        ("GET", "/v26.0/app"),
        ("POST", f"/v26.0/{APP_ID}/uploads"),
        ("POST", "/v26.0/upload:MTphdHRhY2htZW50"),
        ("POST", f"/v26.0/{NUMBER_ID}/whatsapp_business_profile"),
        ("GET", f"/v26.0/{NUMBER_ID}/whatsapp_business_profile"),
        ("GET", f"/v26.0/{NUMBER_ID}"),
        ("GET", f"/v26.0/{NUMBER_ID}"),
    ]
    automation, session, upload, profile = (recorder.requests[index] for index in (0, 2, 3, 4))
    assert json.loads(automation.content) == {"prompts": list(PROMPTS.values()), "commands": [
        {"command_name": command.name, "command_description": command.description} for command in COMMANDS]}
    assert dict(session.url.params) == {"file_name": "angatlo-logo.jpg", "file_length": str(len(PICTURE)),
                                        "file_type": "image/jpeg"}
    assert upload.url.params["sig"] == "ARZ" and upload.content == PICTURE
    assert upload.headers["authorization"] == f"OAuth {TOKEN}" and upload.headers["file_offset"] == "0"
    assert json.loads(profile.content) == {"messaging_product": "whatsapp", "about": PROFILE.about,
                                           "description": PROFILE.description, "vertical": "PROF_SERVICES",
                                           "profile_picture_handle": HANDLE}
    assert "'Test Number'" in out and "Meta shows everything as it was set" in out


def test_the_token_never_appears_in_an_address_or_in_what_is_printed(capsys):
    recorder = Recorder(*applied())
    _, out = run(recorder, capsys)
    assert TOKEN not in out
    assert all(TOKEN not in str(request.url) for request in recorder.requests)
    assert {request.headers["authorization"] for request in recorder.requests} == {f"Bearer {TOKEN}", f"OAuth {TOKEN}"}


def test_a_picture_meta_refuses_still_leaves_the_rest_set_and_says_so(capsys):
    recorder = Recorder(ok({"success": True}), refused(), ok({"success": True}), *as_set(picture_url=""))
    code, out = run(recorder, capsys)
    assert code == 1
    profile = recorder.requests[2]
    assert profile.url.path.endswith("/whatsapp_business_profile")
    assert "profile_picture_handle" not in json.loads(profile.content)
    assert "The picture was not uploaded" in out and "Meta shows everything as it was set" in out


def test_a_picture_edge_cannot_draw_still_leaves_the_rest_set(capsys):
    def no_edge() -> bytes:
        raise PermanentError("render: Edge could not start (Error); is Microsoft Edge installed?")

    recorder = Recorder(ok({"success": True}), ok({"success": True}), *as_set(picture_url=""))
    code, out = run(recorder, capsys, draw=no_edge)
    assert code == 1
    assert [request.url.path.rsplit("/", 1)[-1] for request in recorder.requests[:2]] == [
        "conversational_automation", "whatsapp_business_profile"]
    assert "The picture could not be drawn" in out


def test_without_the_number_nothing_is_drawn_or_sent(capsys):
    recorder = Recorder(ok({"success": True}))
    code = main(["--apply"], env={"WHATSAPP_TOKEN": TOKEN}, http=recorder.client(),
                draw=lambda: pytest.fail("the picture was drawn"))
    out = capsys.readouterr().out
    assert code == 2 and recorder.requests == []
    assert "WHATSAPP_PHONE_NUMBER_ID" in out and "Nothing was changed" in out and TOKEN not in out


def test_a_refused_first_change_leaves_everything_as_it_was(capsys):
    recorder = Recorder(refused())
    code, out = run(recorder, capsys)
    assert code == 2 and len(recorder.requests) == 1
    assert "HTTP 400 (code 100)" in out and "Nothing was changed" in out


def test_meta_showing_something_else_is_reported(capsys):
    recorder = Recorder(*applied()[:5], *as_set(replace(PROFILE, description="An older description")))
    code, out = run(recorder, capsys)
    assert code == 1 and "Meta shows a different description" in out


def test_a_picture_meta_took_but_does_not_show_is_reported(capsys):
    """Review, 5 Dec (CodeRabbit): Meta took the upload yet showed no picture, and --apply said all was set."""
    recorder = Recorder(*applied()[:5], *as_set(picture_url=""))
    code, out = run(recorder, capsys)
    assert code == 1 and "Meta shows no picture, though one was uploaded" in out
    assert "Meta shows everything as it was set" not in out


def test_an_upload_session_not_in_metas_form_is_never_followed():
    recorder = Recorder(ok({"id": APP_ID}), ok({"id": "https://elsewhere.example/upload"}))
    with pytest.raises(PermanentError, match="upload session"):
        client(recorder).upload_picture(PICTURE, "image/jpeg", "picture.jpg")
    assert len(recorder.requests) == 2


def test_an_app_id_that_is_not_a_number_is_never_used():
    recorder = Recorder(ok({"id": "../me"}))
    with pytest.raises(PermanentError, match="which app"):
        client(recorder).upload_picture(PICTURE, "image/jpeg", "picture.jpg")
    assert len(recorder.requests) == 1


def test_a_change_meta_does_not_confirm_is_an_error():
    with pytest.raises(PermanentError, match="did not confirm"):
        client(Recorder(ok({"success": False}))).set_automation(["Check my food label"], ())


def test_a_profile_meta_has_not_set_reads_as_empty():
    assert client(Recorder(ok({"data": []}), ok({"id": NUMBER_ID}))).read() == Profile("", "", "", (), ())


def test_meta_throttling_is_tried_again():
    recorder = Recorder(httpx.Response(400, json={"error": {"code": 80007}}), ok({"success": True}))
    client(recorder).set_automation(["Check my food label"], ())
    assert len(recorder.requests) == 2


@pytest.mark.render
def test_the_profile_picture_is_a_640_pixel_square_jpeg_in_angatlos_green():
    image = Image.open(io.BytesIO(draw_picture(channel=TEST_CHANNEL)))
    assert image.format == "JPEG" and image.size == (640, 640)
    corner = image.convert("RGB").getpixel((4, 4))
    assert all(abs(got - want) <= JPEG_TOLERANCE for got, want in zip(corner, DEEP_GREEN, strict=True))


def test_the_profile_picture_is_drawn_on_the_browser_it_is_given(monkeypatch):
    seen = []

    def drawn_on(drawing, channel):
        seen.append(channel)
        return Drawn(b"picture", None, ())

    monkeypatch.setattr("angatlo.cli.whatsapp_profile.draw_page", drawn_on)
    assert draw_picture(channel="chromium") == b"picture" and seen == ["chromium"]

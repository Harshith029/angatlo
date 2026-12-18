"""Angatlo's WhatsApp profile and chat start-up, set on the number .env names.

    python -m angatlo.cli.whatsapp_profile [--picture-out FILE]   shows what it would set; sends nothing
    python -m angatlo.cli.whatsapp_profile --apply               sets it, then reads it back from Meta

What it sets lives here, so it is reviewed like code and set again after a move to another number:
- the business profile's About line, description and category;
- its picture: whatsapp_assets/angatlo-logo.svg, drawn by Edge as a 640 x 640 JPEG;
- the suggested first messages ("ice breakers"), one in each language. Tapping one sends it, so her first
  message is already in her language, and Angatlo answers in it (languages.py);
- the commands she sees when she types "/": /start, and the ones the guide names (agent/messages.GUIDE).
Meta's limits are checked before anything is sent. The name in her chat list, "Angatlo", is the number's
display name, which Meta reviews when the number is added: this command cannot set it, but it shows the
name Meta has. It reads WHATSAPP_TOKEN, WHATSAPP_PHONE_NUMBER_ID and WHATSAPP_GRAPH_VERSION; the token is
never printed.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import re
import sys
import textwrap
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import httpx

from angatlo.adapters.edge_page import Drawing, draw_page
from angatlo.adapters.render import CHANNEL
from angatlo.adapters.whatsapp import WhatsAppConfig
from angatlo.adapters.whatsapp_profile import Command, Profile, ProfileClient
from angatlo.agent.messages import FIRST_MESSAGES, GUIDE, MESSAGES
from angatlo.runtime.compose import COMMAND
from angatlo.runtime.ports import ServiceError
from angatlo.settings import FORMATS, ConfigError, read_variables

ASSETS = Path(__file__).resolve().parents[1] / "whatsapp_assets"
LOGO = ASSETS / "angatlo-logo.svg"
PICTURE_PX = 640  # the square WhatsApp cuts its round profile picture from
PICTURE_NAME = "angatlo-logo.jpg"
JPEG_QUALITY = 92
VARIABLES = ("WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_GRAPH_VERSION")
DEFAULT_GRAPH_VERSION = "v26.0"
WRAP = 100
# Meta's limits (Cloud API reference: business profiles; conversational components)
MAX_ABOUT = 139
MAX_DESCRIPTION = 512
MAX_PROMPTS = 4
MAX_PROMPT = 80
MAX_COMMANDS = 30
MAX_COMMAND_NAME = 32
MAX_COMMAND_HINT = 256
COMMAND_NAME = re.compile(r"[a-z]+")  # as the guide writes a command (runtime/compose.COMMAND)

ABOUT = "Get your food label right and sell online. Speak or type in ಕನ್ನಡ, తెలుగు, हिन्दी or English."
DESCRIPTION = ("Angatlo helps home food makers get their products ready to sell online. Send photos of your food "
               "label: Angatlo checks it against FSSAI's labelling rules, asks you only what is missing, by voice "
               "or text, and makes a corrected label to print. It also checks your online listing against ONDC's "
               "rules. Speak or type in Kannada, Telugu, Hindi or English. A JanAI Café helper steps in when "
               "needed. Send /delete any time to delete your data.")
VERTICAL = "PROF_SERVICES"  # Meta's "Professional services"
PROMPTS = FIRST_MESSAGES  # one in each language; the web chat's language buttons send the same ones
COMMANDS = (
    Command("start", "Start checking your food label, or carry on where you left off"),
    Command("help", "How Angatlo works"),
    Command("helper", "Talk to a JanAI Café helper"),
    Command("delete", "Delete your data"),
)
PROFILE = Profile(ABOUT, DESCRIPTION, VERTICAL, tuple(PROMPTS.values()), COMMANDS)
Draw = Callable[[], bytes]


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None,
         http: httpx.Client | None = None, draw: Draw | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m angatlo.cli.whatsapp_profile",
                                     description="Set Angatlo's WhatsApp profile, first messages and commands.")
    parser.add_argument("--apply", action="store_true", help="set them on the number .env names, then read them back")
    parser.add_argument("--picture-out", type=Path,
                        help="also write the profile picture to this file: without --apply, to look at before "
                             "anything is sent")
    args = parser.parse_args(argv)
    found = problems(PROFILE)
    if found:
        print("\n".join(f"- {problem}." for problem in found))
        print("Fix these in angatlo/cli/whatsapp_profile.py first. Nothing was sent.")
        return 2
    show(PROFILE)
    draw = draw or draw_picture
    if not args.apply:
        saved = args.picture_out is None or _save(_drawn(draw), args.picture_out)
        print("Nothing was sent: this was a dry run. Add --apply to set it.")
        return 0 if saved else 2
    try:
        config = whatsapp_config(env)
    except ConfigError as error:
        print(f"{_said(error)}. Nothing was changed.")
        return 2
    picture = _drawn(draw)
    if args.picture_out is not None:
        _save(picture, args.picture_out)
    with contextlib.closing(ProfileClient(config, http)) as client:
        return apply(client, PROFILE, picture)


def whatsapp_config(env: Mapping[str, str] | None = None) -> WhatsAppConfig:
    """The number .env names and the token allowed to change it; ConfigError names what is missing."""
    values = read_variables(env, {variable: FORMATS[variable] for variable in VARIABLES})
    missing = [variable for variable in VARIABLES[:2] if not values[variable]]
    if missing:
        raise ConfigError(f"Put {' and '.join(missing)} in .env first (see .env.example)")
    return WhatsAppConfig(values["WHATSAPP_PHONE_NUMBER_ID"], values["WHATSAPP_TOKEN"],
                          values["WHATSAPP_GRAPH_VERSION"] or DEFAULT_GRAPH_VERSION)


def problems(profile: Profile) -> list[str]:
    """What would break Meta's limits, or leave a command the guide names unset; empty when all is well."""
    found = [*_length("The About line", profile.about, MAX_ABOUT),
             *_length("The description", profile.description, MAX_DESCRIPTION)]
    if len(profile.prompts) > MAX_PROMPTS:
        found.append(f"There are {len(profile.prompts)} suggested first messages; WhatsApp shows at most {MAX_PROMPTS}")
    for prompt in profile.prompts:
        what = f"The suggested message {prompt!r}"
        found += _length(what, prompt, MAX_PROMPT) + _emoji(what, prompt)
    if len(profile.commands) > MAX_COMMANDS:
        found.append(f"There are {len(profile.commands)} commands; WhatsApp allows at most {MAX_COMMANDS}")
    for command in profile.commands:
        if not COMMAND_NAME.fullmatch(command.name) or len(command.name) > MAX_COMMAND_NAME:
            found.append(f"The command {command.name!r} must be 1 to {MAX_COMMAND_NAME} small letters, a to z")
        what = f"The hint for /{command.name}"
        found += _length(what, command.description, MAX_COMMAND_HINT) + _emoji(what, command.description)
    unset = sorted(set(COMMAND.findall(MESSAGES[GUIDE])) - {f"/{command.name}" for command in profile.commands})
    if unset:
        found.append(f"The guide tells her to send {', '.join(unset)}, which {'is' if len(unset) == 1 else 'are'} "
                     "not set as a command")
    return found


def show(profile: Profile) -> None:
    print("Angatlo's WhatsApp profile, as --apply sets it:\n")
    print(f"About ({len(profile.about)} of {MAX_ABOUT} characters):\n  {profile.about}")
    print(f"Description ({len(profile.description)} of {MAX_DESCRIPTION} characters):")
    print(textwrap.fill(profile.description, WRAP, initial_indent="  ", subsequent_indent="  "))
    print(f"Category: {profile.vertical}")
    print(f"Picture: {LOGO.name}, drawn as a {PICTURE_PX} x {PICTURE_PX} JPEG")
    print(f"Suggested first messages ({len(profile.prompts)} of {MAX_PROMPTS}):")
    print("\n".join(f"  {prompt}" for prompt in profile.prompts))
    width = max((len(command.name) for command in profile.commands), default=0)
    print(f"Commands ({len(profile.commands)} of {MAX_COMMANDS}):")
    print("\n".join(f"  /{command.name:<{width}}  {command.description}" for command in profile.commands))
    print()


def apply(client: ProfileClient, profile: Profile, picture: bytes | None) -> int:
    """Set it all, then read it back: 0 when Meta shows all of it, 1 when some is missing or different, and 2
    when nothing was changed."""
    try:
        client.set_automation(profile.prompts, profile.commands)
    except ServiceError as error:
        print(f"{_said(error)}. Nothing was changed.")
        return 2
    print("Set the suggested first messages and the commands.")
    handle = _upload(client, picture) if picture is not None else ""
    try:
        client.set_profile(profile, handle)
    except ServiceError as error:
        print(f"The suggested first messages and the commands are set, but the profile is not: {_said(error)}.")
        return 1
    print("Set the About line, the description and the category" + (", and the picture." if handle else "."))
    return 0 if _read_back(client, profile, picture_sent=bool(handle)) and handle else 1


def draw_picture(channel: str = CHANNEL) -> bytes:
    """Angatlo's logo as WhatsApp's profile picture: a square JPEG drawn from the SVG (by Edge unless told)."""
    page = picture_page(LOGO.read_text(encoding="utf-8"))
    return draw_page(Drawing(page, PICTURE_PX, PICTURE_PX, jpeg_quality=JPEG_QUALITY), channel=channel).picture


def picture_page(svg: str) -> str:
    style = f"html, body {{ margin: 0; }} svg {{ display: block; width: {PICTURE_PX}px; height: {PICTURE_PX}px; }}"
    return f'<!doctype html><html><head><meta charset="utf-8"><style>{style}</style></head><body>{svg}</body></html>'


def _upload(client: ProfileClient, picture: bytes) -> str:
    """Meta's handle for the uploaded picture, or "" after saying why it was not uploaded."""
    try:
        return client.upload_picture(picture, "image/jpeg", PICTURE_NAME)
    except ServiceError as error:
        print(f"The picture was not uploaded: {_said(error)}. The rest is set as usual; run --apply again for it.")
        return ""


def _read_back(client: ProfileClient, profile: Profile, picture_sent: bool) -> bool:
    """Say what Meta shows now; True when it is everything as it was set, with a picture if one was sent."""
    try:
        shown, number = client.read(), client.number()
    except ServiceError as error:
        print(f"Reading it back from Meta failed: {_said(error)}.")
        return False
    print(f"Meta shows {number.display_number or 'the number'} as {number.verified_name or '(no name)'!r} (name "
          f"review: {number.name_status or 'not given'}), with {'a' if shown.picture_url else 'no'} picture.")
    different = [what for what, ours, theirs in (
        ("About line", profile.about, shown.about), ("description", profile.description, shown.description),
        ("category", profile.vertical, shown.vertical), ("suggested first messages", profile.prompts, shown.prompts),
        ("commands", profile.commands, shown.commands)) if ours != theirs]
    no_picture = picture_sent and not shown.picture_url
    if no_picture:
        print("Meta shows no picture, though one was uploaded.")
    if different:
        print(f"Meta shows a different {', '.join(different)} from what was set.")
    if no_picture or different:
        return False
    print("Meta shows everything as it was set.")
    return True


def _drawn(draw: Draw) -> bytes | None:
    """The profile picture, or None after saying why it could not be drawn."""
    try:
        return draw()
    except (ServiceError, OSError) as error:
        print(f"The picture could not be drawn: {_said(error)}.")
        return None


def _save(picture: bytes | None, out: Path) -> bool:
    if picture is None:
        return False
    try:
        out.write_bytes(picture)
    except OSError as error:
        print(f"The picture could not be written to {out}: {error.strerror or type(error).__name__}.")
        return False
    print(f"Wrote the picture to {out}.")
    return True


def _length(what: str, text: str, most: int) -> list[str]:
    return [] if 1 <= len(text) <= most else [f"{what} is {len(text)} characters; WhatsApp allows 1 to {most}"]


def _emoji(what: str, text: str) -> list[str]:
    """WhatsApp refuses emojis here. An emoji is a symbol (Unicode's category So) or the sign asking for one."""
    if any(unicodedata.category(char) == "So" or char == "️" for char in text):
        return [f"{what} has an emoji, which WhatsApp does not allow there"]
    return []


def _said(error: Exception) -> str:
    return str(error).rstrip(".")


if __name__ == "__main__":
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")  # Kannada, Telugu and Hindi print on any console or pipe
    sys.exit(main())

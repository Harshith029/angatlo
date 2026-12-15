"""Settings from the environment and the .env file. Secrets live only there: never in code, logs or reprs.

Every value is checked for its form at startup, so a mistyped or badly pasted .env fails at once
with the variable's name (never its value), not later as a puzzling error from Meta or Sarvam.
Real environment variables win over the .env file. The label readers' keys are not here but in
angatlo.cli.reader_keys, so the live server can never pick up the Gemini test key.

ANGATLO_CHANNEL says how makers reach the bot: web (the chat page, the default) or whatsapp. Meta's four
keys are needed in WhatsApp mode only; Sarvam's key always.
"""
from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType

from angatlo.adapters.sarvam import SarvamConfig
from angatlo.adapters.whatsapp import WhatsAppConfig

REQUIRED = {  # Meta's four in WhatsApp mode only (WHATSAPP_ONLY); Sarvam's key always
    "whatsapp_token": "WHATSAPP_TOKEN",
    "phone_number_id": "WHATSAPP_PHONE_NUMBER_ID",
    "app_secret": "WHATSAPP_APP_SECRET",
    "verify_token": "WHATSAPP_VERIFY_TOKEN",
    "sarvam_api_key": "SARVAM_API_KEY",
}
WHATSAPP_ONLY = ("whatsapp_token", "phone_number_id", "app_secret", "verify_token")
CHANNELS = ("web", "whatsapp")  # how makers reach the bot: the web chat page, or Meta's WhatsApp webhook
DEFAULT_CHANNEL = "web"  # Meta restricted the WhatsApp business on 2 Dec; switching back is one line in .env
OPTIONAL = {
    "channel": "ANGATLO_CHANNEL",
    "public_host": "ANGATLO_PUBLIC_HOST",
    "graph_version": "WHATSAPP_GRAPH_VERSION",
    "sarvam_speaker": "SARVAM_SPEAKER",
    "port": "ANGATLO_PORT",
    "console_port": "ANGATLO_CONSOLE_PORT",
    "sarvam_daily_rupees": "SARVAM_DAILY_RUPEES",
    "sarvam_case_rupees": "SARVAM_CASE_RUPEES",
    "address_rupees_per_hour": "ANGATLO_ADDRESS_RUPEES_PER_HOUR",
    "host": "ANGATLO_HOST",
    "browser_channel": "ANGATLO_BROWSER_CHANNEL",
    "demo_helper": "ANGATLO_DEMO_HELPER",
    "trust_forwarded": "ANGATLO_TRUST_FORWARDED",
}
PLATFORM = {"port": "PORT", "public_host": "RENDER_EXTERNAL_HOSTNAME"}  # Render's own, used when ours is not set
HOSTS = ("127.0.0.1", "0.0.0.0")  # only a container listens on all addresses (Dockerfile, render.yaml)
BROWSER_CHANNELS = ("msedge", "chromium")  # chromium: Playwright's light headless shell (adapters/render.py)
FLAGS = ("on", "off")


def _is_on(value: str) -> bool:
    return value == "on"


NUMBERS: dict[str, Callable[[str], object]] = {"port": int, "console_port": int, "sarvam_daily_rupees": Decimal,
                                               "sarvam_case_rupees": Decimal, "address_rupees_per_hour": Decimal,
                                               "demo_helper": _is_on, "trust_forwarded": _is_on}
RUPEES = re.compile(r"\d{1,5}(?:\.\d{1,2})?")
PORT_VARIABLES = ("ANGATLO_PORT", "ANGATLO_CONSOLE_PORT", "PORT")
PORTS = range(1024, 65536)  # not a port only an administrator may open
HEADER_SAFE = re.compile(r"[\x21-\x7e]+")  # printable ASCII with no spaces: safe in an HTTP header
HOST_NAME = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")  # a public name, in lower case
FORMATS = {
    "ANGATLO_CHANNEL": re.compile("|".join(CHANNELS)),
    "ANGATLO_PUBLIC_HOST": HOST_NAME,
    "WHATSAPP_TOKEN": HEADER_SAFE,
    "WHATSAPP_PHONE_NUMBER_ID": re.compile(r"\d{1,32}"),
    "WHATSAPP_APP_SECRET": HEADER_SAFE,
    "WHATSAPP_VERIFY_TOKEN": HEADER_SAFE,
    "SARVAM_API_KEY": HEADER_SAFE,
    "WHATSAPP_GRAPH_VERSION": re.compile(r"v\d{1,3}\.\d{1,2}"),
    "SARVAM_SPEAKER": re.compile(r"[a-z]{1,32}"),
    "ANGATLO_PORT": re.compile(r"[1-9]\d{3,4}"),
    "ANGATLO_CONSOLE_PORT": re.compile(r"[1-9]\d{3,4}"),
    "SARVAM_DAILY_RUPEES": RUPEES,
    "SARVAM_CASE_RUPEES": RUPEES,
    "ANGATLO_ADDRESS_RUPEES_PER_HOUR": RUPEES,
    "ANGATLO_HOST": re.compile("|".join(re.escape(host) for host in HOSTS)),
    "ANGATLO_BROWSER_CHANNEL": re.compile("|".join(BROWSER_CHANNELS)),
    "ANGATLO_DEMO_HELPER": re.compile("|".join(FLAGS)),
    "ANGATLO_TRUST_FORWARDED": re.compile("|".join(FLAGS)),
    "PORT": re.compile(r"[1-9]\d{3,4}"),
    "RENDER_EXTERNAL_HOSTNAME": HOST_NAME,
}
ENV_FILE = ".env"
PROJECT_ROOT = Path(__file__).resolve().parents[2]  # the folder that holds pyproject.toml and .env.example
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class ConfigError(Exception):
    """Settings are missing or malformed. The message names the variables, never any value."""


@dataclass(frozen=True, kw_only=True)
class Settings:
    sarvam_api_key: str = field(repr=False)
    channel: str = DEFAULT_CHANNEL  # one of CHANNELS, one at a time
    whatsapp_token: str = field(default="", repr=False)  # this and the next three: WhatsApp mode only
    phone_number_id: str = ""
    app_secret: str = field(default="", repr=False)
    verify_token: str = field(default="", repr=False)
    public_host: str = ""  # the web chat's own address, if it has one besides the tunnel's (server.py)
    graph_version: str = "v26.0"
    sarvam_speaker: str = "priya"
    port: int = 8000  # on 127.0.0.1 only: the tunnel is the one way in
    console_port: int = 8001  # the helper console, on 127.0.0.1 only; the tunnel never points here
    sarvam_daily_rupees: Decimal = Decimal("25")  # the spend guard refuses Sarvam calls past this each day
    sarvam_case_rupees: Decimal = Decimal("25")  # and past this for one case, however long she chats (runtime/spend.py)
    address_rupees_per_hour: Decimal = Decimal("100")  # the web chat: what one address's messages may cost in an hour
    host: str = "127.0.0.1"  # the chat's address; 0.0.0.0 only in the container. The console is always 127.0.0.1
    browser_channel: str = "msedge"  # the browser that draws labels; "chromium" in the container
    demo_helper: bool = False  # a stand-in for the café helper on a public demo (demo_helper.py)
    trust_forwarded: bool = False  # behind Render's proxies: her address is the last one they did not add

    def __post_init__(self) -> None:
        """Settings made in code are checked as those read from the environment are: above all, WhatsApp mode
        never runs without Meta's app secret, which proves each webhook call came from Meta."""
        if self.channel not in CHANNELS:
            raise ConfigError("settings in the wrong form: ANGATLO_CHANNEL (see .env.example)")
        if self.demo_helper and self.channel != "web":  # it records made-up facts: never beside real makers
            raise ConfigError("ANGATLO_DEMO_HELPER works with ANGATLO_CHANNEL=web only (see .env.example)")
        _check_needed(self.channel, lambda name: getattr(self, name))

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        names = REQUIRED | OPTIONAL
        wanted = [*names.values(), *PLATFORM.values()]
        values = read_variables(env, {variable: FORMATS[variable] for variable in wanted})
        _check_needed(values[OPTIONAL["channel"]] or DEFAULT_CHANNEL, lambda name: values[REQUIRED[name]])
        outside = [variable for variable in PORT_VARIABLES if values[variable] and int(values[variable]) not in PORTS]
        if outside:
            raise ConfigError(f"settings in the wrong form: {', '.join(outside)} (see .env.example)")
        given = {name: values[variable] for name, variable in names.items() if values[variable]}
        for name, variable in PLATFORM.items():  # Render's PORT and host name, when ours are not set
            if name not in given and values[variable]:
                given[name] = values[variable]
        settings = cls(**{name: NUMBERS.get(name, str)(value) for name, value in given.items()})  # type: ignore[arg-type]
        if settings.console_port == settings.port:  # the tunnel points at the bot's port, so this would publish it
            raise ConfigError("ANGATLO_CONSOLE_PORT must differ from ANGATLO_PORT (see .env.example)")
        return settings

    def whatsapp(self) -> WhatsAppConfig:
        return WhatsAppConfig(self.phone_number_id, self.whatsapp_token, self.graph_version)

    def sarvam(self) -> SarvamConfig:
        """Voice replies as mp3 in web mode, which every phone browser plays; as Ogg Opus on WhatsApp, which
        plays it as a voice note."""
        return SarvamConfig(self.sarvam_api_key, speaker=self.sarvam_speaker,
                            voice_codec="mp3" if self.channel == "web" else "opus")


def _check_needed(channel: str, value: Callable[[str], str]) -> None:
    """ConfigError naming every setting this channel cannot run without and does not have: Sarvam's key always,
    and Meta's four on WhatsApp."""
    missing = [REQUIRED[name] for name in REQUIRED
               if (channel == "whatsapp" or name not in WHATSAPP_ONLY) and not value(name)]
    if missing:
        raise ConfigError(f"missing settings: {', '.join(missing)} (see .env.example and TEAM-SETUP.md)")


@dataclass(frozen=True)
class EnvFile:
    path: Path
    values: Mapping[str, str]
    problems: tuple[str, ...]  # by line number only: a broken line may hold a pasted key


def read_variables(env: Mapping[str, str] | None, formats: Mapping[str, re.Pattern[str]]) -> dict[str, str]:
    """Each variable's value, stripped ("" when unset); ConfigError naming any set in the wrong form.

    With no `env` given, the values come from the .env file and the real environment together.
    """
    source = environment() if env is None else env
    values = {variable: source.get(variable, "").strip() for variable in formats}
    malformed = [variable for variable, value in values.items() if value and not formats[variable].fullmatch(value)]
    if malformed:
        raise ConfigError(f"settings in the wrong form: {', '.join(malformed)} (see .env.example)")
    return values


def environment(env_file: Path | None = None) -> dict[str, str]:
    """The settings to use: the .env file's values, with real environment variables winning over them."""
    path = env_file or find_env_file()
    from_file = dict(read_env_file(path).values) if path else {}
    return from_file | dict(os.environ)


def find_env_file() -> Path | None:
    """The .env file in the current folder, else the project's own; None when there is neither."""
    for folder in (Path.cwd(), PROJECT_ROOT):
        candidate = folder / ENV_FILE
        if candidate.is_file():
            return candidate
    return None


def read_env_file(path: Path) -> EnvFile:
    """NAME=value lines. Blank lines, # comments, 'export ', quotes, spaces and a byte order mark are forgiven."""
    values: dict[str, str] = {}
    problems: list[str] = []
    for number, raw in enumerate(path.read_bytes().decode("utf-8-sig", errors="replace").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        name, equals, value = line.removeprefix("export ").partition("=")
        if not equals or not _NAME.fullmatch(name.strip()):
            problems.append(f"line {number} is not NAME=value")
            continue
        values[name.strip()] = _unquoted(value)
    return EnvFile(path, MappingProxyType(values), tuple(problems))


def _unquoted(raw: str) -> str:
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value.split(" #", 1)[0].rstrip()  # an unquoted value may end in a note

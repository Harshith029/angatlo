"""Settings from the environment and the .env file. Secrets live only there: never in code, logs or reprs.

Every value is checked for its form at startup, so a mistyped or badly pasted .env fails at once
with the variable's name (never its value), not later as a puzzling error from Meta or Sarvam.
Real environment variables win over the .env file. The label readers' keys are not here but in
angatlo.cli.reader_keys, so the live server can never pick up the Gemini test key.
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

REQUIRED = {
    "whatsapp_token": "WHATSAPP_TOKEN",
    "phone_number_id": "WHATSAPP_PHONE_NUMBER_ID",
    "app_secret": "WHATSAPP_APP_SECRET",
    "verify_token": "WHATSAPP_VERIFY_TOKEN",
    "sarvam_api_key": "SARVAM_API_KEY",
}
OPTIONAL = {
    "graph_version": "WHATSAPP_GRAPH_VERSION",
    "sarvam_speaker": "SARVAM_SPEAKER",
    "port": "ANGATLO_PORT",
    "console_port": "ANGATLO_CONSOLE_PORT",
    "sarvam_daily_rupees": "SARVAM_DAILY_RUPEES",
}
NUMBERS: dict[str, Callable[[str], object]] = {"port": int, "console_port": int, "sarvam_daily_rupees": Decimal}
PORT_VARIABLES = ("ANGATLO_PORT", "ANGATLO_CONSOLE_PORT")
PORTS = range(1024, 65536)  # not a port only an administrator may open
HEADER_SAFE = re.compile(r"[\x21-\x7e]+")  # printable ASCII with no spaces: safe in an HTTP header
FORMATS = {
    "WHATSAPP_TOKEN": HEADER_SAFE,
    "WHATSAPP_PHONE_NUMBER_ID": re.compile(r"\d{1,32}"),
    "WHATSAPP_APP_SECRET": HEADER_SAFE,
    "WHATSAPP_VERIFY_TOKEN": HEADER_SAFE,
    "SARVAM_API_KEY": HEADER_SAFE,
    "WHATSAPP_GRAPH_VERSION": re.compile(r"v\d{1,3}\.\d{1,2}"),
    "SARVAM_SPEAKER": re.compile(r"[a-z]{1,32}"),
    "ANGATLO_PORT": re.compile(r"[1-9]\d{3,4}"),
    "ANGATLO_CONSOLE_PORT": re.compile(r"[1-9]\d{3,4}"),
    "SARVAM_DAILY_RUPEES": re.compile(r"\d{1,5}(?:\.\d{1,2})?"),
}
ENV_FILE = ".env"
PROJECT_ROOT = Path(__file__).resolve().parents[2]  # the folder that holds pyproject.toml and .env.example
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class ConfigError(Exception):
    """Settings are missing or malformed. The message names the variables, never any value."""


@dataclass(frozen=True)
class Settings:
    whatsapp_token: str = field(repr=False)
    phone_number_id: str
    app_secret: str = field(repr=False)
    verify_token: str = field(repr=False)
    sarvam_api_key: str = field(repr=False)
    graph_version: str = "v26.0"
    sarvam_speaker: str = "priya"
    port: int = 8000  # on 127.0.0.1 only: the tunnel is the one way in
    console_port: int = 8001  # the helper console, on 127.0.0.1 only; the tunnel never points here
    sarvam_daily_rupees: Decimal = Decimal("25")  # the spend guard refuses Sarvam calls past this each day

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        names = REQUIRED | OPTIONAL
        values = read_variables(env, {variable: FORMATS[variable] for variable in names.values()})
        missing = [variable for variable in REQUIRED.values() if not values[variable]]
        if missing:
            raise ConfigError(f"missing settings: {', '.join(missing)} (see .env.example and TEAM-SETUP.md)")
        outside = [variable for variable in PORT_VARIABLES if values[variable] and int(values[variable]) not in PORTS]
        if outside:
            raise ConfigError(f"settings in the wrong form: {', '.join(outside)} (see .env.example)")
        given = {name: values[variable] for name, variable in names.items() if values[variable]}
        settings = cls(**{name: NUMBERS.get(name, str)(value) for name, value in given.items()})  # type: ignore[arg-type]
        if settings.console_port == settings.port:  # the tunnel points at the bot's port, so this would publish it
            raise ConfigError("ANGATLO_CONSOLE_PORT must differ from ANGATLO_PORT (see .env.example)")
        return settings

    def whatsapp(self) -> WhatsAppConfig:
        return WhatsAppConfig(self.phone_number_id, self.whatsapp_token, self.graph_version)

    def sarvam(self) -> SarvamConfig:
        return SarvamConfig(self.sarvam_api_key, speaker=self.sarvam_speaker)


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

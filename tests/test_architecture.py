"""Rules about which code may use what, checked on the source itself."""
from pathlib import Path

import angatlo
from angatlo.settings import FORMATS, OPTIONAL, REQUIRED

ROOT = Path(angatlo.__file__).parent


def users_of(module: str) -> list[str]:
    return sorted(path.relative_to(ROOT).as_posix() for path in ROOT.rglob("*.py")
                  if module in path.read_text(encoding="utf-8"))


def test_only_the_teams_own_commands_can_load_the_gemini_reader():
    """Gemini's free tier may use what it is sent, so it must never be wired to makers' photos."""
    users = users_of("label_reader_gemini")
    assert all(user.startswith("cli/") or user == "adapters/label_reader_gemini.py" for user in users), users


def test_the_live_servers_settings_never_read_the_gemini_test_key():
    variables = set(REQUIRED.values()) | set(OPTIONAL.values()) | set(FORMATS)
    assert not any("GEMINI" in variable for variable in variables)

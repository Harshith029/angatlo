"""Reading the .env file. The team pastes keys into it, so it must forgive the usual pasting mistakes."""
from angatlo import settings
from angatlo.settings import Settings, environment, find_env_file, read_env_file

REQUIRED_NAMES = ("WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_APP_SECRET", "WHATSAPP_VERIFY_TOKEN",
                  "SARVAM_API_KEY")
FULL = ("WHATSAPP_TOKEN=t\nWHATSAPP_PHONE_NUMBER_ID=1234567890\nWHATSAPP_APP_SECRET=s\n"
        "WHATSAPP_VERIFY_TOKEN=v\nSARVAM_API_KEY=k\n")


def env_file(folder, text: str, encoding: str = "utf-8"):
    path = folder / ".env"
    path.write_bytes(text.encode(encoding))
    return path


def test_values_are_read_with_comments_blanks_quotes_and_spaces_forgiven(tmp_path):
    path = env_file(tmp_path, "# a comment\n\nA=plain\nB = spaced out \nC=\"quoted\"\nD='single'\nexport E=x\n"
                              "F=value # a note\nG=\nH=first\nH=second\n")
    read = read_env_file(path)
    assert dict(read.values) == {"A": "plain", "B": "spaced out", "C": "quoted", "D": "single", "E": "x",
                                 "F": "value", "G": "", "H": "second"}
    assert read.problems == ()


def test_a_file_notepad_saved_with_a_byte_order_mark_still_reads(tmp_path):
    assert dict(read_env_file(env_file(tmp_path, "A=1\n", "utf-8-sig")).values) == {"A": "1"}


def test_broken_lines_are_reported_by_number_never_by_their_text(tmp_path):
    read = read_env_file(env_file(tmp_path, "A=1\nsecret-key-pasted-alone\n2BAD=x\n"))
    assert dict(read.values) == {"A": "1"}
    assert read.problems == ("line 2 is not NAME=value", "line 3 is not NAME=value")


def test_real_environment_variables_win_over_the_file(tmp_path, monkeypatch):
    path = env_file(tmp_path, "SARVAM_API_KEY=from-file\nGEMINI_MODEL=from-file\n")
    monkeypatch.setenv("SARVAM_API_KEY", "from-shell")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    values = environment(path)
    assert values["SARVAM_API_KEY"] == "from-shell" and values["GEMINI_MODEL"] == "from-file"


def test_the_file_in_the_current_folder_comes_first_then_the_projects(tmp_path, monkeypatch):
    project, here = tmp_path / "project", tmp_path / "here"
    project.mkdir()
    here.mkdir()
    (project / ".env").write_text("A=project\n")
    monkeypatch.setattr(settings, "PROJECT_ROOT", project)
    monkeypatch.chdir(here)
    assert find_env_file() == project / ".env"
    (here / ".env").write_text("A=here\n")
    assert find_env_file() == here / ".env"


def test_without_any_env_file_only_real_variables_count(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "PROJECT_ROOT", tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ONLY_REAL", "1")
    assert find_env_file() is None and environment()["ONLY_REAL"] == "1"


def test_the_servers_settings_read_the_env_file_by_themselves(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "PROJECT_ROOT", tmp_path)
    monkeypatch.chdir(tmp_path)
    for name in REQUIRED_NAMES:
        monkeypatch.delenv(name, raising=False)
    env_file(tmp_path, FULL)
    assert Settings.from_env().phone_number_id == "1234567890"

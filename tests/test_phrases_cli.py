"""The team's review of the bot's fixed messages in a language (cli/phrases.py): a sheet of what the bot sends now,
the team's corrections saved all together or not at all, and Sarvam's kept translations forgotten. Sarvam is a
stand-in here, as its docs describe it: nothing is sent anywhere."""
import codecs
import csv
import json
import math
from datetime import UTC, datetime

import httpx
import pytest
from test_phrases import MP3, FakeSarvam

from angatlo.adapters.sarvam import SUPPORTED_LANGUAGES
from angatlo.agent.events import Say
from angatlo.agent.messages import GUIDE, MESSAGES
from angatlo.cli import phrases
from angatlo.cli.phrases import COLUMNS, LANGUAGES, NAMES
from angatlo.runtime.compose import compose
from angatlo.runtime.phrases import FIXED_TEXTS, KeptPhrases
from angatlo.runtime.spend import TRANSLATE_PAISE_PER_1000_CHARACTERS, start_of_indian_day
from angatlo.runtime.sqlite_store import Database, SqlitePhrases, SqliteSpend
from angatlo.webchat_words import WORDS

NOW = datetime(2026, 12, 5, 4, 30, tzinfo=UTC)  # 10:00 in India
KEY = "sk_phrases_0123456789abcdef"
KANNADA = "kn-IN"
VEG = "ಇದು ಸಸ್ಯಾಹಾರಿ ಆಹಾರವೇ?"  # "Is this food vegetarian?"
YES = "ಹೌದು"
SHELF = "ಇದು ಎಷ್ಟು ದಿನ ಚೆನ್ನಾಗಿರುತ್ತದೆ?"  # "How many days does it stay good?"
SHELF_BETTER = "ಇದು ಎಷ್ಟು ದಿನ ಕೆಡದೆ ಇರುತ್ತದೆ?"
IN_KANNADA = "ಕನ್ನಡದಲ್ಲಿ: "  # the stand-in's translation: this, then the English, so numbers and commands stay
FIXED = [name for name, text in MESSAGES.items() if text in FIXED_TEXTS]


@pytest.fixture
def db(tmp_path):
    """The bot's database: Sarvam's kept Kannada for one message, the team's correction of another."""
    path = tmp_path / "angatlo.db"
    database = Database(path)
    try:
        store = SqlitePhrases(database)
        store.keep_translation(MESSAGES["ask_shelf_days"], KANNADA, SHELF)
        store.correct([(MESSAGES["btn_yes"], KANNADA, YES)])
    finally:
        database.close()
    return path


class Translate:
    """Sarvam's translate API: Kannada, keeping each number and /command, except for the English in `lose`,
    whose numbers it drops."""

    def __init__(self, lose: str = "") -> None:
        self.asked: list[str] = []
        self.lose = lose

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path != "/translate":
            return httpx.Response(404, json={"error": "not scripted"})
        english = json.loads(request.content)["input"]
        self.asked.append(english)
        words = "".join(char for char in english if not char.isdigit()) if english == self.lose else english
        return httpx.Response(200, json={"translated_text": IN_KANNADA + words})


def run(*argv: str, env=None, http=None) -> int:
    return phrases.main(list(argv), env=env, http=http, now=lambda: NOW)


def read(path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def sheet(db, language: str = KANNADA, *options: str, env=None, http=None) -> list[dict[str, str]]:
    out = db.parent / f"phrases-{language}.csv"
    assert run("sheet", language, "--db", str(db), "--out", str(out), *options, env=env, http=http) == 0
    return read(out)


def by_name(rows) -> dict[str, dict[str, str]]:
    return {row["message"]: row for row in rows}


def write(path, rows, delimiter: str = ",") -> None:
    """A sheet as Excel saves one as "CSV UTF-8": with semicolons where a comma is the decimal mark."""
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=COLUMNS, delimiter=delimiter)
        writer.writeheader()
        writer.writerows(rows)


def reviewed(db, changes: dict[str, str], edit=None, delimiter: str = ","):
    """The sheet as a reviewer saves it: each of `changes` in the corrected column; `edit` changes rows more."""
    rows = sheet(db)
    for row in rows:
        row["corrected"] = changes.get(row["message"], "")
    if edit is not None:
        edit(rows)
    path = db.parent / "reviewed.csv"
    write(path, rows, delimiter)
    return path


def phrase_store(db):
    database = Database(db)
    return database, SqlitePhrases(database)


def row_number(name: str) -> int:
    """Its row as a spreadsheet numbers it: the header is row 1."""
    return FIXED.index(name) + 2


def test_every_language_the_bot_translates_into_has_a_name_and_english_has_no_sheet():
    assert set(LANGUAGES) == set(NAMES) == SUPPORTED_LANGUAGES - {"en-IN"}


def test_the_sheet_lists_every_fixed_message_with_what_the_bot_sends_now(db):
    rows = sheet(db)
    named = by_name(rows)
    assert [row["message"] for row in rows[:len(FIXED)]] == FIXED  # in the catalogue's order
    assert (named["ask_shelf_days"]["sent_now"], named["ask_shelf_days"]["from"]) == (SHELF, "Sarvam")
    assert (named["btn_yes"]["sent_now"], named["btn_yes"]["from"]) == (YES, "team")
    assert (named["ask_veg"]["english"], named["ask_veg"]["sent_now"], named["ask_veg"]["from"]) == (
        MESSAGES["ask_veg"], "", "")  # not translated yet
    assert {row["language"] for row in rows} == {KANNADA} and all(row["corrected"] == "" for row in rows)
    assert list(rows[0]) == list(COLUMNS)


def test_the_sheet_opens_in_excel_with_its_letters_right(db):
    sheet(db)
    assert (db.parent / f"phrases-{KANNADA}.csv").read_bytes().startswith(codecs.BOM_UTF8)


def test_each_row_says_what_a_correction_must_keep(db):
    named = by_name(sheet(db))
    assert named["btn_yes"]["rules"] == "A button: 20 characters at most."
    assert named["ask_net_qty"]["rules"] == "Keep exactly: 200"
    assert named[GUIDE]["rules"] == "Keep exactly: 1, 2, 3, 4, /help, /helper, /delete"
    assert named["ask_veg"]["rules"] == ""


def test_the_pages_own_words_come_last_to_read_with_the_rest(db):
    rows = sheet(db)
    page = rows[len(FIXED):]
    assert [row["message"] for row in page] == [f"page:{key}" for key in WORDS[KANNADA]]
    send = by_name(page)["page:send"]
    assert (send["english"], send["sent_now"], send["from"]) == (WORDS["en-IN"]["send"], WORDS[KANNADA]["send"], "page")
    assert len(sheet(db, "ta-IN")) == len(FIXED)  # the page has no Tamil words


def test_a_cell_a_spreadsheet_would_run_as_a_formula_is_written_as_text(db):
    database, store = phrase_store(db)
    try:
        store.keep_translation(MESSAGES["ask_veg"], KANNADA, '=HYPERLINK("https://example.com")')
    finally:
        database.close()
    assert by_name(sheet(db))["ask_veg"]["sent_now"] == "'=HYPERLINK(\"https://example.com\")"


def test_a_reviewed_sheet_is_saved_and_the_bot_sends_the_teams_words(db, capsys):
    path = reviewed(db, {"ask_veg": f"  {VEG} ", "ask_shelf_days": SHELF_BETTER})  # spaces around are dropped
    assert run("apply", str(path), "--db", str(db)) == 0
    assert "Saved 2 corrections, in Kannada." in capsys.readouterr().out
    database, store = phrase_store(db)
    try:
        assert store.correction(MESSAGES["ask_veg"], KANNADA) == VEG
        assert store.translation(MESSAGES["ask_shelf_days"], KANNADA) == SHELF_BETTER
        assert store.translation(MESSAGES["btn_yes"], KANNADA) == YES  # left blank: as it was
        sarvam = FakeSarvam()
        assert compose(Say("ask_veg"), KANNADA, KeptPhrases(sarvam, sarvam, store, voice=MP3)).body == VEG
        assert sarvam.translations == []
    finally:
        database.close()


@pytest.mark.parametrize(("name", "words", "problem"), [
    (GUIDE, "ಅಂಗಟ್ಲೋ ಹೇಗೆ ಕೆಲಸ ಮಾಡುತ್ತದೆ", "keep these exactly as the English has them: 1, 2, 3, 4, /help, /helper, /delete"),
    ("ask_net_qty", "ಒಂದು ಪ್ಯಾಕ್‌ನಲ್ಲಿ ಎಷ್ಟು ಇದೆ? ಉದಾಹರಣೆಗೆ: ೨೦೦ ಗ್ರಾಂ.", "keep these exactly as the English has them: 200"),
    ("ask_veg", "ఇది శాకాహారమా?", "it is not in Kannada letters"),
    ("ask_veg", "Is it veg?", "it is not in Kannada letters"),
    ("ask_veg", "?? ???????? ????????", "it has question marks where its letters were: save the sheet as CSV UTF-8"),
    ("btn_new_batch", "ಹೊಸ ಬ್ಯಾಚ್ ಈಗಲೇ ಆರಂಭಿಸಿ", "a button has room for 20 characters, and this has 23"),
    ("ask_net_qty", "ಒಂದು ಪ್ಯಾಕ್‌ನಲ್ಲಿ ಎಷ್ಟು ಇದೆ? ಉದಾಹರಣೆಗೆ: 2000 ಗ್ರಾಂ.", "keep these exactly as the English has them: 200"),
    ("ask_veg", f"{VEG} /delete", "it names a command the English does not: /delete"),
], ids=["lost-command", "kannada-digits", "telugu-letters", "english", "saved-without-utf8", "button-too-long",
        "number-changed", "command-added"])
def test_a_sheet_with_one_bad_correction_saves_nothing_and_names_its_row(db, capsys, name, words, problem):
    path = reviewed(db, {"ask_shelf_days": SHELF_BETTER, name: words})
    assert run("apply", str(path), "--db", str(db)) == 1
    err = capsys.readouterr().err
    assert f"Row {row_number(name)} ({name}): {problem}" in err and "Nothing was saved" in err
    database, store = phrase_store(db)
    try:
        assert store.translation(MESSAGES["ask_shelf_days"], KANNADA) == SHELF  # the good row waits too
    finally:
        database.close()


def with_row(name: str, **changes: str):
    def edit(rows):
        next(row for row in rows if row["message"] == name).update(changes)
    return edit


def twice(name: str):
    def edit(rows):
        rows.append(dict(next(row for row in rows if row["message"] == name)))
    return edit


@pytest.mark.parametrize(("edit", "problem"), [
    (with_row("ask_veg", english_id="en-000000000000"),
     "its English has changed since this sheet was made: make a new sheet"),
    (with_row("ask_veg", message="ask_colour"), "no fixed message is called ask_colour"),
    (with_row("ask_veg", language="en-IN"), "en-IN is not a language the bot translates into"),
    (twice("ask_veg"), "this message is in the sheet twice"),
], ids=["english-changed", "unknown-message", "english-language", "twice"])
def test_a_row_edited_outside_its_corrected_column_is_refused(db, capsys, edit, problem):
    path = reviewed(db, {"ask_veg": VEG}, edit=edit)
    assert run("apply", str(path), "--db", str(db)) == 1
    assert problem in capsys.readouterr().err
    database, store = phrase_store(db)
    try:
        assert store.correction(MESSAGES["ask_veg"], KANNADA) is None
    finally:
        database.close()


def test_a_sheet_excel_saved_with_semicolons_is_read_as_well(db, capsys):
    """Code review, 4 Dec: Excel saves "CSV" with semicolons where a comma is the decimal mark, and apply then
    found no language column. The accuracy run's sheets are read the same way (evaluation.py)."""
    path = reviewed(db, {"ask_veg": VEG}, delimiter=";")
    assert run("apply", str(path), "--db", str(db)) == 0
    assert "Saved 1 correction, in Kannada." in capsys.readouterr().out


@pytest.mark.parametrize("words", ["हे शाकाहारी आहे का?", "शाकाहारी?"], ids=["marathi-only", "hindi-has-it-too"])
def test_a_marathi_correction_is_saved_as_marathi(db, words):
    """Marathi and Hindi share a script, so the check of a correction's letters takes either for Marathi."""
    rows = sheet(db, "mr-IN")
    by_name(rows)["ask_veg"]["corrected"] = words
    path = db.parent / "reviewed.csv"
    write(path, rows)
    assert run("apply", str(path), "--db", str(db)) == 0
    database, store = phrase_store(db)
    try:
        assert store.correction(MESSAGES["ask_veg"], "mr-IN") == words
    finally:
        database.close()


def test_no_two_fixed_messages_share_their_english():
    """A correction is kept by its English, so two messages with one English would share it, and a button's
    20-character check would not see the other row's words (code review, 4 Dec)."""
    english = [MESSAGES[name] for name in FIXED]
    assert len(set(english)) == len(english)


def test_a_sheet_with_nothing_corrected_saves_nothing(db, capsys):
    assert run("apply", str(reviewed(db, {})), "--db", str(db)) == 0
    assert "Nothing to save: the corrected column is empty." in capsys.readouterr().out


def test_corrected_page_words_are_listed_for_the_code_and_not_saved(db, capsys):
    path = reviewed(db, {"page:send": "ಕಳುಹಿಸು", "ask_veg": VEG})
    assert run("apply", str(path), "--db", str(db)) == 0
    out = capsys.readouterr().out
    assert "Saved 1 correction, in Kannada." in out
    assert "page:send" in out and "webchat_words.py" in out


@pytest.mark.parametrize(("content", "problem"), [
    ("a,b\n1,2\n".encode(), "is not a sheet made by `phrases sheet`: it has no language column"),
    ("language,message\n".encode("utf-16"), "is not saved as CSV UTF-8"),
], ids=["another-csv", "utf-16"])
def test_a_file_that_is_not_a_sheet_is_refused(db, capsys, content, problem):
    path = db.parent / "other.csv"
    path.write_bytes(content)
    assert run("apply", str(path), "--db", str(db)) == 1
    assert problem in capsys.readouterr().err


def test_forgetting_a_language_drops_sarvams_translations_and_keeps_the_teams(db, capsys):
    assert run("forget", KANNADA, "--db", str(db)) == 0
    out = capsys.readouterr().out
    assert "Forgot 1 of Sarvam's translations into Kannada and 0 voice notes." in out
    assert "The team's corrections stay" in out
    database, store = phrase_store(db)
    try:
        assert store.translation(MESSAGES["ask_shelf_days"], KANNADA) is None
        assert store.translation(MESSAGES["btn_yes"], KANNADA) == YES
    finally:
        database.close()
    assert run("forget", KANNADA, "--corrections", "--db", str(db)) == 0
    assert "and 1 of the team's corrections" in capsys.readouterr().out
    database, store = phrase_store(db)
    try:
        assert store.translation(MESSAGES["btn_yes"], KANNADA) is None
    finally:
        database.close()


@pytest.mark.parametrize("command", [("sheet", KANNADA), ("apply", "reviewed.csv"), ("forget", KANNADA)],
                         ids=["sheet", "apply", "forget"])
def test_without_the_bots_database_nothing_is_made(tmp_path, capsys, command):
    missing = tmp_path / "angatlo.db"
    assert run(*command, "--db", str(missing)) == 1
    assert "No database at" in capsys.readouterr().err and not missing.exists()


@pytest.mark.parametrize("language", ["en-IN", "xx-IN"])
def test_a_sheet_is_only_for_a_language_the_bot_translates_into(db, language):
    with pytest.raises(SystemExit):
        run("sheet", language, "--db", str(db))


def spent_today(db) -> int:
    database = Database(db)
    try:
        return SqliteSpend(database).spent_since(start_of_indian_day(NOW))
    finally:
        database.close()


def test_fill_has_sarvam_translate_only_the_messages_not_kept_and_charges_the_bots_ledger(db, capsys):
    translate = Translate(lose=MESSAGES["ask_net_qty"])
    http = httpx.Client(transport=httpx.MockTransport(translate))
    named = by_name(sheet(db, KANNADA, "--fill", env={"SARVAM_API_KEY": KEY}, http=http))
    kept_already = {MESSAGES["ask_shelf_days"], MESSAGES["btn_yes"]}
    assert sorted(translate.asked) == sorted(MESSAGES[name] for name in FIXED if MESSAGES[name] not in kept_already)
    assert (named["ask_veg"]["sent_now"], named["ask_veg"]["from"]) == (IN_KANNADA + MESSAGES["ask_veg"], "Sarvam")
    assert (named["ask_net_qty"]["sent_now"], named["ask_net_qty"]["from"]) == ("", "")  # it lost the 200: not kept
    out = capsys.readouterr().out
    assert "1 could not be kept, as its translation changed a number or a /command: ask_net_qty" in out
    charged = sum(math.ceil(len(text) * TRANSLATE_PAISE_PER_1000_CHARACTERS / 1000) for text in translate.asked)
    assert spent_today(db) == charged
    assert KEY not in out


def test_fill_stops_at_the_days_cap_and_still_writes_the_sheet(db, capsys):
    translate = Translate()
    http = httpx.Client(transport=httpx.MockTransport(translate))
    rows = sheet(db, KANNADA, "--fill", env={"SARVAM_API_KEY": KEY, "SARVAM_DAILY_RUPEES": "0"}, http=http)
    assert translate.asked == [] and spent_today(db) == 0 and len(rows) > len(FIXED)
    assert "the day's Sarvam spend cap is reached" in capsys.readouterr().out


def test_fill_without_the_sarvam_key_makes_no_sheet(db, capsys):
    out = db.parent / "phrases.csv"
    assert run("sheet", KANNADA, "--fill", "--db", str(db), "--out", str(out), env={}) == 1
    assert "SARVAM_API_KEY" in capsys.readouterr().err and not out.exists()

"""The team's language review of the bot's fixed messages: a sheet to read and correct, then the corrections saved
for the bot to send.

    python -m angatlo.cli.phrases sheet LANGUAGE [--fill] [--out FILE] [--db PATH]
    python -m angatlo.cli.phrases apply FILE [--db PATH]
    python -m angatlo.cli.phrases forget LANGUAGE [--corrections] [--db PATH]

The bot writes its messages in English. Sarvam translates each fixed one (one with none of her details in it) the
first time it is sent in a language, and the bot keeps that translation (runtime/phrases.py). A speaker of the
language should read them before makers do:

- `sheet` writes a CSV of every fixed message in a language: its English, what the bot sends now and where that
  came from (the team, Sarvam, or nothing yet), and what a correction must keep. It is UTF-8 with a byte-order
  mark, so Excel shows its letters right. With --fill, Sarvam first translates the messages not kept yet, through
  the bot's spend guard and the day's cap. The page's own words come last, to read with the rest: they are in
  the page's code (webchat_words.py), so their fixes go there.
- `apply` saves the sheet's corrected column, all together or not at all. A correction must keep every number and
  /command of the English as it is, name no other /command, be in the language's own letters, and fit a button
  (20 characters) when it is one. The bot sends it from its next message on and makes its voice note once. No
  restart is needed. A sheet Excel saved with semicolons, as it does where a comma is the decimal mark, reads too.
- `forget` drops Sarvam's kept translations into a language, so each is asked for again the next time it is sent:
  after Sarvam changes its translation model, say. The team's corrections stay, unless --corrections.

Each works on the bot's database (--db; by default the one the bot uses), which must exist already. Nothing of
any maker's is read, and no key is printed. Exit 0 when done, 1 when something stopped it.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import math
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from string import Formatter
from types import MappingProxyType

import httpx

from angatlo.adapters.sarvam import MAX_SPEAK_CHARACTERS, SUPPORTED_LANGUAGES, SarvamClient
from angatlo.agent.messages import MAX_TITLE, MESSAGES
from angatlo.languages import script_language
from angatlo.runtime.compose import COMMAND, DIGIT_RUN, ENGLISH, added_commands, keeps_fixed
from angatlo.runtime.phrases import FIXED_TEXTS, KeptPhrases
from angatlo.runtime.ports import ServiceError
from angatlo.runtime.spend import TRANSLATE_PAISE_PER_1000_CHARACTERS, GuardedVoice, SpendGuard
from angatlo.runtime.sqlite_store import Database, SqlitePhrases, SqliteSpend, default_path, utc_now
from angatlo.settings import ConfigError, Settings
from angatlo.webchat_words import WORDS

COLUMNS = ("language", "message", "english", "sent_now", "from", "rules", "corrected", "english_id")
NEEDED = ("language", "message", "corrected", "english_id")  # what apply reads; the rest is for the reviewer
NAMES = MappingProxyType({"bn-IN": "Bengali", "gu-IN": "Gujarati", "hi-IN": "Hindi", "kn-IN": "Kannada",
                          "ml-IN": "Malayalam", "mr-IN": "Marathi", "od-IN": "Odia", "pa-IN": "Punjabi",
                          "ta-IN": "Tamil", "te-IN": "Telugu"})
LANGUAGES = tuple(sorted(SUPPORTED_LANGUAGES - {ENGLISH}))
SCRIPT_OF = MappingProxyType({"mr-IN": "hi-IN"})  # Marathi is written in Devanagari, as Hindi is (languages.py)
FIXED = MappingProxyType({name: text for name, text in MESSAGES.items() if text in FIXED_TEXTS})
TEAM, SARVAM, PAGE = "team", "Sarvam", "page"
PAGE_ROW = "page:"  # a row of the page's own words, named by its key in webchat_words.WORDS
BUTTON = "btn_"
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")  # a spreadsheet runs a cell that starts so as a formula
WORDS_FILE = "src/angatlo/webchat_words.py"
NOT_STARTED = "Nothing was translated and no sheet was written."

Clock = Callable[[], datetime]
Correction = tuple[str, str, str]  # (english, language, the team's words)


class SheetError(Exception):
    """A file `apply` cannot read as a sheet."""


@dataclass(frozen=True)
class Checked:
    """A sheet's corrected rows: the corrections to save, the page's words for its code, and the problems."""

    corrections: tuple[Correction, ...]
    page: tuple[str, ...]
    problems: tuple[str, ...]


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None,
         http: httpx.Client | None = None, now: Clock = utc_now) -> int:
    """`env` and `http` stand in for .env and Sarvam in tests (--fill only); without them the real ones are used."""
    args = _parser().parse_args(argv)
    path = args.db or default_path()
    if not path.is_file():  # opening it would make an empty one, which the bot never reads
        return _fail(f"No database at {path}. Start the bot once, or pass --db.")
    try:
        database = Database(path)
    except ServiceError as error:
        return _fail(f"The bot's database did not open ({error}).")
    try:
        if args.command == "sheet":
            return _sheet(args.language, args.out, args.fill, database, env, http, now)
        if args.command == "apply":
            return _apply(args.file, database, now)
        return _forget(args.language, args.corrections, database)
    except ServiceError as error:
        return _fail(f"The bot's database could not be used ({error}).")
    finally:
        database.close()


def sheet_rows(store: SqlitePhrases, language: str) -> list[dict[str, str]]:
    """Every fixed message in the catalogue's order with what the bot sends now, then the page's own words."""
    rows = []
    for name, english in FIXED.items():
        sent = store.translation(english, language) or ""
        source = TEAM if store.correction(english, language) else SARVAM if sent else ""
        rows.append(_row(language, name, english, sent, source, rules(name, english), english_id(english)))
    for key, words in WORDS.get(language, {}).items():
        english = WORDS[ENGLISH][key]
        kept = [f"{{{field}}}" for _, field, _, _ in Formatter().parse(english) if field]
        said = f"In the page's code ({WORDS_FILE})." + (f" Keep exactly: {', '.join(kept)}" if kept else "")
        rows.append(_row(language, PAGE_ROW + key, english, words, PAGE, said, ""))
    return rows


def rules(name: str, english: str) -> str:
    """What a correction of this message must keep: compose sends English instead of a translation that changed a
    number or a /command, and WhatsApp refuses a button title over 20 characters."""
    said = [f"A button: {MAX_TITLE} characters at most."] if name.startswith(BUTTON) else []
    kept = _kept_as_is(english)
    if kept:
        said.append(f"Keep exactly: {', '.join(kept)}")
    return " ".join(said)


def english_id(english: str) -> str:
    """The English a row was made from, so `apply` sees when the catalogue has changed since. It starts with
    letters, so a spreadsheet never reads it as a number."""
    return "en-" + hashlib.sha256(english.encode()).hexdigest()[:12]


def check(rows: Sequence[Mapping[str, str | None]]) -> Checked:
    """Each corrected row, checked as compose and the channels require. A problem names its row as a spreadsheet
    numbers it: the header is row 1."""
    corrections: list[Correction] = []
    page: list[str] = []
    problems: list[str] = []
    seen: set[tuple[str, str]] = set()
    for number, row in enumerate(rows, start=2):
        words = (row.get("corrected") or "").strip()
        if not words:
            continue
        name, language = _field(row, "message"), _field(row, "language")
        problem = _problem(name, language, _field(row, "english_id"), words, seen)
        seen.add((language, name))
        if problem:
            problems.append(f"Row {number} ({name or 'no message'}): {problem}.")
        elif name.startswith(PAGE_ROW):
            page.append(name)
        else:
            corrections.append((FIXED[name], language, words))
    return Checked(tuple(corrections), tuple(page), tuple(problems))


def _problem(name: str, language: str, made_from: str, words: str, seen: set[tuple[str, str]]) -> str:
    if language not in NAMES:
        return f"{language or 'an empty language'} is not a language the bot translates into"
    if (language, name) in seen:
        return "this message is in the sheet twice"
    if name.startswith(PAGE_ROW):
        return ""  # the page's own words: listed for its code, not saved
    english = FIXED.get(name)
    if english is None:
        return f"no fixed message is called {name}" if name else "it names no message"
    if made_from != english_id(english):
        return "its English has changed since this sheet was made: make a new sheet and correct it there"
    if "??" in words:  # what Excel leaves of her letters when a sheet is saved as plain CSV
        return "it has question marks where its letters were: save the sheet as CSV UTF-8, and write it again"
    if len(words) > MAX_SPEAK_CHARACTERS:
        return f"it is too long to be spoken: {MAX_SPEAK_CHARACTERS:,} characters at most"
    if name.startswith(BUTTON) and len(words) > MAX_TITLE:
        return f"a button has room for {MAX_TITLE} characters, and this has {len(words)}"
    added = added_commands(english, words)
    if added:
        return f"it names a command the English does not: {', '.join(added)}"
    if not keeps_fixed(english, words):
        return f"keep these exactly as the English has them: {', '.join(_kept_as_is(english))}"
    if script_language(words) != SCRIPT_OF.get(language, language):
        return f"it is not in {NAMES[language]} letters"
    return ""


def _sheet(language: str, out: Path | None, fill: bool, database: Database, env: Mapping[str, str] | None,
           http: httpx.Client | None, now: Clock) -> int:
    store = SqlitePhrases(database, clock=now)
    if fill and not _fill(store, database, language, env, http, now):
        return 1
    rows = sheet_rows(store, language)
    out = out or Path(f"phrases-{language}.csv")
    try:
        with out.open("w", encoding="utf-8-sig", newline="") as file:  # the byte-order mark tells Excel it is UTF-8
            writer = csv.DictWriter(file, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
    except OSError as error:
        return _fail(f"{out} could not be written ({type(error).__name__}). If it is open in Excel, close it and "
                     "run this again.")
    print(_written(out, rows, language, fill))
    return 0


def _fill(store: SqlitePhrases, database: Database, language: str, env: Mapping[str, str] | None,
          http: httpx.Client | None, now: Clock) -> bool:
    """Have Sarvam translate the fixed messages not kept yet, as the bot would, within the day's cap. False if it
    could not start."""
    try:
        settings = Settings.from_env(env)
    except ConfigError as error:
        _fail(f"{error}. {NOT_STARTED}")
        return False
    except OSError as error:
        _fail(f"The .env file could not be read ({type(error).__name__}). {NOT_STARTED}")
        return False
    missing = {name: english for name, english in FIXED.items() if store.translation(english, language) is None}
    if not missing:
        print(f"Every fixed message is kept in {NAMES[language]} already: nothing to translate.")
        return True
    print(f"Sarvam translates the {len(missing)} messages not kept yet ({sum(map(len, missing.values())):,} "
          f"characters), for about {_rupees(_paise(missing.values()))}, within the day's cap.")
    guard = SpendGuard(SqliteSpend(database, clock=now), settings.sarvam_daily_rupees, clock=now)
    config = settings.sarvam()
    sarvam = SarvamClient(config, http=http)
    voice = GuardedVoice(sarvam, guard)
    kept, tried = KeptPhrases(voice, voice, store, voice=config.voice_id), []
    try:
        for name, english in missing.items():
            try:
                kept.translate(english, ENGLISH, language)  # kept only if it changed no number or /command
            except ServiceError as error:
                print(_stopped(name, error))
                break
            tried.append(name)
    finally:
        sarvam.close()
    print(f"Sarvam translated {len(tried)} of them. Sarvam spend today: {_rupees(guard.spent_today())} of "
          f"Rs {settings.sarvam_daily_rupees}.")
    lost = [name for name in tried if store.translation(missing[name], language) is None]
    if lost:
        its = "its translation" if len(lost) == 1 else "their translations"
        print(f"{len(lost)} could not be kept, as {its} changed a number or a /command: {', '.join(lost)}. The bot "
              "sends these in English, so write them in the corrected column.")
    return True


def _stopped(name: str, error: ServiceError) -> str:
    if "spend cap" in str(error):
        return ("Stopped: the day's Sarvam spend cap is reached, so the rest stay blank in the sheet. The cap starts "
                "again at midnight, India time.")
    return (f"Stopped at {name}: Sarvam did not translate it ({type(error).__name__}: {error}). The rest stay blank "
            "in the sheet.")


def _written(out: Path, rows: Sequence[Mapping[str, str]], language: str, filled: bool) -> str:
    counted = Counter(row["from"] for row in rows)
    page = f", then {counted[PAGE]} of the page's own words to read with them" if counted[PAGE] else ""
    lines = [f"Wrote {out}: {len(FIXED)} messages in {NAMES[language]}, {counted[TEAM]} corrected by the team, "
             f"{counted[SARVAM]} translated by Sarvam and {counted['']} not translated yet{page}."]
    if counted[""] and not filled:
        blank = [FIXED[row["message"]] for row in rows if row["from"] == ""]
        lines.append(f"To see those as the bot would send them, run this again with --fill: Sarvam translates them "
                     f"for about {_rupees(_paise(blank))}, within the day's cap.")
    lines.append("Next: write each fix in its corrected column and leave the rest blank. Save the sheet as CSV UTF-8, "
                 f"then run: python -m angatlo.cli.phrases apply {out}")
    return "\n".join(lines)


def _apply(path: Path, database: Database, now: Clock) -> int:
    try:
        checked = check(_read(path))
    except SheetError as error:
        return _fail(str(error))
    if checked.problems:
        for problem in checked.problems:
            print(problem, file=sys.stderr)
        rows = "that row" if len(checked.problems) == 1 else "those rows"
        return _fail(f"Nothing was saved. Fix {rows} in the sheet, save it as CSV UTF-8, and run apply again.")
    if checked.corrections:
        try:
            SqlitePhrases(database, clock=now).correct(checked.corrections)
        except ServiceError as error:
            return _fail(f"The corrections could not be saved ({error}). Nothing was saved; run apply again.")
        count = len(checked.corrections)
        languages = _and([NAMES[language] for language in dict.fromkeys(row[1] for row in checked.corrections)])
        print(f"Saved {count} correction{'' if count == 1 else 's'}, in {languages}. The bot sends them from its next "
              "message on and makes each voice note once; no restart is needed.")
    if checked.page:
        print(f"Not saved, as they are the page's own words, in its code: {', '.join(checked.page)}. Send these rows "
              f"to whoever updates {WORDS_FILE}.")
    if not checked.corrections and not checked.page:
        print("Nothing to save: the corrected column is empty.")
    return 0


def _read(path: Path) -> list[dict[str, str | None]]:
    try:
        with path.open(encoding="utf-8-sig", newline="") as file:
            text = file.read()
        reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=_delimiter(text))
        missing = [column for column in NEEDED if column not in (reader.fieldnames or ())]
        if missing:
            raise SheetError(f"{path} is not a sheet made by `phrases sheet`: it has no {missing[0]} column.")
        return list(reader)
    except UnicodeDecodeError:
        raise SheetError(f"{path} is not saved as CSV UTF-8. Open it, and save it again as "
                         "'CSV UTF-8 (Comma delimited)'.") from None
    except csv.Error as error:
        raise SheetError(f"{path} could not be read as a CSV file ({error}).") from None
    except OSError as error:
        raise SheetError(f"{path} could not be read ({type(error).__name__}).") from None


def _delimiter(text: str) -> str:
    """"," as `sheet` writes it, or ";" as Excel saves "CSV" where a comma is the decimal mark (code review, 4 Dec),
    told apart by the header, as the graders' sheets are (evaluation.py)."""
    header = text.partition("\n")[0]
    return ";" if header.count(";") > header.count(",") else ","


def _forget(language: str, corrections: bool, database: Database) -> int:
    forgotten = SqlitePhrases(database).forget(language, corrections=corrections)
    also = f", and {forgotten.corrections} of the team's corrections" if corrections else ""
    notes = f"{forgotten.voices} voice note{'' if forgotten.voices == 1 else 's'}"
    print(f"Forgot {forgotten.translations} of Sarvam's translations into {NAMES[language]} and {notes}{also}. "
          "Each is made again the next time the bot sends it.")
    if not corrections:
        print("The team's corrections stay. To forget them too, run this again with --corrections.")
    return 0


def _row(language: str, name: str, english: str, sent: str, source: str, said: str, made_from: str) -> dict[str, str]:
    return {"language": language, "message": name, "english": _cell(english), "sent_now": _cell(sent), "from": source,
            "rules": said, "corrected": "", "english_id": made_from}


def _cell(text: str) -> str:
    """Text a spreadsheet shows as it is: one that starts like a formula gets an apostrophe first, so it never
    runs (a kept translation came from Sarvam)."""
    return f"'{text}" if text.startswith(FORMULA_STARTS) else text


def _kept_as_is(english: str) -> list[str]:
    return list(dict.fromkeys(DIGIT_RUN.findall(english) + COMMAND.findall(english)))


def _field(row: Mapping[str, str | None], column: str) -> str:
    return (row.get(column) or "").strip()


def _paise(texts: Iterable[str]) -> int:
    """At most what the spend guard charges to translate them (runtime/spend.py)."""
    return sum(math.ceil(len(text) * TRANSLATE_PAISE_PER_1000_CHARACTERS / 1000) for text in texts)


def _rupees(paise: int) -> str:
    return f"Rs {Decimal(paise) / 100:.2f}"


def _and(items: Sequence[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m angatlo.cli.phrases",
                                     description="The team's review of the bot's fixed messages in a language.")
    commands = parser.add_subparsers(dest="command", required=True)
    sheet = commands.add_parser("sheet", help="write a sheet of every fixed message in a language, to correct")
    sheet.add_argument("language", choices=LANGUAGES, help="Sarvam's code for it, such as kn-IN")
    sheet.add_argument("--fill", action="store_true",
                       help="first have Sarvam translate the messages not kept yet, within the day's cap")
    sheet.add_argument("--out", type=Path, help="the sheet to write (default: phrases-LANGUAGE.csv here)")
    apply = commands.add_parser("apply", help="save a sheet's corrections, all together or none")
    apply.add_argument("file", type=Path, help="the corrected sheet, saved as CSV UTF-8")
    forget = commands.add_parser("forget", help="drop Sarvam's kept translations into a language")
    forget.add_argument("language", choices=LANGUAGES, help="Sarvam's code for it, such as kn-IN")
    forget.add_argument("--corrections", action="store_true", help="forget the team's corrections too")
    for command in (sheet, apply, forget):
        command.add_argument("--db", type=Path, help="the bot's database (default: the one the bot uses)")
    return parser


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]  # a path or Sarvam's error may need it
    sys.exit(main())

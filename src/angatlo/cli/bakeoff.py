"""The label reader bake-off (2 Dec): read graded labels with each reader and score them.

    python -m angatlo.cli.bakeoff template FOLDER
    python -m angatlo.cli.bakeoff run FOLDER [--readers sarvam gemini] [--fresh]

FOLDER holds one subfolder of photos per label (its front, back and sides), named as you like.
`template` writes labels.csv and grades.csv into FOLDER for the graders (see TEAM-SETUP.md).
`run` reads every label with each reader that has a key in .env (SARVAM_API_KEY,
GEMINI_TEST_API_KEY), checks each reading with the rules, compares the result with the grades,
prints the report and writes it to FOLDER/bakeoff-report.md. Gemini runs only when named
(--readers gemini, or --readers sarvam gemini): its free tier may use what it is sent, so it must
never pick up a folder of makers' photos just because its key is set.

Readings are saved to readings-<reader>.json after every label, so a crash or Ctrl-C loses nothing
that was paid for. A later run sends only the labels whose photos changed, or that failed, so fixing
a grade and running again costs nothing. `--fresh` sets the saved readings aside (as .bak) and reads
everything again, and so does any change to the readers' shared instructions or to a reader's own
settings, such as GEMINI_MODEL. Sarvam's reply is saved too, with its confidences, and each run
makes the reading from it again: a new confidence rule is scored without a new read.

The winner wrongly passes the fewest items, then raises the fewest false alarms. A reader that did
not read every label cannot win: failing is not reading. Everything stays in FOLDER, on this
computer. Gemini's free tier may use what it is sent: use test labels only, never a maker's photos.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any

from angatlo.adapters.label_reader import MAX_PHOTOS, ReadingError, contract_version, reading_from_reply
from angatlo.adapters.label_reader_gemini import GeminiLabelReader
from angatlo.adapters.label_reader_gemini import request_setup as gemini_setup
from angatlo.adapters.label_reader_sarvam import SarvamLabelReader, reading_from_sarvam
from angatlo.adapters.label_reader_sarvam import request_setup as sarvam_setup
from angatlo.cli.reader_keys import ReaderKeys
from angatlo.evaluation import (
    GradeSheet,
    LabelSheet,
    Score,
    compare,
    grade_sheet_template,
    label_sheet_template,
    read_grade_sheet,
    read_label_sheet,
)
from angatlo.models import Finding, LabelReading, Product
from angatlo.rules.items import ITEM_KEYS, ITEMS_BY_KEY
from angatlo.rules.label_rules import check_label
from angatlo.runtime.ports import LabelReader, Media, ServiceError
from angatlo.settings import ConfigError

PHOTO_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
UNSENT_IMAGE_TYPES = frozenset({".heic", ".heif", ".tif", ".tiff", ".bmp", ".gif"})  # photos no reader takes
MAX_PHOTO_BYTES = 16 * 1024 * 1024  # the most WhatsApp lets her send
OPT_IN = frozenset({"gemini"})  # readers that run only when named: Gemini's free tier may keep what it is sent
UNSAFE_START = ("=", "+", "-", "@")  # a spreadsheet runs a cell starting with one of these as a formula
LABELS_FILE, GRADES_FILE, REPORT_FILE = "labels.csv", "grades.csv", "bakeoff-report.md"
CONTRACT = contract_version()
GEMINI_WARNING = ("Gemini runs on its free tier, where Google may use what it is sent to improve its products: "
                  "test labels only, never a maker's photos.")
ONEDRIVE_WARNING = ("This folder is inside OneDrive, so its photos and readings are copied to the cloud: "
                    "keep makers' photos out of it.")

ReaderFactory = Callable[[], LabelReader]
FromReply = Callable[[Mapping[str, Any]], LabelReading]

# Readers whose reply is saved with each reading, and how a saved reply becomes a reading under
# today's rule. Such a reader is asked for its reply (read_reply); any other saves its reading only.
FROM_REPLY: Mapping[str, FromReply] = MappingProxyType({"sarvam": reading_from_sarvam})


@dataclass(frozen=True)
class Pack:
    """One label's photos as they would be sent, the files left out and why, or why it cannot be read."""

    photos: tuple[Media, ...] = ()
    left_out: tuple[str, ...] = ()
    problem: str = ""


@dataclass(frozen=True)
class Outcome:
    reader: str
    findings: Mapping[str, tuple[Finding, ...]]
    failures: Mapping[str, str]
    left_out: Mapping[str, tuple[str, ...]]
    score: Score
    photos_sent: int  # in this run; labels read before were not sent again
    seconds: float


def main(argv: Sequence[str] | None = None, factories: Mapping[str, ReaderFactory] | None = None,
         env: Mapping[str, str] | None = None, setups: Mapping[str, str] | None = None) -> int:
    args = _parser().parse_args(argv)
    folder: Path = args.folder
    if not folder.is_dir():
        return _fail(f"{folder} is not a folder")
    if args.command == "template":
        return _template(folder)
    try:
        if factories is None:
            keys = ReaderKeys.from_env(env)
            factories, setups = _factories(keys), _setups(keys)
    except ConfigError as error:
        return _fail(str(error))
    except OSError as error:
        return _fail(f"the .env file could not be read ({type(error).__name__})")
    available = dict(factories)
    chosen = args.readers or [name for name in available if name not in OPT_IN]
    if not chosen and available:
        named = " ".join(sorted(available))
        return _fail(f"{named} runs only when you name it, because its free tier may use what it is sent: run "
                     f"again with --readers {named}, on test labels only")
    if not chosen:
        return _fail("no reader has a key: set SARVAM_API_KEY or GEMINI_TEST_API_KEY in .env")
    unknown = [name for name in chosen if name not in available]
    if unknown:
        return _fail(f"no key or no such reader: {', '.join(unknown)}")
    return _run(folder, {name: available[name] for name in chosen}, fresh=args.fresh, setups=setups or {})


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m angatlo.cli.bakeoff", description="The label reader bake-off.")
    commands = parser.add_subparsers(dest="command", required=True)
    template = commands.add_parser("template", help="write labels.csv and grades.csv for the graders")
    template.add_argument("folder", type=Path)
    run = commands.add_parser("run", help="read every label with each reader and score them")
    run.add_argument("folder", type=Path)
    run.add_argument("--readers", nargs="+", choices=("sarvam", "gemini"),
                     help="default: every reader with a key, except Gemini, which runs only when named")
    run.add_argument("--fresh", action="store_true", help="set the saved readings aside and read every label again")
    return parser


def _factories(keys: ReaderKeys) -> dict[str, ReaderFactory]:
    found: dict[str, ReaderFactory] = {}
    sarvam, gemini = keys.sarvam(), keys.gemini()
    if sarvam is not None:
        found["sarvam"] = lambda: SarvamLabelReader(sarvam)
    if gemini is not None:
        found["gemini"] = lambda: GeminiLabelReader(gemini)
    return found


def _setups(keys: ReaderKeys) -> dict[str, str]:
    """Each reader's settings without its key, saved with its readings so a change reads them again."""
    found: dict[str, str] = {}
    sarvam, gemini = keys.sarvam(), keys.gemini()
    if sarvam is not None:
        found["sarvam"] = sarvam_setup(sarvam)
    if gemini is not None:
        found["gemini"] = gemini_setup(gemini)
    return found


def _template(folder: Path) -> int:
    labels, refused = label_folders(folder)
    for name in refused:
        print(f"the folder {name} was left out: {_REFUSED_WHY}")
    if not labels:
        return _fail(f"{folder} has no label subfolders; put each label's photos in a folder of its own")
    for name, text in ((LABELS_FILE, label_sheet_template(labels)), (GRADES_FILE, grade_sheet_template(labels))):
        target = folder / name
        if target.exists():
            print(f"{name} is already there; it was left as it is")
            continue
        target.write_text(text, encoding="utf-8")
        print(f"wrote {name}")
    print(f"{len(labels)} labels. Fill in labels.csv (category, single_ingredient), then grades.csv: each grader "
          "marks every item fine, missing or unclear from the photos alone, before seeing any AI result.")
    return 0


def _run(folder: Path, factories: Mapping[str, ReaderFactory], fresh: bool, setups: Mapping[str, str]) -> int:
    try:
        products = read_label_sheet(sheet_text(folder / LABELS_FILE))
        graded = read_grade_sheet(sheet_text(folder / GRADES_FILE))
    except OSError:
        return _fail(f"{LABELS_FILE} and {GRADES_FILE} are needed in {folder}; run the template command first")
    except csv.Error as error:
        return _fail(f"a sheet in {folder} is not plain CSV ({error}); save it again as CSV")
    folders, refused = label_folders(folder)
    labels = [label for label in folders if label in products.products]
    _warn(folder, factories)
    outcomes = [read_all(name, factory, folder, labels, products.products, graded, fresh, setups.get(name, ""))
                for name, factory in factories.items()]
    report = _report(outcomes, labels, graded, mismatches(folders, refused, products, graded))
    (folder / REPORT_FILE).write_text(report, encoding="utf-8")
    print(report)
    return 0


def _warn(folder: Path, factories: Mapping[str, ReaderFactory]) -> None:
    if "gemini" in factories:
        print(GEMINI_WARNING)
    if "onedrive" in str(folder.resolve()).lower():
        print(ONEDRIVE_WARNING)


def read_all(name: str, factory: ReaderFactory, folder: Path, labels: Sequence[str],
              products: Mapping[str, Product], graded: GradeSheet, fresh: bool, setup: str) -> Outcome:
    path = folder / f"readings-{name}.json"
    from_reply = FROM_REPLY.get(name)
    saved = _saved(path, fresh, setup, from_reply)
    started = time.perf_counter()
    readings: dict[str, LabelReading] = {}
    failures: dict[str, str] = {}
    left_out: dict[str, tuple[str, ...]] = {}
    sent = 0
    reader: LabelReader | None = None
    try:
        for label in labels:
            pack = _pack(folder / label)
            if pack.left_out:
                left_out[label] = pack.left_out
            if pack.problem:
                failures[label] = pack.problem
                continue
            fingerprint = _fingerprint(pack.photos)
            if label in saved and saved[label]["photos"] == fingerprint:
                readings[label] = saved[label]["reading"]
                continue
            reader = reader or factory()
            try:
                readings[label], reply = _read(reader, pack.photos, from_reply)
            except (ServiceError, OSError) as error:  # the message carries a status and code, never label text
                failures[label] = f"{type(error).__name__}: {error}"
                continue
            sent += len(pack.photos)
            saved[label] = {"photos": fingerprint, "read_at": _now(), "reading": readings[label], "reply": reply}
            _write(path, name, setup, saved)  # after every label, so a crash or Ctrl-C loses nothing paid for
    finally:
        _close(reader)
    findings = {label: check_label(reading, products[label]) for label, reading in readings.items()}
    return Outcome(name, findings, failures, left_out, compare(findings, graded.grades), sent,
                   time.perf_counter() - started)


def _read(reader: LabelReader, photos: Sequence[Media],
          from_reply: FromReply | None) -> tuple[LabelReading, Mapping[str, Any] | None]:
    """The reading, and the reply it was made from when the reader gives one and its rule is known here."""
    read_reply = getattr(reader, "read_reply", None)
    if from_reply is None or not callable(read_reply):
        return reader.read(photos), None
    reply = read_reply(photos)
    return from_reply(reply), reply


def _pack(label_folder: Path) -> Pack:
    """Her photos in name order, as she would send them. The count is checked before any is read."""
    try:
        usable: list[Path] = []
        left_out: list[str] = []
        for path in sorted(label_folder.iterdir()):
            suffix, name = path.suffix.lower(), _printable(path.name)
            if path.is_symlink():
                left_out.append(f"{name}: a link, not a photo")
            elif not path.is_file() or (suffix not in PHOTO_TYPES and suffix not in UNSENT_IMAGE_TYPES):
                continue  # notes, Thumbs.db and the like
            elif suffix in UNSENT_IMAGE_TYPES:
                left_out.append(f"{name}: {suffix[1:].upper()} photos are not read; save it as JPEG")
            elif path.stat().st_size > MAX_PHOTO_BYTES:
                left_out.append(f"{name}: over 16 MB, more than WhatsApp would send")
            else:
                usable.append(path)
        if not usable:
            return Pack((), tuple(left_out), "no JPEG, PNG or WebP photo in its folder")
        if len(usable) > MAX_PHOTOS:
            return Pack((), tuple(left_out), f"{len(usable)} photos; a label takes at most {MAX_PHOTOS}")
        photos = tuple(Media(f"{label_folder.name}/{path.name}", PHOTO_TYPES[path.suffix.lower()], path.read_bytes())
                       for path in usable)
    except OSError as error:  # a locked file, or a OneDrive file not yet downloaded
        return Pack(problem=f"its photos could not be read ({type(error).__name__})")
    return Pack(photos, tuple(left_out))


def _fingerprint(photos: Sequence[Media]) -> str:
    digest = hashlib.sha256()
    for photo in photos:
        digest.update(photo.media_id.encode())
        digest.update(hashlib.sha256(photo.data).digest())
    return digest.hexdigest()


def _saved(path: Path, fresh: bool, setup: str, from_reply: FromReply | None = None) -> dict[str, dict[str, Any]]:
    """The readings saved by earlier runs, by label; set aside when asked, unreadable or out of date."""
    if not path.exists():
        return {}
    if fresh:
        return _set_aside(path, "as asked")
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        if record.get("contract") != CONTRACT:
            return _set_aside(path, "the readers' instructions have changed since")
        if record.get("setup", "") != setup:
            return _set_aside(path, "the reader's settings have changed since")
        return {label: _kept(label, entry, from_reply) for label, entry in record["labels"].items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        return _set_aside(path, f"it could not be read ({type(error).__name__})")


def _kept(label: str, entry: Mapping[str, Any], from_reply: FromReply | None) -> dict[str, Any]:
    """One saved label. With its reply saved, the reading is made from the reply again, under today's rule.
    A reply that cannot be read again leaves the reading saved with it, so a paid label is not read again."""
    reply = entry.get("reply")
    reading = None
    if reply is not None and from_reply is not None:
        try:
            reading = from_reply(reply)
        except ReadingError:
            print(f"{_printable(label)}: its saved reply could not be read again, so its saved reading is used")
    if reading is None:
        reading = reading_from_reply(entry["reading"])
    return {"photos": str(entry["photos"]), "read_at": str(entry.get("read_at", "")), "reading": reading,
            "reply": reply}


def _set_aside(path: Path, why: str) -> dict[str, dict[str, Any]]:
    backup = path.with_name(path.name + ".bak")
    path.replace(backup)
    print(f"{path.name} was set aside as {backup.name}: {why}. Its labels are read again.")
    return {}


def _write(path: Path, reader: str, setup: str, saved: Mapping[str, Mapping[str, Any]]) -> None:
    """Replace the file in one step, so a crash mid-write never leaves half a file."""
    record = {"reader": reader, "contract": CONTRACT, "setup": setup,
              "labels": {label: _as_saved(entry) for label, entry in saved.items()}}
    partial = path.with_name(path.name + ".partial")
    partial.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    partial.replace(path)


def _as_saved(entry: Mapping[str, Any]) -> dict[str, Any]:
    """One label as it is written: its reading, and the reply it was made from when there is one."""
    saved = {"photos": entry["photos"], "read_at": entry["read_at"], "reading": asdict(entry["reading"])}
    return saved | ({"reply": entry["reply"]} if entry.get("reply") is not None else {})


def _report(outcomes: Sequence[Outcome], labels: Sequence[str], graded: GradeSheet, notes: Sequence[str]) -> str:
    gaps = sum(1 for (label, _), grade in graded.grades.items() if label in labels and grade != "fine")
    scored = sum(1 for label, _ in graded.grades if label in labels)
    lines = ["# Label reader bake-off", "",
             f"{len(labels)} labels; {scored} graded items, {gaps} of them marked missing or unclear by the graders. "
             f"Readers' instructions: version {CONTRACT}.", "",
             "| Reader | Labels read | Failed | False passes | False alarms | Agreement | Photos sent | Time |",
             "|---|---|---|---|---|---|---|---|"]
    lines += [_row(outcome, len(labels)) for outcome in outcomes]
    lines += ["", _verdict(outcomes, len(labels)), ""]
    for outcome in outcomes:
        lines += _details(outcome)
    lines += _left_out(outcomes)
    lines += _not_scored(graded, notes)
    return "\n".join(lines) + "\n"


def _row(outcome: Outcome, label_count: int) -> str:
    score = outcome.score
    rate = f" ({score.false_pass_rate:.0%})" if score.false_pass_rate is not None else ""
    agreement = f"{score.agreement:.0%}" if score.agreement is not None else "-"
    return (f"| {outcome.reader} | {len(outcome.findings)} of {label_count} | {len(outcome.failures)} "
            f"| {len(score.false_passes)} of {score.human_gaps}{rate} "
            f"| {len(score.false_alarms)} of {score.human_fine} "
            f"| {agreement} | {outcome.photos_sent} | {outcome.seconds:.0f} s |")


def _verdict(outcomes: Sequence[Outcome], label_count: int) -> str:
    if len(outcomes) == 1:
        return f"Only {outcomes[0].reader} ran, so there is nothing to compare it with."
    qualified = [o for o in outcomes if not o.failures and len(o.findings) == label_count]
    if not qualified:
        return "No winner: no reader read every label."
    rank = {o.reader: (len(o.score.false_passes), len(o.score.false_alarms)) for o in qualified}
    best = min(rank.values())
    leaders = [reader for reader, place in rank.items() if place == best]
    if len(leaders) > 1:
        return f"No winner: {' and '.join(leaders)} tie on false passes and false alarms."
    return f"**Winner: {leaders[0]}**, with the fewest false passes among the readers that read every label."


def _details(outcome: Outcome) -> list[str]:
    lines = [f"## {outcome.reader}", ""]
    values = {(label, f.key): f.value for label, findings in outcome.findings.items() for f in findings}
    for comparison in outcome.score.false_passes:
        seen = values.get((comparison.label, comparison.item), "")
        lines.append(f"- False pass: {comparison.label}, {ITEMS_BY_KEY[comparison.item].label}. "
                     f"Read: {seen!r}. Graders: {comparison.human}.")
    lines += [f"- Failed: {label}: {reason}" for label, reason in outcome.failures.items()]
    if len(lines) == 2:
        lines.append("- No false passes and no failures.")
    return [*lines, ""]


def _left_out(outcomes: Sequence[Outcome]) -> list[str]:
    files = outcomes[0].left_out if outcomes else {}  # the same files for every reader
    if not files:
        return []
    lines = ["## Files left out", ""]
    lines += [f"- {label}: {note}" for label, notes in files.items() for note in notes]
    return [*lines, ""]


def _not_scored(graded: GradeSheet, notes: Sequence[str]) -> list[str]:
    lines = ["## Not scored", ""]
    lines += [f"- The graders disagree, with no agreed grade: {label} {item}" for label, item in graded.unsettled]
    lines += [f"- Not graded: {label} {item}" for label, item in graded.ungraded]
    lines += [f"- {note}" for note in notes]
    if len(lines) == 2:
        lines.append("- Nothing: every item was graded and settled.")
    return lines


def mismatches(folders: Sequence[str], refused: Sequence[str], products: LabelSheet, graded: GradeSheet) -> list[str]:
    """Everything that keeps a label or a row out of the score, so nothing vanishes silently."""
    in_sheet = set(products.products)
    graded_keys = {*graded.grades, *graded.unsettled, *graded.ungraded}
    graded_labels = {label for label, _ in graded_keys}
    expected = {(label, item) for label in folders if label in in_sheet for item in ITEM_KEYS}
    lines = [f"Not graded: {label} {item} (its row is missing from {GRADES_FILE})"
             for label, item in sorted(expected - graded_keys)]
    lines += [f"The folder {name} was left out: {_REFUSED_WHY}" for name in refused]
    lines += [f"{label} has photos but no usable row in {LABELS_FILE}" for label in folders if label not in in_sheet]
    lines += [f"{label} is in {LABELS_FILE} but has no photo folder" for label in sorted(in_sheet - set(folders))]
    lines += [f"{label} is graded in {GRADES_FILE} but has no photo folder"
              for label in sorted(graded_labels - set(folders))]
    lines += [f"{LABELS_FILE} {problem}" for problem in products.problems]
    lines += [f"{GRADES_FILE} {problem}" for problem in graded.problems]
    return lines


_REFUSED_WHY = ("a link, or a name that starts with =, +, - or @ or holds control characters, "
                "which a spreadsheet could run as a formula")


def label_folders(folder: Path) -> tuple[list[str], list[str]]:
    """The label subfolders in name order, and the ones refused (links, and unsafe names)."""
    labels: list[str] = []
    refused: list[str] = []
    for path in sorted(folder.iterdir()):
        if path.name.startswith(".") or not path.is_dir():
            continue
        if path.is_symlink() or path.name.startswith(UNSAFE_START) or not path.name.isprintable():
            refused.append(_printable(path.name))
        else:
            labels.append(path.name)
    return labels, refused


def sheet_text(path: Path) -> str:
    """A sheet as text: UTF-8 as the template wrote it, or the cp1252 that Excel may save instead."""
    data = path.read_bytes()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _printable(name: str) -> str:
    return "".join(char if char.isprintable() else "?" for char in name)


def _close(reader: LabelReader | None) -> None:
    close = getattr(reader, "close", None)
    if callable(close):
        close()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")  # readers' warnings show
    sys.exit(main())

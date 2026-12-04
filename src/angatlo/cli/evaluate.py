"""The accuracy run (9 Dec): the bake-off's reader, its instructions frozen, on held-out labels graded blind.

    python -m angatlo.cli.evaluate FOLDER --frozen VERSION [--out docs/eval-report.md]

FOLDER is laid out as for the bake-off (cli/bakeoff.py, TEAM-SETUP.md): one subfolder of photos per label,
with labels.csv and grades.csv, graded by two teammates from the photos alone before seeing any AI result.
VERSION is the version of the readers' instructions that the bake-off report names. The run stops if the
instructions changed since: the result must be for the prompt the bake-off chose, never one tuned on these
labels. It also stops, before any photo is sent, until every item of every label has one settled grade and
every label folder has its rows in both sheets.

Only Sarvam's reader runs: it won the bake-off, and Gemini's free tier may keep what it is sent. Readings are
saved in FOLDER as in the bake-off, so a crash or Ctrl-C loses nothing paid for, and running it again reads
only the labels whose photos changed. A read costs about Rs 2 a photo (Document AI at Rs 1 a page, and up to
two jobs a read): 15 labels of 3 photos cost about Rs 90.

The report gives the false-pass rate (items Angatlo calls fine that the graders found missing or unclear)
with its 95% range, the false alarms and the agreement, the same for each label item, every false pass, and
each label that could not be read. The team runs it once, by hand; the tests never do.
"""
from __future__ import annotations

import argparse
import csv
import io
import logging
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

from angatlo.adapters.label_reader_sarvam import SarvamLabelReader
from angatlo.adapters.label_reader_sarvam import request_setup as sarvam_setup
from angatlo.agent.india_time import india_clock
from angatlo.cli.bakeoff import (
    CONTRACT,
    GRADES_FILE,
    LABELS_FILE,
    ONEDRIVE_WARNING,
    Outcome,
    ReaderFactory,
    label_folders,
    mismatches,
    read_all,
    sheet_text,
)
from angatlo.cli.reader_keys import ReaderKeys
from angatlo.evaluation import PASSES, GradeSheet, Score, read_grade_sheet, read_label_sheet, wilson_range
from angatlo.rules.items import ITEMS, ITEMS_BY_KEY
from angatlo.settings import ConfigError

READER = "sarvam"
DEFAULT_OUT = Path("docs") / "eval-report.md"
NOTHING_READ = "Nothing was read."

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


def main(argv: Sequence[str] | None = None, factory: ReaderFactory | None = None,
         env: Mapping[str, str] | None = None, setup: str = "", now: Clock = utc_now) -> int:
    """`factory` and `setup` stand in for Sarvam's reader in tests; without them the key comes from .env."""
    args = _parser().parse_args(argv)
    folder: Path = args.folder
    if not folder.is_dir():
        return _fail(f"{folder} is not a folder")
    if args.frozen != CONTRACT:
        return _fail(f"The readers' instructions are at version {CONTRACT}, not {args.frozen}: this run is for the "
                     f"instructions the bake-off chose, frozen. {NOTHING_READ}")
    try:
        products = read_label_sheet(sheet_text(folder / LABELS_FILE))
        graded = read_grade_sheet(sheet_text(folder / GRADES_FILE))
    except OSError:
        return _fail(f"{LABELS_FILE} and {GRADES_FILE} are needed in {folder}: run the bake-off's template command "
                     f"on it first. {NOTHING_READ}")
    except csv.Error as error:
        return _fail(f"A sheet in {folder} is not plain CSV ({error}); save it again as CSV. {NOTHING_READ}")
    folders, refused = label_folders(folder)
    unready = [*_unsettled(graded), *mismatches(folders, refused, products, graded)]
    if unready:
        return _fail("\n".join([*unready, f"Settle every grade and sheet row first. {NOTHING_READ}"]))
    if factory is None:
        try:
            sarvam = ReaderKeys.from_env(env).sarvam()
        except ConfigError as error:
            return _fail(str(error))
        except OSError as error:
            return _fail(f"The .env file could not be read ({type(error).__name__}). {NOTHING_READ}")
        if sarvam is None:
            return _fail(f"SARVAM_API_KEY is needed in .env. {NOTHING_READ}")
        factory, setup = (lambda: SarvamLabelReader(sarvam)), sarvam_setup(sarvam)
    if "onedrive" in str(folder.resolve()).lower():
        print(ONEDRIVE_WARNING)
    labels = [label for label in folders if label in products.products]
    outcome = read_all(READER, factory, folder, labels, products.products, graded, fresh=False, setup=setup)
    report = evaluation_report(outcome, labels, now())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(report, encoding="utf-8")
    print(report)
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m angatlo.cli.evaluate",
                                     description="The accuracy run on the held-out labels.")
    parser.add_argument("folder", type=Path, help="the held-out labels, laid out as for the bake-off")
    parser.add_argument("--frozen", required=True, metavar="VERSION",
                        help="the readers' instructions version that the bake-off report names")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="where the report goes (docs/eval-report.md)")
    return parser


def _unsettled(graded: GradeSheet) -> list[str]:
    return [*(f"The graders disagree, with no agreed grade: {label} {item}" for label, item in graded.unsettled),
            *(f"Not graded: {label} {item}" for label, item in graded.ungraded)]


def evaluation_report(outcome: Outcome, labels: Sequence[str], made_at: datetime) -> str:
    score = outcome.score
    lines = [
        "# How well Angatlo reads labels: the held-out run", "",
        f"Made on {india_clock(made_at, with_year=True)} India time by `python -m angatlo.cli.evaluate`. Sarvam's "
        f"label reader, with the readers' instructions frozen at version {CONTRACT} (the bake-off's), read "
        f"{len(outcome.findings)} of {len(labels)} labels. Two teammates graded every item of every label from the "
        "photos alone, before seeing any AI result, and every grade was settled before the run.", "",
        "| Measure | Items | Rate |", "|---|---|---|",
        _rate_row("False passes", len(score.false_passes), score.human_gaps),
        _rate_row("False alarms", len(score.false_alarms), score.human_fine),
        _agreement_row(score), "",
        "A false pass is an item Angatlo calls fine that the graders found missing or unclear: she would be told a "
        "label item is fine when it is not, so it is the number that matters most. A false alarm is an item Angatlo "
        "flags that the graders called fine: it costs her a question she did not need. With this few items, the "
        "true rate may be anywhere in its 95% range (Wilson's score interval).", "",
        *_by_item(score), *_false_passes(outcome), *_not_read(outcome), *_left_out(outcome),
    ]
    return "\n".join(lines).rstrip("\n") + "\n"


def _rate_row(name: str, hits: int, total: int) -> str:
    span = wilson_range(hits, total)
    if span is None:
        return f"| {name} | 0 of 0 | - |"
    low, high = span
    return f"| {name} | {hits} of {total} | {hits / total:.0%} (95% range {low:.0%} to {high:.0%}) |"


def _agreement_row(score: Score) -> str:
    total = len(score.comparisons)
    agreed = sum((c.machine in PASSES) == (c.human == "fine") for c in score.comparisons)
    return f"| Agreement | {agreed} of {total} | {f'{agreed / total:.0%}' if total else '-'} |"


def _by_item(score: Score) -> list[str]:
    lines = ["## By label item", "", "| Item | Graded | False passes | False alarms |", "|---|---|---|---|"]
    for item in ITEMS:
        compared = [c for c in score.comparisons if c.item == item.key]
        if not compared:
            continue
        gaps = sum(c.human != "fine" for c in compared)
        lines.append(f"| {item.label} | {len(compared)} | {sum(c.false_pass for c in compared)} of {gaps} "
                     f"| {sum(c.false_alarm for c in compared)} of {len(compared) - gaps} |")
    return [*lines, ""]


def _false_passes(outcome: Outcome) -> list[str]:
    seen = {(label, f.key): f.value for label, findings in outcome.findings.items() for f in findings}
    lines = ["## Every false pass", ""]
    lines += [f"- {c.label}: {ITEMS_BY_KEY[c.item].label}. Read: {seen.get((c.label, c.item), '')!r}. "
              f"Graders: {c.human}." for c in outcome.score.false_passes]
    return [*lines, *(["- None."] if len(lines) == 2 else []), ""]


def _not_read(outcome: Outcome) -> list[str]:
    lines = ["## Labels not read", ""]
    lines += [f"- {label}: {reason}" for label, reason in outcome.failures.items()]
    return [*lines, *(["- None: every label was read."] if len(lines) == 2 else []), ""]


def _left_out(outcome: Outcome) -> list[str]:
    if not outcome.left_out:
        return []
    return ["## Files left out", "",
            *(f"- {label}: {note}" for label, notes in outcome.left_out.items() for note in notes), ""]


def _fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


if __name__ == "__main__":
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")  # a label's lines, read into the report, may be in any script
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")  # the reader's warnings show
    sys.exit(main())

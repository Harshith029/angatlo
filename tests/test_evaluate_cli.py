"""The accuracy run (9 Dec): Sarvam's reader with its instructions frozen, on held-out labels graded blind.

Scripted readers stand in for Sarvam, as in the bake-off's tests: nothing here is sent anywhere.
"""
import csv
import io
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from test_bakeoff_cli import SAMBAR, Scripted, never, ready

from angatlo.cli.bakeoff import CONTRACT
from angatlo.cli.evaluate import main
from angatlo.evaluation import wilson_range
from angatlo.runtime.ports import TemporaryError

NOW = datetime(2026, 12, 9, 6, 30, tzinfo=UTC)  # 12:00 in India
BAKEOFF_VERSION = "bc1b6760dff1"  # the version the bake-off report of 1 Dec names; it chose Sarvam's reader


def evaluate(folder, factory, frozen=CONTRACT):
    out = folder / "eval-report.md"
    code = main([str(folder), "--frozen", frozen, "--out", str(out)], factory=factory, now=lambda: NOW)
    return code, out


def regrade(folder, label, item, **marks):
    """Change one row of grades.csv, as a grader would in the sheet."""
    rows = list(csv.DictReader(io.StringIO((folder / "grades.csv").read_text())))
    with (folder / "grades.csv").open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(row | marks if (row["label"], row["item"]) == (label, item) else row for row in rows)


def test_the_readers_instructions_are_still_the_ones_the_bake_off_chose():
    """The 9 Dec run refuses instructions changed since the bake-off. A change before then needs a new bake-off on
    its 5 labels (never the held-out ones), and this version set to the one its new report names."""
    assert CONTRACT == BAKEOFF_VERSION


def test_the_report_gives_the_false_pass_rate_with_its_range_and_names_every_false_pass(tmp_path):
    folder = ready(tmp_path, "label-01", "label-02",
                   flagged={("label-01", "fssai"): "missing", ("label-02", "batch"): "unclear"})
    reader = Scripted({"label-01": SAMBAR, "label-02": replace(SAMBAR, batch="")})
    code, out = evaluate(folder, lambda: reader)
    text = out.read_text(encoding="utf-8")
    low, high = wilson_range(1, 2)
    assert code == 0
    assert f"| False passes | 1 of 2 | 50% (95% range {low:.0%} to {high:.0%}) |" in text
    assert "| False alarms | 0 of 28 | 0% (95% range 0% to " in text
    assert "| Agreement | 29 of 30 | 97% |" in text
    assert "| FSSAI logo and 14-digit number | 2 | 1 of 1 | 0 of 1 |" in text
    assert "- label-01: FSSAI logo and 14-digit number. Read: '20123456789012'. Graders: missing." in text
    assert "9 Dec 2026, 12:00" in text and f"version {CONTRACT}" in text and "2 of 2 labels" in text


def test_a_label_that_could_not_be_read_is_named_and_counted(tmp_path):
    folder = ready(tmp_path, "label-01", "label-02")
    reader = Scripted({"label-01": SAMBAR, "label-02": TemporaryError("Sarvam: timed out")})
    code, out = evaluate(folder, lambda: reader)
    text = out.read_text(encoding="utf-8")
    assert code == 0
    assert "1 of 2 labels" in text and "- label-02: TemporaryError: Sarvam: timed out" in text


def test_instructions_changed_since_the_bake_off_are_not_run(tmp_path, capsys):
    folder = ready(tmp_path, "label-01")
    code, out = evaluate(folder, never, frozen="0123456789ab")
    assert code == 1 and not out.exists()
    error = capsys.readouterr().err
    assert CONTRACT in error and "0123456789ab" in error and "Nothing was read" in error


@pytest.mark.parametrize("marks, why", [
    ({"grader_b": "missing"}, "the graders disagree"),  # and no agreed grade
    ({"grader_a": "", "grader_b": ""}, "not graded"),
])
def test_nothing_is_read_until_every_item_has_one_settled_grade(tmp_path, capsys, marks, why):
    folder = ready(tmp_path, "label-01", "label-02")
    regrade(folder, "label-02", "fssai", **marks)
    code, out = evaluate(folder, never)
    assert code == 1 and not out.exists()
    error = capsys.readouterr().err
    assert "label-02 fssai" in error and why in error.lower() and "Nothing was read" in error


def test_a_label_folder_missing_from_the_sheets_stops_the_run(tmp_path, capsys):
    folder = ready(tmp_path, "label-01")
    (folder / "label-02").mkdir()
    (folder / "label-02" / "1-front.jpg").write_bytes(b"\xff\xd8front")
    code, out = evaluate(folder, never)
    assert code == 1 and not out.exists()
    assert "label-02 has photos but no usable row in labels.csv" in capsys.readouterr().err


def test_without_a_sarvam_key_it_says_which_one_is_needed(tmp_path, capsys):
    folder = ready(tmp_path, "label-01")
    out = folder / "eval-report.md"
    assert main([str(folder), "--frozen", CONTRACT, "--out", str(out)], env={}) == 1
    assert "SARVAM_API_KEY" in capsys.readouterr().err and not out.exists()


def test_a_folder_that_is_not_there_is_named(tmp_path, capsys):
    assert main([str(tmp_path / "nowhere"), "--frozen", CONTRACT], factory=never) == 1
    assert "is not a folder" in capsys.readouterr().err

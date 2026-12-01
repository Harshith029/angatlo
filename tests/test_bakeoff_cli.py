"""The bake-off command, with scripted readers standing in for Sarvam and Gemini."""
import csv
import io
import json
from dataclasses import replace
from pathlib import Path

import pytest
from test_label_reader import SAMBAR_REPLY

from angatlo.adapters.label_reader import reading_from_reply
from angatlo.adapters.label_reader_sarvam import reading_from_sarvam
from angatlo.cli import bakeoff
from angatlo.cli.bakeoff import Outcome, main
from angatlo.cli.reader_keys import ReaderKeys
from angatlo.evaluation import Score
from angatlo.runtime.ports import TemporaryError
from angatlo.settings import ConfigError

SAMBAR = reading_from_reply(SAMBAR_REPLY)  # a complete label: every rule passes for a spice mix
SHAKY_FSSAI = {"result": SAMBAR_REPLY, "annotations": {"fssai_number": {"confidence": 0.31, "sources": []}}}


class Scripted:
    """A reader that answers by label, from the photo ids the command builds (label/photo)."""

    def __init__(self, answers: dict) -> None:
        self.answers = answers
        self.seen: list[list[str]] = []

    def read(self, photos):
        self.seen.append([photo.media_id for photo in photos])
        answer = self.answers[photos[0].media_id.split("/")[0]]
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def labels_read(self) -> list[str]:
        return [ids[0].split("/")[0] for ids in self.seen]


class Replying(Scripted):
    """A reader like Sarvam's, which also gives its reply as sent: the bake-off keeps the reply."""

    def read(self, photos):
        raise AssertionError("a reader that gives its reply should be asked for the reply")

    def read_reply(self, photos):
        return super().read(photos)


def never():
    raise AssertionError("no new reading was needed, so no reader should have been built")


def folder_with_labels(folder: Path, *labels: str, photos: int = 2) -> Path:
    for label in labels:
        (folder / label).mkdir()
        for number in range(1, photos + 1):
            (folder / label / f"{number}-side.jpg").write_bytes(b"\xff\xd8side-%d" % number)
        (folder / label / "notes.txt").write_text("not a photo")
    return folder


def grade(folder: Path, flagged: dict[tuple[str, str], str]) -> None:
    """Fill in both sheets: every label a spice mix, every item fine unless flagged."""
    labels = list(csv.DictReader(io.StringIO((folder / "labels.csv").read_text())))
    with (folder / "labels.csv").open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(labels[0]))
        writer.writeheader()
        writer.writerows(row | {"category": "spice_mix"} for row in labels)
    rows = list(csv.DictReader(io.StringIO((folder / "grades.csv").read_text())))
    with (folder / "grades.csv").open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        for row in rows:
            mark = flagged.get((row["label"], row["item"]), "fine")
            writer.writerow(row | {"grader_a": mark, "grader_b": mark})


def ready(folder: Path, *labels: str, flagged: dict | None = None, photos: int = 2) -> Path:
    folder_with_labels(folder, *labels, photos=photos)
    main(["template", str(folder)])
    grade(folder, flagged or {})
    return folder


def report(folder: Path) -> str:
    return (folder / "bakeoff-report.md").read_text(encoding="utf-8")


def template_labels(folder: Path) -> list[str]:
    return [row["label"] for row in csv.DictReader(io.StringIO((folder / "labels.csv").read_text()))]


def test_the_template_writes_both_sheets_from_the_label_folders(tmp_path, capsys):
    folder = folder_with_labels(tmp_path, "label-01", "label-02")
    assert main(["template", str(folder)]) == 0
    assert template_labels(folder) == ["label-01", "label-02"]
    assert len(list(csv.DictReader(io.StringIO((folder / "grades.csv").read_text())))) == 30
    (folder / "grades.csv").write_text("graded already")
    assert main(["template", str(folder)]) == 0
    assert (folder / "grades.csv").read_text() == "graded already"  # a filled sheet is never overwritten
    assert "left as it is" in capsys.readouterr().out


def test_a_folder_without_label_subfolders_is_explained(tmp_path, capsys):
    assert main(["template", str(tmp_path)]) == 1
    assert "no label subfolders" in capsys.readouterr().err


def test_the_reader_that_wrongly_passes_fewer_items_wins(tmp_path):
    folder = ready(tmp_path, "label-01", "label-02",
                   flagged={("label-01", "fssai"): "missing", ("label-02", "batch"): "unclear"})
    trusting = Scripted({"label-01": SAMBAR, "label-02": SAMBAR})  # passes both flagged items
    careful = Scripted({"label-01": replace(SAMBAR, fssai_number=""), "label-02": SAMBAR})
    assert main(["run", str(folder)], factories={"trusting": lambda: trusting, "careful": lambda: careful}) == 0
    text = report(folder)
    assert "| trusting | 2 of 2 | 0 | 2 of 2 (100%) | 0 of 28 |" in text
    assert "| careful | 2 of 2 | 0 | 1 of 2 (50%) | 0 of 28 |" in text
    assert "**Winner: careful**" in text
    assert "False pass: label-01, FSSAI logo and 14-digit number. Read: '20123456789012'. Graders: missing." in text
    assert trusting.seen[0] == ["label-01/1-side.jpg", "label-01/2-side.jpg"]  # her photos, in order, no notes


def test_a_reader_that_failed_on_a_label_cannot_win(tmp_path):
    folder = ready(tmp_path, "label-01", "label-02", flagged={("label-01", "fssai"): "missing"})
    failing = Scripted({"label-01": replace(SAMBAR, fssai_number=""), "label-02": TemporaryError("Sarvam: timed out")})
    complete = Scripted({"label-01": SAMBAR, "label-02": SAMBAR})
    main(["run", str(folder)], factories={"failing": lambda: failing, "complete": lambda: complete})
    text = report(folder)
    assert "**Winner: complete**" in text and "- Failed: label-02: TemporaryError: Sarvam: timed out" in text


def test_a_reader_that_did_not_read_every_label_cannot_win():
    partial = Outcome("partial", {"l1": ()}, {}, {}, Score(()), 0, 0.0)
    whole = Outcome("whole", {"l1": (), "l2": ()}, {}, {}, Score(()), 0, 0.0)
    assert "Winner: whole" in bakeoff._verdict([partial, whole], label_count=2)
    assert "no reader read every label" in bakeoff._verdict([partial, partial], label_count=2)


def test_saved_readings_are_scored_again_without_new_calls(tmp_path):
    folder = ready(tmp_path, "label-01", flagged={("label-01", "fssai"): "missing"})
    main(["run", str(folder)], factories={"sarvam": lambda: Scripted({"label-01": SAMBAR})})
    saved = json.loads((folder / "readings-sarvam.json").read_text(encoding="utf-8"))
    assert saved["labels"]["label-01"]["reading"]["fssai_number"] == "20123456789012"
    grade(folder, {})  # the graders fix their sheet: nothing is flagged after all
    main(["run", str(folder)], factories={"sarvam": never})
    assert "| sarvam | 1 of 1 | 0 | 0 of 0 | 0 of 15 | 100% | 0 |" in report(folder)


def test_a_kept_reply_is_scored_again_under_a_new_confidence_rule_without_a_new_read(tmp_path, monkeypatch):
    folder = ready(tmp_path, "label-01")  # every item fine
    main(["run", str(folder)], factories={"sarvam": lambda: Replying({"label-01": SHAKY_FSSAI})})
    saved = json.loads((folder / "readings-sarvam.json").read_text(encoding="utf-8"))
    assert saved["labels"]["label-01"]["reply"] == SHAKY_FSSAI
    assert "| sarvam | 1 of 1 | 0 | 0 of 0 | 1 of 15 |" in report(folder)  # the shaky FSSAI number is a false alarm
    monkeypatch.setattr(bakeoff, "FROM_REPLY", {"sarvam": lambda reply: reading_from_sarvam(reply, min_confidence=0.3)})
    main(["run", str(folder)], factories={"sarvam": never})
    assert "| sarvam | 1 of 1 | 0 | 0 of 0 | 0 of 15 | 100% | 0 |" in report(folder)


def test_kept_replies_survive_a_later_run_that_reads_another_label(tmp_path):
    folder = ready(tmp_path, "label-01", "label-02")
    replies = {"label-01": SHAKY_FSSAI, "label-02": SHAKY_FSSAI}
    main(["run", str(folder)], factories={"sarvam": lambda: Replying(replies)})
    (folder / "label-02" / "2-side.jpg").write_bytes(b"\xff\xd8a clearer retake")
    again = Replying(replies)
    main(["run", str(folder)], factories={"sarvam": lambda: again})
    saved = json.loads((folder / "readings-sarvam.json").read_text(encoding="utf-8"))
    assert again.labels_read() == ["label-02"]
    assert all(entry["reply"] == SHAKY_FSSAI for entry in saved["labels"].values())


def test_a_damaged_saved_reply_falls_back_to_its_saved_reading_without_a_new_read(tmp_path, capsys):
    folder = ready(tmp_path, "label-01")
    main(["run", str(folder)], factories={"sarvam": lambda: Replying({"label-01": SHAKY_FSSAI})})
    path = folder / "readings-sarvam.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    saved["labels"]["label-01"]["reply"] = {"result": "damaged"}
    path.write_text(json.dumps(saved), encoding="utf-8")
    main(["run", str(folder)], factories={"sarvam": never})
    assert "| sarvam | 1 of 1 | 0 | 0 of 0 | 1 of 15 |" in report(folder)
    assert "label-01: its saved reply could not be read again" in capsys.readouterr().out


def test_only_labels_whose_photos_changed_are_read_again(tmp_path):
    folder = ready(tmp_path, "label-01", "label-02")
    main(["run", str(folder)], factories={"sarvam": lambda: Scripted({"label-01": SAMBAR, "label-02": SAMBAR})})
    (folder / "label-02" / "2-side.jpg").write_bytes(b"\xff\xd8a clearer retake")
    again = Scripted({"label-01": SAMBAR, "label-02": SAMBAR})
    main(["run", str(folder)], factories={"sarvam": lambda: again})
    assert again.labels_read() == ["label-02"]


def test_a_crash_midway_keeps_every_reading_already_paid_for(tmp_path):
    folder = ready(tmp_path, "label-01", "label-02")
    crashing = Scripted({"label-01": SAMBAR, "label-02": KeyboardInterrupt()})
    with pytest.raises(KeyboardInterrupt):
        main(["run", str(folder)], factories={"sarvam": lambda: crashing})
    resumed = Scripted({"label-01": SAMBAR, "label-02": SAMBAR})
    main(["run", str(folder)], factories={"sarvam": lambda: resumed})
    assert resumed.labels_read() == ["label-02"]


def test_a_damaged_saved_file_is_set_aside_and_its_labels_read_again(tmp_path, capsys):
    folder = ready(tmp_path, "label-01")
    (folder / "readings-sarvam.json").write_text("{ half a file")
    again = Scripted({"label-01": SAMBAR})
    main(["run", str(folder)], factories={"sarvam": lambda: again})
    assert again.labels_read() == ["label-01"]
    assert (folder / "readings-sarvam.json.bak").read_text() == "{ half a file"
    assert "set aside" in capsys.readouterr().out


def test_fresh_reads_everything_again(tmp_path):
    folder = ready(tmp_path, "label-01")
    main(["run", str(folder)], factories={"sarvam": lambda: Scripted({"label-01": SAMBAR})})
    again = Scripted({"label-01": SAMBAR})
    main(["run", str(folder), "--fresh"], factories={"sarvam": lambda: again})
    assert again.labels_read() == ["label-01"] and (folder / "readings-sarvam.json.bak").exists()


def test_readings_made_under_older_instructions_are_read_again(tmp_path, monkeypatch):
    folder = ready(tmp_path, "label-01")
    main(["run", str(folder)], factories={"sarvam": lambda: Scripted({"label-01": SAMBAR})})
    monkeypatch.setattr(bakeoff, "CONTRACT", "newer-prompt")
    again = Scripted({"label-01": SAMBAR})
    main(["run", str(folder)], factories={"sarvam": lambda: again})
    assert again.labels_read() == ["label-01"]


def test_a_folder_name_that_could_run_as_a_formula_is_left_out(tmp_path, capsys):
    folder = folder_with_labels(tmp_path, "label-01", "=HYPERLINK(1)", "@cmd")
    main(["template", str(folder)])
    assert template_labels(folder) == ["label-01"]
    out = capsys.readouterr().out
    assert "=HYPERLINK(1) was left out" in out and "@cmd was left out" in out


def test_a_linked_folder_is_not_followed(tmp_path):
    folder = tmp_path / "bakeoff"
    folder.mkdir()
    folder_with_labels(folder, "label-01")
    private = tmp_path / "private"
    private.mkdir()
    try:
        (folder / "linked").symlink_to(private, target_is_directory=True)
    except OSError:
        pytest.skip("this machine does not allow symbolic links")
    main(["template", str(folder)])
    assert template_labels(folder) == ["label-01"]


def test_too_many_photos_fail_the_label_before_any_is_read(tmp_path):
    folder = ready(tmp_path, "label-01", photos=9)
    reader = Scripted({"label-01": SAMBAR})
    main(["run", str(folder)], factories={"sarvam": lambda: reader})
    assert reader.seen == [] and "- Failed: label-01: 9 photos; a label takes at most 8" in report(folder)


def test_photos_no_reader_takes_are_listed_not_silently_dropped(tmp_path):
    folder = ready(tmp_path, "label-01")
    (folder / "label-01" / "3-back.HEIC").write_bytes(b"heic")
    main(["run", str(folder)], factories={"sarvam": lambda: Scripted({"label-01": SAMBAR})})
    assert "- label-01: 3-back.HEIC: HEIC photos are not read; save it as JPEG" in report(folder)


def test_photos_that_cannot_be_opened_fail_that_label_only(tmp_path, monkeypatch):
    folder = ready(tmp_path, "label-01", "label-02")
    real_read = Path.read_bytes

    def locked(self):
        if self.parent.name == "label-02":
            raise PermissionError("locked by another program")
        return real_read(self)

    monkeypatch.setattr(Path, "read_bytes", locked)
    main(["run", str(folder)], factories={"sarvam": lambda: Scripted({"label-01": SAMBAR, "label-02": SAMBAR})})
    text = report(folder)
    assert "- Failed: label-02: its photos could not be read (PermissionError)" in text
    assert "| sarvam | 1 of 2 | 1 |" in text


def test_readings_made_with_other_reader_settings_are_read_again(tmp_path):
    folder = ready(tmp_path, "label-01")
    run = ["run", str(folder), "--readers", "gemini"]
    main(run, factories={"gemini": lambda: Scripted({"label-01": SAMBAR})}, setups={"gemini": "gemini-3.6-flash"})
    again = Scripted({"label-01": SAMBAR})
    main(run, factories={"gemini": lambda: again}, setups={"gemini": "gemini-3.7-pro"})
    assert again.labels_read() == ["label-01"]
    main(run, factories={"gemini": never}, setups={"gemini": "gemini-3.7-pro"})


def test_reader_settings_are_saved_without_their_keys():
    keys = ReaderKeys.from_env({"SARVAM_API_KEY": "sk-secret-1", "GEMINI_TEST_API_KEY": "AIza-secret-2",
                                "GEMINI_MODEL": "gemini-3.7-pro"})
    setups = bakeoff._setups(keys)
    assert set(setups) == {"sarvam", "gemini"} and "gemini-3.7-pro" in setups["gemini"]
    assert not any("secret" in setup for setup in setups.values())


def test_grade_rows_deleted_from_the_sheet_are_listed_as_not_graded(tmp_path):
    folder = ready(tmp_path, "label-01")
    rows = [row for row in csv.DictReader(io.StringIO((folder / "grades.csv").read_text())) if row["item"] != "batch"]
    with (folder / "grades.csv").open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    main(["run", str(folder)], factories={"sarvam": lambda: Scripted({"label-01": SAMBAR})})
    text = report(folder)
    assert "Not graded: label-01 batch" in text and "every item was graded" not in text


def test_labels_missing_from_the_sheets_or_the_folders_are_listed(tmp_path):
    folder = ready(tmp_path, "label-01")
    folder_with_labels(folder, "label-03")
    with (folder / "labels.csv").open("a", newline="") as out:
        csv.writer(out).writerow(["label-09", "", "pickle", "no"])
    main(["run", str(folder)], factories={"sarvam": lambda: Scripted({"label-01": SAMBAR})})
    text = report(folder)
    assert "label-03 has photos but no usable row in labels.csv" in text
    assert "label-09 is in labels.csv but has no photo folder" in text


def test_disagreements_are_listed_not_scored(tmp_path):
    folder = ready(tmp_path, "label-01")
    text = (folder / "grades.csv").read_text().replace('label-01,mrp,"MRP, inclusive of all taxes",fine,fine',
                                                      'label-01,mrp,"MRP, inclusive of all taxes",fine,missing')
    (folder / "grades.csv").write_text(text)
    main(["run", str(folder)], factories={"sarvam": lambda: Scripted({"label-01": SAMBAR})})
    assert "The graders disagree, with no agreed grade: label-01 mrp" in report(folder)
    assert "Only sarvam ran" in report(folder)


def test_a_sheet_saved_by_excel_in_cp1252_still_reads(tmp_path):
    folder = ready(tmp_path, "label-01")
    text = (folder / "labels.csv").read_text().replace("label-01,,", "label-01,Crème biscuit,")
    (folder / "labels.csv").write_bytes(text.encode("cp1252"))
    assert main(["run", str(folder)], factories={"sarvam": lambda: Scripted({"label-01": SAMBAR})}) == 0
    assert "| sarvam | 1 of 1 |" in report(folder)


def test_a_sheet_that_is_not_plain_csv_is_explained(tmp_path, capsys):
    folder = ready(tmp_path, "label-01")
    header = (folder / "grades.csv").read_text().splitlines()[0]
    (folder / "grades.csv").write_text(header + "\n" + '"' + "x" * 200_000 + '"\n')
    assert main(["run", str(folder)], factories={"sarvam": never}) == 1
    assert "not plain CSV" in capsys.readouterr().err


def test_gemini_runs_come_with_a_warning_about_its_free_tier(tmp_path, capsys):
    folder = ready(tmp_path, "label-01")
    main(["run", str(folder), "--readers", "gemini"], factories={"gemini": lambda: Scripted({"label-01": SAMBAR})})
    assert "test labels only" in capsys.readouterr().out


def test_gemini_runs_only_when_named_even_with_its_key(tmp_path):
    folder = ready(tmp_path, "label-01")
    sarvam = Scripted({"label-01": SAMBAR})
    assert main(["run", str(folder)], factories={"sarvam": lambda: sarvam, "gemini": never}) == 0
    assert sarvam.labels_read() == ["label-01"] and "| gemini |" not in report(folder)


def test_with_only_gemini_set_up_the_run_asks_to_name_it(tmp_path, capsys):
    folder = ready(tmp_path, "label-01")
    assert main(["run", str(folder)], factories={"gemini": never}) == 1
    assert "--readers gemini" in capsys.readouterr().err


def test_a_folder_inside_onedrive_is_flagged(capsys):
    bakeoff._warn(Path("C:/Users/someone/OneDrive/Desktop/bakeoff"), {})
    assert "OneDrive" in capsys.readouterr().out


def test_without_any_reader_key_the_run_says_what_to_set(tmp_path, capsys):
    folder = folder_with_labels(tmp_path, "label-01")
    assert main(["run", str(folder)], env={}) == 1
    assert "SARVAM_API_KEY or GEMINI_TEST_API_KEY" in capsys.readouterr().err


def test_a_reader_asked_for_without_its_key_is_refused(tmp_path, capsys):
    folder = folder_with_labels(tmp_path, "label-01")
    assert main(["run", str(folder), "--readers", "gemini"], env={"SARVAM_API_KEY": "k"}) == 1
    assert "gemini" in capsys.readouterr().err


def test_running_before_the_sheets_exist_points_to_the_template(tmp_path, capsys):
    folder = folder_with_labels(tmp_path, "label-01")
    assert main(["run", str(folder)], factories={"sarvam": lambda: Scripted({})}) == 1
    assert "template" in capsys.readouterr().err


@pytest.mark.parametrize("env, readers", [
    ({"SARVAM_API_KEY": "s"}, ["sarvam"]), ({"GEMINI_TEST_API_KEY": "g"}, ["gemini"]),
    ({"SARVAM_API_KEY": "s", "GEMINI_TEST_API_KEY": "g", "GEMINI_MODEL": "gemini-3.8-flash"}, ["sarvam", "gemini"]),
    ({"GEMINI_API_KEY": "g"}, []),  # an ordinary Gemini key is never taken for the test key
])
def test_reader_keys_come_from_the_environment(env, readers):
    keys = ReaderKeys.from_env(env)
    assert [name for name, config in (("sarvam", keys.sarvam()), ("gemini", keys.gemini())) if config] == readers
    assert "'s'" not in repr(keys) and "'g'" not in repr(keys)


def test_each_key_builds_its_reader():
    keys = ReaderKeys.from_env({"SARVAM_API_KEY": "s", "GEMINI_TEST_API_KEY": "g"})
    built = [make() for make in bakeoff._factories(keys).values()]
    assert [type(reader).__name__ for reader in built] == ["SarvamLabelReader", "GeminiLabelReader"]
    for reader in built:
        reader.close()


def test_a_malformed_reader_setting_is_named():
    with pytest.raises(ConfigError, match="GEMINI_MODEL"):
        ReaderKeys.from_env({"GEMINI_TEST_API_KEY": "g", "GEMINI_MODEL": "../evil"})

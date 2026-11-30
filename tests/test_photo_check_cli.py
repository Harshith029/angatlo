"""The calibration command the team runs on its real label photos."""
import runpy
import sys

import pytest
from label_photos import label_photo

from angatlo.cli.photo_check import _printable, main


def test_it_measures_every_photo_in_a_folder_and_says_what_the_maker_would_hear(tmp_path, capsys):
    (tmp_path / "sharp.jpg").write_bytes(label_photo())
    (tmp_path / "blurry.JPG").write_bytes(label_photo(blur=3))
    (tmp_path / "notes.txt").write_text("not a photo")
    assert main([str(tmp_path)]) == 0
    lines = {line.split()[0]: line for line in capsys.readouterr().out.splitlines()[1:]}
    assert set(lines) == {"blurry.JPG", "sharp.jpg"}
    assert lines["sharp.jpg"].endswith("ok") and "1600x1200" in lines["sharp.jpg"]
    assert lines["blurry.JPG"].endswith("blurry")


def test_it_runs_as_a_module(tmp_path, capsys, monkeypatch):
    photo = tmp_path / "label.png"
    photo.write_bytes(label_photo(fmt="PNG"))
    monkeypatch.setattr(sys, "argv", ["photo_check", str(photo)])
    monkeypatch.delitem(sys.modules, "angatlo.cli.photo_check", raising=False)  # run it fresh, as python -m does
    with pytest.raises(SystemExit) as finished:
        runpy.run_module("angatlo.cli.photo_check", run_name="__main__")
    assert finished.value.code == 0 and "label.png" in capsys.readouterr().out


def test_a_file_bigger_than_whatsapp_would_send_is_skipped_unread(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("angatlo.cli.photo_check.MAX_PHOTO_BYTES", 10)
    (tmp_path / "huge.jpg").write_bytes(label_photo())
    main([str(tmp_path)])
    line = next(line for line in capsys.readouterr().out.splitlines() if line.startswith("huge.jpg"))
    assert "skipped: over 16 MB" in line


def test_control_characters_in_a_name_cannot_reach_the_terminal():
    assert _printable("label\x1b[31m.jpg") == "label?[31m.jpg"
    assert _printable("లేబుల్.jpg") == "లేబుల్.jpg"  # Telugu names print as they are


def test_a_broken_or_missing_file_is_reported_not_fatal(tmp_path, capsys):
    broken = tmp_path / "broken.jpg"
    broken.write_bytes(b"\xff\xd8 not really a jpeg")
    assert main([str(broken), str(tmp_path / "missing.jpg")]) == 0
    out = capsys.readouterr().out
    assert "broken.jpg" in out and "unreadable" in out
    assert "missing.jpg" in out and "cannot read" in out

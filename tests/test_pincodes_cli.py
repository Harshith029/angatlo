"""Keeping India Post's PIN code directory as the small file areas.py reads."""
import hashlib

import httpx
import pytest

from angatlo.cli import pincodes

SAMPLE_KEY = "579b464db66ec23bdd000001cdd3946e44ce4aad7209ff7b23ac571b"  # data.gov.in's published sample key
API_RECORDS = [  # as data.gov.in's API gives them: India Post's columns, the PIN code sometimes a number
    {"officename": "Guntur H.O", "pincode": 522001, "statename": "ANDHRA PRADESH"},
    {"officename": "Brodipet S.O", "pincode": "522002", "statename": "ANDHRA PRADESH"},
    {"officename": "Hyderabad GPO", "pincode": "500001", "statename": "TELANGANA"},
]

# Rows in the shape of India Post's All India Pincode Directory (data.gov.in): one row per post office.
HEADER = ("circlename,regionname,divisionname,officename,pincode,officetype,delivery,district,statename,"
          "latitude,longitude")
ROWS = [
    "Andhra Pradesh Circle,Vijayawada Region,Guntur Division,Guntur H.O,522001,HO,Delivery,GUNTUR,ANDHRA PRADESH,16.30,80.43",
    "Andhra Pradesh Circle,Vijayawada Region,Guntur Division,Brodipet S.O,522002,SO,Delivery,GUNTUR,ANDHRA PRADESH,NA,NA",
    "Andhra Pradesh Circle,Vijayawada Region,Guntur Division,Kothapet S.O,522002,SO,Delivery,GUNTUR,ANDHRA PRADESH,NA,NA",
    "Tamilnadu Circle,Puducherry Region,Puducherry Division,Yanam S.O,533464,SO,Delivery,YANAM,PUDUCHERRY,NA,NA",
    "Andhra Pradesh Circle,Visakhapatnam Region,Kakinada Division,Yanam B.O,533464,BO,Delivery,EAST GODAVARI,ANDHRA PRADESH,NA,NA",
    "Telangana Circle,Hyderabad City Region,Hyderabad GPO Division,Hyderabad GPO,500001,HO,Delivery,HYDERABAD,TELANGANA,NA,NA",
    "Gujarat Circle,Vadodara Region,Valsad Division,Silvassa S.O,396230,SO,Delivery,DADRA AND NAGAR HAVELI,"
    "THE DADRA AND NAGAR HAVELI AND DAMAN AND DIU,NA,NA",
    "Andhra Pradesh Circle,Vijayawada Region,Guntur Division,Damaged row,52200,SO,Delivery,GUNTUR,ANDHRA PRADESH,NA,NA",
    "Andhra Pradesh Circle,Vijayawada Region,Guntur Division,No state,522005,SO,Delivery,GUNTUR,,NA,NA",
]
INDIA_POST = "\n".join([HEADER, *ROWS]) + "\n"


@pytest.fixture
def small_sample_allowed(monkeypatch):
    """These few rows stand in for the whole directory, which is far over the size a real download must have."""
    monkeypatch.setattr(pincodes, "MIN_STATES", 1)
    monkeypatch.setattr(pincodes, "MIN_PIN_CODES", 1)


def build(tmp_path, text: str = INDIA_POST, encoding: str = "utf-8") -> tuple[int, list[str]]:
    source, out = tmp_path / "directory.csv", tmp_path / "state_pincodes.csv"
    source.write_bytes(text.encode(encoding))
    status = pincodes.main([str(source), "--out", str(out)])
    return status, out.read_text(encoding="utf-8").splitlines() if out.exists() else []


def test_each_state_and_pin_code_pair_is_kept_once_with_the_state_written_plainly(tmp_path, small_sample_allowed):
    status, lines = build(tmp_path)
    assert status == 0
    assert lines == ["state,pincode", "Andhra Pradesh,522001", "Andhra Pradesh,522002", "Andhra Pradesh,533464",
                     "Puducherry,533464", "Telangana,500001",
                     "The Dadra and Nagar Haveli and Daman and Diu,396230"]


def test_it_reports_what_it_kept_and_skipped_and_the_downloads_fingerprint(tmp_path, capsys, small_sample_allowed):
    build(tmp_path)
    report = capsys.readouterr().out
    assert hashlib.sha256(INDIA_POST.encode()).hexdigest() in report
    assert "Read 9 rows" in report and "Skipped 2 rows" in report
    assert "5 PIN codes in 4 states" in report
    assert "1 PIN code is listed under more than one state" in report


def test_a_download_with_a_byte_order_mark_or_in_windows_encoding_is_read(tmp_path, small_sample_allowed):
    assert build(tmp_path, "﻿" + INDIA_POST)[1][1] == "Andhra Pradesh,522001"
    assert build(tmp_path, INDIA_POST.replace("Brodipet", "Brodipét"), "cp1252")[1][1] == "Andhra Pradesh,522001"


def test_two_spellings_of_one_state_are_kept_as_its_most_common_one(tmp_path, small_sample_allowed):
    """Review, 2 Dec: "Andaman & Nicobar Islands" and "Andaman and Nicobar Islands" would split one state's codes."""
    rows = ["x,x,x,Port Blair H.O,744101,HO,Delivery,SOUTH ANDAMAN,ANDAMAN & NICOBAR ISLANDS,NA,NA",
            "x,x,x,Haddo S.O,744102,SO,Delivery,SOUTH ANDAMAN,ANDAMAN & NICOBAR ISLANDS,NA,NA",
            "x,x,x,Car Nicobar S.O,744301,SO,Delivery,NICOBAR,ANDAMAN AND NICOBAR ISLANDS,NA,NA",
            "x,x,x,Silvassa S.O,396230,SO,Delivery,DADRA AND NAGAR HAVELI,DADRA & NAGAR HAVELI,NA,NA",
            "x,x,x,Daman S.O,396210,SO,Delivery,DAMAN,THE DADRA AND NAGAR HAVELI AND DAMAN AND DIU,NA,NA",
            "x,x,x,Diu S.O,362520,SO,Delivery,DIU,THE DADRA AND NAGAR HAVELI AND DAMAN AND DIU,NA,NA"]
    status, lines = build(tmp_path, "\n".join([HEADER, *rows]) + "\n")
    assert status == 0
    assert lines[1:] == ["Andaman & Nicobar Islands,744101", "Andaman & Nicobar Islands,744102",
                         "Andaman & Nicobar Islands,744301", "The Dadra and Nagar Haveli and Daman and Diu,362520",
                         "The Dadra and Nagar Haveli and Daman and Diu,396210",
                         "The Dadra and Nagar Haveli and Daman and Diu,396230"]


@pytest.mark.parametrize("unknown", ["NA", "N/A", "n.a.", "-", "NIL", "NULL"])
def test_a_state_marked_not_available_is_no_state_and_shares_no_code(tmp_path, capsys, small_sample_allowed, unknown):
    """2 Dec, India Post's real directory: 338 PIN codes were also listed under a state "NA", which made them
    look shared with another state, so they were left out of their own state's area."""
    marked = INDIA_POST + f"x,x,x,Guntur S.O,522001,SO,Delivery,GUNTUR,{unknown},NA,NA\n"
    status, lines = build(tmp_path, marked)
    assert status == 0 and "Andhra Pradesh,522001" in lines
    assert {line.split(",")[0] for line in lines[1:]} == {"Andhra Pradesh", "Puducherry", "Telangana",
                                                          "The Dadra and Nagar Haveli and Daman and Diu"}
    assert "Skipped 3 rows" in capsys.readouterr().out


def test_a_state_name_with_a_broken_letter_is_skipped(tmp_path, capsys, small_sample_allowed):
    """Review, 2 Dec: a letter lost in the text's encoding would make a state of its own."""
    broken = INDIA_POST.replace("Delivery,HYDERABAD,TELANGANA", "Delivery,HYDERABAD,TELAN�GANA")
    status, lines = build(tmp_path, broken)
    assert status == 0 and not any("Telan" in line for line in lines)
    assert "Skipped 3 rows" in capsys.readouterr().out


def test_a_file_far_smaller_than_india_posts_whole_directory_is_not_kept(tmp_path, capsys):
    """Review, 2 Dec: a cut-off download would become the directory, and her area would shrink unseen."""
    out = tmp_path / "state_pincodes.csv"
    out.write_text("state,pincode\nAndhra Pradesh,522001\n", encoding="utf-8")
    source = tmp_path / "directory.csv"
    source.write_text(INDIA_POST, encoding="utf-8")
    assert pincodes.main([str(source), "--out", str(out)]) == 2
    assert out.read_text(encoding="utf-8") == "state,pincode\nAndhra Pradesh,522001\n"  # left as it was
    assert "too few" in capsys.readouterr().out


def test_the_directory_is_written_whole_or_not_at_all(tmp_path, monkeypatch, small_sample_allowed):
    """Review, 2 Dec: a write cut off halfway left a short file that areas.py would have read as whole."""
    out = tmp_path / "state_pincodes.csv"
    out.write_text("state,pincode\nAndhra Pradesh,522001\n", encoding="utf-8")

    def fail(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(pincodes.os, "replace", fail)
    source = tmp_path / "directory.csv"
    source.write_text(INDIA_POST, encoding="utf-8")
    assert pincodes.main([str(source), "--out", str(out)]) == 2
    assert out.read_text(encoding="utf-8") == "state,pincode\nAndhra Pradesh,522001\n"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["directory.csv", "state_pincodes.csv"]


@pytest.mark.parametrize("header", ["officename,pincode,district", "officename,statename,district"])
def test_a_file_without_a_pin_code_or_state_column_is_refused(tmp_path, capsys, header):
    status, lines = build(tmp_path, header + "\nGuntur H.O,522001,GUNTUR\n")
    assert status == 2 and lines == []
    assert "pincode and statename" in capsys.readouterr().out


def test_a_missing_or_broken_file_is_reported_without_a_traceback(tmp_path, capsys):
    """Review, 2 Dec: a missing file or a broken CSV field raised a traceback."""
    assert pincodes.main([str(tmp_path / "nowhere.csv"), "--out", str(tmp_path / "out.csv")]) == 2
    broken = tmp_path / "broken.csv"
    broken.write_text(HEADER + '\n"' + "x" * 200_000 + '",x\n', encoding="utf-8")  # one field over the CSV limit
    assert pincodes.main([str(broken), "--out", str(tmp_path / "out.csv")]) == 2
    assert "Traceback" not in capsys.readouterr().out and not (tmp_path / "out.csv").exists()


def data_gov_in(monkeypatch, answer) -> list[httpx.Request]:
    """Stand in for data.gov.in's API: `answer(request)` gives each reply. Returns the requests it got."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return answer(request)

    monkeypatch.setattr(pincodes, "_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(pincodes, "PAUSE_SECONDS", 0)
    monkeypatch.setenv("DATA_GOV_IN_API_KEY", SAMPLE_KEY)
    return seen


def pages_of_two(request: httpx.Request) -> httpx.Response:
    """data.gov.in giving at most two records a page, whatever the request's limit."""
    offset = int(request.url.params["offset"])
    page = API_RECORDS[offset:offset + 2]
    return httpx.Response(200, json={"status": "ok", "total": len(API_RECORDS), "count": len(page),
                                     "offset": str(offset), "updated_date": "2026-11-10T08:12:00Z", "records": page})


def test_the_directory_is_fetched_page_by_page_through_data_gov_ins_api(tmp_path, capsys, monkeypatch,
                                                                       small_sample_allowed):
    seen = data_gov_in(monkeypatch, pages_of_two)
    out = tmp_path / "state_pincodes.csv"
    assert pincodes.main(["--api", "--out", str(out)]) == 0
    assert out.read_text(encoding="utf-8").splitlines() == [
        "state,pincode", "Andhra Pradesh,522001", "Andhra Pradesh,522002", "Telangana,500001"]
    assert [request.url.params["offset"] for request in seen] == ["0", "2"]  # on from what it got, not asked
    assert all(request.url.params["api-key"] == SAMPLE_KEY for request in seen)
    report = capsys.readouterr().out
    assert "updated 2026-11-10" in report and SAMPLE_KEY not in report


def test_a_refused_key_is_reported_without_the_key_and_nothing_is_changed(tmp_path, capsys, monkeypatch):
    data_gov_in(monkeypatch, lambda request: httpx.Response(403, json={"status": "error", "message": "bad key"}))
    out = tmp_path / "state_pincodes.csv"
    assert pincodes.main(["--api", "--out", str(out)]) == 2
    report = capsys.readouterr().out
    assert "403" in report and SAMPLE_KEY not in report and not out.exists()


def test_a_reply_without_its_records_changes_nothing(tmp_path, capsys, monkeypatch):
    data_gov_in(monkeypatch, lambda request: httpx.Response(200, json={"status": "ok", "message": "busy"}))
    out = tmp_path / "state_pincodes.csv"
    assert pincodes.main(["--api", "--out", str(out)]) == 2 and not out.exists()


def test_a_directory_whose_pages_end_before_its_total_changes_nothing(tmp_path, capsys, monkeypatch,
                                                                     small_sample_allowed):
    """Review, 5 Dec (CodeRabbit): an empty page before the total was taken as the end, so a directory cut short
    could replace the whole one, and the PIN codes it left out would drop out of every maker's area."""
    def ends_early(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params["offset"])
        page = API_RECORDS[:2] if offset == 0 else []
        return httpx.Response(200, json={"status": "ok", "total": len(API_RECORDS), "count": len(page),
                                         "offset": str(offset), "records": page})

    data_gov_in(monkeypatch, ends_early)
    out = tmp_path / "state_pincodes.csv"
    assert pincodes.main(["--api", "--out", str(out)]) == 2 and not out.exists()
    assert f"ended at 2 of the {len(API_RECORDS)} records" in capsys.readouterr().out


def test_without_a_key_it_says_where_to_get_one(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("DATA_GOV_IN_API_KEY", "")  # a real variable, even empty, wins over .env
    assert pincodes.main(["--api", "--out", str(tmp_path / "out.csv")]) == 2
    assert "DATA_GOV_IN_API_KEY" in capsys.readouterr().out


def test_it_takes_a_downloaded_file_or_the_api_never_both(tmp_path):
    with pytest.raises(SystemExit):
        pincodes.main([str(tmp_path / "directory.csv"), "--api"])
    with pytest.raises(SystemExit):
        pincodes.main([])


@pytest.mark.parametrize("name, plain", [
    ("ANDHRA  PRADESH", "Andhra Pradesh"), ("JAMMU & KASHMIR", "Jammu & Kashmir"),
    ("THE DADRA AND NAGAR HAVELI AND DAMAN AND DIU", "The Dadra and Nagar Haveli and Daman and Diu"),
])
def test_state_names_are_written_plainly(name, plain):
    assert pincodes.tidy_state(name) == plain

"""Contract tests for the Sarvam Document AI label reader, using shapes from docs.sarvam.ai."""
import io
import json
import re
import zipfile

import httpx
import pytest
from mock_http import Recorder
from PIL import Image
from test_label_reader import SAMBAR_REPLY

from angatlo.adapters.label_reader import INSTRUCTIONS, ReadingError, reading_schema
from angatlo.adapters.label_reader_sarvam import (
    RetiredKeys,
    SarvamLabelReader,
    SarvamReaderConfig,
    reading_from_sarvam,
    request_setup,
    zip_pages,
)
from angatlo.models import Additive
from angatlo.runtime.ports import DAY_LIMIT, BudgetReached, Media, PermanentError, TemporaryError
from angatlo.runtime.sqlite_store import Database, SqliteRetiredKeys

CONFIG = SarvamReaderConfig(api_key="test-key")
FRONT, BACK = Media("p1", "image/jpeg", b"\xff\xd8front"), Media("p2", "image/png", b"\x89PNGback")
JOB = "20261202_6eb74174-e2c3-490d-afe5-d2e7e9e2b6c7"
SUBMITTED = httpx.Response(200, json={"job_id": JOB, "status": "pending"})
RUNNING = httpx.Response(200, json={"status": "running", "phase": "read"})
DONE = httpx.Response(200, json={"status": "completed"})


def results(result: object = SAMBAR_REPLY, confidence: dict | None = None) -> httpx.Response:
    annotations = {name: {"confidence": value, "sources": []} for name, value in (confidence or {}).items()}
    return httpx.Response(200, json={"type": "extract", "job_id": JOB, "status": "completed", "result": result,
                                     "annotations": annotations})


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.waits: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.now += seconds


def sarvam(*responses: httpx.Response, config: SarvamReaderConfig = CONFIG, retired: RetiredKeys | None = None,
           before_job=lambda pages: None) -> tuple[SarvamLabelReader, Recorder, Clock]:
    """A reader on scripted replies. Each gets its own retired keys, unless a test shares them."""
    recorder, clock = Recorder(*responses), Clock()
    reader = SarvamLabelReader(config, http=recorder.client(), sleep=clock.sleep, clock=clock,
                               retired=retired if retired is not None else RetiredKeys(), before_job=before_job)
    return reader, recorder, clock


def field(request: httpx.Request, name: str) -> str:
    found = re.search(rf'name="{name}"\r\n\r\n(.*?)\r\n--'.encode(), request.content, re.DOTALL)
    return found.group(1).decode() if found else ""


def test_the_photos_go_as_one_ordered_zip_with_the_shared_schema():
    reader, recorder, _ = sarvam(SUBMITTED, DONE, results())
    reader.read([FRONT, BACK])
    submit = recorder.requests[0]
    assert str(submit.url) == "https://api.sarvam.ai/doc-ai/v1/job/extract"
    assert submit.headers["api-subscription-key"] == "test-key"
    assert json.loads(field(submit, "schema")) == reading_schema() | {"description": INSTRUCTIONS}
    sent = (field(submit, "language"), field(submit, "output_format"), field(submit, "mode"))
    assert sent == ("en-IN", "json", "basic")
    assert b'filename="label.zip"' in submit.content and b"Content-Type: application/zip" in submit.content


def test_the_zip_keeps_her_photos_in_order_and_is_the_same_every_time():
    pages = zip_pages([FRONT, BACK])
    with zipfile.ZipFile(io.BytesIO(pages)) as archive:
        assert archive.namelist() == ["01.jpg", "02.png"]
        assert archive.read("01.jpg") == FRONT.data and archive.read("02.png") == BACK.data
    assert zip_pages([FRONT, BACK]) == pages  # no timestamps, so the idempotency key is stable


def test_a_webp_photo_is_turned_into_a_jpeg_because_sarvam_takes_no_webp():
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48), "white").save(buffer, "WEBP")
    with zipfile.ZipFile(io.BytesIO(zip_pages([Media("w", "image/webp", buffer.getvalue())]))) as archive:
        assert archive.namelist() == ["01.jpg"] and archive.read("01.jpg").startswith(b"\xff\xd8")


def test_a_retried_submission_reuses_its_key_so_sarvam_never_charges_twice():
    first, first_recorder, _ = sarvam(SUBMITTED, DONE, results())
    first.read([FRONT, BACK])
    second, second_recorder, _ = sarvam(SUBMITTED, DONE, results())
    second.read([FRONT, BACK])
    key = first_recorder.requests[0].headers["idempotency-key"]
    assert re.fullmatch(r"[0-9a-f]{64}", key) and second_recorder.requests[0].headers["idempotency-key"] == key


def test_the_job_is_watched_with_growing_pauses_until_it_finishes():
    reader, recorder, clock = sarvam(SUBMITTED, RUNNING, RUNNING, RUNNING, DONE, results())
    assert reader.read([FRONT]).fssai_number == "20123456789012"
    assert clock.waits == [1.0, 1.5, 2.25]
    assert [r.url.path for r in recorder.requests[1:]] == [f"/doc-ai/v1/job/{JOB}/status"] * 4 + [
        f"/doc-ai/v1/job/{JOB}/results"]


def test_a_job_still_running_at_the_deadline_is_temporary():
    reader, recorder, clock = sarvam(SUBMITTED, RUNNING, config=SarvamReaderConfig(api_key="k", deadline_seconds=10))
    with pytest.raises(TemporaryError, match="still running"):
        reader.read([FRONT])
    assert clock.now <= 10 and all(r.url.path.endswith("/status") for r in recorder.requests[1:])


@pytest.mark.parametrize("status, error", [("failed", TemporaryError), ("cancelled", TemporaryError),
                                           ("partially_completed", TemporaryError), ("rejected", PermanentError)])
def test_a_job_that_ends_without_a_result(status, error):
    reader, _, _ = sarvam(SUBMITTED, httpx.Response(200, json={"status": status}))
    with pytest.raises(error):
        reader.read([FRONT])


def test_fields_sarvam_is_unsure_of_count_as_unreadable():
    reader, _, _ = sarvam(SUBMITTED, DONE, results(confidence={"fssai_number": 0.31, "mrp_text": 0.97}))
    reading = reader.read([FRONT])
    assert reading.fssai_number == "" and reading.unreadable == ("fssai",)
    assert reading.mrp_text == "MRP Rs 90 (incl. of all taxes)"


def test_a_confidence_sent_as_text_or_for_part_of_a_field_still_counts():
    reader, _, _ = sarvam(SUBMITTED, DONE, results(confidence={"fssai_number": "0.2", "additives[0].ins": 0.1,
                                                               "batch": "high"}))
    assert reader.read([FRONT]).unreadable == ("additives", "fssai")


def test_a_reply_with_no_confidences_warns_that_the_check_did_not_run(caplog):
    reader, _, _ = sarvam(SUBMITTED, DONE, results())
    reader.read([FRONT])
    assert "confidence check did not run" in caplog.text


def test_a_doubtful_part_inside_a_list_field_makes_the_field_unreadable():
    box = {"page_num": 1, "bbox_norm": [0.01, 0.02, 0.3, 0.4]}  # small numbers, but places on the page
    annotations = {"fssai_number": {"confidence": 0.95, "sources": [box]},
                   "additives": [{"functional_class": {"confidence": 0.9, "sources": [box]},
                                  "ins": {"confidence": 0.2, "sources": [box]}}]}
    reply = httpx.Response(200, json={"type": "extract", "job_id": JOB, "status": "completed",
                                      "result": SAMBAR_REPLY, "annotations": annotations})
    reader, _, _ = sarvam(SUBMITTED, DONE, reply)
    assert reader.read([FRONT]).unreadable == ("additives",)


def test_only_confidence_fields_count_and_nesting_past_the_schema_is_ignored(caplog):
    too_deep: object = {"confidence": 0.1}
    for _ in range(12):
        too_deep = [too_deep]
    annotations = {"fssai_number": 0.1, "batch": too_deep}  # a bare number is not a {confidence} leaf
    reply = httpx.Response(200, json={"type": "extract", "job_id": JOB, "status": "completed",
                                      "result": SAMBAR_REPLY, "annotations": annotations})
    reader, _, _ = sarvam(SUBMITTED, DONE, reply)
    assert reader.read([FRONT]).unreadable == ()
    assert "confidence check did not run" in caplog.text


SHAKY_FSSAI = {"result": SAMBAR_REPLY, "annotations": {"fssai_number": {"confidence": 0.31, "sources": []}}}


def test_the_reply_is_given_as_sarvam_sent_it_so_the_bake_off_can_keep_it():
    reader, _, _ = sarvam(SUBMITTED, DONE, results(confidence={"fssai_number": 0.31}))
    reply = reader.read_reply([FRONT])
    assert reply == SHAKY_FSSAI  # the fields and their confidences, and nothing else of the job
    assert json.loads(json.dumps(reply)) == reply  # saved as it is


def test_a_kept_reply_gives_the_reading_the_reader_gives():
    reader, _, _ = sarvam(SUBMITTED, DONE, results(confidence={"fssai_number": 0.31}))
    assert reading_from_sarvam(SHAKY_FSSAI) == reader.read([FRONT])


def test_a_kept_reply_is_judged_by_the_confidence_rule_it_is_given():
    assert reading_from_sarvam(SHAKY_FSSAI).unreadable == ("fssai",)
    assert reading_from_sarvam(SHAKY_FSSAI, min_confidence=0.3).fssai_number == "20123456789012"


def test_a_kept_reply_that_holds_no_reading_is_refused():
    with pytest.raises(ReadingError):
        reading_from_sarvam({"result": "oops", "annotations": {}})


def note(confidence: float) -> dict:
    return {"confidence": confidence, "sources": []}


def test_a_part_left_empty_has_nothing_to_misread_so_its_zero_does_not_count():
    """As Sarvam sent label-04's additives in the bake-off: no name, and that empty name rated 0."""
    additives = [{"functional_class": "Preservative", "name": None, "ins": "211"}]
    reply = {"result": SAMBAR_REPLY | {"additives": additives},
             "annotations": {"additives": [{"functional_class": note(1), "name": note(0), "ins": note(1)}]}}
    reading = reading_from_sarvam(reply)
    assert reading.additives == (Additive("Preservative", "", "211"),) and reading.unreadable == ()


def test_an_unsure_list_entry_is_forgiven_when_a_sure_entry_repeats_it():
    """Sarvam copies a list once per photo it is on: a shaky copy of an entry read surely elsewhere adds nothing."""
    ingredients = ["Green Mango", "Chilli Powder", "Salt", "Green Mango", "Chili Powder", "Salt"]
    reply = {"result": SAMBAR_REPLY | {"ingredients": ingredients},
             "annotations": {"ingredients": [note(1), note(1), note(1), note(1), note(0.286), note(1)]}}
    reading = reading_from_sarvam(reply)
    assert reading.unreadable == ()
    assert reading.ingredients == ("Green Mango", "Chilli Powder", "Salt", "Green Mango", "Salt")  # the sure copy stays


@pytest.mark.parametrize("field, entries, unreadable", [
    ("ingredients", ["Acidity regulator (INS 330)", "Acidity regulator (INS 380)"], ("ingredients",)),
    ("additives", [{"functional_class": "Acidity regulator", "name": "", "ins": "330"},
                   {"functional_class": "Acidity regulator", "name": "", "ins": "380"}], ("additives",)),
])
def test_an_unsure_entry_with_other_numbers_is_not_a_copy(field, entries, unreadable):
    notes = [note(1), note(0.3)] if field == "ingredients" else [
        {"functional_class": note(1), "ins": note(1)}, {"functional_class": note(1), "ins": note(0.3)}]
    reply = {"result": SAMBAR_REPLY | {field: entries}, "annotations": {field: notes}}
    assert reading_from_sarvam(reply).unreadable == unreadable


def test_an_entry_with_nothing_in_it_has_nothing_to_misread():
    nothing = {"functional_class": "", "name": None, "ins": ""}
    reply = {"result": SAMBAR_REPLY | {"additives": [nothing]}, "annotations": {"additives": [note(0)]}}
    reading = reading_from_sarvam(reply)
    assert reading.additives == () and reading.unreadable == ()


@pytest.mark.parametrize("sure, unsure", [("Rice flour", "Wheat flour"),
                                          ("Coriander", "Mixed spices (Cumin, Clove, Mustard)"),
                                          ("Sodium nitrate", "Sodium nitrite"),  # CodeRabbit, 5 Dec: another additive
                                          ("Potassium metabisulphite", "Potassium metabisulphate")])
def test_an_unsure_list_entry_that_nothing_repeats_still_makes_the_list_unreadable(sure, unsure):
    reply = {"result": SAMBAR_REPLY | {"ingredients": [sure, unsure]},
             "annotations": {"ingredients": [note(1), note(0.286)]}}
    reading = reading_from_sarvam(reply)
    assert reading.ingredients == () and reading.unreadable == ("ingredients",)


@pytest.mark.parametrize("result, annotations, unreadable", [
    ({"ingredients": "Coriander, Red chilli, Toor dal"},  # one string, but a note for each entry
     {"ingredients": [note(1), note(0.2), note(1)]}, ("ingredients",)),
    ({}, {"additives[3].ins": note(0.1)}, ("additives",)),  # an entry the result does not have
    ({}, {"batch": [note(0.9), note(0.2)]}, ("batch",)),  # notes for a list, a text in the result
    ({}, {"batch[0]": note(0.2)}, ("batch",)),
    ({}, {"ingredients": [[note(0.9)], [note(0.2)]]}, ("ingredients",)),  # nested deeper than the result
])
def test_a_confidence_with_no_value_to_line_up_with_still_counts(result, annotations, unreadable):
    """Only a part seen to be empty is let off: when the reply does not line up, the confidence counts."""
    reply = {"result": SAMBAR_REPLY | result, "annotations": annotations}
    assert reading_from_sarvam(reply).unreadable == unreadable


def test_a_list_rated_only_as_a_whole_is_judged_as_a_whole():
    reply = {"result": SAMBAR_REPLY, "annotations": {"ingredients": note(0.3), "fssai_number": note(0.9)}}
    assert reading_from_sarvam(reply).unreadable == ("ingredients",)


def test_the_setup_leaves_out_the_confidence_rule_because_it_is_applied_after_the_read():
    stricter = SarvamReaderConfig(api_key="test-key", min_confidence=0.8)
    assert request_setup(CONFIG) == request_setup(stricter) and "confidence" not in request_setup(CONFIG)


def test_a_job_that_read_only_some_pages_gives_no_reading():
    reader, recorder, _ = sarvam(SUBMITTED, httpx.Response(200, json={"status": "partially_completed"}))
    with pytest.raises(TemporaryError, match="partially_completed"):
        reader.read([FRONT, BACK])
    assert not any(request.url.path.endswith("/results") for request in recorder.requests)


def test_after_a_job_fails_the_next_read_starts_a_new_job():
    reader, recorder, _ = sarvam(SUBMITTED, httpx.Response(200, json={"status": "failed"}), SUBMITTED, DONE,
                                 results())
    with pytest.raises(TemporaryError):
        reader.read([FRONT])
    assert reader.read([FRONT]).fssai_number == "20123456789012"
    first, second = (request.headers["idempotency-key"] for request in recorder.requests if request.method == "POST")
    assert first != second  # the same key would only bring back the failed job


@pytest.mark.parametrize("ending, same_key", [(httpx.Response(200, json={"status": "failed"}), False),
                                              (RUNNING, True)], ids=["failed", "outcome-unknown"])
def test_a_fresh_reader_knows_which_jobs_failed(ending, same_key):
    shared, config = RetiredKeys(), SarvamReaderConfig(api_key="k", deadline_seconds=0.5)
    first, first_calls, _ = sarvam(SUBMITTED, ending, config=config, retired=shared)
    with pytest.raises(TemporaryError):
        first.read([FRONT])
    fresh, fresh_calls, _ = sarvam(SUBMITTED, DONE, results(), config=config, retired=shared)
    fresh.read([FRONT])
    keys = [calls.requests[0].headers["idempotency-key"] for calls in (first_calls, fresh_calls)]
    assert (keys[0] == keys[1]) is same_key


def test_a_job_whose_outcome_is_unknown_is_asked_for_again_under_the_same_key():
    config = SarvamReaderConfig(api_key="k", deadline_seconds=0.5)
    reader, recorder, _ = sarvam(SUBMITTED, RUNNING, SUBMITTED, DONE, results(), config=config)
    with pytest.raises(TemporaryError, match="still running"):
        reader.read([FRONT])
    reader.read([FRONT])
    first, second = (request.headers["idempotency-key"] for request in recorder.requests if request.method == "POST")
    assert first == second  # it may still finish, so Sarvam must not start and charge a second job


def test_the_submission_key_changes_with_the_mode_and_the_language():
    keys = set()
    for config in (CONFIG, SarvamReaderConfig(api_key="test-key", mode="advanced"),
                   SarvamReaderConfig(api_key="test-key", language="hi-IN")):
        reader, recorder, _ = sarvam(SUBMITTED, DONE, results(), config=config)
        reader.read([FRONT])
        keys.add(recorder.requests[0].headers["idempotency-key"])
    assert len(keys) == 3


def test_an_unusable_result_is_tried_once_more_as_a_new_job():
    reader, recorder, _ = sarvam(SUBMITTED, DONE, results(result="oops"), SUBMITTED, DONE, results())
    assert reader.read([FRONT]).batch == "B-12"
    submits = [r for r in recorder.requests if r.url.path.endswith("/extract")]
    assert len(submits) == 2 and submits[0].headers["idempotency-key"] != submits[1].headers["idempotency-key"]


def test_two_unusable_results_hand_the_label_to_a_helper():
    reader, _, _ = sarvam(SUBMITTED, DONE, results(result=None))
    with pytest.raises(PermanentError, match="no usable reading"):
        reader.read([FRONT])


@pytest.mark.parametrize("job_id", ["", "../job/other", "a" * 200, None])
def test_a_job_id_that_could_change_the_url_is_refused(job_id):
    reader, recorder, _ = sarvam(httpx.Response(200, json={"job_id": job_id}))
    with pytest.raises(PermanentError):
        reader.read([FRONT])
    assert len(recorder.requests) == 1


def test_photos_sarvam_cannot_read_are_refused_before_any_call():
    reader, recorder, _ = sarvam(SUBMITTED)
    with pytest.raises(PermanentError):
        reader.read([Media("g", "image/gif", b"GIF89a")])
    assert recorder.requests == []


def test_a_webp_that_will_not_open_is_permanent_not_a_crash():
    reader, recorder, _ = sarvam(SUBMITTED)
    with pytest.raises(PermanentError):
        reader.read([Media("w", "image/webp", b"RIFF-not-really")])
    assert recorder.requests == []


def test_the_key_never_shows_in_the_config_repr():
    assert "test-key" not in repr(CONFIG)


def test_closing_leaves_a_borrowed_http_client_open():
    borrowed = Recorder(SUBMITTED).client()
    SarvamLabelReader(CONFIG, http=borrowed).close()
    assert not borrowed.is_closed
    SarvamLabelReader(CONFIG).close()


def test_after_a_restart_the_reader_goes_straight_to_a_new_job(tmp_path):
    """Retired keys are kept in the database, so a restart does not fetch each failed job once more."""
    failed = httpx.Response(200, json={"status": "failed"})
    first_db = Database(tmp_path / "angatlo.db")
    first, first_calls, _ = sarvam(SUBMITTED, failed, SUBMITTED, failed,
                                   retired=RetiredKeys(SqliteRetiredKeys(first_db)))
    for _ in range(2):
        with pytest.raises(TemporaryError):
            first.read([FRONT])
    first_db.close()
    again = Database(tmp_path / "angatlo.db")
    fresh, fresh_calls, _ = sarvam(SUBMITTED, DONE, results(), retired=RetiredKeys(SqliteRetiredKeys(again)))
    assert fresh.read([FRONT]).fssai_number == "20123456789012"
    failed_keys = {request.headers["idempotency-key"] for request in first_calls.requests if request.method == "POST"}
    [new_key] = [request.headers["idempotency-key"] for request in fresh_calls.requests if request.method == "POST"]
    assert len(failed_keys) == 2 and new_key not in failed_keys
    again.close()


def test_a_key_that_cannot_be_saved_is_still_retired_for_this_run(caplog):
    class Broken:
        def load(self):
            return []

        def add(self, key):
            raise TemporaryError("SQLite: SQLITE_BUSY")

    reader, recorder, _ = sarvam(SUBMITTED, httpx.Response(200, json={"status": "failed"}), SUBMITTED, DONE,
                                 results(), retired=RetiredKeys(Broken()))
    with pytest.raises(TemporaryError, match="ended failed"):
        reader.read([FRONT])
    reader.read([FRONT])
    first, second = (request.headers["idempotency-key"] for request in recorder.requests if request.method == "POST")
    assert first != second
    assert "could not be saved" in caplog.text


def test_a_job_is_charged_just_before_it_is_sent_and_one_usable_job_is_charged_once():
    charged = []
    reader, recorder, _ = sarvam(SUBMITTED, DONE, results(), before_job=lambda pages: charged.append(
        (pages, len(recorder.requests))))
    reader.read([FRONT, BACK])
    assert charged == [(2, 0)]  # both pages, before any request


def test_a_second_job_is_charged_only_when_the_first_result_is_unusable():
    charged = []
    reader, _, _ = sarvam(SUBMITTED, DONE, results(result="oops"), SUBMITTED, DONE, results(),
                          before_job=charged.append)
    reader.read([FRONT])
    assert charged == [1, 1]


def test_a_job_the_spend_guard_refuses_is_never_sent():
    def refuse(pages: int) -> None:
        raise BudgetReached("sarvam_doc_ai", DAY_LIMIT)

    reader, recorder, _ = sarvam(SUBMITTED, before_job=refuse)
    with pytest.raises(BudgetReached):
        reader.read([FRONT])
    assert recorder.requests == []


def test_photos_sarvam_cannot_take_are_refused_before_any_charge():
    charged = []
    reader, _, _ = sarvam(SUBMITTED, before_job=charged.append)
    with pytest.raises(PermanentError):
        reader.read([Media("g", "image/gif", b"GIF89a")])
    assert charged == []

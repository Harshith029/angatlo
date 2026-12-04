"""Scoring a label reader against blind human grades (PRD: "How we count a false pass")."""
import csv
import io

import pytest

from angatlo.evaluation import (
    GRADE_COLUMNS,
    LABEL_COLUMNS,
    Comparison,
    compare,
    grade_sheet_template,
    label_sheet_template,
    read_grade_sheet,
    read_label_sheet,
    wilson_range,
)
from angatlo.models import Finding, Status
from angatlo.rules.items import ITEM_KEYS, ITEMS


def rows(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(text)))


def sheet(*graded: tuple[str, str, str, str, str]) -> str:
    """A grades.csv holding (label, item, grader_a, grader_b, agreed) rows."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(GRADE_COLUMNS)
    for label, item, a, b, agreed in graded:
        writer.writerow([label, item, "", a, b, agreed, ""])
    return out.getvalue()


def finding(item: str, status: Status) -> Finding:
    return Finding(key=item, label=item, rule="", status=status)


def test_the_templates_list_every_label_and_all_fifteen_items_for_each():
    labels = rows(label_sheet_template(["label-01", "label-02"]))
    assert [row["label"] for row in labels] == ["label-01", "label-02"] and list(labels[0]) == list(LABEL_COLUMNS)
    grades = rows(grade_sheet_template(["label-01", "label-02"]))
    assert len(grades) == 30 and [row["item"] for row in grades[:15]] == list(ITEM_KEYS)
    assert grades[0]["item_name"] == ITEMS[0].label and list(grades[0]) == list(GRADE_COLUMNS)


def test_an_agreed_grade_wins_and_matching_graders_settle_an_item():
    graded = read_grade_sheet(sheet(("l1", "fssai", "fine", "missing", "missing"), ("l1", "batch", "Unclear", "u", ""),
                                    ("l1", "mrp", "fine", "missing", ""), ("l1", "storage", "fine", "", "")))
    assert graded.grades == {("l1", "fssai"): "missing", ("l1", "batch"): "unclear"}
    assert graded.unsettled == (("l1", "mrp"),) and graded.ungraded == (("l1", "storage"),)
    assert graded.problems == ()


def test_bad_rows_are_reported_with_their_row_number_and_left_out():
    graded = read_grade_sheet(sheet(("l1", "fssai", "fien", "fine", ""), ("l1", "colour", "fine", "fine", ""),
                                    ("", "batch", "fine", "fine", ""), ("l1", "mrp", "fine", "fine", ""),
                                    ("l1", "mrp", "missing", "missing", "")))
    assert graded.grades == {("l1", "mrp"): "fine"}
    assert [problem.split(":")[0] for problem in graded.problems] == ["row 2", "row 3", "row 4", "row 6"]
    assert "fien" in graded.problems[0] and "colour" in graded.problems[1] and "twice" in graded.problems[3]


def test_a_sheet_saved_by_excel_with_a_byte_order_mark_still_reads():
    graded = read_grade_sheet("﻿" + sheet(("l1", "fssai", "fine", "fine", "")))
    assert graded.grades == {("l1", "fssai"): "fine"}


def test_a_sheet_excel_saved_with_semicolons_still_reads():
    text = "label;item;item_name;grader_a;grader_b;agreed;notes\nl1;fssai;FSSAI number;fine;fine;;\n"
    assert read_grade_sheet(text).grades == {("l1", "fssai"): "fine"}


def test_rows_of_empty_cells_at_the_end_are_ignored():
    graded = read_grade_sheet(sheet(("l1", "fssai", "fine", "fine", "")) + ",,,,,,\n,,,,,,\n")
    assert graded.problems == () and graded.grades == {("l1", "fssai"): "fine"}


def test_a_grade_sheet_without_the_right_columns_is_one_clear_problem():
    graded = read_grade_sheet("label,item,grade\nl1,fssai,fine\n")
    assert graded.grades == {} and "grader_a" in graded.problems[0]


def test_the_label_sheet_gives_each_label_its_product():
    text = ("label,product,category,single_ingredient\n"
            "l1,Sambar powder,spice_mix,no\nl2,,pickle,\nl3,Chilli powder,spice,YES\nl4,Murukku,crisps,no\n")
    labels = read_label_sheet(text)
    assert labels.products["l1"].category == "spice_mix" and labels.products["l1"].name == "Sambar powder"
    assert labels.products["l2"].name == "l2" and not labels.products["l2"].single_ingredient
    assert labels.products["l3"].single_ingredient
    assert "l4" not in labels.products and "crisps" in labels.problems[0]


def test_a_false_pass_is_an_item_called_fine_that_the_graders_flagged():
    findings = {"l1": [finding("fssai", Status.PRESENT), finding("nutrition", Status.NOT_NEEDED),
                       finding("batch", Status.MISSING), finding("mrp", Status.UNCLEAR),
                       finding("storage", Status.PRESENT)]}
    grades = {("l1", "fssai"): "missing", ("l1", "nutrition"): "unclear", ("l1", "batch"): "missing",
              ("l1", "mrp"): "fine", ("l1", "storage"): "fine"}
    score = compare(findings, grades)
    assert [(c.label, c.item) for c in score.false_passes] == [("l1", "fssai"), ("l1", "nutrition")]
    assert [(c.label, c.item) for c in score.false_alarms] == [("l1", "mrp")]
    assert (score.human_gaps, score.human_fine) == (3, 2)
    assert score.false_pass_rate == pytest.approx(2 / 3) and score.agreement == pytest.approx(2 / 5)


def test_items_without_a_settled_grade_are_not_scored():
    score = compare({"l1": [finding("fssai", Status.PRESENT), finding("batch", Status.PRESENT)]},
                    {("l1", "batch"): "fine"})
    assert score.comparisons == (Comparison("l1", "batch", "fine", Status.PRESENT),)


def test_with_nothing_flagged_there_is_no_rate_to_report():
    score = compare({"l1": [finding("batch", Status.PRESENT)]}, {("l1", "batch"): "fine"})
    assert score.false_pass_rate is None and score.agreement == 1.0
    assert compare({}, {}).agreement is None


def test_the_95_percent_range_of_a_rate_from_few_items_is_wide_and_never_below_zero():
    """Wilson's score interval: no false pass in 30 flagged items still leaves room for up to 11%."""
    low, high = wilson_range(0, 30)
    assert low == pytest.approx(0.0, abs=1e-12) and high == pytest.approx(0.1135, abs=1e-4)
    assert wilson_range(1, 2) == pytest.approx((0.0945, 0.9055), abs=1e-4)
    assert wilson_range(30, 30)[1] == pytest.approx(1.0)
    assert wilson_range(0, 0) is None

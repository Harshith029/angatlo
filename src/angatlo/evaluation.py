"""Scoring a label reader against blind human grades: the false-pass rate (PRD, "Honest numbers").

Two teammates grade each label's 15 items as fine, missing or unclear, from the photos alone and
before seeing any AI result. A false pass is an item Angatlo calls fine (present, or not needed)
that the graders marked missing or unclear. The false-pass rate is the false passes divided by the
items the graders marked missing or unclear. A false alarm is the reverse: Angatlo flags an item the
graders called fine, which costs her a needless question rather than a wrong listing.

The sheets are plain CSV, which Excel and Google Sheets open:
- labels.csv, one row per label: label, product, category, single_ingredient (yes or no);
- grades.csv, one row per label item: label, item, item_name, grader_a, grader_b, agreed, notes.
  `agreed` wins; otherwise grader_a and grader_b must match. An item they disagree on with no agreed
  grade, or one not graded, stays out of the score and is listed, so the team settles it first.
"""
from __future__ import annotations

import csv
import io
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from angatlo.models import Finding, Product, Status
from angatlo.rules.items import ITEM_KEYS, ITEMS

WILSON_Z = 1.96  # a 95% range
GRADES = ("fine", "missing", "unclear")
CATEGORIES = ("pickle", "papad", "snack", "spice", "spice_mix", "curry_powder", "herb", "sprinkler_masala", "millet",
              "flour", "other")  # as in models.Product
LABEL_COLUMNS = ("label", "product", "category", "single_ingredient")
GRADE_COLUMNS = ("label", "item", "item_name", "grader_a", "grader_b", "agreed", "notes")
PASSES = frozenset({Status.PRESENT, Status.NOT_NEEDED})
YES, NO = frozenset({"yes", "y", "true"}), frozenset({"no", "n", "false", ""})

Key = tuple[str, str]  # (label, item)


@dataclass(frozen=True)
class GradeSheet:
    grades: Mapping[Key, str]  # the settled grade of each item
    unsettled: tuple[Key, ...]  # the graders disagree and there is no agreed grade
    ungraded: tuple[Key, ...]
    problems: tuple[str, ...]  # rows that could not be used, with their row number


@dataclass(frozen=True)
class LabelSheet:
    products: Mapping[str, Product]
    problems: tuple[str, ...]


@dataclass(frozen=True)
class Comparison:
    label: str
    item: str
    human: str
    machine: Status

    @property
    def false_pass(self) -> bool:
        return self.machine in PASSES and self.human != "fine"

    @property
    def false_alarm(self) -> bool:
        return self.machine not in PASSES and self.human == "fine"


@dataclass(frozen=True)
class Score:
    comparisons: tuple[Comparison, ...]

    @property
    def false_passes(self) -> tuple[Comparison, ...]:
        return tuple(c for c in self.comparisons if c.false_pass)

    @property
    def false_alarms(self) -> tuple[Comparison, ...]:
        return tuple(c for c in self.comparisons if c.false_alarm)

    @property
    def human_gaps(self) -> int:
        return sum(c.human != "fine" for c in self.comparisons)

    @property
    def human_fine(self) -> int:
        return len(self.comparisons) - self.human_gaps

    @property
    def false_pass_rate(self) -> float | None:
        return len(self.false_passes) / self.human_gaps if self.human_gaps else None

    @property
    def agreement(self) -> float | None:
        """The share of items where Angatlo and the graders agree on fine versus not fine."""
        if not self.comparisons:
            return None
        return sum((c.machine in PASSES) == (c.human == "fine") for c in self.comparisons) / len(self.comparisons)


def label_sheet_template(labels: Iterable[str]) -> str:
    return _csv(LABEL_COLUMNS, ([label, "", "", "no"] for label in labels))


def grade_sheet_template(labels: Iterable[str]) -> str:
    return _csv(GRADE_COLUMNS, ([label, item.key, item.label, "", "", "", ""] for label in labels for item in ITEMS))


def read_label_sheet(text: str) -> LabelSheet:
    products: dict[str, Product] = {}
    problems: list[str] = []
    for number, row in _rows(text, LABEL_COLUMNS, problems):
        label, category = row["label"], row["category"].lower()
        single = row["single_ingredient"].lower()
        if not label or label in products:
            problems.append(f"row {number}: {'no label' if not label else f'{label} is listed twice'}")
        elif category not in CATEGORIES:
            problems.append(f"row {number}: {label} has category '{category}'; use one of {', '.join(CATEGORIES)}")
        elif single not in YES | NO:
            problems.append(f"row {number}: {label} has single_ingredient '{single}'; use yes or no")
        else:
            products[label] = Product(name=row["product"] or label, category=category, single_ingredient=single in YES)
    return LabelSheet(products, tuple(problems))


def read_grade_sheet(text: str) -> GradeSheet:
    grades: dict[Key, str] = {}
    unsettled: list[Key] = []
    ungraded: list[Key] = []
    problems: list[str] = []
    seen: set[Key] = set()
    for number, row in _rows(text, GRADE_COLUMNS, problems):
        key = (row["label"], row["item"])
        given = {column: _grade(row[column]) for column in ("grader_a", "grader_b", "agreed")}
        bad = [row[column] for column, value in given.items() if value is None]
        if not key[0] or key[1] not in ITEM_KEYS:
            problems.append(f"row {number}: {'no label' if not key[0] else f'unknown item {key[1]!r}'}")
        elif key in seen:
            problems.append(f"row {number}: {key[0]} {key[1]} is graded twice; the first row counts")
        elif bad:
            problems.append(f"row {number}: {bad[0]!r} is not fine, missing or unclear")
        else:
            seen.add(key)
            settled = given["agreed"] or (given["grader_a"] if given["grader_a"] == given["grader_b"] else "")
            if settled:
                grades[key] = settled
            elif given["grader_a"] and given["grader_b"]:
                unsettled.append(key)
            else:
                ungraded.append(key)
    return GradeSheet(grades, tuple(unsettled), tuple(ungraded), tuple(problems))


def wilson_range(hits: int, total: int, z: float = WILSON_Z) -> tuple[float, float] | None:
    """The 95% range of a rate of `hits` in `total` (Wilson's score interval). Unlike rate plus or minus twice
    its error, it stays between 0 and 1 and is honest for few items: 0 of 30 still gives up to 11%. None
    when there is nothing to count."""
    if total <= 0:
        return None
    rate, spread = hits / total, z * z / total
    centre = (rate + spread / 2) / (1 + spread)
    half = z * math.sqrt(rate * (1 - rate) / total + spread / (4 * total)) / (1 + spread)
    return max(0.0, centre - half), min(1.0, centre + half)


def compare(findings: Mapping[str, Sequence[Finding]], grades: Mapping[Key, str]) -> Score:
    """Line up each finding with its settled human grade; items without one are not scored."""
    return Score(tuple(Comparison(label, finding.key, grades[(label, finding.key)], finding.status)
                       for label, label_findings in findings.items() for finding in label_findings
                       if (label, finding.key) in grades))


def _grade(value: str) -> str | None:
    """'' for no grade, the grade for fine, missing or unclear (or f, m, u), None for anything else."""
    word = value.strip().lower()
    if not word:
        return ""
    return next((grade for grade in GRADES if word in (grade, grade[0])), None)


def _rows(text: str, columns: Sequence[str], problems: list[str]) -> Iterable[tuple[int, dict[str, str]]]:
    """Rows as stripped strings, numbered as a spreadsheet shows them (the header is row 1).

    Excel may save a byte order mark, use ';' between cells in some locales, and add rows of empty
    cells at the end; all three are taken in stride.
    """
    body = text.removeprefix("﻿")
    header = body.split("\n", 1)[0]
    reader = csv.DictReader(io.StringIO(body), delimiter=";" if header.count(";") > header.count(",") else ",")
    missing = [column for column in columns if column not in (reader.fieldnames or ())]
    if missing:
        problems.append(f"the sheet lacks the column(s) {', '.join(missing)}; start from the template")
        return []
    rows = ((number, {column: (row.get(column) or "").strip() for column in columns})
            for number, row in enumerate(reader, start=2))
    return [(number, values) for number, values in rows if any(values.values())]


def _csv(columns: Sequence[str], rows: Iterable[Sequence[str]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return out.getvalue()

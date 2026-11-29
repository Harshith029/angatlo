from dataclasses import replace

from conftest import GOOD_LABEL, PICKLE

from angatlo.fixes import sort_fixes
from angatlo.rules.label_rules import check_label


def test_fixes_are_sorted_into_four_groups():
    reading = replace(GOOD_LABEL, batch="", nutrients=(), nutrition_text="",
                      fssai_number="1362301000", storage="")
    plan = sort_fixes(check_label(reading, PICKLE))
    assert [f.key for f in plan.her_facts] == ["batch"]
    assert [f.key for f in plan.lab] == ["nutrition"]
    assert [f.key for f in plan.helper] == ["fssai"]
    assert [f.key for f in plan.drafts] == ["storage"]
    assert not plan.is_empty


def test_every_fix_says_what_to_do():
    reading = replace(GOOD_LABEL, batch="", storage="")
    plan = sort_fixes(check_label(reading, PICKLE))
    assert all(fix.action for fix in plan.all_fixes)


def test_a_clean_label_gives_an_empty_plan():
    plan = sort_fixes(check_label(GOOD_LABEL, PICKLE))
    assert plan.is_empty
    assert not plan.needs_retake


def test_unreadable_items_ask_for_a_retake_first():
    plan = sort_fixes(check_label(replace(GOOD_LABEL, batch="", unreadable=("batch",)), PICKLE))
    assert plan.needs_retake
    assert [f.key for f in plan.retake] == ["batch"]

"""The case codec: a case read back from storage is the case that was stored, field for field."""
import dataclasses
import json
from datetime import UTC, datetime
from types import MappingProxyType

import pytest
from test_runtime import finish_demo, make_world, run_demo

from angatlo.agent.state import Case, Fact, Source, Stage
from angatlo.models import Additive, LabelReading
from angatlo.runtime.case_codec import CodecError, decode_case, encode_case

# Every field away from its default, with values the label reader's own cleanup would change ("N/A",
# an unreadable list out of the usual order), so the codec cannot lean on it.
FULL_READING = LabelReading(
    food_name_front="Mango Pickle", ingredients=("Mango", "Gingelly oil"), ingredients_text="Mango, Gingelly oil",
    nutrition_text="Per 100 g: Energy 250 kcal", nutrients=("energy",), veg_mark="veg",
    additives=(Additive("Preservative", "sodium benzoate", "211"), Additive("", "citric acid", "")),
    address_prefix="Mfd. by", address_text="Lakshmi Foods, Guntur 522001", fssai_logo=True,
    fssai_number="20123456789012", net_quantity="500 g", mrp_text="MRP Rs 180", consumer_care="9876543210",
    batch="N/A", mfg_or_pack_date="Pkd 10/2026", use_by_or_expiry="Use by 04/2027", best_before="6 months",
    storage="Cool, dry place", allergen_statement="Contains: mustard", languages=("English", "తెలుగు"),
    unreadable=("net_qty", "address"),
)


def full_case() -> Case:
    return Case(case_id="c1", maker_id="919000000001", stage=Stage.ASKING, consent_version="v1", language="te-IN",
                photo_ids=("p1", "p2"), retakes=1, reading=FULL_READING, read_failures=1,
                facts=MappingProxyType({"fssai_number": Fact("20123456789012", Source.MAKER),
                                        "batch": Fact("B-14", Source.LABEL)}),
                pending="q_batch", proposed="B-14", misreads=2, open_handoffs=frozenset({"verify_fssai"}),
                done_handoffs=frozenset({"unreadable_label", "book_lab"}), label_hash="abc123", label_png="png-1",
                label_pdf="pdf-1", approvals=frozenset({"G1:abc123"}), validated_key="key-9", validator_retries=1,
                submission_ref="SANDBOX-1", quiet_until=datetime(2026, 12, 1, 6, 16, 50, tzinfo=UTC), version=7)


def test_the_full_case_leaves_no_field_at_its_default():
    """Guards the tests below: a field added to Case or LabelReading must be added here too."""
    for value, kind in ((full_case(), Case), (FULL_READING, LabelReading)):
        defaults = kind(case_id="c", maker_id="m") if kind is Case else kind()
        same = [item.name for item in dataclasses.fields(kind) if getattr(value, item.name) == getattr(defaults, item.name)]
        assert same == [], same


def test_every_field_comes_back_as_it_was_stored():
    assert decode_case(encode_case(full_case())) == full_case()


def test_a_new_case_comes_back_as_it_was_stored():
    case = Case(case_id="c2", maker_id="m2")
    assert decode_case(encode_case(case)) == case


def test_a_reading_with_nothing_seen_comes_back_as_it_was_stored():
    case = Case(case_id="c3", maker_id="m3", reading=LabelReading())
    assert decode_case(encode_case(case)) == case


def test_the_codec_writes_every_field_of_the_case():
    written = set(json.loads(encode_case(full_case()))) - {"v"}
    assert written == {item.name for item in dataclasses.fields(Case)}


def test_every_case_of_the_demo_conversation_comes_back_as_it_was_stored():
    world, saved = make_world(), []
    store_save = world.store.save

    def recording(case, expected_version):
        stored = store_save(case, expected_version)
        saved.append(stored)
        return stored

    world.store.save = recording
    finish_demo(world, run_demo(world))
    assert len(saved) > 20 and saved[-1].stage == Stage.SUBMITTED
    for case in saved:
        assert decode_case(encode_case(case)) == case


def test_a_case_stored_before_the_quiet_window_reads_back_without_one():
    """Version 1 bodies, written before 1 Dec, have no quiet_until: the cases already stored keep working."""
    body = json.loads(encode_case(full_case()))
    body.pop("quiet_until")
    body["v"] = 1
    assert decode_case(json.dumps(body)) == dataclasses.replace(full_case(), quiet_until=None)


def test_the_same_case_is_always_written_the_same_way():
    assert encode_case(full_case()) == encode_case(full_case())


def _with(**changes: object) -> str:
    body = json.loads(encode_case(full_case()))
    body.update(changes)
    return json.dumps(body)


def _with_reading(**changes: object) -> str:
    body = json.loads(encode_case(full_case()))
    body["reading"].update(changes)
    return json.dumps(body)


@pytest.mark.parametrize("text", [
    "{not json", "[]", json.dumps({"v": 99}), json.dumps({"v": 1}), _with(stage="dancing"), _with(retakes="1"),
    _with(retakes=True), _with(photo_ids="p1"), _with(facts={"batch": {"value": "B-1", "source": "rumour"}}),
    _with_reading(fssai_logo="yes"), _with_reading(ingredients="Mango"), _with_reading(additives=[{"name": "x"}]),
    _with_reading(batch=None), _with(quiet_until="soon"), _with(quiet_until=5),
], ids=["not-json", "not-an-object", "another-version", "fields-missing", "unknown-stage", "count-as-text",
        "count-as-flag", "list-as-text", "unknown-source", "flag-as-text", "texts-as-text", "additive-parts-missing",
        "reading-text-missing", "time-as-a-word", "time-as-a-number"])
def test_a_body_that_cannot_be_read_exactly_is_refused_not_guessed(text):
    with pytest.raises(CodecError):
        decode_case(text)

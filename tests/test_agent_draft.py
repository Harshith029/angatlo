from dataclasses import replace
from types import MappingProxyType

import pytest

from angatlo.agent.draft import contains_line, listing_facts, merge, mrp_of, product_of, quantity_only
from angatlo.agent.state import Case, Fact, Source
from angatlo.models import Additive, LabelReading, Product, Status
from angatlo.rules.allergens import ALLERGEN_WORDS, GLUTEN, declared_groups
from angatlo.rules.label_rules import check_label

PARTIAL = LabelReading(food_name_front="Sambar Podi", ingredients=("Coriander", "Red chilli", "Toor dal"),
                       veg_mark="veg", address_prefix="Manufactured by",
                       address_text="Sri Lakshmi Home Foods, 4-12 Temple Street, Guntur 522002",
                       net_quantity="200 g", mrp_text="MRP Rs 90", storage="Store in a cool, dry place",
                       languages=("Telugu",))

FACTS = {
    "category": "spice_mix", "fssai_number": "20123456789012", "consumer_care": "9876543210",
    "batch": "SP-261201-1", "packing_date": "2026-12-01", "shelf_life_days": "120",
}


def case_with(facts: dict[str, str], reading: LabelReading = PARTIAL) -> Case:
    return Case(case_id="c1", maker_id="m1", reading=reading,
                facts=MappingProxyType({k: Fact(v, Source.MAKER) for k, v in facts.items()}))


@pytest.mark.parametrize("answer, expected", [
    ("Acidity regulator INS 260 and preservative INS 211",
     (Additive("Acidity regulator", "", "260"), Additive("Preservative", "", "211"))),
    ("preservative (sodium benzoate, INS 211)", (Additive("Preservative", "sodium benzoate", "211"),)),
    ("I add sodium benzoate as preservative", (Additive("Preservative", "sodium benzoate", ""),)),
    ("Preservative E211", (Additive("Preservative", "", "211"),)),
    ("Preservative 211", (Additive("Preservative", "", "211"),)),
    ("preservative at 100 ppm (INS 211)", (Additive("Preservative", "", "211"),)),  # CodeRabbit, 5 Dec
    ("Emulsifier 322, E471", (Additive("Emulsifier", "", "322, 471"),)),  # CodeRabbit on #8: an unmarked first stays
    ("Preservative 250 ppm, INS 211", (Additive("Preservative", "", "211"),)),  # an amount before the number
    ("Acidity regulator INS 330, 1000 mg", (Additive("Acidity regulator", "", "330"),)),  # an amount listed after
    ("Acidity regulator INS 330, 100 gm", (Additive("Acidity regulator", "", "330"),)),  # review, 5 Dec: any unit
    ("Preservative INS 211, 250 grams", (Additive("Preservative", "", "211"),)),
    ("Preservative sodium benzoate 1000 INS 211",  # a marked number wins over a figure beside it
     (Additive("Preservative", "sodium benzoate", "211"),)),
    ("Antioxidant INS 300 L-ascorbic acid", (Additive("Antioxidant", "ascorbic acid", "300"),)),  # "L-" is no litre
    ("Preservative 100.5 ppm", (Additive("Preservative", "", ""),)),  # CodeRabbit on #8: a decimal is an amount
    ("Preservative INS 211, 100.5 ppm", (Additive("Preservative", "", "211"),)),
    ("Preservative 0.211", (Additive("Preservative", "", ""),)),  # CodeRabbit's re-check: so is the part of a decimal
    ("Preservative 0.211, INS 202", (Additive("Preservative", "", "202"),)),
    ("preservative:sodium benzoate:211", (Additive("Preservative", "sodium benzoate", "211"),)),
    ("citric acid", (Additive("", "citric acid", ""),)),  # no class: the label check asks for it
    ("I add something", ()),  # her other words never reach the label
    ("none", ()),
])
def test_her_additives_answer_is_read_by_class_name_and_number(answer, expected):
    assert merge(case_with({**FACTS, "additives": answer})).additives == expected


def test_the_additives_she_named_in_the_live_test_pass_the_label_check():
    """Live test, 1 Dec: she answered "Acidity regulator INS 260 and preservative INS 211" and confirmed it,
    yet her case went to a helper: the whole answer was taken as one additive's class, with no number."""
    case = case_with({**FACTS, "category": "pickle",
                      "ingredients": "Green mango, salt, rice bran oil, mustard, fenugreek, turmeric, "
                                     "acidity regulator INS 260, asafoetida, preservative INS 211",
                      "additives": "Acidity regulator INS 260 and preservative INS 211"})
    [additives] = [f for f in check_label(merge(case), product_of(case)) if f.key == "additives"]
    assert additives.status == Status.PRESENT


def test_additives_her_ingredients_declare_count_as_her_additives():
    """She declared each additive in her ingredients, by its class and INS number, as labels do."""
    case = case_with({**FACTS, "category": "pickle",
                      "ingredients": "Green mango, salt, acidity regulator INS 260, preservative INS 211"})
    merged = merge(case)
    assert merged.additives == (Additive("Acidity regulator", "", "260"), Additive("Preservative", "", "211"))
    [additives] = [f for f in check_label(merged, product_of(case)) if f.key == "additives"]
    assert additives.status == Status.PRESENT


@pytest.mark.parametrize("ingredients, expected", [
    ("Rice, salt, no added preservative", ()),  # a class with no name or number: she is asked, as before
    ("Chilli, natural colour (turmeric)", ()),
    ("Oil, emulsifier (INS 322, 471)", (Additive("Emulsifier", "", "322, 471"),)),  # one bracket, two numbers
    ("Mango, preservative INS 211 100 ppm", (Additive("Preservative", "", "211"),)),  # an amount is no number
    ("Rice, seasoning (preservative INS 211; acidity regulator INS 330)",  # CodeRabbit, 5 Dec
     (Additive("Preservative", "", "211"), Additive("Acidity regulator", "", "330"))),
], ids=["no-added", "class-with-spice", "bracketed-numbers", "amount-after-number", "two-in-one-bracket"])
def test_only_additives_her_ingredients_fully_declare_count_as_hers(ingredients, expected):
    """Review, 1 Dec: an additive with no name or number skipped her question and went to a helper."""
    assert merge(case_with({**FACTS, "ingredients": ingredients})).additives == expected


def test_an_ingredient_with_two_ins_numbers_in_brackets_stays_one_ingredient():
    """Planning, 2 Dec: her ingredients were split at every comma, so "Emulsifier (INS 322, 471)" became two."""
    merged = merge(case_with({**FACTS, "ingredients": "Oil, Emulsifier (INS 322, 471); Salt"}))
    assert merged.ingredients == ("Oil", "Emulsifier (INS 322, 471)", "Salt")
    assert merged.ingredients_text == "Oil, Emulsifier (INS 322, 471), Salt"


def test_her_own_additives_answer_wins_over_her_ingredients():
    case = case_with({**FACTS, "ingredients": "Mango, salt, preservative INS 211", "additives": "none"})
    assert merge(case).additives == ()


def test_her_facts_complete_the_label_so_every_rule_passes():
    case = case_with(FACTS)
    findings = check_label(merge(case), product_of(case))
    assert all(f.status in (Status.PRESENT, Status.NOT_NEEDED) for f in findings)


def test_packing_date_and_shelf_life_give_dates_in_day_month_year():
    merged = merge(case_with(FACTS))
    assert merged.mfg_or_pack_date == "Pkd: 01/12/2026"
    assert merged.use_by_or_expiry == "Use by: 31/03/2027"


def test_corrected_label_always_carries_english():
    assert "English" in merge(case_with(FACTS)).languages


def test_her_answer_overrides_what_the_photo_showed():
    merged = merge(case_with({**FACTS, "net_quantity": "250 g"}))
    assert merged.net_quantity == "250 g"


def test_mrp_fact_is_written_with_the_tax_words():
    assert merge(case_with({**FACTS, "mrp": "95"})).mrp_text == "MRP Rs 95 (incl. of all taxes)"


def test_no_category_means_no_product_yet():
    assert product_of(case_with({})) is None


def test_product_uses_her_shelf_life():
    assert product_of(case_with(FACTS)) == Product(name="Sambar Podi", category="spice_mix", shelf_life_days=120)


@pytest.mark.parametrize("days", ["²", "3²"])
def test_a_shelf_life_that_is_not_plain_digits_is_left_out_instead_of_crashing(days):
    """Code review, 6 Dec: "²" passes str.isdigit(), but int() refuses it."""
    case = case_with({**FACTS, "shelf_life_days": days})
    without = case_with({name: value for name, value in FACTS.items() if name != "shelf_life_days"})
    assert product_of(case).shelf_life_days is None
    assert merge(case).use_by_or_expiry == merge(without).use_by_or_expiry


def test_contains_line_declares_every_group_it_names():
    for group in ALLERGEN_WORDS:
        assert declared_groups(contains_line(frozenset({group}))) == frozenset({group})


@pytest.mark.parametrize("printed", [
    "NET WEIGHT: 200 g", "Net Wt. 200 g", "Net Qty: 200 g", "NETWT 200 g", "200 g", "net-weight: 200 g",
    "Nett Wt 200 g", "Weight: 200 g", "Net 200 g", "Net weight:\n200 g",
])
def test_her_label_and_listing_show_the_net_quantity_without_her_packs_heading(printed):
    """Live run, 4 Dec: the reader copies the quantity as printed ("NET WEIGHT: 200 g"), so her label said "Net
    quantity: NET WEIGHT: 200 g", and her listing would have been named "Sambar Podi NET WEIGHT: 200 g"."""
    case = case_with(FACTS, replace(PARTIAL, net_quantity=printed))
    assert (merge(case).net_quantity, listing_facts(case)["name"]) == ("200 g", "Sambar Podi 200 g")


@pytest.mark.parametrize("printed", ["NET WEIGHT", "500 g (net weight)", "Netherlands 200 g", "Massala 200 g"])
def test_only_a_whole_heading_at_the_start_is_taken_off_the_quantity(printed):
    """A heading with nothing after it stays as printed, and so does a word that only starts like one."""
    assert quantity_only(printed) == printed


def test_listing_facts_use_the_ondc_category_and_month_year():
    facts = listing_facts(case_with({**FACTS, "selling_price": "85"}))
    assert facts["category_id"] == "Masala & Seasoning"
    assert facts["month_year_of_packing"] == "12/2026"
    assert facts["mrp"] == "90"
    assert facts["price"] == "85"
    assert facts["additives"] == "NA"


def test_the_contains_line_names_the_group_found_and_never_a_food_that_was_not_there():
    """BUG-10: oats printed as "wheat (gluten)" and crab as "crustaceans (prawn)", claims no one had made."""
    line = contains_line(frozenset({GLUTEN, "crustaceans"}))
    assert "wheat" not in line and "prawn" not in line
    assert "cereals containing gluten" in line and "crustaceans" in line
    assert declared_groups(line) == frozenset({GLUTEN, "crustaceans"})


# ---------- BUG-06: dates already printed on her pack count for her batch and her listing ----------

PRINTED = replace(PARTIAL, batch="B-14", mfg_or_pack_date="Pkd: 01/12/2026", use_by_or_expiry="Use by: 31/03/2027")


def test_a_full_printed_packing_date_gives_the_listing_its_month_and_the_batch_its_dates():
    from angatlo.agent.planner import batch_of
    case = case_with({"category": "pickle"}, PRINTED)
    assert listing_facts(case)["month_year_of_packing"] == "12/2026"
    kept = batch_of(case)
    assert (kept.batch, kept.packed_on, kept.shelf_life_days) == ("B-14", "2026-12-01", 120)


def test_a_month_only_printed_date_gives_the_listing_its_month_and_never_an_invented_day():
    from angatlo.agent.planner import batch_of
    case = case_with({"category": "pickle"}, replace(PRINTED, mfg_or_pack_date="Pkd 10/2026",
                                                     use_by_or_expiry="Use by 04/2027"))
    assert listing_facts(case)["month_year_of_packing"] == "10/2026"
    assert batch_of(case) is None


def test_the_date_she_gave_wins_over_the_printed_one():
    case = case_with({"category": "pickle", "packing_date": "2026-11-05", "shelf_life_days": "60"}, PRINTED)
    assert listing_facts(case)["month_year_of_packing"] == "11/2026"


@pytest.mark.parametrize("printed, mrp", [
    ("MRP ₹1,250/-", "1250"), ("MRP Rs. 1,00,000", "100000"), ("एमआरपी ₹१,२५०", "1250"), ("MRP Rs 90.50", "90.50"),
    ("MRP Rs. 90/- (incl. of all taxes)", "90"),
])
def test_an_mrp_printed_with_commas_is_read_whole(printed, mrp):
    """14 Dec: "MRP ₹1,250" was read as Rs 1, so every price she gave was "more than the MRP on your label"."""
    assert mrp_of(Case(maker_id="m1", case_id="c1", reading=replace(PARTIAL, mrp_text=printed))) == mrp


@pytest.mark.parametrize("printed", ["MRP Rs 2,50", "MRP ₹95.5.0"])
def test_an_mrp_printed_in_part_is_not_read_as_a_smaller_price(printed):
    """CodeRabbit on #16: "Rs 2,50" was read as Rs 2, and every price she gave was then "above the MRP"."""
    assert mrp_of(Case(maker_id="m1", case_id="c1", reading=replace(PARTIAL, mrp_text=printed))) == ""


@pytest.mark.parametrize("printed, batch", [
    ("Batch No. B-14", "B-14"), ("B.No. 12", "12"), ("BATCH NO.: SP-1", "SP-1"), ("Lot number 7", "7"),
    ("Batch: 7A", "7A"), ("Batch Code - X1", "X1"), ("B-14", "B-14"), ("Lot 5", "Lot 5"), ("BN22", "BN22"),
    ("NO14", "NO14"),
])
def test_a_batch_heading_on_her_pack_is_not_printed_twice(printed, batch):
    """Her label and the listing message write "Batch" themselves, so it read "Batch No.: Batch No. B-14"."""
    case = Case(maker_id="m1", case_id="c1", reading=replace(PARTIAL, batch=printed))
    assert merge(case).batch == batch

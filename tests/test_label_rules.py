from dataclasses import replace
from datetime import date

import pytest
from conftest import GOOD_LABEL, PICKLE

from angatlo.models import Additive, FixKind, Product, Status
from angatlo.rules.items import ITEM_KEYS
from angatlo.rules.label_rules import check_label
from angatlo.rules.nutrition_values import nutrition_problems, read_values
from angatlo.rules.printed_dates import printed_date


def finding(reading, key, product=PICKLE):
    return next(f for f in check_label(reading, product) if f.key == key)


def test_returns_one_finding_per_item_in_a_fixed_order():
    findings = check_label(GOOD_LABEL, PICKLE)
    assert tuple(f.key for f in findings) == ITEM_KEYS
    assert len(ITEM_KEYS) == 15


def test_a_complete_pickle_label_passes_every_item():
    statuses = {f.key: f.status for f in check_label(GOOD_LABEL, PICKLE)}
    assert statuses["additives"] == Status.NOT_NEEDED
    assert statuses["allergens"] == Status.NOT_NEEDED
    assert all(s in (Status.PRESENT, Status.NOT_NEEDED) for s in statuses.values())


def test_every_finding_cites_its_regulation():
    assert all(f.rule.startswith("Reg ") for f in check_label(GOOD_LABEL, PICKLE))


def test_missing_name_on_front_is_missing():
    assert finding(replace(GOOD_LABEL, food_name_front=""), "name_front").status == Status.MISSING


def test_missing_batch_number_is_her_fact():
    f = finding(replace(GOOD_LABEL, batch=""), "batch")
    assert f.status == Status.MISSING
    assert f.fix_kind == FixKind.HER_FACT
    assert f.rule == "Reg 5(9)"


def test_fssai_number_with_ten_readable_digits_is_unclear_and_goes_to_a_helper():
    f = finding(replace(GOOD_LABEL, fssai_number="1362301000"), "fssai")
    assert f.status == Status.UNCLEAR
    assert "10 of 14" in f.note
    assert f.fix_kind == FixKind.HELPER


def test_fssai_number_without_logo_is_missing():
    f = finding(replace(GOOD_LABEL, fssai_logo=False), "fssai")
    assert f.status == Status.MISSING
    assert "logo" in f.note


def test_no_fssai_number_at_all_is_missing():
    assert finding(replace(GOOD_LABEL, fssai_number="", fssai_logo=False), "fssai").status == Status.MISSING


def test_spice_powder_needs_no_nutrition_table():
    spice = Product(name="Chilli powder", category="spice", single_ingredient=True)
    reading = replace(GOOD_LABEL, nutrients=(), nutrition_text="")
    assert finding(reading, "nutrition", spice).status == Status.NOT_NEEDED


def test_chaat_masala_still_needs_a_nutrition_table():
    masala = Product(name="Chaat masala", category="sprinkler_masala")
    reading = replace(GOOD_LABEL, nutrients=(), nutrition_text="")
    f = finding(reading, "nutrition", masala)
    assert f.status == Status.MISSING
    assert f.fix_kind == FixKind.LAB


def test_partial_nutrition_table_names_what_is_missing():
    f = finding(replace(GOOD_LABEL, nutrients=("energy", "protein")), "nutrition")
    assert f.status == Status.MISSING
    assert "carbohydrate" in f.note and "fat" in f.note


@pytest.mark.parametrize("names", [
    ("ENERGY (kcal)", "PROTEIN (g)", "CARBOHYDRATE (g)", "TOTAL SUGAR (g)", "TOTAL FAT (g)"),
    ("Energy Value (kcal)", "Protein (g)", "Carbohydrate (g)", "Total Sugars (g)", "Total Fat (g)"),
    ("Energy, Kcal", "Protein, g", "Carbohydrate, g", "Sugars, g", "Fat, g"),
    ("Calories", "Protein / Protéines", "Carbohydrate / Glucides", "Sugars / Sucres", "Fat / Lipides"),
    ("*Energy", "Protein", "Total Carbohydrates", "of which Sugar", "Fat, Total"),
    ("Energy", "Protein", "Carbs", "Sugars", "Fat"),
], ids=["units", "energy-value", "units-after-a-comma", "two-languages", "other-wordings", "short-names"])
def test_a_nutrient_counts_however_the_table_words_it(names):
    assert finding(replace(GOOD_LABEL, nutrients=names), "nutrition").status == Status.PRESENT


@pytest.mark.parametrize(("part", "lacks"), [
    ("Sugar alcohols (polyols)", "sugars"),
    ("Reducing sugars", "sugars"),
    ("Omega-3 Fat", "fat"),
    ("Fat soluble vitamins", "fat"),
    ("Calories from fat", "energy"),
])
def test_a_part_or_kind_of_a_nutrient_does_not_stand_in_for_its_total(part, lacks):
    rows = {"energy": "Energy (kcal)", "protein": "Protein (g)", "carbohydrate": "Carbohydrate (g)",
            "sugars": "Total Sugars (g)", "fat": "Total Fat (g)"}
    names = (*(row for nutrient, row in rows.items() if nutrient != lacks), part)
    f = finding(replace(GOOD_LABEL, nutrients=names), "nutrition")
    assert f.status == Status.MISSING
    assert f.note == f"The table lacks: {lacks}."


def test_a_table_given_only_per_serving_cannot_pass():
    per_serving = ("Nutrition Facts. Serving size 2 pieces (24 g): Calories 75.8, Fat 0.52 g, Carbohydrate 11.7 g, "
                   "Sugars 0.26 g, Protein 4.46 g")
    f = finding(replace(GOOD_LABEL, nutrition_text=per_serving), "nutrition")
    assert f.status == Status.UNCLEAR and "100 g" in f.note


@pytest.mark.parametrize("text", ["NUTRITIONAL INFORMATION PER 100g: Energy 250 kcal",
                                  "Nutritional Information | Per (100g) | Energy 250 kcal",
                                  "Per 100 g: Energy 250 kcal", "Values per 100 ml: Energy 250 kcal",
                                  "As per 100gm: Energy 250 kcal", "Energy kcal/100 g: 250"])
def test_a_table_per_100_g_or_ml_counts_however_it_is_written(text):
    assert finding(replace(GOOD_LABEL, nutrition_text=text), "nutrition").status == Status.PRESENT


@pytest.mark.parametrize("text", ["Pack size 100 g. Serving size 25 g. Nutrition values per serving: Energy 120 kcal",
                                  "Net weight: 100 g | Per serve (20 g): Energy 104 kcal"])
def test_a_100_g_pack_size_is_not_a_per_100_g_table(text):
    assert finding(replace(GOOD_LABEL, nutrition_text=text), "nutrition").status == Status.UNCLEAR


def test_a_total_row_that_describes_its_parts_still_counts():
    names = ("Energy (kcal)", "Protein (g)", "Carbohydrate (g)", "Total Sugars (including added sugars)",
             "Total Fat (of which saturated fat 1.4 g)")
    assert finding(replace(GOOD_LABEL, nutrients=names), "nutrition").status == Status.PRESENT


@pytest.mark.parametrize(("part", "lacks"), [("Fat (saturated)", "fat"), ("Fat (trans)", "fat"),
                                             ("Sugars (added)", "sugars")])
def test_a_part_named_in_brackets_does_not_stand_in_for_its_total(part, lacks):
    rows = {"energy": "Energy (kcal)", "protein": "Protein (g)", "carbohydrate": "Carbohydrate (g)",
            "sugars": "Total Sugars (g)", "fat": "Total Fat (g)"}
    names = (*(row for nutrient, row in rows.items() if nutrient != lacks), part)
    f = finding(replace(GOOD_LABEL, nutrients=names), "nutrition")
    assert f.status == Status.MISSING and f.note == f"The table lacks: {lacks}."


def test_a_table_whose_basis_cannot_be_seen_is_unclear():
    assert finding(replace(GOOD_LABEL, nutrition_text=""), "nutrition").status == Status.UNCLEAR


def test_added_sugars_and_saturated_fat_do_not_stand_in_for_sugars_and_fat():
    names = ("Energy (kcal)", "Protein (g)", "Carbohydrate (g)", "Added Sugars (g)", "Saturated Fat (g)",
             "Trans Fat (g)", "MUFA (g)")
    f = finding(replace(GOOD_LABEL, nutrients=names), "nutrition")
    assert f.status == Status.MISSING
    assert f.note == "The table lacks: sugars, fat."


def test_single_ingredient_food_needs_no_ingredient_list():
    flour = Product(name="Ragi flour", category="flour", single_ingredient=True)
    assert finding(replace(GOOD_LABEL, ingredients=()), "ingredients", flour).status == Status.NOT_NEEDED


def test_missing_ingredient_list_is_her_fact():
    f = finding(replace(GOOD_LABEL, ingredients=(), ingredients_text=""), "ingredients")
    assert f.status == Status.MISSING
    assert f.fix_kind == FixKind.HER_FACT


def test_no_veg_mark_is_missing():
    assert finding(replace(GOOD_LABEL, veg_mark=""), "veg_mark").status == Status.MISSING


def test_additive_without_name_or_ins_number_is_missing():
    reading = replace(GOOD_LABEL, additives=(Additive(functional_class="Preservative"),))
    f = finding(reading, "additives")
    assert f.status == Status.MISSING
    assert "Preservative" in f.note


def test_additive_with_class_and_ins_number_passes():
    reading = replace(GOOD_LABEL, additives=(Additive(functional_class="Preservative", ins="211"),))
    assert finding(reading, "additives").status == Status.PRESENT


def test_additive_without_its_class_is_missing():
    reading = replace(GOOD_LABEL, additives=(Additive(name="sodium benzoate"),))
    assert finding(reading, "additives").status == Status.MISSING


def test_address_without_pin_code_is_unclear():
    reading = replace(GOOD_LABEL, address_text="Lakshmi Foods, Main Road, Guntur")
    f = finding(reading, "address")
    assert f.status == Status.UNCLEAR
    assert "PIN" in f.note


@pytest.mark.parametrize("address", [
    "Nestle India Ltd., World Trade Centre, Barakhamba Lane, New Delhi - 110 001",
    "Empire Spices, Ghatkopar (E), Mumbai (MH)-400075.",
    "Nestle India Ltd., Barakhamba Lane, New Delhi - 110 001, India.",
], ids=["with-a-space", "after-a-hyphen", "space-then-country"])
def test_a_pin_code_counts_with_or_without_a_space(address):
    assert finding(replace(GOOD_LABEL, address_text=address), "address").status == Status.PRESENT


@pytest.mark.parametrize("address", [
    "Lakshmi Foods, Shop No. 101-102, Main Road, Guntur",
    "Lakshmi Foods, Survey No. 052001, Main Road, Guntur",
    "Lakshmi Foods, Shop 101 102, Main Road, Guntur",
    "Lakshmi Foods, Main Road, Guntur. Toll free 1800 123 456",
    "Lakshmi Foods, Main Road, Guntur. Ph 040 234567",
], ids=["two-shop-numbers", "starts-with-zero", "two-numbers-and-a-space", "toll-free-number", "phone-number"])
def test_numbers_that_cannot_be_a_pin_code_do_not_count(address):
    assert finding(replace(GOOD_LABEL, address_text=address), "address").status == Status.UNCLEAR


def test_address_without_manufactured_by_words_is_missing():
    assert finding(replace(GOOD_LABEL, address_prefix=""), "address").status == Status.MISSING


def test_net_quantity_without_a_unit_is_missing():
    f = finding(replace(GOOD_LABEL, net_quantity="500"), "net_qty")
    assert f.status == Status.MISSING
    assert "unit" in f.note


def test_mrp_without_tax_words_passes_with_a_note():
    f = finding(replace(GOOD_LABEL, mrp_text="MRP Rs 180"), "mrp")
    assert f.status == Status.PRESENT
    assert "inclusive of all taxes" in f.note


def test_missing_mrp_is_her_fact():
    f = finding(replace(GOOD_LABEL, mrp_text=""), "mrp")
    assert f.status == Status.MISSING
    assert f.fix_kind == FixKind.HER_FACT


def test_missing_consumer_care_is_missing():
    assert finding(replace(GOOD_LABEL, consumer_care=""), "consumer_care").status == Status.MISSING


def test_email_counts_as_consumer_care():
    reading = replace(GOOD_LABEL, consumer_care="care@lakshmifoods.in")
    assert finding(reading, "consumer_care").status == Status.PRESENT


def test_best_before_alone_is_not_enough_and_needs_a_lab():
    reading = replace(GOOD_LABEL, use_by_or_expiry="", best_before="Best before 6 months")
    f = finding(reading, "dates")
    assert f.status == Status.MISSING
    assert f.fix_kind == FixKind.LAB
    assert "Best before" in f.note


def test_missing_packing_date_is_her_fact():
    f = finding(replace(GOOD_LABEL, mfg_or_pack_date=""), "dates")
    assert f.status == Status.MISSING
    assert f.fix_kind == FixKind.HER_FACT


@pytest.mark.parametrize("packed, use_by", [
    ("Pkd 12/2026", "Use by 10/2026"),  # BUG-07: expiry before packing was "present"
    ("Pkd: 01/12/2026", "Use by: 01/12/2026"),
    ("Packed 5 Dec 2026", "Expiry 4 Dec 2026"),
    ("Pkd 2026-12-01", "Exp 2026-11-01"),
])
def test_printed_dates_that_cannot_both_be_true_are_not_clear(packed, use_by):
    f = finding(replace(GOOD_LABEL, mfg_or_pack_date=packed, use_by_or_expiry=use_by), "dates")
    assert f.status == Status.UNCLEAR and "before" in f.note


@pytest.mark.parametrize("packed, use_by", [
    ("Pkd 10/2026", "Use by 04/2027"), ("Pkd: 01/12/2026", "Use by: 31/03/2027"),
    ("Packed on the day", "Use by 04/2027"),  # a date it cannot read is never called wrong
    ("Pkd 12/2026", "Use by 12/2026"),  # the same month: a month-only expiry runs to its end
])
def test_printed_dates_in_order_or_unreadable_stay_present(packed, use_by):
    assert finding(replace(GOOD_LABEL, mfg_or_pack_date=packed, use_by_or_expiry=use_by), "dates").status \
        == Status.PRESENT


def test_food_that_keeps_seven_days_or_less_may_skip_the_packing_date():
    fresh = Product(name="Murukku", category="snack", shelf_life_days=5)
    assert finding(replace(GOOD_LABEL, mfg_or_pack_date=""), "dates", fresh).status == Status.PRESENT


def test_tiny_pack_may_skip_the_packing_date():
    tiny = Product(name="Masala sachet", category="spice_mix", tiny_pack=True, small_pack=True)
    assert finding(replace(GOOD_LABEL, mfg_or_pack_date=""), "dates", tiny).status == Status.PRESENT


def test_missing_storage_words_are_a_draft_to_confirm():
    f = finding(replace(GOOD_LABEL, storage=""), "storage")
    assert f.status == Status.UNCLEAR
    assert f.fix_kind == FixKind.DRAFT


def test_wheat_without_a_contains_line_is_missing():
    reading = replace(GOOD_LABEL, ingredients=GOOD_LABEL.ingredients + ("Wheat flour",))
    f = finding(reading, "allergens")
    assert f.status == Status.MISSING
    assert "cereals containing gluten" in f.note
    assert f.fix_kind == FixKind.DRAFT


def test_contains_line_that_covers_the_allergen_passes():
    reading = replace(GOOD_LABEL, ingredients=GOOD_LABEL.ingredients + ("Wheat flour",),
                      allergen_statement="Contains: wheat")
    assert finding(reading, "allergens").status == Status.PRESENT


def test_sulphite_preservative_needs_an_amount_check():
    reading = replace(GOOD_LABEL, ingredients=GOOD_LABEL.ingredients + ("Preservative (INS 223)",))
    f = finding(reading, "allergens")
    assert f.status == Status.UNCLEAR
    assert "10 mg/kg" in f.note


def test_product_that_is_itself_the_allergen_needs_no_contains_line():
    peanuts = Product(name="Roasted peanuts", category="snack", single_ingredient=True)
    reading = replace(GOOD_LABEL, ingredients=("Peanuts",))
    assert finding(reading, "allergens", peanuts).status == Status.NOT_NEEDED


def test_label_only_in_telugu_fails_the_language_rule():
    assert finding(replace(GOOD_LABEL, languages=("Telugu",)), "language").status == Status.MISSING


def test_hindi_counts_for_the_language_rule():
    assert finding(replace(GOOD_LABEL, languages=("Hindi", "Kannada")), "language").status == Status.PRESENT


def test_unreadable_item_asks_for_a_clearer_photo():
    f = finding(replace(GOOD_LABEL, batch="", unreadable=("batch",)), "batch")
    assert f.status == Status.UNCLEAR
    assert "clearer photo" in f.note


def test_an_additive_named_only_in_the_ingredients_cannot_pass():
    reading = replace(GOOD_LABEL, ingredients=("Mango", "Salt", "Sodium benzoate (INS 211)"), additives=())
    f = finding(reading, "additives")
    assert f.status == Status.UNCLEAR and "class" in f.note


def test_plain_ingredients_need_no_additive_declaration():
    reading = replace(GOOD_LABEL, ingredients=("Mango", "Mustard", "Chilli", "Salt", "Sesame oil"), additives=())
    assert finding(reading, "additives").status == Status.NOT_NEEDED


@pytest.mark.parametrize(("written", "named"), [
    ("Sodium Bicarbonate", "sodium bicarbonate"), ("Citric Acid", "citric acid"), ("Sodium Benzoate", "sodium benzoate"),
    ("Monosodium Glutamate", "monosodium glutamate"), ("Guar Gum", "guar gum"),
    ("Potassium Metabisulphite", "potassium metabisulphite"), ("Tartrazine", "tartrazine"),
    ("Ascorbic Acid", "ascorbic acid"), ("Sodium Bi-carbonate", "sodium bi carbonate"),
    ("Mono and Diglycerides", "diglycerides"), ("KMS", "kms"), ("Calcium Chloride", "calcium chloride"),
])
def test_an_additive_named_without_its_class_cannot_pass(written, named):
    reading = replace(GOOD_LABEL, ingredients=("Black gram flour", "Asafoetida", written, "Edible vegetable oil"),
                      additives=())
    f = finding(reading, "additives")
    assert f.status == Status.MISSING
    assert named in f.note and "class" in f.note


@pytest.mark.parametrize("entry", ["Sweetener (Sucralose)", "Colour (Caramel)", "Gelling agent (Pectin)",
                                   "Humectant (Glycerol)", "Firming agent (Calcium chloride)"])
def test_any_additive_class_marks_an_additive_to_declare(entry):
    """The ingredients declare an additive the reader left out of its list: the rules cannot tell which
    is right, so the item is unclear and a person checks it."""
    reading = replace(GOOD_LABEL, ingredients=("Mango", "Salt", entry), additives=())
    assert finding(reading, "additives").status == Status.UNCLEAR


def test_additives_grouped_under_one_class_pass_when_declared_by_number():
    reading = replace(GOOD_LABEL, ingredients=("Rice flour", "Thickener (Guar gum", "Xanthan gum)"),
                      additives=(Additive(functional_class="Thickener", ins="412"),
                                 Additive(functional_class="Thickener", ins="415")))
    assert finding(reading, "additives").status == Status.PRESENT


def test_a_named_additive_inside_a_compound_ingredient_cannot_pass():
    reading = replace(GOOD_LABEL, ingredients=("Mango", "Seasoning (Salt, Acidity regulator (INS 330), Citric acid)"),
                      additives=(Additive(functional_class="Acidity regulator", ins="330"),))
    f = finding(reading, "additives")
    assert f.status == Status.MISSING and "citric acid" in f.note


def test_a_class_before_a_bracketed_note_still_declares_the_additive():
    reading = replace(GOOD_LABEL, ingredients=("Mango", "Salt", "Preservative (Class II) Sodium benzoate"),
                      additives=(Additive(functional_class="Preservative", ins="211"),))
    assert finding(reading, "additives").status == Status.PRESENT


def test_additives_cannot_pass_when_the_ingredients_could_not_be_read():
    reading = replace(GOOD_LABEL, ingredients=("Salt", "Chilli"), additives=(), unreadable=("ingredients",))
    f = finding(reading, "additives")
    assert f.status == Status.UNCLEAR and f.retake


def test_a_bare_class_beside_declared_additives_cannot_pass():
    reading = replace(GOOD_LABEL, ingredients=("Salt", "Preservative", "Acidity regulator (citric acid)"),
                      additives=(Additive(functional_class="Acidity regulator", name="citric acid", ins="330"),))
    f = finding(reading, "additives")
    assert f.status == Status.MISSING and "preservative" in f.note


@pytest.mark.parametrize(("ingredients", "declared"), [
    (("Salt", "Preservative"), (Additive(functional_class="Preservative"),)),
    (("Salt", "Preservative"), ()),
    (("Salt", "Sodium benzoate"), (Additive(name="Sodium benzoate"),)),
    (("Salt", "Sodium benzoate"), ()),
], ids=["bare-class-read-as-an-additive", "bare-class-only-in-the-ingredients", "unclassed-read-as-an-additive",
        "unclassed-only-in-the-ingredients"])
def test_an_incomplete_additive_is_missing_however_the_reader_reports_it(ingredients, declared):
    """The grading guide: an additive without its class, or a class without the name or number, is
    missing, even when it is written inside the ingredient list."""
    reading = replace(GOOD_LABEL, ingredients=ingredients, additives=declared)
    assert finding(reading, "additives").status == Status.MISSING


@pytest.mark.parametrize(("entry", "declared"), [
    ("Flavour enhancer (635)", Additive(functional_class="Flavour enhancer", ins="635")),
    ("Colour (150d)", Additive(functional_class="Colour", ins="150d")),
    ("Contains permitted class II preservative (INS 211)", Additive(functional_class="Preservative", ins="211")),
    ("Acidity regulator: citric acid", Additive(functional_class="Acidity regulator", name="citric acid")),
    ("Colour (Beetroot red)", Additive(functional_class="Colour", name="Beetroot red")),
], ids=["bare-number", "number-and-letter", "class-ii-statement", "after-a-colon", "a-name-we-do-not-list"])
def test_a_class_with_its_name_or_number_beside_it_passes(entry, declared):
    reading = replace(GOOD_LABEL, ingredients=("Mango", "Salt", entry), additives=(declared,))
    assert finding(reading, "additives").status == Status.PRESENT


def test_lactic_acid_bacteria_are_not_an_additive():
    reading = replace(GOOD_LABEL, ingredients=("Rice", "Black gram", "Lactic acid bacteria", "Salt"), additives=())
    assert finding(reading, "additives").status == Status.NOT_NEEDED


def test_a_declared_additive_covers_its_other_names():
    reading = replace(GOOD_LABEL, ingredients=("Rice flour", "Baking soda", "Salt"),
                      additives=(Additive(functional_class="Raising agent", name="Sodium bicarbonate"),))
    assert finding(reading, "additives").status == Status.PRESENT


def test_an_additive_named_beside_declared_ones_cannot_pass():
    reading = replace(GOOD_LABEL, ingredients=("Mango", "Salt", "Citric acid", "Preservative (INS 211)"),
                      additives=(Additive(functional_class="Preservative", ins="211"),))
    f = finding(reading, "additives")
    assert f.status == Status.MISSING and "citric acid" in f.note


def test_additives_declared_under_their_class_pass():
    reading = replace(GOOD_LABEL, ingredients=("Rice flour", "Thickener (Guar gum", "Xanthan gum)",
                                               "Raising agent (Sodium bicarbonate)"),
                      additives=(Additive(functional_class="Thickener", name="Guar gum"),
                                 Additive(functional_class="Thickener", name="Xanthan gum"),
                                 Additive(functional_class="Raising agent", name="Sodium bicarbonate")))
    assert finding(reading, "additives").status == Status.PRESENT


def test_salts_and_sour_ingredients_are_not_taken_for_additives():
    reading = replace(GOOD_LABEL, ingredients=("Mango", "Iodised salt", "Black salt", "Rock salt", "Vinegar",
                                               "Lemon juice", "Tamarind"), additives=())
    assert finding(reading, "additives").status == Status.NOT_NEEDED


def test_a_partly_read_item_is_a_retake_even_if_what_was_read_would_pass():
    f = finding(replace(GOOD_LABEL, unreadable=("batch",)), "batch")
    assert f.status == Status.UNCLEAR and f.retake


def test_allergens_cannot_pass_when_the_ingredients_could_not_be_read():
    f = finding(replace(GOOD_LABEL, ingredients=(), unreadable=("ingredients",)), "allergens")
    assert f.status == Status.UNCLEAR and f.retake


def test_an_exemption_from_the_product_itself_stands_even_if_that_part_was_unreadable():
    spice = Product(name="Chilli powder", category="spice")
    f = finding(replace(GOOD_LABEL, unreadable=("nutrition",)), "nutrition", spice)
    assert f.status == Status.NOT_NEEDED and not f.retake


def test_small_pack_note_for_items_that_may_go_on_the_outer_pack():
    small = Product(name="Pickle sachet", category="pickle", small_pack=True)
    f = finding(replace(GOOD_LABEL, batch=""), "batch", small)
    assert f.status == Status.MISSING
    assert "Reg 8(1)" in f.note


# ---------- BUG-11: the numbers in a nutrition table are checked, not only its words ----------

GOOD_VALUES = "Per 100 g: Energy 250 kcal, Protein 2 g, Carbohydrate 10 g, Total sugars 1 g, Total fat 22 g"


@pytest.mark.parametrize("text", ["Per 100 g: Energy, Protein, Carbohydrate, Total sugars, Total fat",
                                  "NUTRITIONAL INFORMATION PER 100g", "Nutritional Information | Per (100g) |"])
def test_a_table_with_the_right_words_and_no_numbers_is_not_clear(text):
    f = finding(replace(GOOD_LABEL, nutrition_text=text), "nutrition")
    assert f.status == Status.UNCLEAR and "value" in f.note


@pytest.mark.parametrize("text, problem", [
    (GOOD_VALUES.replace("Protein 2 g", "Protein 120 g"), "more than 100 g"),
    (GOOD_VALUES.replace("Total sugars 1 g", "Total sugars 30 g"), "sugars"),
    (GOOD_VALUES + ", Saturated fat 30 g", "saturated"),
    (GOOD_VALUES + ", Trans fat 30 g", "trans"),
    (GOOD_VALUES.replace("250 kcal", "900 kcal"), "energy"),
    (GOOD_VALUES.replace("250 kcal", "25 kcal"), "energy"),
    ("Per 100 g: Energy 250 kcal, Protein 50 g, Carbohydrate 50 g, Total fat 50 g", "more than 100 g"),
    ("Per 100 g: Energy 1500 kcal, Total fat 22 g", "energy"),
])
def test_values_that_cannot_be_right_are_not_clear_never_fine(text, problem):
    f = finding(replace(GOOD_LABEL, nutrition_text=text), "nutrition")
    assert f.status == Status.UNCLEAR and problem in f.note.lower()


@pytest.mark.parametrize("text", [
    GOOD_VALUES,
    GOOD_VALUES.replace("250 kcal", "1046 kJ"),  # the same energy in kilojoules
    GOOD_VALUES + ", Saturated fat 8 g, Trans fat 0 g",
    GOOD_VALUES.replace("250 kcal", "300 kcal"),  # fibre and rounding: the tolerance is wide
    "Per 100 g: Energy=250 kcal; Protein=2 g; Carbohydrate=10 g; Total sugars=1 g; Total fat=22 g",
])
def test_ordinary_values_stay_present(text):
    assert finding(replace(GOOD_LABEL, nutrition_text=text), "nutrition").status == Status.PRESENT


def test_there_are_still_fifteen_label_checks():
    assert len(check_label(GOOD_LABEL, PICKLE)) == 15


def test_energy_named_in_kilojoules_in_its_row_name_is_not_read_as_kcal():
    text = "Per 100 g: Energy (kJ) 1046, Protein 2 g, Carbohydrate 10 g, Total sugars 1 g, Total fat 22 g"
    assert finding(replace(GOOD_LABEL, nutrition_text=text), "nutrition").status == Status.PRESENT


# ---------- code review of #14, 14 Dec ----------

def nutrition(text):
    return finding(replace(GOOD_LABEL, nutrition_text=text), "nutrition")


@pytest.mark.parametrize("text", [
    "Per 100 g: Energy 1,046 kJ; Protein 2 g; Carbohydrate 10 g; Total sugars 1 g; Total fat 22 g",
    "Per 100 g: Energy=1,046 kJ; Protein=2,000 mg; Carbohydrate=10,000 mg; Total sugars=1,000 mg; Total fat=22,000 mg",
    "Per 100 g: Energy १,०४६ kJ, Protein २ g, Carbohydrate १० g, Total sugars १ g, Total fat २२ g",
])
def test_a_value_with_thousands_commas_is_read_whole(text):
    """"Energy 1,046 kJ" was read as 1, which does not fit the rest of the table."""
    f = nutrition(text)
    assert f.status == Status.PRESENT, f.note
    values = read_values(text)
    assert [round(values[name]) for name in ("energy", "protein", "carbohydrate", "sugars", "fat")] == [250, 2, 10, 1, 22]


def test_a_value_whose_comma_is_no_thousands_comma_is_never_read_in_part():
    assert "energy" not in read_values("Per 100 g: Energy 2,50 kcal")
    assert nutrition(GOOD_VALUES.replace("250 kcal", "2,50 kcal")).status == Status.PRESENT  # not checked, not wrong


@pytest.mark.parametrize("text", [
    "Per 100 g: Energy kcal; Protein g; Carbohydrate g; Sugars g; Fat g; Serving size 30 g",
    "Per 100 g: Energy, Protein, Carbohydrate, Total sugars, Total fat. Net weight 200 g",
    GOOD_VALUES.replace("Protein 2 g", "Protein g"), GOOD_VALUES.replace("Total fat 22 g", "Total fat"),
    "Per 100 g: Energy kcal, Protein g, Carbohydrate 10 g, Total sugars 1 g, Total fat 22 g",
    GOOD_VALUES.replace("Total fat 22 g", "Total fat g, Dietary fibre 3 g"),
    GOOD_VALUES.replace("Protein 2 g", "Protein 4%"),
])
def test_a_nutrient_named_without_its_amount_is_not_clear(text):
    """Any number used to count as a value, even the size of a serving."""
    f = nutrition(text)
    assert f.status == Status.UNCLEAR and "value" in f.note and f.fix_kind == FixKind.LAB


@pytest.mark.parametrize("text", [
    "Per 100 g: Energy 250 kcal; Protein 2 g; Carbohydrate 10 g; Total sugars nil; Trans fat <0.1 g; Total fat 22 g",
    "Per 100 g: Energy 250 kcal; Protein trace; Carbohydrate 62 g; Total sugars: 0; Total fat < 0.5 g",
    "Per 100 g, per serve (30 g) Energy (kcal) 250 75 Protein (g) 2 0.6 Carbohydrate (g) 10 3 Total Sugars (g) 1 0.3 "
    "Total Fat (g) 22 6.6",
    "Per 100 g Energy (kcal) Protein (g) Carbohydrate (g) Total Sugars (g) Total Fat (g) 250 2 10 1 22",
    "Energy, protein, carbohydrate, sugars and fat per 100 g: Energy 250 kcal, Protein 2 g, Carbohydrate 10 g, "
    "Sugars 1 g, Fat 22 g",
    "Per 100 g\nEnergy\n250 kcal\nProtein (N x 6.25)\n2 g\nCarbohydrate (by difference)\n10 g\nTotal Sugars\n1 g\n"
    "Total Fat\n22 g",
    "Per 100 g: ऊर्जा 250 kcal, प्रोटीन 2 g",
    "Per 100 g: 250 kcal energy, 2 g protein, 10 g carbohydrate, 1 g sugars, 22 g fat",
    "Per 100 g: Energy 250 kcal 12%, Protein* 2 g 4%, Carbohydrate 10 g, Total Sugars 1 g, Added sugars, Fat, Total 22 g",
], ids=["nil", "trace", "two-columns", "values-after-the-names", "names-first-as-a-heading", "one-per-line",
        "names-in-hindi", "values-before-the-names", "percent-of-the-daily-need"])
def test_a_table_whose_nutrients_all_have_an_amount_counts_however_it_is_laid_out(text):
    f = nutrition(text)
    assert f.status == Status.PRESENT, f.note


def test_a_table_copied_as_cells_is_still_only_checked_for_numbers():
    assert nutrition("Nutrition | Per 100 g | Energy (kcal) | 250 Protein (g) | 2").status == Status.PRESENT
    assert nutrition("Nutrition | Per 100 g | Energy (kcal) | Protein (g) |").status == Status.UNCLEAR


@pytest.mark.parametrize("energy", ["Energy (kcal/kJ) 250/1046", "Energy (kJ/kcal) 1046/250", "Energy kcal (kJ) 250 (1046)",
                                    "Energy 250 kcal / 1046 kJ", "Energy (kJ/kcal) 250 kcal",
                                    "Energy (kcal/kJ) 250", "Energy 1046/250 (kJ/kcal)"])
def test_energy_given_in_both_units_takes_the_unit_of_its_first_value_or_is_not_checked(energy):
    f = nutrition(GOOD_VALUES.replace("Energy 250 kcal", energy))
    assert f.status == Status.PRESENT, f.note


def test_energy_given_in_both_units_is_still_checked():
    f = nutrition(GOOD_VALUES.replace("Energy 250 kcal", "Energy (kcal/kJ) 900/3766"))
    assert f.status == Status.UNCLEAR and "Energy (900 kcal)" in f.note


@pytest.mark.parametrize("protein", ["Protein (mg) 2000", "Protein, mg 2000", "Protein 2000 mg", "Protein (mg) 2 g",
                                     "Protein (g/mg) 2000"])
def test_a_nutrient_given_in_milligrams_is_not_read_as_grams(protein):
    f = nutrition(GOOD_VALUES.replace("Protein 2 g", protein))
    assert f.status == Status.PRESENT, f.note


def test_a_nutrient_given_in_milligrams_is_still_checked():
    f = nutrition(GOOD_VALUES.replace("Protein 2 g", "Protein (mg) 120000"))
    assert f.status == Status.UNCLEAR and "Protein is more than 100 g" in f.note


BELOW_A_BOUND = ("Per 100 g: Energy 40 kcal; Protein 0 g; Carbohydrate 10 g; Total sugars <0.1 g; Total fat 0 g; "
                 "Saturated fat <0.1 g; Trans fat ≤ 0.1 g")


def test_an_amount_given_only_as_below_a_bound_counts_as_given_but_is_never_called_wrong():
    """"Saturated fat <0.1 g" with "Total fat 0 g" was read as 0.1 g, so a right table was "not clear"."""
    f = nutrition(BELOW_A_BOUND)
    assert f.status == Status.PRESENT, f.note
    assert {"sugars", "saturated", "trans"}.isdisjoint(read_values(BELOW_A_BOUND))
    assert nutrition(BELOW_A_BOUND.replace("<0.1 g", "0.1 g", 1)).status == Status.PRESENT  # an exact one is read
    wrong = nutrition(BELOW_A_BOUND.replace("Saturated fat <0.1 g", "Saturated fat 2 g"))
    assert wrong.status == Status.UNCLEAR and "Saturated plus trans fat" in wrong.note


@pytest.mark.parametrize("title", ["Nutrition per 100 g:", "Nutritional information (per 100 g)", "Typical values per 100 g"])
def test_a_title_before_values_given_first_does_not_move_them_to_other_nutrients(title):
    text = f"{title} 250 kcal energy, 2 g protein, 10 g carbohydrate, 1 g sugars, 22 g fat"
    assert nutrition(text).status == Status.PRESENT, nutrition(text).note
    assert read_values(text) == {"energy": 250, "protein": 2, "carbohydrate": 10, "sugars": 1, "fat": 22}


def test_a_table_that_starts_with_its_serving_size_keeps_its_names_first():
    text = "Serving size 30 g; Energy 250 kcal; Protein 2 g; Carbohydrate 10 g; Total sugars 1 g; Total fat 22 g; Sugars"
    assert read_values(text) == {"energy": 250, "protein": 2, "carbohydrate": 10, "sugars": 1, "fat": 22}


@pytest.mark.parametrize("row, kind, value", [
    ("Carbohydrate (including sugars) 10 g", "carbohydrate", 10), ("Carbohydrate [of which sugars] 10 g", "carbohydrate", 10),
    ("Total fat (saturated) 22 g", "fat", 22), ("Fat (saturated) 2 g", "saturated", 2),
])
def test_a_part_named_in_brackets_leaves_the_value_with_the_nutrient_the_row_is_about(row, kind, value):
    """"Carbohydrate (including sugars) 10 g" gave its 10 g to sugars, so carbohydrate had none. A row that calls
    itself the total keeps its value; "Fat (saturated)" is the part, as the label check reads it."""
    values = read_values(f"Per 100 g: Energy 250 kcal; Protein 2 g; {row}; Total sugars 1 g")
    assert values[kind] == value and values["sugars"] == 1


def test_a_value_inside_the_brackets_stays_with_the_part_named_there():
    values = read_values("Per 100 g: Energy 250 kcal; Protein 2 g; Total fat 22 g (of which saturated 2 g)")
    assert values["saturated"] == 2 and values["fat"] == 22


def test_sugars_are_compared_with_carbohydrate_only_when_both_are_given():
    """A syrup's 110 g of sugars in 100 ml was "more than carbohydrate" when the table gave no carbohydrate."""
    assert "Sugars are more than carbohydrate." not in nutrition_problems("Per 100 ml: Energy 440 kcal; Sugars 110 g")
    assert "Sugars are more than carbohydrate." in nutrition_problems("Per 100 ml: Carbohydrate 100 g; Sugars 110 g")


SYRUP = "Per 100 ml: Energy 440 kcal; Protein 0 g; Carbohydrate 110 g; Sugars 100 g; Total fat 0 g"


def test_100_ml_may_hold_more_than_100_g():
    f = nutrition(SYRUP)
    assert f.status == Status.PRESENT, f.note
    assert nutrition(SYRUP.replace("100 ml", "100 g")).status == Status.UNCLEAR


@pytest.mark.parametrize("text, problem", [
    (SYRUP.replace("Sugars 100 g", "Sugars 120 g"), "Sugars are more than carbohydrate"),
    (SYRUP.replace("440 kcal", "40 kcal"), "Energy (40 kcal) does not fit"),
    (SYRUP.replace("440 kcal", "1500 kcal"), "Energy is over 950 kcal in 100 ml"),
])
def test_a_per_100_ml_table_keeps_the_checks_that_do_not_need_its_weight(text, problem):
    f = nutrition(text)
    assert f.status == Status.UNCLEAR and problem in f.note


@pytest.mark.parametrize("packed, use_by", [
    ("Packed 5-Dec-2026", "Expiry 4-Dec-2026"), ("05/Dec/2026", "04/Dec/2026"), ("5.Dec.2026", "4.Dec.2026"),
    ("5th Dec 2026", "4th December, 2026"), ("Pkd 05–Dec–2026", "Exp 04–Dec–2026"),
])
def test_a_day_joined_to_its_month_name_is_not_lost(packed, use_by):
    """"5-Dec-2026" was read as December, so a use-by date a day too early looked fine."""
    f = finding(replace(GOOD_LABEL, mfg_or_pack_date=packed, use_by_or_expiry=use_by), "dates")
    assert f.status == Status.UNCLEAR and "before" in f.note


@pytest.mark.parametrize("text, first, last", [
    ("5-Dec-2026", date(2026, 12, 5), date(2026, 12, 5)), ("5 Dec 2026", date(2026, 12, 5), date(2026, 12, 5)),
    ("Pkd. Dec-2026", date(2026, 12, 1), date(2026, 12, 31)), ("DEC 2026", date(2026, 12, 1), date(2026, 12, 31)),
    ("Dec/2026", date(2026, 12, 1), date(2026, 12, 31)), ("31-Feb-2026", None, None),
])
def test_a_month_with_a_day_is_that_day_and_one_without_stays_the_whole_month(text, first, last):
    assert (printed_date(text), printed_date(text, last_day=True)) == (first, last)


SERVING_FIRST = ("Per serving (200 g), per 100 g\nEnergy (kcal) 1000 500\nProtein (g) 40 20\nCarbohydrate (g) 120 60\n"
                 "Total sugars (g) 20 10\nTotal fat (g) 40 20")


def test_a_table_that_prints_its_serving_column_first_is_read_from_its_per_100_column():
    """CodeRabbit on #16: the serving's values were checked as per 100 g, so a right label was sent to a lab."""
    values = read_values(SERVING_FIRST)
    assert (values["energy"], values["carbohydrate"], values["fat"]) == (500, 60, 20)
    assert nutrition_problems(SERVING_FIRST) == []
    assert nutrition(SERVING_FIRST).status == Status.PRESENT


@pytest.mark.parametrize("headings", [
    "Per serving (200 g)\nPer 100 g",  # CodeRabbit's example
    "Per serving (200  g)\nPer 100 g",  # and its re-check of #17: the reader keeps both spaces
    "Nutrition facts\nPer Serve 200 g\nPer 100 g",
    "Amount per portion:\n- per 100 g",
    "(Per pack 200 g)\n(Per 100 g)",
    "Per serving (4 x 50 g)\nPer 100 g",  # CodeRabbit on fc3a001: a serving of several pieces
    "Per serve (4×50g)\nPer 100 g",
    "Per serving (200 g)\nPer 100 g (2 pieces per serving)",  # CodeRabbit on 3c01fa1: a note, not a column
    "Per serving (200 g)\nPer 100 g, 2 pieces per serving",
])
def test_a_serving_column_headed_on_a_line_above_is_not_read_as_the_per_100_one(headings):
    """CodeRabbit's re-check of #16: only the line that says "per 100 g" was searched for a serving column."""
    text = headings + SERVING_FIRST.partition("per 100 g")[2]
    values = read_values(text)
    assert (values["energy"], values["carbohydrate"], values["fat"]) == (500, 60, 20)
    assert nutrition_problems(text) == []


NOTE_ABOVE = ("Nutrition information\nPer 100 g\nEnergy (kcal) 500\nProtein (g) 20\nCarbohydrate (g) 120\n"
              "Total sugars (g) 10\nTotal fat (g) 20")


@pytest.mark.parametrize("note", ["Per serving (30 g): 150 kcal", "Per serving (2 x 15 g): 150 kcal", "Per pack 4 servings",
                                  "Best enjoyed 1 spoon per serving"])
def test_a_note_about_servings_above_the_table_is_no_column(note):
    """CodeRabbit on #17: the note was taken for a column, so 120 g of carbohydrate in 100 g passed unchecked."""
    for text in (f"{note}\n{NOTE_ABOVE}", f"{note}\n{NOTE_ABOVE.partition(chr(10))[2]}"):
        assert read_values(text)["carbohydrate"] == 120
        assert any("more than 100 g" in problem for problem in nutrition_problems(text))


def test_two_values_that_both_name_their_unit_are_the_two_columns():
    """CodeRabbit on #17: the row's name has two units, but each value says which one it is in."""
    heading = "Per serving (30 g), per 100 g\n"
    assert read_values(heading + "Energy (kcal/kJ) 300 kcal 1000 kcal")["energy"] == 1000
    assert "energy" not in read_values(heading + "Energy 250 kcal 1046 kJ")  # one column, in two units


@pytest.mark.parametrize("count", ["Servings per pack: 8\nPer 100 g", "Servings per pack: 8, per 100 g"])
def test_how_many_servings_a_pack_holds_is_no_column(count):
    values = read_values(f"{count}\nEnergy (kcal) 500\nCarbohydrate (g) 120")
    assert (values["energy"], values["carbohydrate"]) == (500, 120)


@pytest.mark.parametrize("heading", ["Per serving (30 g), per 100 g", "Per serving (30 g)\nPer 100 g"])
def test_two_energy_units_are_not_taken_for_the_two_columns(heading):
    """250 kcal and 1046 kJ for one column, or 250 for a serving and 1046 for 100 g? Not certain, so not checked."""
    text = heading + "\nEnergy (kcal/kJ) 250/1046\nCarbohydrate (g) 18 60"
    assert "energy" not in read_values(text) and nutrition_problems(text) == []


def test_a_table_that_prints_its_per_100_column_first_is_read_as_before():
    values = read_values("Per 100 g, per serving (30 g)\nEnergy (kcal) 500 150\nCarbohydrate (g) 60 18")
    assert (values["energy"], values["carbohydrate"]) == (500, 60)


@pytest.mark.parametrize("heading", [
    "Per 100 g, per serving (30 g)", "Per (100 g)   Per serve 30 g",
    "(Per 100 g) (Per serving (30 g))", "Per 100 g: per serving (30 g)",  # CodeRabbit on e8ac9cc
    "Per 100 g (approx.)  Per serving (30 g)",
])
def test_the_line_that_says_per_100_g_decides_the_order_when_it_names_both_columns(heading):
    """CodeRabbit on fc3a001: a serving's heading on the line above made the per-100 column the second, though the
    line that says "per 100 g" prints it first, so 120 g of carbohydrate in 100 g was read as 18 and passed."""
    text = f"Per serving (30 g)\n{heading}\nEnergy (kcal) 500 150\nCarbohydrate (g) 120 18"
    assert read_values(text)["carbohydrate"] == 120
    assert any("more than 100 g" in problem for problem in nutrition_problems(text))


def test_two_spellings_of_one_unit_are_one_value_for_each_column():
    """CodeRabbit on 3c01fa1: "18 g" and "120 gm" are both grams, so each column has its value."""
    text = "Per serving (30 g), per 100 g\nCarbohydrate 18 g 120 gm"
    assert read_values(text)["carbohydrate"] == 120
    assert any("more than 100 g" in problem for problem in nutrition_problems(text))
    assert "carbohydrate" not in read_values("Per serving (30 g), per 100 g\nCarbohydrate 18 g 120 mg")


def test_a_row_with_one_value_in_a_serving_first_table_keeps_the_nutrient_but_not_a_value():
    """Which column its one value is in cannot be told, so it is not checked as per 100 g."""
    text = SERVING_FIRST + "\nSaturated fat (g) 30"
    assert "saturated" not in read_values(text)
    assert nutrition(text).status == Status.PRESENT


@pytest.mark.parametrize("printed", ["5 Dec 20260", "Use by: Dec 20260", "05-DEC-202612"])
def test_a_year_with_more_than_four_digits_is_no_date(printed):
    """CodeRabbit on #16: "5 Dec 20260" was read as 5 December 2026."""
    assert printed_date(printed) is None and printed_date(printed, last_day=True) is None


def test_a_four_digit_year_after_a_month_name_is_still_read():
    assert printed_date("5 Dec 2026") == date(2026, 12, 5) and printed_date("Dec 2026", last_day=True) == date(2026, 12, 31)


@pytest.mark.parametrize("protein", [".5 g", "1/2 g"])
def test_a_half_gram_written_short_is_not_checked_as_a_whole_number(protein):
    """CodeRabbit on #16: ".5 g" was read as 5 g and "1/2 g" as 1 g, so 99.5 g in 100 g was "more than 100 g"."""
    text = f"Per 100 g: Energy 500 kcal; Protein {protein}; Carbohydrate 80 g; Total sugars 1 g; Total fat 19 g"
    assert "protein" not in read_values(text) and nutrition_problems(text) == []
    assert nutrition(text).status == Status.PRESENT

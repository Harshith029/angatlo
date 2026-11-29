from dataclasses import replace

from angatlo.ondc import FOOD_BLOCK, PACKAGED_BLOCK, ListingFacts, build_item, validate_item

FACTS = ListingFacts(
    item_id="mango-pickle-500g",
    name="Mango Pickle 500 g",
    common_name="Mango pickle",
    image_urls=("https://example.org/label-front.jpg", "https://example.org/label-back.jpg"),
    mrp_rupees="180.00",
    net_quantity="500 g",
    month_year_of_packing="10/2026",
    maker_name="Lakshmi Foods",
    maker_address="2-14 Main Road, Guntur, Andhra Pradesh 522001",
    consumer_care="Lakshmi Foods, care@lakshmifoods.in, 9876543210",
    fssai_number="20123456789012",
    ingredients="Mango; Gingelly oil; Chilli powder; Salt; Mustard; Fenugreek",
    nutrition="Energy(kcal) - (per 100g) 250; Protein(g) - (per 100g) 2",
    additives="NA",
)


def paths(issues):
    return [issue.path for issue in issues]


def test_a_complete_item_passes():
    assert validate_item(build_item(FACTS)) == ()


def test_item_uses_ondc_field_names():
    item = build_item(FACTS)
    assert item[FOOD_BLOCK]["brand_owner_FSSAI_license_no"] == "20123456789012"
    assert item[PACKAGED_BLOCK]["month_year_of_manufacture_packing_import"] == "10/2026"
    assert item["@ondc/org/contact_details_consumer_care"] == FACTS.consumer_care


def test_missing_nutrition_is_reported_with_its_field_path():
    issues = validate_item(build_item(replace(FACTS, nutrition="")))
    assert paths(issues) == [f"{FOOD_BLOCK}.nutritional_info"]


def test_fssai_number_must_have_fourteen_digits():
    issues = validate_item(build_item(replace(FACTS, fssai_number="1362301000")))
    assert paths(issues) == [f"{FOOD_BLOCK}.brand_owner_FSSAI_license_no"]


def test_month_and_year_must_look_like_mm_slash_yyyy():
    issues = validate_item(build_item(replace(FACTS, month_year_of_packing="Oct 2026")))
    assert paths(issues) == [f"{PACKAGED_BLOCK}.month_year_of_manufacture_packing_import"]


def test_food_block_given_as_a_string_is_rejected_like_ondc_does():
    item = {**build_item(FACTS), FOOD_BLOCK: "ingredients: mango"}
    assert f"{FOOD_BLOCK}" in paths(validate_item(item))


def test_label_photo_is_required():
    assert "descriptor.images" in paths(validate_item(build_item(replace(FACTS, image_urls=()))))


def test_single_ingredient_food_may_leave_out_ingredients():
    facts = replace(FACTS, single_ingredient=True, ingredients="")
    assert validate_item(build_item(facts)) == ()


def test_every_issue_names_its_source():
    issues = validate_item(build_item(replace(FACTS, nutrition="", net_quantity="")))
    assert issues and all(issue.source for issue in issues)

import pytest

from angatlo.rules.allergens import GLUTEN, NUTS, SOY, declared_groups, detect_allergen_groups


def test_finds_wheat_and_peanut_groups():
    groups = detect_allergen_groups(("Wheat flour", "Peanuts", "Salt"))
    assert groups == frozenset({"cereals containing gluten", "peanuts and tree nuts"})


def test_mustard_and_sesame_are_never_flagged():
    assert detect_allergen_groups(("Mustard seeds", "Sesame", "Gingelly oil", "Til")) == frozenset()


def test_oil_made_from_an_allergen_is_exempt():
    assert detect_allergen_groups(("Groundnut oil", "Refined soybean oil")) == frozenset()


def test_coconut_milk_and_cocoa_butter_are_not_dairy():
    assert detect_allergen_groups(("Coconut milk", "Cocoa butter")) == frozenset()


def test_indian_ingredient_names_are_recognised():
    groups = detect_allergen_groups(("Maida", "Ghee", "Kaju"))
    assert groups == frozenset({"cereals containing gluten", "milk", "peanuts and tree nuts"})


def test_sulphite_preservative_is_detected_by_ins_number():
    assert detect_allergen_groups(("Preservative (INS 223)",)) == frozenset({"sulphite"})


def test_eggplant_is_not_egg():
    assert detect_allergen_groups(("Eggplant", "Egg plant")) == frozenset()


def test_a_contains_line_is_read_into_groups():
    assert declared_groups("Contains: wheat, milk") == frozenset({"cereals containing gluten", "milk"})


def test_allergen_names_without_contains_do_not_count_as_a_declaration():
    assert declared_groups("Made with wheat") == frozenset()


def test_empty_statement_declares_nothing():
    assert declared_groups("") == frozenset()


# ---------- code review, 6 Dec: only the oil is exempt, and more of the names makers use ----------

@pytest.mark.parametrize(("ingredient", "group"), [
    ("Peanuts (roasted in palm oil)", NUTS),
    ("Cashews fried in groundnut oil", NUTS),
    ("Fried peanuts (peanuts, palm oil, salt)", NUTS),
    ("Masala (soya chunks, sunflower oil, salt)", SOY),
    ("Peanuts and groundnut oil", NUTS),
])
def test_a_nut_or_soy_food_counts_even_beside_an_oil(ingredient, group):
    """Any "oil" in an ingredient used to drop its nuts and soy, so peanuts roasted in palm oil passed."""
    assert detect_allergen_groups((ingredient,)) == frozenset({group})


@pytest.mark.parametrize("oil", [
    "Groundnut oil", "Peanut oil", "Ground nut oil", "Cold-pressed groundnut-oil", "Almond oil", "Refined soybean oil",
    "Soya bean oil", "Refined palmolein & soyabean oil", "Edible vegetable oil (soyabean, palmolein)",
    "Vegetable oils (groundnut)",
])
def test_an_oil_made_from_nuts_or_soy_is_exempt_however_it_is_written(oil):
    assert detect_allergen_groups((oil,)) == frozenset()


def test_butter_oil_is_still_milk():
    assert detect_allergen_groups(("Butter oil",)) == frozenset({"milk"})


@pytest.mark.parametrize(("ingredient", "group"), [
    ("Buttermilk", "milk"), ("Dahi", "milk"), ("Malai", "milk"), ("Mawa", "milk"), ("Mava", "milk"),
    ("Chhena", "milk"), ("Chenna", "milk"), ("Lassi", "milk"), ("Chaas", "milk"), ("Chhaas", "milk"),
    ("Sodium caseinate", "milk"), ("Dairy whitener", "milk"), ("SMP", "milk"),
    ("Mixed nuts", NUTS), ("Ground nuts", NUTS), ("Chestnuts", NUTS), ("Dry fruits", NUTS), ("Chilgoza", NUTS),
    ("Chironji", NUTS),
    ("Mayonnaise", "egg"),
    ("Dalia", GLUTEN), ("Vermicelli", GLUTEN), ("Semiya", GLUTEN),
])
def test_more_names_makers_use_for_an_allergen_are_recognised(ingredient, group):
    assert detect_allergen_groups((ingredient,)) == frozenset({group})


@pytest.mark.parametrize("ingredient", [
    "Eggless mayonnaise", "Veg mayonnaise", "Betel nut", "Areca nut", "Fox nuts", "Coconut cream", "Cream of tartar",
    "Rice vermicelli", "Non-dairy creamer", "Coconut", "Nutmeg", "Water chestnut flour",
])
def test_names_that_only_look_like_an_allergen_are_not_flagged(ingredient):
    assert detect_allergen_groups((ingredient,)) == frozenset()


def test_a_contains_line_naming_nuts_declares_them():
    assert declared_groups("Contains: Milk, Nuts") == frozenset({"milk", NUTS})

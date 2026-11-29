from angatlo.rules.allergens import declared_groups, detect_allergen_groups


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

import os
import subprocess
import sys
import unicodedata
from pathlib import Path

import pytest

import angatlo
from angatlo.rules import allergens
from angatlo.rules.allergens import GLUTEN, NUTS, SOY, declared_groups, detect_allergen_groups

SOURCE_ROOT = Path(angatlo.__file__).resolve().parents[1]  # src, for a separate Python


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
    "Vegetable oils (groundnut)", "Refined oil (soyabean)", "Oil (groundnut)", "Vegetable oil (palmolein oil & soyabean oil)",
    "Chilli oil (groundnut oil, garlic)", "Chestnut oil", "Chironji oil", "Chilgoza oil", "Vegetable oil (chestnut)",
    "Wood-pressed oil (groundnut)", "Double filtered oil (groundnut)",
])
def test_an_oil_made_from_nuts_or_soy_is_exempt_however_it_is_written(oil):
    assert detect_allergen_groups((oil,)) == frozenset()


# ---------- CodeRabbit on #9, 6 Dec ----------

@pytest.mark.parametrize(("ingredient", "group"), [
    ("Chilli oil (peanut pieces, garlic)", NUTS),
    ("Chilli oil (groundnut, garlic)", NUTS),
    ("Chilli oil (groundnut, sesame)", NUTS),
    ("Vegetable oil (soy protein, palmolein)", SOY),
])
def test_brackets_after_an_oil_that_list_what_it_holds_keep_their_allergens(ingredient, group):
    """Every nut or soy name in an oil's brackets was taken out, so the peanut pieces in a chilli oil passed. Brackets
    name what an oil is made from only after a plain oil ("vegetable oil", "refined oil"), and only when every name in
    them is one an oil is made from."""
    assert detect_allergen_groups((ingredient,)) == frozenset({group})


def test_a_long_list_of_oil_names_is_read_once_not_in_2_to_the_n_tries():
    """Each name had two readings ("soybean", or "soy" then "bean"), so a list of them with no "oil" after it took 2^n
    tries to give up on: 18 names took 0.3 s, and one message holds 80. It runs in a separate Python, so a slow pattern
    fails the test instead of hanging it."""
    texts = "['soybean and ' * 80 + 'salt', 'palm kernel / ' * 70 + 'salt', 'Vegetable oil (' + 'soyabean, ' * 90 + ')']"
    script = f"from angatlo.rules.allergens import detect_allergen_groups as d; print(sorted(d({texts})))"
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=30, check=True,
                          env={**os.environ, "PYTHONPATH": str(SOURCE_ROOT)})
    assert done.stdout.strip() == str([SOY])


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


# ---------- BUG-10: allergens written in Indian scripts, and wording that claimed more than was found ----------

# One everyday word per group in each script: (script, milk, egg, fish, crustaceans, nuts, gluten, soy). No native
# speaker has checked them; the point is that a missing match is never read as "no allergen".
INDIC_WORDS = [
    ("hindi", "दूध", "अंडे", "मछली", "झींगा", "मूंगफली", "गेहूं", "सोया"),
    ("marathi", "तूप", "अंडी", "मासे", "कोळंबी", "शेंगदाणे", "गहू", "सोयाबीन"),
    ("bengali", "দুধ", "ডিম", "মাছ", "চিংড়ি", "চিনাবাদাম", "ময়দা", "সয়া"),
    ("punjabi", "ਦੁੱਧ", "ਆਂਡਾ", "ਮੱਛੀ", "ਝੀਂਗਾ", "ਮੂੰਗਫਲੀ", "ਕਣਕ", "ਸੋਇਆ"),
    ("gujarati", "દૂધ", "ઈંડું", "માછલી", "ઝીંગા", "મગફળી", "ઘઉં", "સોયા"),
    ("odia", "ଦୁଧ", "ଅଣ୍ଡା", "ମାଛ", "ଚିଂଡ଼ି", "ଚିନାବାଦାମ", "ଗହମ", "ସୋୟା"),
    ("tamil", "நெய்", "முட்டை", "மீன்", "இறால்", "வேர்க்கடலை", "கோதுமை", "சோயா"),
    ("telugu", "పాలు", "గుడ్డు", "చేప", "రొయ్యలు", "వేరుశెనగ", "మైదా", "సోయా"),
    ("kannada", "ಹಾಲು", "ಮೊಟ್ಟೆ", "ಮೀನು", "ಸೀಗಡಿ", "ಕಡಲೆಕಾಯಿ", "ಮೈದಾ", "ಸೋಯಾ"),
    ("malayalam", "നെയ്യ്", "മുട്ട", "മീൻ", "ചെമ്മീൻ", "നിലക്കടല", "ഗോതമ്പ്", "സോയ"),
]
GROUP_ORDER = ("milk", "egg", "fish", "crustaceans", NUTS, GLUTEN, SOY)


@pytest.mark.parametrize("row", INDIC_WORDS, ids=[row[0] for row in INDIC_WORDS])
def test_an_allergen_written_in_an_indian_script_is_found_whatever_follows_it(row):
    for group, word in zip(GROUP_ORDER, row[1:], strict=True):
        assert detect_allergen_groups((word,)) == frozenset({group}), (row[0], word)
        assert detect_allergen_groups((f"{word}లు, salt",)) >= frozenset({group})  # an ending after the word


@pytest.mark.parametrize("ingredient", [
    "चावल", "हल्दी", "नमक", "धनिया", "लाल मिर्च", "जीरा", "नारियल का दूध", "दूधी",  # Hindi
    "পেঁয়াজ", "হলুদ", "লবণ", "নারকেল",  # Bengali
    "పసుపు", "ఉప్పు", "కారం", "పాలకూర", "కొబ్బరి పాలు", "ధనియాలు",  # Telugu
    "ಅರಿಶಿನ", "ಉಪ್ಪು", "ಅಕ್ಕಿ", "ತೆಂಗಿನ ಹಾಲು", "ಜೀರಿಗೆ",  # Kannada
    "மஞ்சள்", "உப்பு", "அரிசி", "தேங்காய் பால்", "புளி",  # Tamil
    "മഞ്ഞൾ", "ഉപ്പ്", "അരി", "തേങ്ങാപ്പാൽ",  # Malayalam
    "હળદર", "મીઠું", "ચોખા", "ਹਲਦੀ", "ਲੂਣ", "ହଳଦୀ", "ଲୁଣ",  # Gujarati, Punjabi, Odia
])
def test_everyday_ingredients_in_an_indian_script_are_not_flagged(ingredient):
    assert detect_allergen_groups((ingredient,)) == frozenset()


@pytest.mark.parametrize(("ingredient", "groups"), [
    ("Peanut butter", {NUTS}), ("Almond butter", {NUTS}), ("Cashew butter", {NUTS}),
    ("Shea butter", set()), ("Oats", {GLUTEN}), ("Barley", {GLUTEN}), ("Crab", {"crustaceans"}),
    ("Almond", {NUTS}),
])
def test_a_nut_butter_is_the_nut_and_not_milk(ingredient, groups):
    assert detect_allergen_groups((ingredient,)) == frozenset(groups)


# ---------- CodeRabbit on #14, 14 Dec ----------

@pytest.mark.parametrize("ingredients", ["नमक।दूध", "नमक॥दूध", "লবণ।দুধ", "ਲੂਣ।ਦੁੱਧ", "नमक। दूध", "नमक,दूध"])
def test_a_word_right_after_a_danda_is_found(ingredients):
    """The danda (।) is the full stop of several Indian scripts, not a letter: it ends the word before it."""
    assert detect_allergen_groups((ingredients,)) == frozenset({"milk"})


@pytest.mark.parametrize("ingredient", ["सूजीदूध", "कादूध", "ক্ষদুধ"])
def test_a_word_is_still_not_read_from_the_middle_of_another(ingredient):
    assert "milk" not in detect_allergen_groups((ingredient,))


@pytest.mark.parametrize(("ingredient", "groups"), [
    ("Peanut buttermilk", {NUTS, "milk"}), ("Almond buttermilk", {NUTS, "milk"}), ("Cashew buttercream", {NUTS}),
    ("Peanut butter, buttermilk", {NUTS, "milk"}), ("Peanut butter", {NUTS}), ("Groundnut butter", {NUTS}),
    ("Coconut butter", set()),
])
def test_only_the_whole_word_butter_is_taken_out_of_a_nut_butter(ingredient, groups):
    """"Peanut buttermilk" became "peanutmilk", in which neither the peanut nor the milk was found."""
    assert detect_allergen_groups((ingredient,)) == frozenset(groups)


def test_every_indian_word_is_written_in_the_form_the_ingredients_are_read_in():
    """Ingredients are brought to one Unicode form before the words are looked for, so a word kept in another form
    would never be found."""
    words = [word for group in allergens.INDIC_WORDS.values() for word in group] + list(allergens.NOT_ALLERGENS)
    assert [word for word in words if unicodedata.normalize("NFC", word) != word] == []

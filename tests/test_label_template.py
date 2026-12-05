"""Her corrected label as HTML: everything she approved at G1, sized as the labelling laws require."""
import re
from dataclasses import replace
from html import escape

import pytest

from angatlo.agent.hashing import short
from angatlo.label_template import (
    ASSET_ORIGIN,
    CAP_HEIGHT_EM,
    DECLARATION_FONT_MM,
    FONT_FILES,
    LABEL_MM,
    MIN_DECLARATION_MM,
    MIN_LETTER_MM,
    TEXT_FONT_MM,
    VEG_MARK,
    label_html,
    nutrition_table,
    sheet_html,
)
from angatlo.models import Additive, LabelReading, Product

HASH = "1a2b3c4d" + "e" * 56
# A pickle label's nutrition table as the label reader copied it in the live test of 1 Dec: one line, cells
# divided by "|", each row's last value running into the next nutrient's name.
COPIED_TABLE = (
    "Nutritional Information | Per (100g) | Per Serve (15g) | % RDA Per Serve Energy Value (kcal) | 200 | 30.00 | "
    "1.50 Protein (g) | 3.39 | 0.51 | 0.94 Carbohydrate (g) | 21.3 | 3.20 | * Total Sugars (g) | 3.26 | 0.49 | "
    "* Added Sugars (g) | 0.00 | 0.00 | 0.00 Total Fat (g) | 11.3 | 1.70 | 2.53 Saturated Fat (g) | 3.19 | 0.48 | "
    "2.18 Trans Fat (g) | 0.00 | 0.00 | 0.00 *MUFA (g) | 1.9 | 0.29 | * *PUFA (g) | 4.74 | 0.71 | "
    "* Cholesterol (mg) | 0.00 | 0.00 | * Sodium (mg) | 4358.86 | 653.83 | 32.69"
)
PRODUCT = Product(name="Sambar Podi", category="spice_mix")
READING = LabelReading(
    food_name_front="Sambar Podi",
    ingredients=("Coriander", "Red chilli", "Toor dal", "Chana dal", "Cumin", "Asafoetida"),
    ingredients_text="Coriander, Red chilli, Toor dal, Chana dal, Cumin, Asafoetida",
    nutrition_text="Per 100 g: Energy=320 kcal; Protein=12 g; Carbohydrate=50 g; Total fat=8 g",
    veg_mark="veg",
    additives=(Additive("Preservative", "sodium benzoate", "211"), Additive("Acidity regulator", "", "330")),
    address_prefix="Manufactured by",
    address_text="Savitri Home Masala, 7-3 Arundelpet 4th Line, Guntur 522002",
    fssai_logo=True,
    fssai_number="20123456789012",
    net_quantity="200 g",
    mrp_text="MRP Rs 90 (incl. of all taxes)",
    consumer_care="9876543211",
    batch="SP-261203-1",
    mfg_or_pack_date="Pkd: 01/12/2026",
    use_by_or_expiry="Use by: 31/03/2027",
    storage="Store in a cool, dry place",
    allergen_statement="Contains: Mustard",
)


def label(reading: LabelReading = READING, has_logo: bool = True) -> str:
    return label_html(reading, PRODUCT, HASH, has_logo=has_logo)


def text_of(html: str) -> str:
    """The words a reader sees, without tags or the page's style rules."""
    body = re.sub(r"(?s)<style.*?</style>", " ", html)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))


def test_every_item_she_approved_is_on_her_label():
    words = text_of(label())
    for expected in ("Sambar Podi", "Net quantity: 200 g", "MRP Rs 90 (incl. of all taxes)",
                     "Ingredients: Coriander, Red chilli, Toor dal, Chana dal, Cumin, Asafoetida, "
                     "Preservative (sodium benzoate), Acidity regulator (INS 330)",
                     "Contains: Mustard",
                     "Manufactured by: Savitri Home Masala, 7-3 Arundelpet 4th Line, Guntur 522002",
                     "Reg. No. 20123456789012", "Batch No.: SP-261203-1", "Pkd: 01/12/2026", "Use by: 31/03/2027",
                     "Store in a cool, dry place", "Customer care: 9876543211"):
        assert expected in words, expected


def test_her_own_maker_wording_is_kept_with_one_colon():
    """Live render, 1 Dec: her label's "MARKETED BY:" was printed as "MARKETED BY::"."""
    words = text_of(label(replace(READING, address_prefix="MARKETED BY:", address_text="Empire Spices, Mumbai 400075")))
    assert "MARKETED BY: Empire Spices, Mumbai 400075" in words and "::" not in words


def test_without_a_name_on_her_label_the_products_name_is_used():
    assert "Sambar Podi" in text_of(label(replace(READING, food_name_front="")))


@pytest.mark.parametrize("words", ["Net quantity: 200 g", "MRP Rs 90", "Manufactured by:", "Pkd: 01/12/2026",
                                   "Use by: 31/03/2027", "Customer care: 9876543211"])
def test_the_legal_metrology_declarations_are_printed_at_their_larger_size(words):
    assert re.search(r'<p class="declaration">[^<]*' + re.escape(words), label()), words


def test_the_veg_mark_follows_her_answer_and_is_left_out_without_one():
    assert 'class="mark veg"' in label()
    assert 'class="mark non-veg"' in label(replace(READING, veg_mark="non-veg"))
    assert 'class="mark' not in label(replace(READING, veg_mark=""))


def test_her_words_are_printed_as_text_never_run():
    html = label(replace(READING, food_name_front="<b>Sambar</b> Podi", address_text="<script>alert(1)</script>"))
    assert "<b>Sambar</b>" not in html and "&lt;b&gt;Sambar&lt;/b&gt; Podi" in html
    assert "<script>alert(1)" not in html


def test_her_words_cannot_close_the_style_or_add_a_script():
    html = label(replace(READING, storage="</style><script>alert(1)</script>"))
    assert "&lt;/style&gt;&lt;script&gt;" in html and html.count("</style>") == label().count("</style>")


def test_parts_her_label_does_not_need_are_left_out():
    bare = replace(READING, allergen_statement="", nutrition_text="NA", nutrients=(), batch="", storage="",
                   use_by_or_expiry="")
    words = text_of(label(bare))
    for absent in ("Contains", "Nutrition", "Batch", "Store in", "Use by"):
        assert absent not in words, absent


def test_nutrition_typed_in_the_console_becomes_a_table_per_100_g():
    html = label()
    rows = re.findall(r'<th scope="row">([^<]+)</th>\s*<td>([^<]+)</td>', html)
    assert rows == [("Energy", "320 kcal"), ("Protein", "12 g"), ("Carbohydrate", "50 g"), ("Total fat", "8 g")]
    assert "Nutrition information per 100 g" in text_of(html)


def test_a_nutrition_table_the_reader_copied_as_one_line_keeps_every_row_and_column():
    """Live render, 1 Dec: her pickle's copied table was printed as one long line of numbers and bars."""
    table = nutrition_table(COPIED_TABLE)
    assert table.columns == ("Per (100g)", "Per Serve (15g)", "% RDA Per Serve")
    assert len(table.rows) == 12
    assert table.rows[0] == ("Energy Value (kcal)", "200", "30.00", "1.50")
    assert table.rows[2] == ("Carbohydrate (g)", "21.3", "3.20", "*")
    assert table.rows[8] == ("MUFA (g)", "1.9", "0.29", "*")
    assert table.rows[-1] == ("Sodium (mg)", "4358.86", "653.83", "32.69")


def test_her_copied_nutrition_table_is_printed_as_a_table():
    html = label(replace(READING, nutrition_text=COPIED_TABLE))
    assert re.findall(r'<th scope="col">([^<]+)</th>', html) == ["Per (100g)", "Per Serve (15g)", "% RDA Per Serve"]
    assert '<tr><th scope="row">Sodium (mg)</th><td>4358.86</td><td>653.83</td><td>32.69</td></tr>' in html
    assert "|" not in text_of(html)


@pytest.mark.parametrize("approved", [
    "Nutrition | Per Serve (15g) | Energy (kcal) | 30 | Protein (g) | 0.5",  # no column per 100 g
    "Nutrition | Per 100 g | Per Serve | Energy (kcal) | 200 | Protein (g) | 3.4 | 0.5",  # a cell is missing
    "Nutrition | Per 100 g | Energy (kcal) | * | Protein (g) | 3.4",  # no value per 100 g
    "Energy 320 kcal, Protein 12 g, per 100 g",  # not a table at all
    "Nutrition | Per 100 g | Energy (kcal) | 200 | Protein (g) | 5 | Vitamin A (IU) | 100",  # a row it cannot read
    "Nutrition | Per 100 g | Energy (kcal) | 200 | Protein (g) | 1,5 | Fat (g) | 3",  # a comma that is no thousands
], ids=["no-per-100", "missing-cell", "starred-per-100", "plain-text", "unknown-unit", "decimal-comma"])
def test_nutrition_text_that_is_not_a_clear_table_is_printed_as_she_approved_it(approved):
    assert nutrition_table(approved) is None
    assert approved in text_of(label(replace(READING, nutrition_text=approved)))


def test_nutrition_in_any_other_form_is_printed_as_she_approved_it():
    approved = "Energy 320 kcal, Protein 12 g, per 100 g"
    html = label(replace(READING, nutrition_text=approved))
    assert approved in text_of(html) and "<th" not in html


def test_an_additive_already_named_in_her_ingredients_is_not_listed_twice():
    reading = replace(READING, ingredients=("Rice flour", "Thickener (Guar gum)"),
                      ingredients_text="Rice flour, Thickener (Guar gum)",
                      additives=(Additive("Thickener", "guar gum", ""), Additive("Preservative", "", "211")))
    words = text_of(label(reading))
    assert words.lower().count("guar gum") == 1
    assert "Ingredients: Rice flour, Thickener (Guar gum), Preservative (INS 211)" in words


def test_a_value_written_with_thousands_commas_is_kept_whole():
    """CodeRabbit, 5 Dec: "1,200" was read as "1"."""
    table = nutrition_table("Nutrition | Per 100 g | Energy (kcal) | 1,200 | Sodium (mg) | 1,050.5")
    assert table.rows == (("Energy (kcal)", "1,200"), ("Sodium (mg)", "1,050.5"))


def test_an_additive_her_ingredients_name_without_its_class_gets_its_class_in_place():
    """CodeRabbit, 5 Dec: an additive her ingredients named alone was printed with no class (Reg 5(5))."""
    reading = replace(READING, ingredients=("Mango", "Salt", "Sodium benzoate"),
                      ingredients_text="Mango, Salt, Sodium benzoate",
                      additives=(Additive("Preservative", "sodium benzoate", "211"),))
    words = text_of(label(reading))
    assert "Ingredients: Mango, Salt, Preservative (Sodium benzoate)" in words
    assert words.lower().count("sodium benzoate") == 1


def test_an_additive_number_in_her_ingredients_text_gets_its_class_in_place():
    reading = replace(READING, ingredients=(), ingredients_text="Mango, salt, INS 211, oil",
                      additives=(Additive("Preservative", "", "211"),))
    assert "Ingredients: Mango, salt, Preservative (INS 211), oil" in text_of(label(reading))


@pytest.mark.parametrize(("text", "additive", "printed"), [
    ("Mango, Preservative (potassium sorbate), sodium benzoate", Additive("Preservative", "sodium benzoate", ""),
     "Mango, Preservative (potassium sorbate), Preservative (sodium benzoate)"),  # another's class is not its own
    ("Mango, Preservatives (INS 211, INS 202)", Additive("Preservative", "", "211"),
     "Mango, Preservatives (INS 211, INS 202)"),  # the heading of its bracket declares it
    ("Oil, Emulsifiers and stabilisers (INS 322, 471)", Additive("Emulsifier", "", "322, 471"),
     "Oil, Emulsifiers and stabilisers (INS 322, 471)"),
], ids=["class-of-another", "plural-heading", "joint-heading"])
def test_an_additive_is_classed_by_its_own_declaration_not_by_another_one_in_her_text(text, additive, printed):
    """CodeRabbit on #8, 5 Dec: with no ingredient list, her whole text is one entry, and the class of another
    additive anywhere in it kept this one from getting its own."""
    reading = replace(READING, ingredients=(), ingredients_text=text, additives=(additive,))
    assert f"Ingredients: {printed}" in text_of(label(reading))


@pytest.mark.parametrize(("ingredients", "additive", "printed"), [
    (("Sugar (330 g)", "citric acid"), Additive("Acidity regulator", "citric acid", "330"),
     "Sugar (330 g), Acidity regulator (citric acid)"),  # found by its name, not by an amount with its number
    (("Sugar (330 g)", "Salt"), Additive("Acidity regulator", "", "330"),
     "Sugar (330 g), Salt, Acidity regulator (INS 330)"),  # only an amount has its number: it is added at the end
    (("Mango", "330", "Salt"), Additive("Acidity regulator", "", "330"),
     "Mango, Acidity regulator (330), Salt"),  # a bare INS number still names it
    (("Sugar (330.5 g)", "Salt"), Additive("Acidity regulator", "", "330"),
     "Sugar (330.5 g), Salt, Acidity regulator (INS 330)"),  # nor does a decimal amount (CodeRabbit on #8)
    (("Sugar (0.330)", "Salt"), Additive("Acidity regulator", "", "330"),
     "Sugar (0.330), Salt, Acidity regulator (INS 330)"),  # nor the part of a decimal (CodeRabbit's re-check)
    (("Sugar", "5.E330"), Additive("Acidity regulator", "", "330"),
     "Sugar, 5.Acidity regulator (E330)"),  # a marked number is one even right after "5.", as her answer reads it
], ids=["name-over-amount", "only-an-amount", "bare-number", "decimal-amount", "decimal-part", "marked-after-a-point"])
def test_an_amount_in_her_ingredients_is_never_taken_for_an_additive_number(ingredients, additive, printed):
    """CodeRabbit on #8, 5 Dec: "Sugar (330 g)" was taken for citric acid's INS 330, and her label printed
    "Sugar (Acidity regulator (330) g)"."""
    reading = replace(READING, ingredients=ingredients, ingredients_text=", ".join(ingredients),
                      additives=(additive,))
    assert f"Ingredients: {printed}" in text_of(label(reading))


@pytest.mark.parametrize("written", ["INS 322,E471", "INS 322, E471", "E322 & E471", "322/471", "INS 322 and INS 471"])
def test_an_additives_numbers_are_found_in_her_ingredients_however_she_listed_them(written):
    """CodeRabbit on #8, 5 Dec: "Emulsifier (INS 322,E471)" is read as the numbers "322, 471", which were then
    looked for written just so, and her label printed the emulsifier a second time at the end."""
    reading = replace(READING, ingredients=("Oil", f"Emulsifier ({written})"),
                      ingredients_text=f"Oil, Emulsifier ({written})", additives=(Additive("Emulsifier", "", "322, 471"),))
    words = text_of(label(reading))  # her label's words as its page has them: "&" is "&amp;"
    assert f"Ingredients: Oil, Emulsifier ({escape(written)})" in words and words.count("Emulsifier") == 1


@pytest.mark.parametrize(("number", "word"), [("10012011000123", "Lic. No."), ("20123456789012", "Reg. No.")])
def test_her_fssai_number_says_whether_it_is_a_licence_or_a_registration(number, word):
    assert f"{word} {number}" in text_of(label(replace(READING, fssai_number=number)))


def test_until_the_official_logo_is_added_a_marked_box_stands_in_and_the_label_says_it_is_a_draft():
    draft = label(has_logo=False)
    assert 'class="logo-box"' in draft and "FSSAI logo" in text_of(draft)
    assert "not ready to print" in text_of(draft).lower()
    final = label(has_logo=True)
    assert f'src="{ASSET_ORIGIN}/assets/fssai-logo.png"' in final
    assert "not ready to print" not in text_of(final).lower()


def test_the_footer_ties_a_printed_label_to_the_one_she_approved():
    assert f"Label by Angatlo · {short(HASH)}" in text_of(label())


def test_sizes_meet_the_labelling_laws_for_an_a6_panel():
    width, height = LABEL_MM
    assert (width, height) == (105, 148) and 100 < width * height / 100 <= 500  # the 100 to 500 sq cm rows apply
    assert VEG_MARK.circle_mm >= 4 and VEG_MARK.triangle_mm >= 3.5 and VEG_MARK.square_mm >= 8
    assert MIN_DECLARATION_MM == 2.5 and DECLARATION_FONT_MM * CAP_HEIGHT_EM >= MIN_DECLARATION_MM
    assert MIN_LETTER_MM == 2.0 and TEXT_FONT_MM * CAP_HEIGHT_EM >= MIN_LETTER_MM
    html = label()
    assert f"--declaration: {DECLARATION_FONT_MM}mm" in html and f"--text: {TEXT_FONT_MM}mm" in html
    assert f"size: {width}mm {height}mm" in html


def test_the_print_sheet_holds_four_labels_with_cut_lines_on_a4():
    sheet = sheet_html(READING, PRODUCT, HASH, has_logo=True)
    assert sheet.count('<section class="label') == 4
    assert "size: A4" in sheet and 'class="cut' in sheet


def test_each_script_she_may_write_in_has_a_bundled_font():
    html = label()
    for family, file_name in FONT_FILES.items():
        assert f'font-family: "{family}"' in html and f"{ASSET_ORIGIN}/assets/fonts/{file_name}" in html
    assert set(FONT_FILES) == {"Noto Sans", "Noto Sans Devanagari", "Noto Sans Telugu", "Noto Sans Kannada"}
    assert "సాంబార్ పొడి" in text_of(label(replace(READING, food_name_front="సాంబార్ పొడి")))


def test_the_pages_name_no_address_outside_the_label_host():
    html = label() + sheet_html(READING, PRODUCT, HASH, has_logo=True)
    found = [a or b for a, b in re.findall(r"""(?:src|href)=["']([^"']+)|url\(["']?([^"')]+)""", html)]
    assert found and all(url.startswith(f"{ASSET_ORIGIN}/") for url in found)

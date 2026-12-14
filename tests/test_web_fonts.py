"""Her chat page's fonts (web_fonts.py): Noto Sans for each script, cut from the label's own fonts by
tools/make_web_fonts.py, served by the page as its own files and named in chat.css with the characters each
holds, so her phone draws every word of the page in them and fetches only the scripts it shows."""
import itertools
import re
import unicodedata
from pathlib import Path

import pytest

from angatlo.agent.messages import FIRST_MESSAGES
from angatlo.web_fonts import HEADLINE_FONT, TEXT_FONTS, WEB_FONTS, WEIGHTS, WOFF_TYPE, WebFont, code_points
from angatlo.webchat import PAGE_FILES
from angatlo.webchat_words import NAMES, ORDER, WORDS

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "angatlo"
STATIC = PACKAGE / "static"
LABEL_FONTS = PACKAGE / "label_assets" / "fonts"
CSS = (STATIC / "chat.css").read_text("utf-8")
PAGE = (PACKAGE / "templates" / "chat.html").read_text("utf-8")
BOT_SIGNS = "₹–…é"  # the rupee sign, the dash, the ellipsis and Café's é, in Angatlo's own messages
LATIN = "Noto Sans"
# The joiners (ZWNJ, ZWJ) and the dotted circle: every Indic font holds them, and only Indic fonts do, so a
# joiner inside a word is drawn by the font of the letters round it, and the word is shaped as one.
INSIDE_A_WORD = {0x200C, 0x200D, 0x25CC}
# Each Indic font's script, as OpenType names it, and the features that join its letters (GSUB) and place its
# marks (GPOS), from the OpenType spec for Indic scripts.
SCRIPT_TAGS = {"Noto Sans Kannada": "knd2", "Noto Sans Telugu": "tel2", "Noto Sans Devanagari": "dev2"}
INDIC_SHAPING = {f"GSUB:{tag}" for tag in ("nukt", "akhn", "rphf", "rkrf", "pref", "blwf", "abvf", "half", "pstf",
                                           "vatu", "cjct", "init", "pres", "abvs", "blws", "psts", "haln")} | {
    f"GPOS:{tag}" for tag in ("dist", "abvm", "blwm")}


def font_faces() -> list[dict[str, str]]:
    """chat.css's @font-face rules, in order, each as its descriptors with their spaces evened out."""
    faces = []
    for body in re.findall(r"@font-face\s*\{([^}]*)\}", CSS):
        faces.append({name: " ".join(value.split()) for name, value in re.findall(r"([a-z-]+)\s*:\s*([^;]+);", body)})
    return faces


def fonts_tool():
    return pytest.importorskip("fontTools.ttLib", reason="fontTools reads the fonts: pip install -e .[dev]")


def features_for(font, script: str) -> set[str]:
    """The GSUB and GPOS features a font registers for one script, in any of its languages."""
    found = set()
    for table_tag in ("GSUB", "GPOS"):
        table = font[table_tag].table
        records = table.FeatureList.FeatureRecord
        for script_record in table.ScriptList.ScriptRecord:
            if script_record.ScriptTag != script:
                continue
            languages = [language.LangSys for language in script_record.Script.LangSysRecord]
            if script_record.Script.DefaultLangSys:
                languages.append(script_record.Script.DefaultLangSys)
            for language in languages:
                indices = list(language.FeatureIndex)
                if language.ReqFeatureIndex != 0xFFFF:  # 0xFFFF: no required feature
                    indices.append(language.ReqFeatureIndex)
                found.update(f"{table_tag}:{records[index].FeatureTag}" for index in indices)
    return found


def indic_fonts() -> list[WebFont]:
    return [font for font in TEXT_FONTS if font.family in SCRIPT_TAGS]


def missing_from(font: WebFont, texts: list[str]) -> list[str]:
    """The characters of these words the font has no drawing for."""
    held = set(fonts_tool().TTFont(STATIC / font.file).getBestCmap())
    return sorted({character for text in texts for character in text if ord(character) not in held})


@pytest.mark.parametrize("font", WEB_FONTS, ids=lambda font: font.file)
def test_her_page_serves_each_font_as_its_own_woff_file(font):
    path, kind = PAGE_FILES[font.file]
    assert (path, kind) == (STATIC / font.file, WOFF_TYPE)
    assert path.read_bytes()[:4] == b"wOFF"


def test_chat_css_names_each_font_with_the_characters_it_holds_and_shows_words_while_it_loads():
    faces = font_faces()
    assert [face["font-family"] for face in faces] == [f'"{font.family}"' for font in WEB_FONTS]
    for face, font in zip(faces, WEB_FONTS, strict=True):
        assert face["src"] == f'url("/static/{font.file}") format("woff")'
        assert face["unicode-range"] == font.ranges
        assert face["font-weight"] == " ".join(str(weight) for weight in sorted(set(font.weights)))
        assert face["font-display"] == "swap"


def test_the_page_draws_each_script_from_its_font_before_the_phones_own():
    [stack] = re.findall(r":root\s*\{[^}]*?font-family:\s*([^;]+);", CSS)
    families = [name.strip().strip('"') for name in stack.split(",")]
    assert families[: len(TEXT_FONTS)] == [font.family for font in TEXT_FONTS]
    assert families[len(TEXT_FONTS):] and "sans-serif" in families  # a phone's own font, while hers loads


def test_the_headline_font_draws_angatlos_name_and_every_english_heading_before_the_text_font_does():
    [stack] = re.findall(r"--headline:\s*([^;]+);", CSS)
    families = [name.strip().strip('"') for name in stack.split(",")]
    assert families[:2] == [HEADLINE_FONT.family, LATIN]  # her own words in other scripts are set in the text fonts
    assert missing_from(HEADLINE_FONT, ["Angatlo", *WORDS["en-IN"].values()]) == []


def test_each_character_has_one_font_but_the_joiners_and_dotted_circle_that_every_indic_font_holds():
    [latin] = [font for font in TEXT_FONTS if font.family == LATIN]
    assert not set(code_points(latin.ranges)) & INSIDE_A_WORD  # else Latin, first in the stack, would draw them
    assert {font.family for font in indic_fonts()} == set(SCRIPT_TAGS)
    for font in indic_fonts():
        assert INSIDE_A_WORD <= set(code_points(font.ranges))
    for first, second in itertools.combinations(TEXT_FONTS, 2):
        assert set(code_points(first.ranges)) & set(code_points(second.ranges)) <= INSIDE_A_WORD


@pytest.mark.parametrize("font", [TEXT_FONTS[0], HEADLINE_FONT], ids=lambda font: font.file)
def test_the_page_asks_at_once_for_the_two_fonts_that_every_page_shows(font):
    assert f'<link rel="preload" href="/static/{font.file}" as="font" type="{WOFF_TYPE}" crossorigin>' in PAGE


@pytest.mark.parametrize("font", WEB_FONTS, ids=lambda font: font.file)
def test_each_font_holds_every_character_of_its_range_that_the_label_font_has(font):
    ttlib = fonts_tool()
    whole = set(ttlib.TTFont(LABEL_FONTS / font.source).getBestCmap())
    cut = set(ttlib.TTFont(STATIC / font.file).getBestCmap())
    assert cut == whole & set(code_points(font.ranges))


@pytest.mark.parametrize("font", TEXT_FONTS, ids=lambda font: font.file)
def test_each_text_font_goes_from_regular_to_bold_at_normal_width(font):
    [weight] = fonts_tool().TTFont(STATIC / font.file)["fvar"].axes  # the width axis is gone: normal width only
    assert (weight.axisTag, weight.minValue, weight.maxValue) == ("wght", *WEIGHTS)


def test_the_headline_font_is_one_heavy_narrow_cut_and_small():
    cut = fonts_tool().TTFont(STATIC / HEADLINE_FONT.file)
    assert "fvar" not in cut  # one weight and one width, so it has no axis left
    assert cut["OS/2"].usWeightClass == HEADLINE_FONT.weights[0] == HEADLINE_FONT.weights[1] > WEIGHTS[1]
    assert HEADLINE_FONT.width < 100
    assert (STATIC / HEADLINE_FONT.file).stat().st_size < 20_000


@pytest.mark.parametrize("font", WEB_FONTS, ids=lambda font: font.file)
def test_each_font_keeps_its_licence_its_date_and_its_shaping(font):
    ttlib = fonts_tool()
    cut = ttlib.TTFont(STATIC / font.file)
    assert "SIL Open Font License" in cut["name"].getDebugName(13)
    # the label font's date, not the day it was cut, so cutting again gives the same bytes
    assert cut["head"].modified == ttlib.TTFont(LABEL_FONTS / font.source)["head"].modified
    assert "GSUB" in cut and "GPOS" in cut  # the shaping that joins Indic letters, and places their marks


@pytest.mark.parametrize("font", indic_fonts(), ids=lambda font: font.file)
def test_each_indic_font_keeps_every_feature_that_joins_its_letters_and_places_their_marks(font):
    """The cut drops only features whose rules touch no letter it keeps (the label fonts' Latin ones)."""
    ttlib = fonts_tool()
    script = SCRIPT_TAGS[font.family]
    needed = features_for(ttlib.TTFont(LABEL_FONTS / font.source), script) & INDIC_SHAPING
    assert {"GSUB:akhn", "GSUB:rphf", "GSUB:blwf", "GPOS:abvm"} <= needed  # conjuncts, ra's forms, marks above
    assert needed <= features_for(ttlib.TTFont(STATIC / font.file), script)


def test_every_character_of_her_pages_words_is_in_the_font_that_draws_it():
    """In every language: the page's own words, each language's name and first message, and the signs in
    Angatlo's messages. Each character is drawn from the first font whose range holds it, and that font has
    it, so no word of the page falls back to a phone's own font."""
    ttlib = fonts_tool()
    held = {font.file: set(ttlib.TTFont(STATIC / font.file).getBestCmap()) for font in TEXT_FONTS}
    texts = [BOT_SIGNS] + [text for language in ORDER
                           for text in (*WORDS[language].values(), NAMES[language], FIRST_MESSAGES[language])]
    characters = {character for text in texts for character in text if unicodedata.category(character) != "Cc"}
    missing = []
    for character in sorted(characters):
        drawer = next((font for font in TEXT_FONTS if ord(character) in code_points(font.ranges)), None)
        if drawer is None or ord(character) not in held[drawer.file]:
            missing.append(f"U+{ord(character):04X} {unicodedata.name(character, '?')}")
    assert missing == []

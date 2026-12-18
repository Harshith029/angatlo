"""Angatlo's printed guide (cli/whatsapp_guide.py), and Edge drawing one page by hand (adapters/edge_page.py)."""
import html
import re

import pytest
from playwright.sync_api import Error as PlaywrightError
from mock_http import Recorder
from browser_channel import TEST_CHANNEL
from test_render import StandInPlaywright, playwright_as, png_size
from test_whatsapp_profile import ENV, foreign_letters, ok

from angatlo.adapters.edge_page import Drawing, Drawn, draw_page
from angatlo.agent.messages import GUIDE, MESSAGES
from angatlo.cli.whatsapp_guide import FITS, PDF_NAME, PNG_NAME, SCALE, TEXTS, chat_link, guide_page, main, qr_svg
from angatlo.cli.whatsapp_profile import PROMPTS
from angatlo.label_template import ASSET_ORIGIN
from angatlo.languages import script_language
from angatlo.runtime.compose import COMMAND
from angatlo.runtime.ports import PermanentError

NUMBER = "+1 555-178-5711"
A4_PX = (794, 1123)  # 210 x 297 mm at 96 CSS pixels to the inch, rounded up


def drawn(drawing: Drawing) -> Drawn:
    return Drawn(b"PNG picture", b"%PDF-1.7 page", ())


def test_the_chat_link_is_the_numbers_digits_with_nothing_typed_in():
    assert chat_link(NUMBER) == "https://wa.me/15551785711"
    assert chat_link(" +91 98765 43210 ") == "https://wa.me/919876543210"
    assert chat_link("0091 98765 43210") == "https://wa.me/919876543210"  # 00: dialling out of India


@pytest.mark.parametrize("number", [
    "", "12345", "+1 555 CALL NOW", "+91 98765 43210 12345 6", "javascript:alert(1)",
    "98765 43210", "098765 43210", "+0 98765 43210",  # review, 2 Dec: no country code, so the QR opens no chat
])
def test_anything_but_a_phone_number_with_its_country_code_is_refused(number):
    with pytest.raises(ValueError, match="not a phone number"):
        chat_link(number)


def test_the_page_carries_the_number_and_the_qr_code_that_opens_its_chat():
    page = guide_page(NUMBER)
    assert qr_svg("https://wa.me/15551785711") in page
    assert NUMBER in page


def test_each_language_box_has_its_suggested_message_four_steps_and_the_commands():
    assert [text.language for text in TEXTS] == list(PROMPTS)
    page = html.unescape(guide_page(NUMBER))
    for text in TEXTS:
        assert text.start.count("{prompt}") == 1 and len(text.steps) == 4
        assert set(COMMAND.findall(text.commands)) == set(COMMAND.findall(MESSAGES[GUIDE]))
        for line in (text.heading, PROMPTS[text.language], *text.steps, text.commands):
            assert line in page, line


def test_the_english_steps_are_the_chat_guides_own():
    assert list(TEXTS[0].steps) == re.findall(r"^\d\. (.+)$", MESSAGES[GUIDE], flags=re.MULTILINE)


def test_each_language_is_written_in_its_own_script_alone():
    for text in TEXTS[1:]:
        for line in (text.heading, text.start, *text.steps, text.commands):
            assert script_language(line) == text.language, line
            assert not foreign_letters(line, text.language), line


def test_the_page_asks_only_for_the_bundled_fonts():
    page = guide_page(NUMBER)
    assert re.findall(r"\b(?:src|href)\s*=", page) == []
    addresses = re.findall(r'url\("([^"]+)"\)', page)
    assert addresses and all(address.startswith(f"{ASSET_ORIGIN}/assets/fonts/") for address in addresses)


def test_the_command_draws_one_a4_page_and_writes_the_pdf_and_the_png(tmp_path, capsys):
    asked: list[Drawing] = []

    def draw(drawing: Drawing) -> Drawn:
        asked.append(drawing)
        return drawn(drawing)

    assert main(["--number", NUMBER, "--out", str(tmp_path)], draw=draw) == 0
    assert (tmp_path / PDF_NAME).read_bytes() == b"%PDF-1.7 page"
    assert (tmp_path / PNG_NAME).read_bytes() == b"PNG picture"
    (drawing,) = asked
    assert (drawing.width, drawing.height, drawing.scale, drawing.pdf, drawing.fits) == (*A4_PX, SCALE, True, FITS)
    assert "https://wa.me/15551785711" in capsys.readouterr().out


def test_without_a_number_it_asks_meta_for_the_one_env_names(tmp_path, capsys):
    recorder = Recorder(ok({"display_phone_number": "+91 98765 43210", "verified_name": "Angatlo",
                            "name_status": "APPROVED"}))
    assert main(["--out", str(tmp_path)], env=ENV, http=recorder.client(), draw=drawn) == 0
    assert [request.url.path for request in recorder.requests] == ["/v26.0/1234567890"]
    assert "https://wa.me/919876543210" in capsys.readouterr().out


def test_a_wrong_number_draws_and_writes_nothing(tmp_path, capsys):
    assert main(["--number", "12345", "--out", str(tmp_path)], draw=lambda drawing: pytest.fail("drawn")) == 2
    assert list(tmp_path.iterdir()) == []
    assert "Nothing was written" in capsys.readouterr().out


@pytest.mark.render
def test_edge_draws_the_guide_on_one_a4_page_with_every_script_and_fetches_nothing():
    result = draw_page(Drawing(guide_page(NUMBER), *A4_PX, scale=SCALE, pdf=True, fits=FITS), channel=TEST_CHANNEL)
    assert result.refused == ()
    assert result.pdf.startswith(b"%PDF-") and len(re.findall(rb"/Type\s*/Page\b(?!s)", result.pdf)) == 1
    assert png_size(result.picture) == (A4_PX[0] * SCALE, A4_PX[1] * SCALE)


@pytest.mark.render
def test_a_page_that_asks_for_anything_outside_is_refused_it():
    page = '<!doctype html><meta charset="utf-8"><img src="https://example.org/pixel.png"><p>Angatlo</p>'
    assert draw_page(Drawing(page, 200, 100), channel=TEST_CHANNEL).refused == ("https://example.org/pixel.png",)


@pytest.mark.render
def test_a_page_whose_text_does_not_fit_is_refused():
    page = '<!doctype html><meta charset="utf-8"><div class="box" style="height: 20px; overflow: hidden">' + (
        "Angatlo " * 200) + "</div>"
    with pytest.raises(PermanentError, match="does not fit"):
        draw_page(Drawing(page, 200, 100, fits=".box"), channel=TEST_CHANNEL)


def test_the_page_drawer_starts_chromium_as_the_light_headless_shell_as_the_label_drawer_does(monkeypatch):
    """Playwright's Chromium, on the hosted site and in CI, is no channel at all (ADR 0005); Edge keeps its channel."""
    playwright = StandInPlaywright(PlaywrightError("not here"), PlaywrightError("not here"))
    playwright_as(monkeypatch, playwright)
    for channel, name in (("msedge", "Microsoft Edge"), ("chromium", "Playwright's Chromium")):
        with pytest.raises(PermanentError, match=f"{name} could not start"):
            draw_page(Drawing("<p>Angatlo</p>", 200, 100), channel=channel)
    edge, shell = playwright.options
    assert edge == {"headless": True, "channel": "msedge"}
    assert shell == {"headless": True, "channel": None, "args": ["--disable-dev-shm-usage"]}

"""The label drawer: Edge, driven by Playwright, draws her label as a picture and her print sheet as a PDF.

Tests marked "render" start the Edge installed on this laptop: run them with -m render."""
import contextlib
import re
import struct
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
from browser_channel import TEST_CHANNEL, launch
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright
from test_label_template import COPIED_TABLE, HASH, PRODUCT, READING

from angatlo.adapters.render import (
    LABEL_URL,
    LOAD_FONTS,
    SHEET_URL,
    EdgeLabelDrawer,
    _Job,
    asset_path,
    css_px,
    run_in_page,
)
from angatlo.label_template import ASSET_ORIGIN, ASSETS_DIR, LABEL_MM, label_html, sheet_html
from angatlo.models import LabelReading
from angatlo.runtime.ports import PermanentError, TemporaryError

MM_PER_INCH, CSS_PX_PER_INCH, SCALE = 25.4, 96, 3


def pages(reading: LabelReading = READING) -> tuple[str, str]:
    return label_html(reading, PRODUCT, HASH, has_logo=False), sheet_html(reading, PRODUCT, HASH, has_logo=False)


def png_size(data: bytes) -> tuple[int, int]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def test_only_bundled_fonts_and_images_are_ever_served():
    assert asset_path(ASSETS_DIR, f"{ASSET_ORIGIN}/assets/fonts/NotoSans.ttf") == (
        ASSETS_DIR.resolve() / "fonts" / "NotoSans.ttf")
    for refused in (f"{ASSET_ORIGIN}/assets/../label_template.py", f"{ASSET_ORIGIN}/assets/fonts/%2e%2e/%2e%2e/app.py",
                    f"{ASSET_ORIGIN}/assets/README.md", f"{ASSET_ORIGIN}/assets/fonts/missing.ttf",
                    f"{ASSET_ORIGIN}/assets/fonts/OFL-NotoSans.txt", "https://example.org/assets/fonts/NotoSans.ttf",
                    f"{ASSET_ORIGIN}/other/fonts/NotoSans.ttf", f"{ASSET_ORIGIN}/assets/fonts/NotoSans.ttf?x=1",
                    f"{ASSET_ORIGIN}/assets/fonts/%00.ttf"):
        assert asset_path(ASSETS_DIR, refused) is None, refused


class NoDrawingBrowser:
    """A browser that must not be asked to draw anything."""

    def is_connected(self) -> bool:
        return True

    def new_context(self, **options):
        raise AssertionError("a label nobody was waiting for was drawn")


def test_a_label_whose_caller_gave_up_waiting_is_never_drawn():
    """Review, 1 Dec: a timed-out job stayed queued, and Edge drew it later for nobody."""
    drawer, job, browser = EdgeLabelDrawer(), _Job(*pages()), NoDrawingBrowser()
    job.result.cancel()  # what draw() does when it stops waiting
    assert drawer._handle(None, browser, job, RuntimeError) is browser
    assert job.result.cancelled()


def test_the_page_for_the_picture_holds_a_whole_a6_label():
    assert (css_px(LABEL_MM[0]), css_px(LABEL_MM[1])) == (397, 560)  # 105 x 148 mm at 96 px an inch, rounded up


PNG, PDF = b"\x89PNG\r\n\x1a\nlabel", b"%PDF-1.7 sheet"


class StandInPage:
    def __init__(self, fonts_missing: tuple[str, ...] = ()) -> None:
        self.fonts_missing = fonts_missing

    def goto(self, url, wait_until):
        pass

    def wait_for_function(self, expression, arg=None, timeout=None):  # the drawer's only way to run a script
        value = list(self.fonts_missing) if LOAD_FONTS in expression else False
        return SimpleNamespace(json_value=lambda: {"value": value})

    def locator(self, selector):
        return self

    def screenshot(self, type):
        return PNG

    def pdf(self, **options):
        return PDF


class StandInBrowser:
    """Plays Edge: draws through a stand-in page, or fails as told."""

    def __init__(self, fail_with: Exception | None = None, fonts_missing: tuple[str, ...] = ()) -> None:
        self.fail_with, self.fonts_missing, self.closed = fail_with, fonts_missing, False

    def is_connected(self) -> bool:
        return not self.closed

    def new_context(self, **options):
        if self.fail_with is not None:
            raise self.fail_with
        return self

    def set_default_timeout(self, milliseconds):
        pass

    def route(self, pattern, handler):
        pass

    def new_page(self):
        return StandInPage(self.fonts_missing)

    def close(self):
        self.closed = True


class StandInPlaywright:
    """Plays Playwright: each launch takes the next browser, or raises the next error."""

    def __init__(self, *launches) -> None:
        self.launches, self.launched = list(launches), 0
        self.chromium = self
        self.options: list[dict] = []

    def launch(self, headless, channel=None, **more):
        self.options.append({"headless": headless, "channel": channel, **more})
        self.launched += 1
        found = self.launches.pop(0)
        if isinstance(found, Exception):
            raise found
        return found


def playwright_as(monkeypatch, playwright: StandInPlaywright | Exception) -> None:
    """Make the drawer's thread find this stand-in instead of Playwright."""

    @contextlib.contextmanager
    def stand_in():
        if isinstance(playwright, Exception):
            raise playwright
        yield playwright

    monkeypatch.setattr("playwright.sync_api.sync_playwright", stand_in)


def test_a_crash_while_drawing_is_worth_trying_again_and_edge_starts_afresh(monkeypatch):
    crashed, fresh = StandInBrowser(fail_with=PlaywrightError("Target closed")), StandInBrowser()
    playwright = StandInPlaywright(crashed, fresh)
    playwright_as(monkeypatch, playwright)
    drawer = EdgeLabelDrawer(wait_seconds=5)
    try:
        with pytest.raises(TemporaryError, match="Edge failed"):
            drawer.draw(*pages())
        assert crashed.closed
        assert drawer.draw(*pages()) == (PNG, PDF)
        assert playwright.launched == 2
    finally:
        drawer.close()


def test_edge_is_launched_by_its_channel_and_chromium_means_playwrights_light_headless_shell(monkeypatch):
    playwright = StandInPlaywright(StandInBrowser(), StandInBrowser())
    playwright_as(monkeypatch, playwright)
    for channel in ("msedge", "chromium"):
        drawer = EdgeLabelDrawer(channel=channel, wait_seconds=5)
        try:
            drawer.draw(*pages())
        finally:
            drawer.close()
    edge, shell = playwright.options
    assert edge == {"headless": True, "channel": "msedge"}  # as before
    assert shell["channel"] is None and shell["headless"] is True  # no channel: the headless shell, not full Chromium
    assert shell["args"] == ["--disable-dev-shm-usage"]  # a container's /dev/shm is small


def test_edge_that_cannot_start_sends_her_label_to_a_helper(monkeypatch):
    playwright_as(monkeypatch, StandInPlaywright(PlaywrightError("Chromium distribution 'msedge' is not found")))
    drawer = EdgeLabelDrawer(wait_seconds=5)
    try:
        with pytest.raises(PermanentError, match="Edge could not start"):
            drawer.draw(*pages())
    finally:
        drawer.close()


def test_edge_slow_to_start_is_worth_trying_again(monkeypatch):
    """CodeRabbit, 5 Dec: a start that only timed out was taken for Edge missing, so her label went to a helper."""
    playwright = StandInPlaywright(PlaywrightTimeout("Timeout 180000ms exceeded."), StandInBrowser())
    playwright_as(monkeypatch, playwright)
    drawer = EdgeLabelDrawer(wait_seconds=5)
    try:
        with pytest.raises(TemporaryError, match="slow to start"):
            drawer.draw(*pages())
        assert drawer.draw(*pages()) == (PNG, PDF)
        assert playwright.launched == 2
    finally:
        drawer.close()


def test_when_playwright_cannot_start_a_waiting_label_is_told_at_once(monkeypatch):
    """Review, 1 Dec: a start-up error other than Playwright's own left callers waiting the full minute."""
    playwright_as(monkeypatch, OSError("the driver could not start"))
    drawer = EdgeLabelDrawer(wait_seconds=30)
    started = time.monotonic()
    try:
        with pytest.raises(PermanentError, match="Playwright did not start"):
            drawer.draw(*pages())
        assert time.monotonic() - started < 10
    finally:
        drawer.close()


def test_fonts_that_do_not_load_send_her_label_to_a_helper(monkeypatch):
    playwright_as(monkeypatch, StandInPlaywright(StandInBrowser(fonts_missing=("Noto Sans Telugu",))))
    drawer = EdgeLabelDrawer(wait_seconds=5)
    try:
        with pytest.raises(PermanentError, match="fonts did not load .Noto Sans Telugu."):
            drawer.draw(*pages())
    finally:
        drawer.close()


class StandInRoute:
    def __init__(self, url: str, fail_fulfil: bool = False) -> None:
        self.request = SimpleNamespace(url=url)
        self.fail_fulfil, self.answer, self.aborted = fail_fulfil, None, False

    def fulfill(self, **answer):
        if self.fail_fulfil:
            raise UnicodeEncodeError("utf-8", "x", 0, 1, "surrogates not allowed")
        self.answer = answer

    def abort(self):
        self.aborted = True


def test_the_drawer_serves_her_pages_and_bundled_fonts_and_refuses_everything_else():
    drawer, job = EdgeLabelDrawer(), _Job(*pages())
    page, font, outside, broken = (StandInRoute(LABEL_URL), StandInRoute(f"{ASSET_ORIGIN}/assets/fonts/NotoSans.ttf"),
                                   StandInRoute("https://example.org/pixel.png"), StandInRoute(SHEET_URL, True))
    for route in (page, font, outside, broken):
        drawer._serve(route, job)
    assert page.answer["body"] == job.label_page.encode("utf-8") and page.answer["content_type"].startswith("text/html")
    assert font.answer["content_type"] == "font/ttf" and font.answer["body"][:4] == b"\x00\x01\x00\x00"
    assert outside.aborted and list(drawer.refused) == ["https://example.org/pixel.png"]
    assert broken.aborted  # never left unanswered, which would hold the page until it timed out


def test_a_closed_drawer_draws_nothing():
    drawer = EdgeLabelDrawer()
    drawer.close()
    with pytest.raises(PermanentError, match="closed"):
        drawer.draw(*pages())


@pytest.fixture(scope="module")
def edge():
    drawer = EdgeLabelDrawer(channel=TEST_CHANNEL)
    yield drawer
    drawer.close()


@pytest.mark.render
def test_edge_draws_her_label_as_a_sharp_picture_and_her_sheet_as_one_a4_page(edge):
    png, pdf = edge.draw(*pages())
    width, height = png_size(png)
    expected = [round(mm / MM_PER_INCH * CSS_PX_PER_INCH * SCALE) for mm in LABEL_MM]
    assert abs(width - expected[0]) <= SCALE and abs(height - expected[1]) <= SCALE
    assert pdf.startswith(b"%PDF-")
    assert len(re.findall(rb"/Type\s*/Page\b(?!s)", pdf)) == 1


@pytest.mark.render
def test_every_bundled_font_loads_and_her_own_script_draws(edge):
    png, _ = edge.draw(*pages(replace(READING, food_name_front="సాంబార్ పొడి / सांबार पोडी / ಸಾಂಬಾರ್ ಪುಡಿ")))
    assert png_size(png)[0] > 0  # the drawer refuses a label whose fonts did not all load


@pytest.mark.render
def test_a_font_that_never_arrives_counts_as_not_loaded_instead_of_holding_edge():
    """CodeRabbit, 5 Dec: evaluate has no time limit, so one font load that never ended held the drawer for good."""
    held_for_5_s = (f"async waitMs => Promise.race([({LOAD_FONTS})(waitMs), "
                    "new Promise(done => setTimeout(done, 5000, 'held'))])")
    with sync_playwright() as playwright:
        browser = launch(playwright)
        try:
            page = browser.new_page()
            page.route("**/held.ttf", lambda route: None)  # never answered, like a load that hangs
            page.set_content("<style>@font-face { font-family: Held; src: url(https://fonts.example/held.ttf); }"
                             "</style><p>x</p>")
            assert page.evaluate(held_for_5_s, 500) == ["Held"]
        finally:
            browser.close()


@pytest.mark.render
def test_a_page_that_stops_answering_is_given_up_on_at_its_time_limit():
    """CodeRabbit, 5 Dec: page.evaluate has no time limit, so a page stuck in a script held the drawer for good. The
    drawer runs its checks through run_in_page, whose limit Playwright keeps outside the page; the error that ends
    it closes that Edge, and the next label starts a fresh one (test_a_crash_while_drawing_...)."""
    with sync_playwright() as playwright:
        browser = launch(playwright)
        try:
            page = browser.new_page()
            assert run_in_page(page, "async n => [n, 'answered']", 7, timeout_ms=5000) == [7, "answered"]
            assert run_in_page(page, "() => false", timeout_ms=5000) is False
            page.evaluate("() => { setTimeout(() => { for (;;) {} }, 100); }")  # the page stops answering
            time.sleep(0.5)
            started = time.monotonic()
            with pytest.raises(PlaywrightTimeout):
                run_in_page(page, "() => true", timeout_ms=1000)
            assert time.monotonic() - started < 5
        finally:
            browser.close()


@pytest.mark.render
def test_nothing_outside_the_bundled_files_is_ever_fetched(edge):
    label_page, sheet_page = pages()
    tracked = label_page.replace("</section>", '<img src="https://example.org/pixel.png"></section>', 1)
    edge.draw(tracked, sheet_page)
    assert "https://example.org/pixel.png" in edge.refused


@pytest.mark.render
def test_a_broken_character_in_her_text_does_not_hold_up_the_drawer(edge):
    """Review, 1 Dec: a lone surrogate from a reading stalled every label for 30 s, then failed."""
    started = time.monotonic()
    png, _ = edge.draw(*pages(replace(READING, storage="Keep cool \ud800 and dry")))
    assert png_size(png)[0] > 0 and time.monotonic() - started < 10


@pytest.mark.render
def test_a_full_copied_nutrition_table_and_a_long_address_still_fit_on_a6(edge):
    roomy = replace(READING, nutrition_text=COPIED_TABLE,
                    address_text="Empire Spices & Foods Ltd., A-305, Damji Shamji Corporate Square, Laxmi Nagar, "
                                 "Ghatkopar (E), Mumbai (MH) 400075")
    png, _ = edge.draw(*pages(roomy))
    assert png_size(png)[0] > 0  # a label that does not fit is refused


@pytest.mark.render
def test_a_label_too_long_for_a6_goes_to_a_helper(edge):
    crowded = replace(READING, ingredients=tuple(f"Ingredient number {n}" for n in range(200)))
    with pytest.raises(PermanentError, match="does not fit"):
        edge.draw(*pages(crowded))


@pytest.mark.render
def test_without_the_edge_it_needs_the_label_goes_to_a_helper():
    missing = EdgeLabelDrawer(channel="msedge-canary")  # a build of Edge this laptop does not have
    try:
        with pytest.raises(PermanentError, match="Edge"):
            missing.draw(*pages())
    finally:
        missing.close()


@pytest.mark.render
def test_a_drawing_that_takes_too_long_is_worth_trying_again():
    slow = EdgeLabelDrawer(channel=TEST_CHANNEL, wait_seconds=0.01)
    try:
        with pytest.raises(TemporaryError, match="too long"):
            slow.draw(*pages())
    finally:
        slow.close()

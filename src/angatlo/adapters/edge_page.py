"""One page drawn by a fresh Microsoft Edge, for the commands run by hand: Angatlo's WhatsApp profile picture
and its printed guide.

As with her labels (render.py, ADR 0003), the page is served at a made-up address with the bundled fonts beside
it and every other request is refused, so nothing leaves this laptop; and every font must load before anything
is drawn. Unlike the label drawer, Edge starts and stops within the call: a command draws once and ends.
Errors leave as the ports' errors: PermanentError when Edge is missing or the page is wrong, TemporaryError
when Edge failed and another try may work.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from angatlo.adapters.render import (
    CHANNEL,
    CONTENT_TYPES,
    FONT_WAIT_MS,
    LOAD_FONTS,
    PAGE_TIMEOUT_MS,
    asset_path,
    browser_name,
    launch_options,
    run_in_page,
)
from angatlo.label_template import ASSET_ORIGIN, ASSETS_DIR
from angatlo.runtime.ports import PermanentError, TemporaryError

LOG = logging.getLogger(__name__)
PAGE_URL = f"{ASSET_ORIGIN}/pages/page.html"
OVERFLOWS = """selector => [...document.querySelectorAll(selector)].some(
  box => box.scrollHeight > box.clientHeight + 1 || box.scrollWidth > box.clientWidth + 1)"""


@dataclass(frozen=True)
class Drawing:
    """What to draw, and what to give back."""

    page: str  # the whole HTML page
    width: int  # the window it is drawn in, in CSS pixels
    height: int
    scale: float = 1  # device pixels to each CSS pixel in the picture
    jpeg_quality: int = 0  # 1 to 100 for a JPEG picture; 0 for a PNG one
    pdf: bool = False  # also print the page as a PDF
    fits: str = ""  # a CSS selector: each element it selects must hold all its content


@dataclass(frozen=True)
class Drawn:
    picture: bytes  # the window, as a PNG or a JPEG
    pdf: bytes  # the page printed, or b"" when not asked for
    refused: tuple[str, ...]  # addresses the page asked for and was refused


def draw_page(drawing: Drawing, channel: str = CHANNEL, assets: Path = ASSETS_DIR) -> Drawn:
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise PermanentError("render: Playwright is not installed") from error
    refused: list[str] = []
    try:
        with sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch(**launch_options(channel))
            except PlaywrightError as error:
                name = browser_name(channel)
                raise PermanentError(f"render: {name} could not start ({type(error).__name__}); "
                                     f"is {name} installed?") from error
            try:
                picture, printed = _draw(browser, drawing, assets, refused)
            finally:
                browser.close()
    except PlaywrightError as error:
        raise TemporaryError(f"render: Edge failed ({type(error).__name__})") from error
    return Drawn(picture, printed, tuple(refused))


def _draw(browser: Any, drawing: Drawing, assets: Path, refused: list[str]) -> tuple[bytes, bytes]:
    context = browser.new_context(viewport={"width": drawing.width, "height": drawing.height},
                                  device_scale_factor=drawing.scale)
    try:
        context.set_default_timeout(PAGE_TIMEOUT_MS)
        context.route("**/*", lambda route: _serve(route, drawing.page, assets, refused))
        tab = context.new_page()
        tab.goto(PAGE_URL, wait_until="load")
        failed = run_in_page(tab, LOAD_FONTS, FONT_WAIT_MS)
        if failed:
            raise PermanentError(f"render: the bundled fonts did not load ({', '.join(sorted(set(failed)))})")
        if drawing.fits and run_in_page(tab, OVERFLOWS, drawing.fits):
            raise PermanentError(f"render: the page does not fit ({drawing.fits})")
        if drawing.jpeg_quality:
            picture = tab.screenshot(type="jpeg", quality=drawing.jpeg_quality)
        else:
            picture = tab.screenshot(type="png")
        return picture, tab.pdf(prefer_css_page_size=True, print_background=True) if drawing.pdf else b""
    finally:
        context.close()


def _serve(route: Any, page: str, assets: Path, refused: list[str]) -> None:
    try:
        _answer(route, page, assets, refused)
    except Exception as error:  # an unanswered request would hold the page until it timed out
        LOG.warning("page request failed", extra={"error": type(error).__name__})
        route.abort()


def _answer(route: Any, page: str, assets: Path, refused: list[str]) -> None:
    url = route.request.url
    if url == PAGE_URL:
        # A broken character (a lone surrogate) is printed as "?" rather than failing.
        route.fulfill(status=200, content_type="text/html; charset=utf-8", body=page.encode("utf-8", "replace"))
        return
    path = asset_path(assets, url)
    if path is None:  # only the bundled fonts are served: nothing leaves this laptop
        refused.append(url)
        route.abort()
        return
    route.fulfill(status=200, content_type=CONTENT_TYPES[path.suffix], body=path.read_bytes())

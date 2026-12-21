"""Draws her label with Microsoft Edge, through Playwright (ADR 0003): the A6 label as a PNG for WhatsApp,
and the A4 sheet of four as a PDF to print.

- One thread owns Playwright and one headless Edge: the copy installed with Windows (channel "msedge"), so
  nothing is downloaded. Playwright's sync API runs on that thread only, with its own event loop (on
  Windows a Proactor loop, which can start Edge as a child process). Callers queue a job and wait.
- Each page is served at a made-up address (label_template.ASSET_ORIGIN), with its fonts beside it, from
  the bundled files. Every other request is refused, so drawing a label never touches the internet and
  looks the same on every machine.
- Edge starts with the first label (or at start()), and again after a failure. It stops with the bot.
- Errors leave as the ports' errors: Edge missing, fonts that do not load, or a label that does not fit on
  A6 are PermanentError (a person must look); a timeout or a crash is TemporaryError.
"""
from __future__ import annotations

import logging
import math
import queue
import threading
from collections import deque
from collections.abc import Sequence
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from angatlo.label_template import ASSET_ORIGIN, ASSETS_DIR, LABEL_MM
from angatlo.runtime.ports import PermanentError, ServiceError, TemporaryError

LOG = logging.getLogger(__name__)
CHANNEL = "msedge"
CONTAINER_CHANNEL = "chromium"  # ANGATLO_BROWSER_CHANNEL in the container: the headless shell Playwright installs
WAIT_SECONDS = 60.0
PAGE_TIMEOUT_MS = 30_000
SCALE = 3  # three device pixels to each CSS pixel: about 1191 x 1678 for A6
ASSET_PREFIX = f"{ASSET_ORIGIN}/assets/"
LABEL_URL, SHEET_URL = f"{ASSET_ORIGIN}/pages/label.html", f"{ASSET_ORIGIN}/pages/sheet.html"
CONTENT_TYPES = {".ttf": "font/ttf", ".png": "image/png"}
REFUSED_KEPT = 50
FONT_WAIT_MS = 10_000  # a font still loading after this counts as not loaded, so one stuck load never holds Edge
LOAD_FONTS = """async waitMs => {
  const faces = [...document.fonts];
  const waited = new Promise(done => setTimeout(done, waitMs));
  await Promise.race([Promise.allSettled(faces.map(face => face.load())), waited]);
  return faces.filter(face => face.status !== "loaded").map(face => face.family);
}"""
OVERFLOWS = """() => [...document.querySelectorAll(".label")].some(
  label => label.scrollHeight > label.clientHeight + 1 || label.scrollWidth > label.clientWidth + 1)"""


def run_in_page(page: Any, script: str, arg: Any = None, timeout_ms: float = PAGE_TIMEOUT_MS) -> Any:
    """What a script (a function, maybe async) returns in the page, or Playwright's TimeoutError after timeout_ms,
    even if the page has stopped answering. page.evaluate has no time limit, so one page stuck in it would hold
    the drawer for good; wait_for_function's limit is kept by Playwright, outside the page. The answer is wrapped,
    as wait_for_function waits for a truthy one."""
    answer = page.wait_for_function(f"async arg => ({{ value: await ({script})(arg) }})", arg=arg, timeout=timeout_ms)
    return answer.json_value()["value"]


def css_px(mm: float) -> int:
    """A length in CSS pixels (96 to the inch), rounded up, so a page that size holds it whole."""
    return math.ceil(mm / 25.4 * 96)


def asset_path(assets: Path, url: str) -> Path | None:
    """The bundled file a URL names, or None for anything else: another address, a query, a path that
    climbs out of the folder, or a kind of file a label never uses."""
    if not url.startswith(ASSET_PREFIX) or urlsplit(url).query:
        return None
    name = unquote(url[len(ASSET_PREFIX):])
    if "\x00" in name:
        return None
    root = assets.resolve()
    try:
        path = (root / name).resolve()
    except (OSError, ValueError):  # a name Windows cannot even look up
        return None
    if root not in path.parents or path.suffix not in CONTENT_TYPES or not path.is_file():
        return None
    return path


@dataclass
class _Job:
    label_page: str
    sheet_page: str
    warm_up: bool = False  # only start Edge, so the first label is quick
    result: Future[tuple[bytes, bytes]] = field(default_factory=Future)


def launch_options(channel: str, args: Sequence[str] = ()) -> dict[str, Any]:
    """How Playwright starts the browser on this channel: Edge by its channel. "chromium" (the container, and CI)
    is no channel at all: with headless on and no channel, Playwright starts its light chromium-headless-shell;
    channel="chromium" would start the full browser, which takes more of the free plan's 512 MB. /dev/shm is small
    in a container, so Chromium keeps its shared memory in /tmp there. Playwright's own default already runs
    Chromium without its sandbox: see ADR 0005. The label drawer and the page drawer (edge_page.py) both start
    their browser this way."""
    if channel == CONTAINER_CHANNEL:
        return {"headless": True, "args": ["--disable-dev-shm-usage", *args]}
    options: dict[str, Any] = {"channel": channel, "headless": True}
    return {**options, "args": list(args)} if args else options


def browser_name(channel: str) -> str:
    """The browser in the messages: Edge on a laptop, Playwright's Chromium in the container (CodeRabbit on #16)."""
    return "Playwright's Chromium" if channel == CONTAINER_CHANNEL else "Microsoft Edge"


class EdgeLabelDrawer:
    """The LabelDrawer port, on Microsoft Edge."""

    def __init__(self, assets: Path = ASSETS_DIR, channel: str = CHANNEL, wait_seconds: float = WAIT_SECONDS) -> None:
        self._assets = assets
        self._channel = channel
        self._wait = wait_seconds
        self._jobs: queue.SimpleQueue[_Job | None] = queue.SimpleQueue()
        self._thread: threading.Thread | None = None
        self._guard = threading.Lock()
        self._closed = False
        self.refused: deque[str] = deque(maxlen=REFUSED_KEPT)  # addresses a page asked for and was refused

    def start(self) -> None:
        """Start Edge now, in the background; the log says whether it started."""
        self._queue(_Job("", "", warm_up=True))

    def draw(self, label_page: str, sheet_page: str) -> tuple[bytes, bytes]:
        job = _Job(label_page, sheet_page)
        self._queue(job)
        try:
            return job.result.result(timeout=self._wait)
        except TimeoutError as error:
            job.result.cancel()  # still queued: Edge skips it; already being drawn: it finishes, unread
            raise TemporaryError("render: Edge took too long to draw the label") from error

    def close(self) -> None:
        with self._guard:
            self._closed = True
            thread, self._thread = self._thread, None
        if thread is not None:
            self._jobs.put(None)
            thread.join(timeout=self._wait)

    def _queue(self, job: _Job) -> None:
        with self._guard:
            if self._closed:
                raise PermanentError("render: the label drawer is closed")
            self._jobs.put(job)  # before the thread starts, so a thread that fails at once still answers it
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._work, name="label-drawer", daemon=True)
                self._thread.start()

    def _work(self) -> None:
        """The drawer's own thread: the only one that touches Playwright."""
        try:
            from playwright.sync_api import Error as PlaywrightError
            from playwright.sync_api import sync_playwright
        except ImportError:
            self._give_up(PermanentError("render: Playwright is not installed"))
            return
        try:
            with sync_playwright() as playwright:
                browser = None
                while (job := self._jobs.get()) is not None:
                    browser = self._handle(playwright, browser, job, PlaywrightError)
                _close_quietly(browser)
        except Exception as error:  # Playwright itself could not start: tell the waiting callers at once
            LOG.warning("label drawer could not start Playwright", extra={"error": type(error).__name__})
            self._give_up(PermanentError(f"render: Playwright did not start ({type(error).__name__})"))

    def _handle(self, playwright: Any, browser: Any, job: _Job, playwright_error: type[Exception]) -> Any:
        """Do one job; return the browser to keep for the next, or None so Edge starts afresh."""
        if not job.warm_up and not job.result.set_running_or_notify_cancel():
            return browser  # its caller gave up waiting: nothing to draw
        try:
            if browser is None or not browser.is_connected():
                browser = self._launch(playwright, playwright_error)
            if not job.warm_up:
                job.result.set_result(self._draw(browser, job))
            return browser
        except ServiceError as error:
            job.result.set_exception(error)
            return browser
        except playwright_error as error:
            LOG.warning("label drawing failed", extra={"error": type(error).__name__})
            job.result.set_exception(TemporaryError(f"render: Edge failed ({type(error).__name__})"))
        except Exception as error:  # a fault in drawing: logged, and her label goes to a helper
            LOG.exception("label drawing broke", extra={"error": type(error).__name__})
            job.result.set_exception(PermanentError(f"render: {type(error).__name__}"))
        _close_quietly(browser)
        return None

    def _launch_options(self) -> dict[str, Any]:
        return launch_options(self._channel)

    def _launch(self, playwright: Any, playwright_error: type[Exception]) -> Any:
        from playwright.sync_api import TimeoutError as PlaywrightTimeout  # there for sure: _work imported Playwright

        name = self._browser_name()
        try:
            browser = playwright.chromium.launch(**self._launch_options())
        except PlaywrightTimeout as error:  # it is there but was slow, as on a busy laptop: worth trying again
            LOG.warning("label browser was slow to start", extra={"browser": name, "error": type(error).__name__})
            raise TemporaryError(f"render: {name} was slow to start") from error
        except playwright_error as error:
            LOG.warning("label browser could not start", extra={"browser": name, "error": type(error).__name__})
            raise PermanentError(f"render: {name} could not start ({type(error).__name__}); "
                                 f"is {name} installed?") from error
        LOG.info("label browser started", extra={"browser": name})
        return browser

    def _browser_name(self) -> str:
        return browser_name(self._channel)

    def _draw(self, browser: Any, job: _Job) -> tuple[bytes, bytes]:
        context = browser.new_context(viewport={"width": css_px(LABEL_MM[0]), "height": css_px(LABEL_MM[1])},
                                      device_scale_factor=SCALE)
        try:
            context.set_default_timeout(PAGE_TIMEOUT_MS)
            context.route("**/*", lambda route: self._serve(route, job))
            page = context.new_page()
            self._open(page, LABEL_URL)
            png = page.locator(".label").screenshot(type="png")
            self._open(page, SHEET_URL)
            return png, page.pdf(prefer_css_page_size=True, print_background=True)
        finally:
            context.close()

    @staticmethod
    def _open(page: Any, url: str) -> None:
        """Load one of the job's pages and check it: every bundled font loaded, and every label fits."""
        page.goto(url, wait_until="load")
        failed = run_in_page(page, LOAD_FONTS, FONT_WAIT_MS)
        if failed:
            raise PermanentError(f"render: the bundled fonts did not load ({', '.join(sorted(set(failed)))})")
        if run_in_page(page, OVERFLOWS):
            raise PermanentError("render: her label does not fit on A6")

    def _serve(self, route: Any, job: _Job) -> None:
        try:
            self._answer(route, job)
        except Exception as error:  # an unanswered request would hold the page until it timed out
            LOG.warning("label page request failed", extra={"error": type(error).__name__})
            route.abort()

    def _answer(self, route: Any, job: _Job) -> None:
        url = route.request.url
        if url in (LABEL_URL, SHEET_URL):
            page = job.label_page if url == LABEL_URL else job.sheet_page
            # A broken character in her text (a lone surrogate) is printed as "?" rather than failing.
            route.fulfill(status=200, content_type="text/html; charset=utf-8", body=page.encode("utf-8", "replace"))
            return
        path = asset_path(self._assets, url)
        if path is None:  # nothing leaves this laptop, and only bundled files are served
            self.refused.append(url)
            route.abort()
            return
        route.fulfill(status=200, content_type=CONTENT_TYPES[path.suffix], body=path.read_bytes())

    def _give_up(self, error: ServiceError) -> None:
        """This thread is ending: answer every waiting label, and let the next one start a fresh thread. Both
        happen under the guard, so a label queued meanwhile is either answered here or starts that thread."""
        with self._guard:
            if self._thread is threading.current_thread():
                self._thread = None
            self._refuse_waiting(error)

    def _refuse_waiting(self, error: ServiceError) -> None:
        while True:
            try:
                job = self._jobs.get_nowait()
            except queue.Empty:
                return
            if job is not None and not job.warm_up and job.result.set_running_or_notify_cancel():
                job.result.set_exception(error)


def _close_quietly(browser: Any) -> None:
    if browser is None:
        return
    try:
        browser.close()
    except Exception as error:  # it may have gone already; the next label starts a new one
        LOG.info("Edge closed with an error", extra={"error": type(error).__name__})

"""The browser that the opt-in browser tests (pytest -m render) start: the laptop's Microsoft Edge, as before, or
Playwright's light Chromium when ANGATLO_BROWSER_CHANNEL=chromium, as on the hosted site and in the Browser tests
workflow (.github/workflows/browser.yml). In CI a browser that does not start fails the test, because a skipped
browser test would look like a pass."""

import os

import pytest

from angatlo.adapters.render import CHANNEL, launch_options

TEST_CHANNEL = os.environ.get("ANGATLO_BROWSER_CHANNEL") or CHANNEL


def launch(playwright, args=()):
    """Start the test browser the way the label drawer starts its own (render.launch_options)."""
    return playwright.chromium.launch(**launch_options(TEST_CHANNEL, args))


def browser_did_not_start(reason: str) -> None:
    """Skip on a laptop without the browser, as before; fail in CI (GitHub sets CI), where the tests must run."""
    if os.environ.get("CI"):
        pytest.fail(f"{reason}. In CI the browser tests must run, not be skipped.")
    pytest.skip(reason)

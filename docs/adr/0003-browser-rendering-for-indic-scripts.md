# ADR 0003: Draw labels with a browser engine, so Indian scripts print correctly

- **Status:** Accepted
- **Date:** 29 Nov 2026, with the approved build plan
- **Related:** [Architecture](../architecture.md) · [PRD](../PRD.md)

## Context

- Angatlo sends her a corrected label, ready to print, as a PNG and a PDF.
- The required details must be in English or Hindi, and she may add her own language, such as Telugu. So one label often mixes scripts.
- Indian scripts need **shaping**. Letters join into conjuncts, and vowel signs change form or position. Text drawn without shaping shows broken letters. On a label, that looks wrong and can be misread.
- Angatlo runs on Windows. Three ways to draw labels were weighed:
  - **ReportLab**, the usual Python PDF library. Its default install breaks Indic conjuncts. Shaping with HarfBuzz arrived only in version 4.4 (April 2025), as an optional extra (`uharfbuzz`) that ReportLab called experimental.
  - **Pillow**, the usual Python image library. It shapes text only through libraqm. Pillow's wheels load FriBiDi for libraqm at runtime, and on Windows that means compiling FriBiDi and installing `fribidi.dll` by hand. Without it, Pillow has no raqm, so it cannot shape.
  - **A browser engine.** Browsers already shape Indian scripts correctly. Microsoft Edge is built on Chromium, comes with Windows, and Playwright can drive the copy already installed.
- One more Windows detail. The browser runs as a child process, and on Windows, asyncio can start child processes only on the Proactor event loop. The web server may run a different loop.

## Decision

1. Write each label as HTML and CSS, and draw it with **Playwright driving Microsoft Edge** (the `msedge` channel).
2. **Bundle the Noto fonts** we print with, so the output never depends on the fonts installed on a machine.
3. Produce **both a PNG and a PDF** from the same page.
4. Run Playwright **on its own thread, with its own Proactor event loop**, apart from the web server.
5. Cache renders by content hash. Gate G1 is tied to the label's content hash, so the label she approves is the label we print.
6. `render.py` is the real adapter behind the `LabelRenderer` port. Tests use a fake.

## Consequences

**Good**

- Telugu and Hindi conjuncts print correctly.
- Bundled fonts give the same label on every machine and every run.
- One HTML template gives both the PNG and the PDF.
- Edge is already on the machine, so there is no separate browser to download.

**Costs and risks**

- Drawing needs a real browser, which is heavier than a Python library. Caching by content hash keeps repeat renders free.
- An Edge update could change the output slightly.
- The thread and loop set-up is extra code, and it must be tested on Windows. This is the plan's "Windows, OneDrive and the event loop" risk: Playwright gets its own thread and loop.

## Sources

- **Pillow** documentation, "Building from source", section "External libraries" (libraqm), read on 29 Nov 2026: <https://pillow.readthedocs.io/en/stable/installation/building-from-source.html>
- **ReportLab** 4.4.0 release notes (shaping added as an experimental feature): <https://docs.reportlab.com/releases/notes/whats-new-44/>
- **Playwright for Python**, "Browsers", section "Google Chrome & Microsoft Edge" (the `msedge` channel): <https://playwright.dev/python/docs/browsers>
- **Python** documentation, "asyncio: Platform Support", section "Subprocess Support on Windows": <https://docs.python.org/3/library/asyncio-platforms.html>
- **Noto fonts:** <https://notofonts.github.io/>
- **The build plan** approved on 29 Nov 2026: "Print-ready labels that shape Indian scripts correctly", with "ReportLab … breaks Indic conjuncts".

## Update, 17 Dec 2026

The hosted demo on Render does not use Edge. It sets `ANGATLO_BROWSER_CHANNEL=chromium` (`render.yaml`, `Dockerfile`), and Playwright starts its light chromium-headless-shell there (`adapters/render.py`). Edge stays the laptop default. The decision is unchanged: a browser engine shapes the scripts; only the browser differs.

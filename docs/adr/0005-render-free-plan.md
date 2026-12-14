# ADR 0005: A public demo on Render's free plan, with a demo helper

- **Status:** Accepted
- **Date:** 14 Dec 2026
- **Related:** [ADR 0003](0003-browser-rendering-for-indic-scripts.md) · [ADR 0004](0004-web-chat-channel.md) · [Team setup](../../TEAM-SETUP.md), section 10

## Context

- Judges test a public copy, and the team has no money for hosting. The chat so far ran on the team laptop behind a Cloudflare quick tunnel, which is not there when the laptop sleeps.
- Render's free plan runs a Docker web service for nothing: 0.1 CPU, 512 MB of memory, one instance, no disk that lasts, asleep after 15 minutes without a visit, about a minute to wake, 750 instance hours a month.
- The café helper is a person at the helper console. A judge has none, so two kinds of task would hold her chat for good.

## Decision

1. **Settings from the environment, defaults unchanged.** `ANGATLO_HOST` (127.0.0.1 or 0.0.0.0), `ANGATLO_BROWSER_CHANNEL` (msedge or chromium), `ANGATLO_DEMO_HELPER` and `ANGATLO_TRUST_FORWARDED` (on or off), and Render's `PORT` and `RENDER_EXTERNAL_HOSTNAME` when `ANGATLO_PORT` and `ANGATLO_PUBLIC_HOST` are empty. Each is checked in its form at start, as the others are. The helper console always stays on 127.0.0.1, so it is never public; CI checks this from outside the container.
2. **One container, the light browser.** `python:3.11-slim`, the package installed editable (every file under `src` is read as in git), and `playwright install --with-deps --only-shell chromium`. `ANGATLO_BROWSER_CHANNEL=chromium` launches with no channel: Playwright then starts `chromium-headless-shell`, while `channel="chromium"` would start the full browser (Playwright's browser docs). Chromium also gets `--disable-dev-shm-usage`, because a container's `/dev/shm` is small. The app runs as a non-root user.
3. **No extra sandbox switch.** Playwright's `chromiumSandbox` option defaults to off, so it already starts Chromium with `--no-sandbox`, as it does for Edge today; a container without extra privileges cannot start Chromium's own sandbox. This is acceptable because the browser draws only our own templates: every address except the made-up one for the bundled pages and fonts is refused (ADR 0003), and no page of hers or anyone else's is ever opened.
4. **The demo helper** (`demo_helper.py`, on only with `ANGATLO_DEMO_HELPER=on`). It looks at the open tasks every 2 seconds and, 6 seconds after one of two kinds opens, closes it in her own queue the way the console does: it checks the task is still open and still the newest of its kind, tells her, calls `Runtime.resolve_handoff` and closes the rows. `verify_fssai` is closed with the facts the console's form sends (`fssai_verified=yes` and the checked number). `listing_error` first saves a made-up shop in Mysuru, Karnataka (PIN 570001, an example.com email, a landline in an unused exchange, because the shop form cannot do without a phone), then closes with no facts, so her listing is checked again. The message is `demo_helper_note`, "In this demo, the café helper's step is simulated.", translated into her language like every fixed message (kept once per language). Every other kind of task waits for a person. A task a person closed meanwhile is left alone; a failure is logged with its error type and tried again after 30 seconds; the note is said once per task.
5. **Her address behind Render.** Render does not document a header for it. Reports on its forum say its proxy keeps a visitor's own `X-Forwarded-For` and adds the address it saw to the end, and that it sits behind Cloudflare, so `CF-Connecting-IP` can also be written by a visitor. With `ANGATLO_TRUST_FORWARDED=on`, `client_address.forwarded_client` walks `X-Forwarded-For` from the right, skips Cloudflare's published ranges and every non-public address, and takes the first address left. Anything a visitor writes stands to the left of what the proxies add, so it is never reached; `CF-Connecting-IP` is ignored. If every entry is a proxy, the connection's own address is used. Judges on different networks get their own limits.
6. **The health check by any Host.** `/health` answers `{"status": "ok"}` whatever Host asks, because Render's docs say its check uses the service's `onrender.com` name or a custom domain but do not show the header, and a refused check restarts the service. Every other path still answers only the names on the list (`RENDER_EXTERNAL_HOSTNAME` is added as `ANGATLO_PUBLIC_HOST` when that is empty).
7. **A wiped disk is a fresh start.** The database, its lock and the logs go to `~/.local/share/Angatlo` (created on start, the user's home in the image). A cookie from before the wipe is a valid secret with no chat: the page loads and the chat is empty (tested). Nothing is kept across restarts, and the README says so.
8. **Blueprint and keep-warm.** `render.yaml`: a Docker web service, free plan, Singapore, branch `main`, `autoDeployTrigger: commit`, `/health`, the settings above, `SARVAM_DAILY_RUPEES=50`, and `SARVAM_API_KEY` with `sync: false`, so Render asks for it. `keep-warm.yml` asks for `/health` every 10 minutes until 31 Dec 2026, from the repository variable `ANGATLO_URL`, and never fails the run.
9. **CI proves the container** (`container.yml`): it builds the image, runs it with `--memory=512m --memory-swap=512m --cpus=0.1` (the free plan's tenth of a CPU) and a made-up key, waits for `/health`, loads the page, draws a label as PNG and PDF twice with the headless shell while `/health` is still asked, checks port 8001 cannot be reached from outside and prints the image size, the seconds and the memory used. No Sarvam call. In the first run at that speed (14 Dec 2026, run 49235975243): `/health` answered 8 s after the start, the page took 0.5 s, the first label 24 s with the browser's start and the second 13.0 s (the bot waits 60 s), `/health` answered within 0.5 s while a label was drawn, and memory peaked at 434 MB, file cache included.

## What was read

Render's Blueprint spec (field names, `autoDeployTrigger` replacing `autoDeploy`, `sync: false` asked only when the Blueprint is first created), its free plan page (sleep after 15 minutes, about a minute to wake, files lost at restart, 750 hours, one instance), its environment variables page (`PORT` defaults to 10000, `RENDER_EXTERNAL_HOSTNAME`), its health check page (HTTP check, 2xx within 5 seconds, restart after 60 seconds of failures; the Host is the onrender.com name), Playwright's browser page (no channel plus headless is the headless shell; `--only-shell`), and Render's community posts on `X-Forwarded-For`.

## Not verified

- Which header carries her address on Render, and whether Render adds to or replaces `X-Forwarded-For`: the walk from the right works for either, but it has not been seen on a live service. If every judge showed the same address, the limits would be shared; check the first visits.
- The exact Host Render's health check sends; the exemption makes it not matter.
- Speed and memory on Render itself: CI measures the container at the free plan's 512 MB and 0.1 CPU, on GitHub's machine, with no maker's photos and no second visitor at the same time.
- Whether the free plan's 750 hours cover a month with keep-warm on: one service awake all month is 744 hours, so it fits only when nothing else in the workspace runs.
- That `angatlo.onrender.com` is free; Render adds a suffix when it is not.

- **A known limit (security review).** Anyone can send requests from a Cloudflare address, such as a Cloudflare Worker, and a forged left-hand entry could then be taken as her address, so a determined script could rotate addresses past the per-address limits. The backstop is the day's Sarvam cap (₹50, counted from the last restart) and the per-maker limits. The demo helper refuses to start with WhatsApp. The image and its Python packages are not pinned by digest or lockfile.

## Consequences

- The judges' copy needs no laptop. Its cost is the Sarvam spend. The team allows ₹100 a day. The day's count is in the database, which a restart wipes, so the cap is set to ₹50: a day with one restart stays within ₹100, but a day with many visitors and more restarts could pass it.
- It is a demo: a maker's chat does not outlive a restart, and the café helper's steps are simulated. The README, the form and the video say so.
- Two kinds of task are closed with no person. Only these two, only with the setting on, and always with a message to her.

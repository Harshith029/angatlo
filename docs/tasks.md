# Angatlo prototype: tasks and schedule

- **Source:** the build plan approved on 29 Nov 2026
- **Goal:** an MVP by 6 Dec, judging-ready by 10 Dec
- **Related:** [PRD](PRD.md) · [Architecture](architecture.md) · step-by-step help for the team's tasks: [TEAM-SETUP.md](../TEAM-SETUP.md)

"Claude builds" is the code and docs work. "Team does" is what needs the team's own accounts, phones, keys and people. Tick each box when it is done.

## Key dates

| Date | Milestone |
|---|---|
| 29 Nov | Build plan approved |
| 30 Nov | ONDC's validator running in Docker, with passing envelopes frozen as fixtures (day 2). Done early, on 29 Nov. |
| 2 Dec | Label reader bake-off |
| 3 Dec | First real end-to-end run on a phone |
| 6 Dec | **MVP complete** |
| 9 Dec | Accuracy run and the ₹ per case report |
| 10 Dec | **Judging-ready** |
| 12 Dec | The team submits |
| 13 Dec, 11:59 pm | **Deadline.** Only the team leader submits, from the HackCulture dashboard. |

## Rules for the schedule

- A strict MVP cut by 6 Dec.
- Stretch goals only after 10 Dec, and only if the MVP is solid.
- 13 Dec is kept as a buffer.

## 29–30 Nov: foundations

### Claude builds

- [x] Add the missing `__init__.py` files
- [x] Planning docs: [PRD](PRD.md), [architecture](architecture.md), [ADR 0001](adr/0001-rules-decide-ai-reads.md), [ADR 0002](adr/0002-ondc-official-validator.md), [ADR 0003](adr/0003-browser-rendering-for-indic-scripts.md) and this task list
- [x] Run `git init`
- [ ] A private GitHub repo plus CI, after the team leader OKs it
- [x] Create the runtime folder, `%LOCALAPPDATA%\Angatlo`
- [x] Start ONDC's validator in Docker, and freeze a passing RET10 `on_search` envelope as a fixture. Two pass: sambar powder and mango pickle ([tools/ondc_validator/README.md](../tools/ondc_validator/README.md)).
- [x] Write `catalogue.py` with its tests, test-first
- [x] Build the pure `step()` core
- [x] Fakes that can fail on demand, one for each port
- [x] Write the golden demo test, with 3 failure branches: a blurry photo, a misheard answer, and the helper's FSSAI check
- [x] Give the team a one-page setup checklist: Meta, WhatsApp, Sarvam and Gemini keys, and label photos ([TEAM-SETUP.md](../TEAM-SETUP.md))

### Team does

- [ ] Create the Meta app, and get a WhatsApp test number
- [ ] Register the test phones
- [ ] Get a permanent System User token
- [ ] Get a Sarvam key
- [ ] Get a Gemini key
- [ ] Photograph 20 shop labels (TEAM-SETUP.md gives 1 Dec as the last day)

## 1–3 Dec: real services

### Claude builds

- [x] WhatsApp adapter (29 Nov): webhook signature check, messages in and out, voice notes and media, tested on Meta's payload shapes
- [x] Sarvam adapter, proven by an audio round trip. Built and tested on 29 Nov. Done 4 Dec: the live smoke test spoke Telugu and heard it back, through the bot's spend guard.
- [x] Photo check (29 Nov): an unreadable, too small, too dark or blurry photo goes back in about 0.1 s, before any AI. Its thresholds are first choices from drawn test photos; tune them on the team's 20 label photos with `python -m angatlo.cli.photo_check <folder>`.
- [x] Label readers (29 Nov): Sarvam Document AI Extract and Google Gemini behind one contract (`adapters/label_reader.py`), plus the bake-off command `python -m angatlo.cli.bakeoff` (template and run).
- [x] **Label reader bake-off, 2 Dec:** Sarvam Document AI Extract against Google Gemini's free tier. The winner wrongly passes fewer label items on the 5 graded photos. Done 30 Nov, early: Sarvam won, with no false passes on the 22 items marked missing or unclear, against one for Gemini (readers' instructions `bc1b6760dff1`; the report is in the team's bake-off folder).
- [x] Label renderer (1 Dec: Edge through Playwright, bundled Noto fonts; drafts until the official FSSAI logo is added)
- [x] **First real end-to-end run on a phone, 3 Dec.** Done 2 Dec on WhatsApp, before Meta's restriction (test listing `TEST-20261202-1`).
- [ ] **Web chat, built 3 Dec** ([ADR 0004](adr/0004-web-chat-channel.md)). Meta restricted Angatlo's WhatsApp business on 2 Dec, so makers now chat on a web page through the tunnel. It is tested on fakes and in Edge at phone size. Live runs on 4 Dec, with real Sarvam: this laptop end to end (test listing `TEST-20261204-1`), and an Android phone with Chrome through the tunnel (language, consent, a voice note). Next: camera photos, the label, Change and Delete on a phone, and an iPhone check.

### Team does

- [ ] Grade the 5 bake-off labels blind, before the 2 Dec bake-off. Claude graded them from the photos alone on 30 Nov, before any reader ran; a teammate should still spot-check those grades.
- [ ] Then grade the 15 held-out labels blind. They are needed before the 9 Dec accuracy run, and TEAM-SETUP.md gives 8 Dec as the last day.
- [ ] Review the Kannada, Telugu and Hindi messages with `python -m angatlo.cli.phrases`, by 6 Dec (TEAM-SETUP.md section 6)

## 4–6 Dec: the full flow (MVP)

### Claude builds

- [x] Answer parsing and read-backs. Done: her answers are parsed (`runtime/answers.py`). An answer in her own words (text, a number or a date) is read back for her yes before it is kept; a tapped choice is kept as it is.
- [x] Gates G1–G3. Done: her label (G1), her price (G2) and her listing (G3), each approval tied to a hash of exactly what she saw.
- [x] Helper console (`/helper`). Done 1 Dec, on its own listener at http://127.0.0.1:8001, with **Write to her** for web makers since 3 Dec.
- [x] ONDC validating and the submit flow. Done: the listing check, then her test listing in Angatlo's test seller app (`TEST-20261202-1` on WhatsApp, `TEST-20261204-1` on the web chat).
- [x] Delete-my-data. Done: one step wipes her case, her chat and her files; on 4 Dec the web chat's Menu left only the goodbye.
- [x] Metering. Done: every paid call is kept in `usage`, priced per case on the console and by `cli/cost_report.py`.
- [ ] **MVP complete, 6 Dec**

### Team does

- [ ] Line up 3–5 makers and 2–3 shops

## 7–8 Dec: what makes it different

### Claude builds

- [x] GST radius: an in-state delivery area (pincode lists or a circle), with an envelope that also passes ONDC's validator. Done 2 Dec: her state's PIN codes (type 11) from India Post's directory; ONDC's official validator accepted every state's area.
- [x] Freshness windows. Done 4 Dec (`channels.py`): she sells a batch herself until her label's use-by date; online orders must reach buyers while 30% of the shelf life or 45 days is left (FSSAI's e-commerce rule). She is told both dates after her test listing is saved.
- [x] Price floor: below the lowest safe price she is warned and asked again.
- [x] `/trace/{case}`. Done 4 Dec: every step, how long her label and listing took, and what her case cost at most, on the helper console.
- [x] Minimal batch log. Done 4 Dec: approving her label keeps the batch with its packing date and shelf life (`batches`), shown with its dates on her case's page; deleted with her case.

### Team does

- [ ] User tests, with consent, with one person playing the café helper

## 9 Dec: measure

### Claude builds

- [x] The accuracy run's command. Built 4 Dec: `python -m angatlo.cli.evaluate FOLDER --frozen VERSION` writes `docs/eval-report.md` (TEAM-SETUP.md, section 11). It runs only when:
  - every held-out label is fully graded;
  - the prompt is still at the version the bake-off chose.
- [x] The ₹ per case report. Done 4 Dec: `python -m angatlo.cli.cost_report` wrote `docs/cost-report.md` from the bot's database.

### Team does

- [ ] Run the accuracy test on the 15 held-out labels, once every grade is settled: `py -3.11 -m angatlo.cli.evaluate C:\angatlo-labels\heldout --frozen bc1b6760dff1` (TEAM-SETUP.md, section 11).
  - It costs about ₹2 a photo, about ₹90 for 15 labels of 3 photos.
  - Like the bake-off, it is not counted in the bot's daily cap.
- [ ] Write up the test findings

## 10 Dec: judging-ready

### Claude builds

- [ ] Hardening
- [ ] Security review
- [ ] Code-review agent pass, and the fixes it finds
- [x] README and runbook. Done 4 Dec: `README.md` says what works, how to run it and every command; `TEAM-SETUP.md` section 10 is the runbook.

### Team does

- [ ] Demo rehearsal
- [ ] Update the deck with the measured numbers

## 11–12 Dec: stretch and submit

### Claude builds

- [ ] Stretch, only if the MVP is solid: the passport and QR code, a "Why?" button, a recall drill
- [x] Web-simulator fallback. Done 3 Dec, as the web chat itself ([ADR 0004](adr/0004-web-chat-channel.md)). On 4 Dec it gained her four steps above the chat, and a QR code on a laptop screen that opens it on a phone.

### Team does

- [ ] Record the demo video
- [ ] **Submit by 12 Dec**

## 13 Dec: buffer

- [ ] Buffer for both. The deadline is 11:59 pm, and only the team leader can submit.

## Checks before we call it done

These come from the plan's verification section.

- [ ] **Unit tests:** the pure core and domain, written test-first. The rules have 100% coverage, and the whole project at least 80%.
- [ ] **Contract tests:** each adapter against official example payloads (`httpx.MockTransport`), plus HMAC signature tests and the button-length test. WhatsApp and Sarvam were done on 29 Nov.
- [ ] **ONDC:** the frozen envelope passes the dockerised official validator, and the test suite runs the in-house check against it.
- [ ] **Golden conversation:** the demo flow plus three failure branches (a blurry photo, a misheard answer, the helper's FSSAI check) runs on fakes in CI.
- [x] **Live smoke test:** `python -m angatlo.cli.smoke` makes one real call to each paid Sarvam service, through the bot's spend guard: it translates, speaks, hears and reads a test label. Built 4 Dec; its first live run passed all four checks for ₹2.41. One message from a phone checks WhatsApp.
- [ ] **Accuracy:** `python -m angatlo.cli.evaluate` runs the frozen prompt on the held-out labels and writes `docs/eval-report.md` with:
  - the false-pass rate and its 95% range;
  - per-item agreement.

  Built 4 Dec; the team runs it on 9 Dec.
- [ ] **End to end:** a real phone completes the demo flow, `/trace/{case}` shows each step, and `/helper` resolves the handoff.

## Decisions still open

- **The label reader (decided on 30 Nov).** Sarvam won the bake-off, so real makers' photos are read by Sarvam, and Gemini's free tier stays with test labels. See [open point 8](architecture.md#13-open-points).
- **The barcode (decided on 29 Nov).** Angatlo sends her EAN when her pack has a barcode, and otherwise a seller code ("5:"), which ONDC's spec and its current Workbench accept. Done on 29 Nov: ONDC's hosted Protocol Workbench accepted all three fixtures. See [open point 9](architecture.md#13-open-points).
- **Sarvam's daily cap on the user-test days.** ₹25 a day (`SARVAM_DAILY_RUPEES`) covers one or two full cases. Raising it for 7–8 Dec is the team leader's decision.
- **A fixed address for the web chat, before the finale.** A quick tunnel's address changes each time it starts, and every maker's chat then starts over. A fixed one needs a named Cloudflare tunnel with a domain, or another tunnel service with an account. See [ADR 0004](adr/0004-web-chat-channel.md).

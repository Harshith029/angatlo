# Angatlo architecture

- **Status:** planned design, from the build plan approved on 29 Nov 2026
- **Related:** [PRD](PRD.md) · [Tasks and schedule](tasks.md) · [ADR 0001](adr/0001-rules-decide-ai-reads.md) · [ADR 0002](adr/0002-ondc-official-validator.md) · [ADR 0003](adr/0003-browser-rendering-for-indic-scripts.md)

## 1. The idea in short

Angatlo is built as **ports and adapters around a pure decision core**.

- The **core** makes every decision. It never sends a message, reads a file or calls an API, so it is easy to test.
- A **port** is an interface the system needs, such as "send a WhatsApp message" or "read these label photos".
- An **adapter** is the code behind a port. Each port has a real adapter and a fake one. The fakes can fail on demand, so the tests cover errors too.
- **Worker threads** join them up. They feed events into the core and carry out the commands it returns.

## 2. Diagram

```mermaid
flowchart LR
    maker(["Home food maker<br/>WhatsApp on her phone"])
    helper(["Café helper<br/>browser on the Angatlo machine"])

    subgraph outside["Outside services"]
        meta["WhatsApp Cloud API<br/>Graph v26.0"]
        sarvamApi["Sarvam APIs"]
        geminiApi["Google Gemini API"]
        ondcV["ONDC log-validation-utility<br/>Docker, pinned commit"]
        edgeB["Microsoft Edge"]
        db[("SQLite file<br/>in the runtime folder")]
    end

    subgraph adapters["Adapters: real code at the edges"]
        web["FastAPI web app"]
        waA["whatsapp.py"]
        svA["sarvam.py, audio.py"]
        lrA["label_reader_sarvam.py<br/>label_reader_gemini.py"]
        rdA["render.py"]
        ovA["ondc_validator.py"]
        stA["sqlite_store.py"]
    end

    subgraph ports["Ports: Protocols, each with a fake for tests"]
        portList["Messenger · SpeechToText · TextToSpeech<br/>LabelReader · AnswerParser · LabelRenderer<br/>CatalogueValidator · CaseStore · Inbox · Outbox<br/>HandoffQueue · Timers · Meter"]
    end

    worker["Worker threads<br/>one maker at a time"]

    subgraph core["Pure core: decides, no input or output"]
        stepFn["agent/core.py<br/>step(case, event, now)<br/>returns (case, commands)"]
        domain["Existing rules and domain<br/>check_label · sort_fixes · cost_sheet<br/>fssai_tier · gst_route · build_item"]
        newMods["New pure modules<br/>questions.py · draft.py<br/>channels.py · catalogue.py"]
    end

    maker <--> meta
    meta -- "signed webhook" --> web
    helper -- "127.0.0.1 only" --> web
    web -- "writes to inbox" --> portList
    worker -- "claims messages, runs commands" --> portList
    worker -- "event" --> stepFn
    stepFn -- "new case and commands" --> worker
    stepFn --> domain
    stepFn --> newMods
    portList -. "implemented by" .-> adapters
    waA --> meta
    svA --> sarvamApi
    lrA --> sarvamApi
    lrA --> geminiApi
    rdA --> edgeB
    ovA --> ondcV
    stA --> db
```

## 3. How one message moves through the system

1. Meta sends her message to `POST /webhook`.
2. The web app checks the signature in `X-Hub-Signature-256` against the raw body.
3. It writes the message to the `inbox` table, keyed by its unique WhatsApp message id. Only then does it reply 200.
4. A worker claims her messages, one maker at a time. Photos wait 8 s, so photos sent together are read together.
5. The worker loads her case and calls `step(case, event, now)`.
6. `step()` returns the new case and a list of commands, such as "send this message", "read these photos" or "open a handoff for a helper".
7. In one database transaction, the worker saves the new case (with a version check), adds an `audit` row, and adds an `outbox` row for each command.
8. The worker carries out each outbox row through its port, and marks it done.
9. Each result, such as a finished label reading, comes back as a new event. The loop runs again.

## 4. Components

### 4.1 The pure core

- `agent/core.py` holds `step(case, event, now) -> (case, commands)`.
  - The case, the plan and the conversation all live in this one pure function, with no input or output.
  - The time is passed in as `now`, so tests can control it.
- It reuses the existing modules: `check_label`, `sort_fixes`, `cost_sheet`, `fssai_tier`, `gst_route` and `build_item`.
- New pure modules:

  | Module | Job |
  |---|---|
  | `questions.py` | Maps each gap to a question: the answer type, the buttons, and which draft field the answer fills |
  | `draft.py` | A `LabelDraft` that records where each field came from. It is merged into the `LabelReading` before every re-check. |
  | `channels.py` | Freshness windows per channel, and the sales radius |
  | `catalogue.py` | Builds the full ONDC `on_search` envelope (see below) |

- `ItemSpec` gains an `effective_from` date, so a rule can be scheduled to start later ([ADR 0001](adr/0001-rules-decide-ai-reads.md)).

`catalogue.py` in more detail ([ADR 0002](adr/0002-ondc-official-validator.md)):

- It maps the product category to the block ONDC requires, mirroring ONDC's own table.
- It fills "NA" for licence fields that do not apply.
- It builds the full `on_search` envelope.
- The price is her approved price, and the MRP (maximum retail price) is the maximum.

`channels.py` in more detail:

- **Freshness.** From her shelf life and packing date, it works out for each channel when a batch stops being sellable. ONDC needs 30% or 45 days left, and Amazon needs 3 months.
- **Sales radius.** It follows `gst_route()`: in her state now, after a PAN enrolment (Notification 34/2023-Central Tax); across India after GST registration (CGST Act, section 24(i)). The ONDC item's delivery area is set to match.

### 4.2 What already exists

These modules were built and tested before the plan (77 tests passing on 29 Nov). They are reused as they are. All of them are pure functions over frozen dataclasses.

| Module | What it does |
|---|---|
| `models.py` | The shared data types: `Product`, `LabelReading`, `Finding`, `Status`, `FixKind` |
| `rules/items.py` | The 15 FSSAI label items, each with the regulation behind it |
| `rules/label_rules.py` | `check_label()`: decides each of the 15 items and cites its clause |
| `rules/allergens.py` | FSSAI's 8 allergen groups, and how to spot them in an ingredient list |
| `fixes.py` | `sort_fixes()`: sorts each gap into draft / her fact / lab / helper / retake |
| `costing.py` | `cost_sheet()`: the unit cost, the lowest safe price and a suggested price, in exact decimals |
| `registration.py` | `fssai_tier()` (basic registration or a licence) and `gst_route()` (where she may sell) |
| `ondc.py` | `build_item()` and `validate_item()`: the packaged-food fields of an ONDC item, and a check on them |

### 4.3 Ports

Ports are synchronous Python `Protocol`s. Worker threads carry them out. Each port has a fake for tests.

| Port | Job | Real adapter |
|---|---|---|
| `Messenger` | Send text, buttons and media; fetch the media she sends | `whatsapp.py` |
| `SpeechToText` | Turn her voice note into text | `sarvam.py` (`saaras:v4`, auto language) |
| `TextToSpeech` | Turn a reply into a voice note, as OGG/Opus mono | `sarvam.py` (`bulbul:v3`) with `audio.py` |
| `LabelReader` | Copy the label photos into a `LabelReading` | `label_reader_sarvam.py` or `label_reader_gemini.py`, picked by the 2 Dec bake-off |
| `AnswerParser` | Turn a free-form answer into a typed value | Plain parsers first, then Sarvam `sarvam-105b` with a JSON schema |
| `LabelRenderer` | Draw the corrected label as a PNG and a PDF | `render.py` |
| `CatalogueValidator` | Check the `on_search` envelope | `ondc_validator.py` (ONDC's validator over HTTP), plus our stricter in-house check |
| `CaseStore` | Load and save a case: a snapshot plus a `version`, with optimistic locking and an append-only `audit` table | `sqlite_store.py` |
| `Inbox` / `Outbox` | Make sure each incoming message, and each send or action, happens once | SQLite tables `inbox` and `outbox` |
| `HandoffQueue` | Pass an item to a café helper, and bring the answer back | SQLite table `handoffs`, shown in `/helper` |
| `Timers` | Fire an event later, such as the end of the 8 s photo window | Not named in the plan (see [Open points](#12-open-points)) |
| `Meter` | Record each paid API call and its cost | SQLite table `usage` |

Every AI provider sits behind a port. So another provider, such as Lyzr if its credits arrive, can plug in without touching the core.

### 4.4 Adapters

**`whatsapp.py`** (WhatsApp Cloud API)

- Uses Graph v26.0, and answers Meta's GET verify handshake.
- Checks the HMAC signature in `X-Hub-Signature-256` against the raw request body.
- Identifies her by `wa_id`, falling back to `user_id`.
- Uploads media first, then sends it by media id.
- Sends voice notes as OGG with `voice: true`, kept under 512 KB.

**`sarvam.py`**

- Speech-to-text with `saaras:v4` (auto language), text-to-speech with `bulbul:v3`, and translation with `mayura:v1`.
- Splits voice notes longer than 30 s at silences.

**`audio.py`**

- PyAV transcodes audio to Opus mono at 24 kbps.

**`label_reader_sarvam.py` and `label_reader_gemini.py`**

- The same interface, over Sarvam Document AI Extract and Google Gemini's free tier.
- The JSON they return is validated. If it fails: one retry, then a helper.
- Readings are cached by photo hash.

**`render.py`** ([ADR 0003](adr/0003-browser-rendering-for-indic-scripts.md))

- Playwright drives Microsoft Edge (the Edge channel), with bundled Noto fonts.
- It runs on its own thread, with its own Proactor event loop.

**`ondc_validator.py`** ([ADR 0002](adr/0002-ondc-official-validator.md))

- Calls ONDC's log-validation-utility, which runs in Docker at a pinned commit.

**`sqlite_store.py`**

- Holds the SQLite tables in section 5.

Each adapter has contract tests against the provider's official example payloads, using `httpx.MockTransport`.

### 4.5 Web app

FastAPI, with pages rendered on the server.

| Route | Used by | Reachable from |
|---|---|---|
| `GET /webhook` | Meta, to verify the webhook | The tunnel |
| `POST /webhook` | Meta, for every incoming message | The tunnel |
| `/p/{token}` | Built only if time allows | The tunnel |
| `/helper` | The café helper's console | 127.0.0.1 only |
| `/trace/{case}` | The team and the judges: every step of one case | 127.0.0.1 only |

Section 11 explains how the 127.0.0.1-only routes stay off the tunnel.

### 4.6 Command-line tools

- `python -m angatlo.cli.smoke`: the live smoke test. It sends real Sarvam, label reader and WhatsApp calls to the test number.
- `python -m angatlo.cli.evaluate`: runs the frozen prompt on the held-out labels, and writes `docs/eval-report.md` with the false-pass rate and per-item agreement.

### 4.7 Messages and languages

- Telugu, Hindi and English texts are translated ahead of time and committed. Teammates review them.
- A test fails on any button title over 20 characters, or any message with more than 3 buttons.
- Replies are routed by button id, never by button title.
- Other languages are translated at runtime, with English button titles as the fallback.
- Proactive messages outside WhatsApp's 24-hour window, such as freshness warnings, need Meta-approved templates. Until those are approved, they are sent only inside the window.

## 5. Data model (SQLite)

- One SQLite file, in the runtime folder `%LOCALAPPDATA%\Angatlo`, outside OneDrive.
- Six tables. The columns below are the planned shape. The code has the final word on names and types.
- Money is stored as an exact decimal, never as a float, as in `costing.py`.

### `cases`: the latest snapshot of each case

| Column | Meaning |
|---|---|
| `case_id` | Primary key |
| `maker_id` | Her WhatsApp `wa_id`, or `user_id` when there is no `wa_id` |
| `stage` | The current state ([section 6](#6-conversation-state-machine)) |
| `snapshot` | The whole case as JSON: the reading, the draft, the plan, the gates and the conversation |
| `version` | Goes up by 1 on every save |
| `created_at`, `updated_at`, `closed_at` | Times |

**Optimistic locking.** Every save says which version it started from. If the stored version has moved on, the save fails. The worker then reloads the case and runs `step()` again. Because `step()` is pure, running it again is safe, and nothing is overwritten by accident.

### `audit`: one row per step, never changed

| Column | Meaning |
|---|---|
| `case_id`, `version` | Together, the key: one row for each saved version |
| `at` | When it happened |
| `event` | What came in |
| `commands` | What the core decided to do |
| `stage_before`, `stage_after` | The change of state |

`/trace/{case}` is built from this table. Rows are only ever added. They are deleted only when the whole case is purged.

### `inbox`: every incoming message, stored before we reply 200

| Column | Meaning |
|---|---|
| `wa_message_id` | WhatsApp's message id. It is unique, so a repeat delivery is ignored. |
| `maker_id` | Who sent it |
| `received_at` | When it arrived |
| `payload` | The message as JSON |
| `status` | `new`, `claimed` or `done` |

### `outbox`: every send and every action

| Column | Meaning |
|---|---|
| `key` | A unique key for the action, so it happens only once |
| `case_id` | The case it belongs to |
| `kind` | For example: send a message, read a label, render, validate, submit |
| `status` | `pending`, `done` or `failed` |
| `attempts` | How many tries so far |
| `result` | For example, WhatsApp's id for the sent message |

The submission's key is `hash(case, label, price)`, so the same submission can never go out twice.

### `handoffs`: work for a café helper

| Column | Meaning |
|---|---|
| `handoff_id` | Primary key |
| `case_id` | The case |
| `kind` | For example: check the FSSAI number on FoSCoS, a label that could not be read, an unknown validator error, a request for a person |
| `status` | `open` or `resolved` |
| `answer` | What the helper found |
| `opened_at`, `resolved_at` | Times |

### `usage`: every paid API call

| Column | Meaning |
|---|---|
| `case_id` | The case it was for |
| `provider` | For example, Sarvam or Gemini |
| `operation` | For example: speech-to-text, text-to-speech, translation, answer parsing, label reading |
| `units` | What the provider bills by |
| `cost_inr` | The cost in ₹, as an exact decimal |
| `at` | When |

The cost of a case is the sum of `cost_inr` for that case.

### Files

Rendered labels and other cached results also live in the runtime folder, keyed by content hash. Audio and photos are deleted early ([section 9](#9-privacy-dpdp)).

## 6. Conversation state machine

The whole flow, from the plan:

```text
NEW → CONSENT (G0) → PHOTOS (quality gate, 8 s debounce) → READING → [RETAKE]
    → ASKING(q) ⇄ HELPER → RENDERING → LABEL_REVIEW (G1)
    → PRICE_REVIEW (G2, floor warning) → RADIUS (GST)
    → VALIDATING (known error → ASKING; unknown → HELPER)
    → SUBMIT_REVIEW (G3) → SUBMITTED
```

| State | What happens | Next state |
|---|---|---|
| `NEW` | Her first message opens a case. | `CONSENT` |
| `CONSENT` | She sees the privacy notice and taps to agree (**G0**). The notice version is stored. | `PHOTOS` |
| `PHOTOS` | She sends label photos. Photos are grouped for 8 s. Plain blur and size checks run before any AI (the quality gate). | `READING` when the photos pass; `RETAKE` when one fails |
| `READING` | The label reader copies the photos into a `LabelReading`. Then `check_label` decides the 15 items. | `RETAKE` if a part could not be read; `HELPER` if the reader fails twice; otherwise `ASKING` |
| `RETAKE` | She is asked for a clearer photo of that part. | `PHOTOS` |
| `ASKING(q)` | One question at a time, chosen from the gaps. Each answer is read back with [Correct] / [Change]. The rules re-check after every answer. | The next question; `HELPER` for an item a person must check; `RENDERING` when the rules find no gaps left |
| `HELPER` | A café helper handles the item in `/helper`, for example by checking the FSSAI number on FoSCoS. | Back to `ASKING` |
| `RENDERING` | The corrected label is drawn as a PNG and a PDF. | `LABEL_REVIEW` |
| `LABEL_REVIEW` | She checks the label and approves it (**G1**). | `PRICE_REVIEW` |
| `PRICE_REVIEW` | From her costs, Angatlo works out the cost sheet. A warning shows if her price is below the lowest safe price. She approves the price (**G2**). | `RADIUS` |
| `RADIUS` | `gst_route()` decides where she may sell, for example "in-state for now". The ONDC delivery area is set to match. | `VALIDATING` |
| `VALIDATING` | The full `on_search` envelope goes to ONDC's validator and to our in-house check. | `SUBMIT_REVIEW` on a pass; `ASKING` on a known error (its reason becomes the next question); `HELPER` on an unknown error |
| `SUBMIT_REVIEW` | She approves the submission (**G3**). | `SUBMITTED` |
| `SUBMITTED` | The item goes to a sandbox, clearly labelled. She gets the freshness dates per channel. | The end |
| `CLOSED` | Reached from any state, by "delete" and a confirm. Her data is purged. | The end |

**From any state:**

- "delete" → confirm → `CLOSED` (purged).
- "human" → `HELPER`.
- A stale button → the current step is repeated.

**After every answer**, `check_label(merge(reading, draft))` runs again. So the rules engine, not the AI, decides what to ask next.

### Gates

A gate is a step she must approve herself, by tapping a button.

| Gate | She approves | Tied to |
|---|---|---|
| **G0** | The privacy notice (her consent) | The notice version, which is stored |
| **G1** | The corrected label | The label's content hash. The button id carries it, for example `G1:<label_sha12>`. |
| **G2** | Her price | The price she approves. A warning shows if it is below the lowest safe price. |
| **G3** | The submission | The submission key `hash(case, label, price)` |

**Rules for every gate:**

- A spoken "yes" only re-sends the button. She approves by tapping it.
- The button id carries the content hash. So an old button can never approve new content; it only repeats the current step.
- Any edit after G1 resets the gates, so she approves again.

## 7. Reliability and idempotency

Idempotency means that doing a thing twice has the same effect as doing it once. WhatsApp may deliver a message more than once, and a worker may stop halfway through. So every step must be safe to repeat.

- **Store first, then reply.** Each webhook message goes into `inbox`, keyed by its unique WhatsApp id, before we reply 200. A repeat delivery is ignored.
- **One maker at a time.** The worker claims messages one maker at a time, so her messages are handled in order.
- **Photo grouping.** Photos are grouped for 8 s before reading, so three photos sent together become one reading.
- **Outbox.** An `outbox` row records every send and action, with a unique key. After a crash, the worker finishes the pending rows and skips the done ones.
- **Optimistic locking.** Every case save checks the `version` ([section 5](#5-data-model-sqlite)).
- **Timeouts and retries.** Every outside call has a timeout. Calls retry with backoff and jitter: each wait is longer than the last, with a little randomness. Errors fall into 4 classes, and each class is handled in its own way.
- **Cache by content hash.** Renders, validations and readings are cached by the hash of what went in. A repeat costs nothing and gives the same answer.
- **Label reader failures.** Its JSON is validated. If that fails, it retries once, then a helper takes over.
- **Stale buttons.** An old button repeats the current step. It never approves anything new.

## 8. Security

- **Webhook signature.** Every `POST /webhook` must carry a valid HMAC-SHA256 signature in `X-Hub-Signature-256`, made with the Meta app secret. It is checked against the raw body, before parsing. A bad signature is rejected.
- **Verify handshake.** `GET /webhook` echoes Meta's challenge only when the verify token matches.
- **A small public surface.** Only `/webhook` (and `/p/{token}`, if built) goes through the tunnel. The helper console and the trace pages stay on 127.0.0.1 ([section 11](#11-network-exposure-the-127001-only-routes)).
- **Secrets from the environment.** The WhatsApp token, the Meta app secret and the Sarvam and Gemini keys come from environment variables, loaded from a local `.env` file. The keys and the `.env` file are never committed. A `.env.example` lists the names only.
- **Approvals bound to content.** Button ids carry content hashes, and the submission key is `hash(case, label, price)`.
- **Review.** A security review and a code-review agent pass happen on 10 Dec.

## 9. Privacy (DPDP)

India's Digital Personal Data Protection Act, 2023 (DPDP) shapes what we keep and for how long.

- **Consent first.** Nothing else happens before G0. The version of the notice she agreed to is stored.
- **Never stored:** Aadhaar, PAN or bank details. Angatlo does not ask for them. The GST step may tell her to enrol with her PAN, but it never asks for the number.
- **Deleted early.** Audio is deleted after transcription. Photos are deleted after reading.
- **Purged.** Closed cases are purged after 30 days.
- **"Delete my data"** works at any time, from any state, after a confirm. It removes her case and everything linked to it.
- **Logs** are JSON, with the case id and a hashed maker id, and never the message text.
- **Location.** Runtime data lives in `%LOCALAPPDATA%\Angatlo`, outside OneDrive, so it is never synced to the cloud.
- **User tests** run only with consent.
- **Gemini's free tier sees only test labels.** On the unpaid tier, Google may use what we send to improve its products, and its terms say not to send personal information. A home maker's label shows her name, address and phone number. See [open point 8](#12-open-points).

## 10. Observability

- **Logs.** Structured JSON lines. Every line has the case id and a hashed maker id, and never the message text.
- **Trace page.** `/trace/{case}` shows every step the agent took, from the `audit` table: what came in, the change of state, and the commands.
- **Cost.** The `Meter` port writes a `usage` row for each paid call, so the cost per case comes from real usage.
- **Work queues.** The `outbox` and `handoffs` tables show what is pending, what failed, and what waits for a helper.
- **Smoke test.** `python -m angatlo.cli.smoke` checks the real outside services.
- **Accuracy report.** `python -m angatlo.cli.evaluate` writes `docs/eval-report.md`.

## 11. Network exposure: the 127.0.0.1-only routes

- Meta reaches the machine through a tunnel.
- A tunnel forwards to a local port, so everything served on that port becomes public. Binding a route to 127.0.0.1 does not hide it from a tunnel that points at the same port.
- So the app runs two listeners:

  | Listener | Serves | Who can reach it |
  |---|---|---|
  | **Public.** The tunnel points here. | `/webhook`, and `/p/{token}` if it is built | Meta, through the tunnel |
  | **Local.** Bound to 127.0.0.1, on a different port. The tunnel never points here. | `/helper` and `/trace/{case}` | Only someone on this machine |

- Any other path on the public listener returns 404.

## 12. Open points

The plan leaves these for the code to settle:

1. The names of the 4 error classes.
2. Which port carries runtime translation (`mayura:v1`). The plan puts translation in `sarvam.py` but names no port for it.
3. The real adapter behind `Timers`, and whether a pending timer survives a restart.
4. Where the batch record from the batch-number question is kept. None of the six tables is named for it.
5. What `/p/{token}` shows, if it is built.
6. How to drop an Aadhaar, PAN or bank number she sends by mistake, so that it is never stored.
7. Whether the public listener needs rate limiting on top of the signature check. This is for the 10 Dec security review.
8. **A decision for the team leader: the label reader and real makers' photos.** The 2 Dec bake-off may pick Gemini's free tier. But that tier is limited to test labels (see [section 9](#9-privacy-dpdp)). If Gemini wins, real makers' photos, from the 7–8 Dec user tests onwards, need either a paid Gemini tier or the Sarvam reader.

## 13. Glossary

| Term | Meaning |
|---|---|
| Adapter | The code behind a port: a real one that talks to an outside service, or a fake one for tests |
| Content hash | A short fingerprint of some content. Any change to the content gives a new hash. |
| Envelope | The full ONDC message: who it is from, the domain and version, and the catalogue |
| False pass | A label item Angatlo calls fine when blind human graders mark it missing or unclear |
| Fake | A stand-in adapter for tests. It can fail on demand. |
| FoSCoS | FSSAI's Food Safety Compliance System, where FSSAI numbers can be checked |
| Gate | A step she must approve herself, by tapping a button |
| Handoff | An item passed to a café helper |
| `on_search` | The message in which a seller app sends its catalogue back to a buyer app |
| Port | An interface the core's commands need, such as `Messenger` or `LabelReader` |
| RET10 | ONDC's code for the grocery retail domain |
| Sandbox | A test destination. Nothing sent there goes live. |

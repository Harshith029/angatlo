# Angatlo architecture

- **Status:** planned design, from the build plan approved on 29 Nov 2026, updated as parts are built. Since 3 Dec, makers chat on a web page while Meta keeps WhatsApp restricted ([ADR 0004](adr/0004-web-chat-channel.md)).
- **Related:** [PRD](PRD.md) · [Tasks and schedule](tasks.md) · [ADR 0001](adr/0001-rules-decide-ai-reads.md) · [ADR 0002](adr/0002-ondc-official-validator.md) · [ADR 0003](adr/0003-browser-rendering-for-indic-scripts.md) · [ADR 0004](adr/0004-web-chat-channel.md)

## 1. The idea in short

Angatlo is built as **ports and adapters around a pure decision core**.

- The **core** makes every decision. It never sends a message, reads a file or calls an API, so it is easy to test.
- A **port** is an interface the system needs, such as "send a WhatsApp message" or "read these label photos".
- An **adapter** is the code behind a port. Each port has a real adapter and a fake one. The fakes can fail on demand, so the tests cover errors too.
- **Worker threads** join them up. They feed events into the core and carry out the commands it returns.
- **The channel** is one adapter behind the `Messenger` port, picked by `ANGATLO_CHANNEL`: the web chat (`web`, the default since 3 Dec) or WhatsApp (`whatsapp`).

## 2. Diagram

Read it from the top. Messages come in through the inbound adapter. The worker asks the pure core what to do, then carries out its commands through the ports. Each port has its own lane down to the adapter and the outside service behind it.

```mermaid
flowchart TB
    maker(["Home food maker<br/>on WhatsApp"])
    helper(["Café helper<br/>on the Angatlo machine"])
    metaIn["WhatsApp Cloud API<br/>delivers her messages"]
    web["Inbound adapter: FastAPI web app<br/>public: /webhook<br/>127.0.0.1 only: /helper and /trace"]
    worker["Worker threads<br/>one maker at a time"]

    subgraph core["Pure core: decides, never does input or output"]
        stepFn["agent/core.py<br/>step(case, event, now)<br/>returns (case, commands)"]
        domain["Rules and domain<br/>check_label · sort_fixes · cost_sheet<br/>fssai_tier · gst_route · build_item"]
        newMods["New pure modules<br/>questions.py · draft.py<br/>channels.py · catalogue.py"]
    end

    subgraph ports["Ports: synchronous Protocols, each with a fake for tests"]
        pMsg["Messenger"]
        pSarvam["SpeechToText · TextToSpeech<br/>AnswerParser"]
        pRead["LabelReader"]
        pRender["LabelRenderer"]
        pVal["CatalogueValidator"]
        pStore["CaseStore · Inbox · Outbox<br/>HandoffQueue · Meter"]
        pTime["Timers"]
    end

    subgraph adapters["Outbound adapters"]
        aMsg["whatsapp.py"]
        aSarvam["sarvam.py · audio.py<br/>plain parsers first"]
        aRead["label_reader_sarvam.py<br/>label_reader_gemini.py"]
        aRender["render.py<br/>Playwright"]
        aVal["ondc_validator.py"]
        aStore["sqlite_store.py"]
    end

    subgraph services["Outside services and storage"]
        sMsg["WhatsApp Cloud API<br/>sends our replies"]
        sSarvam["Sarvam APIs"]
        sGemini["Google Gemini API"]
        sEdge["Microsoft Edge"]
        sOndc["ONDC log-validation-utility<br/>Docker, pinned commit"]
        sDb[("SQLite file<br/>runtime folder")]
    end

    maker --> metaIn
    metaIn -- "signed webhook" --> web
    helper -- "127.0.0.1 only" --> web
    web -- "stores each message<br/>in the inbox" --> pStore
    web ~~~ worker
    stepFn <-- "events in, new case<br/>and commands out" --> worker
    stepFn --- domain
    stepFn --- newMods
    worker -- "claims messages,<br/>runs commands" --> ports
    pMsg --> aMsg --> sMsg
    pSarvam --> aSarvam --> sSarvam
    pRead --> aRead
    aRead --> sSarvam
    aRead --> sGemini
    pRender --> aRender --> sEdge
    pVal --> aVal --> sOndc
    pStore --> aStore --> sDb
```

`Timers` has no lane in the diagram. Its adapter, settled on 30 Nov, is SQLite rows and a scheduler thread (see [open point 3](#13-open-points)).

In web mode the diagram changes in two places ([ADR 0004](adr/0004-web-chat-channel.md)). Her phone's browser takes Meta's place: her page posts to `/chat/*` on the same web app, through the same tunnel. And `webchat.py` takes the place of `whatsapp.py` behind `Messenger`: replies go into her chat in the SQLite file, and her page reads them from there.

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

The same flow as a sequence diagram:

```mermaid
sequenceDiagram
    participant M as Meta (WhatsApp)
    participant W as Web app
    participant DB as SQLite
    participant K as Worker
    participant C as Core step()
    participant P as Ports and adapters
    M->>W: POST /webhook, signed
    W->>W: Check X-Hub-Signature-256 on the raw body
    W->>DB: Insert into inbox, keyed by the WhatsApp message id
    W-->>M: 200 OK
    K->>DB: Claim this maker's messages, load the case
    K->>C: step(case, event, now)
    C-->>K: New case and commands
    K->>DB: One transaction with the case (version check), audit row and outbox rows
    K->>P: Carry out each outbox row
    P-->>K: Result, as a new event
    K->>DB: Mark the outbox row done
```

**On the web chat**, only steps 1 to 3 differ:

1. Her page posts her message to `/chat/text`, `/chat/button`, `/chat/photo` or `/chat/voice`, with an id of its own. After a network drop, it sends the message again with the same id.
2. The web app checks the host name, her cookie, that the post came from her own page, and the limits ([section 8](#8-security)).
3. It writes her line into her chat (`web_lines`), then passes her message through the same intake steps as a webhook message (`admit`). If the bot does not take it, her line comes back out, and her page offers to send it again.

From step 4 on, nothing changes. Replies are written into her chat, and her page asks for new lines (`GET /chat/lines`).

Two commands that only her page sends go to `/chat/text` too. `/language te-IN` changes her language: her answers stay, and the question she is on is asked again in the new one. `/new` closes her case, removes what it kept, and starts an empty chat (`languages.py`, `runtime/engine.py`).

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
  | `channels.py` | Until when each batch may be sold: by her, and online under FSSAI's rule (built 4 Dec) |
  | `progress.py` | Which of the four steps above her chat page she is on: label photos, questions, new label, sell online. It uses the agent's own G1 check, so the questions after her yes to the label count as selling online (built 4 Dec) |
  | `areas.py` | The sales radius as ONDC delivery areas: her own state's PIN codes, from India Post's directory (built 2 Dec) |
  | `catalogue.py` | Builds the full ONDC `on_search` envelope (see below) |

- `ItemSpec` gains an `effective_from` date, so a rule can be scheduled to start later ([ADR 0001](adr/0001-rules-decide-ai-reads.md)).

`catalogue.py` in more detail ([ADR 0002](adr/0002-ondc-official-validator.md)). It was built on 29 Nov, and two of its envelopes already pass ONDC's validator.

- It sets the category to one of the 29 categories in the validator's own table, mirroring ONDC's table.
- It fills both statutory blocks for every item, and "NA" for licence fields that do not apply.
- It builds the full `on_search` envelope.
- The price is her approved price, and the MRP (maximum retail price) is the maximum.

`channels.py` in more detail (built 4 Dec):

- **Freshness.** From her packing date and shelf life it gives each batch two dates. She may sell it herself until the use-by date on her label. Online, on ONDC or any other app, an order must reach the buyer while 30% of the shelf life or 45 days is still left, so the last day is the use-by date minus the smaller of the two (30% is rounded up to whole days).
- **The source.** FSSAI's rule for e-commerce food businesses: "shelf life of 30 percent or 45 days before expiry at the time of delivery to the consumer" (FSS (Licensing and Registration of Food Business) Amendment Regulations, 2018, as FSSAI's press note gives them; repeated in FSSAI's advisory RCD-13/1/2024-Regulatory-FSSAI of 3 Dec 2024). The rule says "or", and it is read as written: either one is enough.
- **No app's own rule.** An earlier draft of this plan said Amazon needs 3 months left. No official or public source for India was found, so it was dropped. ONDC sets no rule of its own here; FSSAI's covers it.
- **Where it shows.** After her test listing is saved, she is told both dates for her batch. The helper console shows them on her case's page, beside her batch log (below).
- **Her batch log.** When she approves a label (gate G1) with the packing date and shelf life she gave, the batch is kept in `batches` (`SqliteBatches`): one entry a batch, with the label she last approved for it. It is deleted with her case. Dates printed on her own pack are kept as printed and never parsed, so they give no entry.
- **Sales radius** is not here: it follows `registration.gst_route()` and `runtime/listing.service_area` (`areas.py`, below). That means in her state now, after a PAN enrolment (Notification 34/2023-Central Tax), and across India after GST registration (CGST Act, section 24(i)). The ONDC item's delivery area is set to match.

`areas.py` (built 2 Dec, after the first live run found her listing still said all of India):

- **The data.** India Post's All India Pincode Directory (data.gov.in, Government Open Data Licence - India). `python -m angatlo.cli.pincodes --api` fetches it through data.gov.in's API with the team's key (`DATA_GOV_IN_API_KEY` in `.env`, never printed); a CSV from the site's download form also works. It keeps each state and PIN code pair once, in `india_post/state_pincodes.csv`, and refuses a fetch far smaller than India's whole directory. `india_post/README.md` records each refresh.
- **Her area.** `runtime/listing.service_area` gives all of India (serviceability type 12) once she has GST registration. Until then it gives her state's PIN codes (type 11), written as ranges like "522001-522003,522005" that only join neighbouring codes.
- **Never another state.** A PIN code India Post lists under two states is left out of both, even when it is her own shop's code: buyers there then do not see her listing, which is the safe side of the GST rule. So is a likely mistake: an Army Post Office code (starting with 9), or a code whose first two digits are rare in its state, such as Telangana's 799001 (Agartala, in Tripura). The data's own README lists them. A shop whose state India Post does not know gets no area at all: the listing check reports "state", and a café helper corrects her shop profile. The shop form saves the state as India Post spells it, and refuses a PIN code India Post lists only in another state.
- **The check.** `validate_on_search` copies the validator's serviceability rules: one area per item category, naming this shop's location and category; type 11 values are 6-digit codes or ranges with the unit "pincode"; type 12 is "IND" with the unit "country".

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
| `Messenger` | Send text, buttons and media; fetch the media she sends; say whether this channel can reach a maker at all (`reaches`) | `whatsapp.py`, or `webchat.py` in web mode |
| `SpeechToText` | Turn her voice note into text | `sarvam.py` (`saaras:v4`, auto language) |
| `TextToSpeech` | Turn a reply into a voice note: OGG/Opus for WhatsApp, MP3 for the web chat | `sarvam.py` (`bulbul:v3`) |
| `LabelReader` | Copy the label photos into a `LabelReading` | `label_reader_sarvam.py`, which won the bake-off (open point 8). `label_reader_gemini.py` runs only in the team's bake-off, on test labels. |
| `AnswerParser` | Turn a free-form answer into a typed value | Plain parsers first, then Sarvam `sarvam-105b` with a JSON schema |
| `LabelRenderer` | Draw the corrected label as a PNG and a PDF | `render.py` |
| `CatalogueValidator` | Check the `on_search` envelope | `ondc_validator.py` (ONDC's validator over HTTP), plus our stricter in-house check |
| `CaseStore` | Load and save a case: a snapshot plus a `version`, with optimistic locking and an append-only `audit` table | `sqlite_store.py` |
| `Inbox` / `Outbox` | Make sure each incoming message, and each send or action, happens once | SQLite tables `inbox` and `outbox` |
| `HandoffQueue` | Pass an item to a café helper, and bring the answer back | SQLite table `handoffs`, shown in `/helper` |
| `Timers` | Fire an event later, such as the end of the 8 s photo window | `runtime/timers.py`: SQLite rows and a scheduler thread (see [Open points](#13-open-points)) |
| `Meter` | Record each paid API call and its cost | SQLite table `usage` |

Every AI provider sits behind a port. So another provider, such as Lyzr if its credits arrive, can plug in without touching the core.

Two wrappers sit on the translation and voice ports. `runtime/phrases.py` keeps fixed messages: a message with none of her details in it is translated and spoken once per language, then kept, so later chats in that language get it free. And the spend guard (`runtime/spend.py`) checks Sarvam's own limits, then charges each call to the day's cap before it is made.

### 4.4 Adapters

**`whatsapp.py`** (WhatsApp Cloud API)

- Uses Graph v26.0, and answers Meta's GET verify handshake.
- Checks the HMAC signature in `X-Hub-Signature-256` against the raw request body.
- Identifies her by `wa_id`, falling back to `user_id`.
- Uploads media first, then sends it by media id.
- Sends voice notes as OGG with `voice: true`, kept under 512 KB.
- Used in WhatsApp mode only (`ANGATLO_CHANNEL=whatsapp`). Meta has restricted Angatlo's WhatsApp business since 2 Dec ([ADR 0004](adr/0004-web-chat-channel.md)).

**`webchat.py`** (web mode, since 3 Dec)

- Writes each reply into her chat in SQLite: its text and buttons in `web_lines`, and its file, if any (a voice reply, her label picture or her print sheet), in `web_media`.
- Keeps her own uploads there too, and reads them back for the photo check, the label reader and speech to text.
- Its `reaches` is true only for web makers, whose ids start `web:`. The `reaches` of `whatsapp.py` is true for every other maker.
- Caps: 200 files and 50 MB of uploads for each maker. Uploads stop when all web chat files together reach 2 GB.

**`sarvam.py`**

- Speech-to-text with `saaras:v4` (auto language), text-to-speech with `bulbul:v3`, and translation with `mayura:v1`.
- Refuses a voice note over 30 s before any call, since the real-time endpoint takes no more. It can time an Ogg note (WhatsApp's), but not a WebM or MP4 one (the web chat's); her page stops recording at 28 s.
- Speaks replies as OGG/Opus for WhatsApp, or as MP3 for the web chat (`SarvamConfig.voice_codec`).

**`audio.py`** (planned, not built)

- PyAV was to transcode audio to Opus mono at 24 kbps. It was not needed: Sarvam speaks Opus itself, at 16 kHz.

**`label_reader_sarvam.py` and `label_reader_gemini.py`**

- The same interface, over Sarvam Document AI Extract and Google Gemini's free tier.
- The JSON they return is validated. If it fails: one retry, then a helper.
- The bake-off saves every reading (`readings-<reader>.json`), and Sarvam's reply with its confidences, so scoring again, even under a new confidence rule, costs nothing. The live system keeps no cache of readings, because a reading holds a maker's name and address.

**`photo_check.py`**

- Plain measurements, with no AI: a blurry, dark or tiny photo goes back for a retake before any AI sees it.
- `resave` is for the web chat. It saves her photo again from its pixels alone, upright and at most 2048 pixels on its longer side, so its hidden data (the phone, the time, the GPS position) is gone. It opens photos under the check's own limits.

**`render.py`** ([ADR 0003](adr/0003-browser-rendering-for-indic-scripts.md))

- Playwright drives Microsoft Edge (the Edge channel), with bundled Noto fonts (`label_assets/fonts`, pinned and checksummed in `label_assets/README.md`).
- The pages come from `label_template.py`: an A6 label (105 × 148 mm) drawn as the PNG she is sent, and an A4 sheet of four drawn as the PDF she prints. Sizes follow the FSS (Labelling and Display) Regulations 2020, Reg 5(4)(c) for the veg mark, and the Legal Metrology (Packaged Commodities) Rules 2011, Rule 7(2) for letter heights.
- Pages are served at a made-up address from the bundled files; every other request is refused, so a label never touches the internet.
- Nutrition prints as a table. It is built from the console's "Name=value" form, or from a table the label reader copied as one line of "|"-divided cells, which is rebuilt with every original column. Text that is no clear table is printed exactly as she approved it.
- A label that does not fit, fonts that do not load, or a missing Edge go to a café helper (`render_failed`). Until the official FSSAI logo is bundled, labels are drafts that say so.
- It runs on its own thread, with its own Proactor event loop.

**`ondc_validator.py`** ([ADR 0002](adr/0002-ondc-official-validator.md))

- Calls ONDC's log-validation-utility, which runs in Docker at a pinned commit (`4d13362`), on 127.0.0.1:3006, with flow 8.
- The set-up steps and the validator's quirks are in [tools/ondc_validator/README.md](../tools/ondc_validator/README.md).

**`sqlite_store.py`**

- Holds the SQLite tables in section 5.

Each adapter has contract tests against the provider's official example payloads, using `httpx.MockTransport`.

### 4.5 Web app

FastAPI, with pages rendered on the server.

| Route | Used by | Reachable from |
|---|---|---|
| `GET /health` | A check that the bot is up | The tunnel |
| `GET /webhook` | Meta, to verify the webhook. WhatsApp mode only. | The tunnel |
| `POST /webhook` | Meta, for every incoming message. WhatsApp mode only. | The tunnel |
| `GET /` and `GET /static/{name}` | Her chat page, and its own scripts, styles, logo and fonts (Noto Sans for each writing system and one heavy cut of it for headings, `web_fonts.py`; her phone fetches only the ones the page shows). Its other pictures are drawn in the page itself (`templates/chat_art.html`). Through the tunnel, a laptop screen also shows a QR code of the page's own address, "Scan to open on your phone" (`qr.py`); it holds the address alone, never her cookie. Web mode only. | The tunnel |
| `POST /chat/text`, `/chat/button`, `/chat/photo` and `/chat/voice` | Her page, for each message she sends. Web mode only. | The tunnel |
| `GET /chat/lines?after=N` and `GET /chat/media/{id}` | Her page: her new lines, whether she has agreed, the language of her chat, and the step her case is on (`agent/progress.py`); and her files. All for her own cookie only. Web mode only. | The tunnel |
| `/p/{token}` | Built only if time allows | The tunnel |
| `/helper` | The café helper's console. Built on 1 Dec as its own listener, `http://127.0.0.1:8001/` (`console.py`). A web maker's task page has a **Write to her** box and shows her last 20 chat lines. | 127.0.0.1 only |
| `/cases` and `/trace/{case}` | The team and the judges, on the console's listener: the latest cases with what each cost at most; and for one case, every step, what it used and cost, and how long her label and her listing took | 127.0.0.1 only |

Section 11 explains how the 127.0.0.1-only routes stay off the tunnel.

### 4.6 Command-line tools

The README's **Commands** table lists every command and what it costs. Three need more words here:

- `python -m angatlo.cli.smoke`: the live smoke test, run before each live session. It makes one real call to each paid Sarvam service the bot uses, and says which works and how long it took:
  - translate an English sentence into Telugu;
  - speak Telugu, as mp3 for the web chat or Ogg Opus for WhatsApp;
  - hear that voice back;
  - read a test label it draws, with the time on it, so Document AI reads it fresh.

  Its calls go through the bot's own spend guard and ledger, so its cost (about ₹2.40) counts toward the day's cap. It never calls WhatsApp: in WhatsApp mode, only one message from a phone proves that Meta delivers the replies. Its first live run, on 4 Dec, passed all four checks for ₹2.41.
- `python -m angatlo.cli.evaluate FOLDER --frozen VERSION`: the 9 Dec accuracy run (`cli/evaluate.py`). Sarvam's reader reads the held-out labels, which are laid out as for the bake-off. Its instructions stay frozen at `VERSION`, the version the bake-off report names. Before any photo is sent, it refuses to run if:
  - the instructions changed since the bake-off;
  - an item has no settled grade;
  - a label folder has no row in the sheets.

  It writes `docs/eval-report.md` with:
  - the false-pass rate and its 95% range (Wilson's score interval);
  - the false alarms and the agreement;
  - the same three numbers for each label item;
  - every false pass;
  - each label that could not be read.

  A test keeps the instructions at the bake-off's version, `bc1b6760dff1`, until then.
- `python -m angatlo.cli.phrases`: the team's review of the bot's fixed messages in one language (`cli/phrases.py`):
  - `sheet LANGUAGE` writes a CSV for Excel or Google Sheets. Each row is a fixed message: its English, what the bot sends now, where that came from (the team, Sarvam, or not translated yet) and what a correction must keep. The page's own words come last, to read with them. With `--fill`, Sarvam first translates the messages not kept yet, through the spend guard and the day's cap.
  - `apply FILE` saves the corrected column, all together or not at all. A correction must keep every number and /command of the English, each number whole ("120" does not keep "20"), name no other /command, be in the language's own letters, and fit a button (20 characters) when it is one. The bot holds Sarvam's translations to the same number and command rules, and sends the English when one fails them. A row whose English has changed since the sheet was made is refused. The bot sends a correction from its next message on, with no restart.
  - `forget LANGUAGE` drops Sarvam's kept translations into a language, so each is made again: after Sarvam changes its translation model, say. The team's corrections stay, unless `--corrections`.

### 4.7 Messages and languages

- Replies are written in English (`agent/messages.py`) and translated into her language by Sarvam (`mayura:v1`) as they are sent (`runtime/compose.py`). A translation that fails, or that loses a number or a command, goes out in English instead. Fixed messages are kept after their first translation (`runtime/phrases.py`). A speaker of each language reviews and corrects them with `python -m angatlo.cli.phrases` (section 4.6).
- A test fails on any button title over 20 characters, or any message with more than 3 buttons.
- Replies are routed by button id, never by button title.
- A translated button title that is too long falls back to the reviewed English one.
- Proactive messages outside WhatsApp's 24-hour window, such as freshness warnings, need Meta-approved templates. Until those are approved, they are sent only inside the window.

## 5. Data model (SQLite)

- One SQLite file, in the runtime folder `%LOCALAPPDATA%\Angatlo`, outside OneDrive.
- Six tables were planned; those marked "built" were added since. The columns below are the planned shape. The code has the final word on names and types.
- Money is stored as an exact decimal, never as a float, as in `costing.py`.

### `cases`: the latest snapshot of each case

| Column | Meaning |
|---|---|
| `case_id` | Primary key |
| `maker_id` | Her WhatsApp `wa_id`, or `user_id` when there is no `wa_id`. On the web chat, `web:` and a hash of her cookie's secret. |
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

### `shops`: her shop for ONDC (built, schema version 2)

| Column | Meaning |
|---|---|
| `maker_id` | Primary key: her WhatsApp id |
| `body` | Her shop profile as JSON: name, address and PIN, her city's STD code, location pin, phone, email, opening days and hours, order terms, one photo link, customer care, and the barcode number if any |
| `updated_at` | When a café helper last saved it |

A helper fills it once in the console (`/handoffs/{id}/shop`), where ONDC's own checks run on it first. The listing check reads it for every listing. The seller app is not stored with it: every shop is listed through one plainly labelled test seller app until a real one takes Angatlo on. A version 1 file gains this table at start. A profile is saved only for the case of the helper's task, and only while that case is still hers: deleting her case deletes her profile in the same step, and a save that began before the delete saves nothing, even once she has started a new case. The form carries the case and kind of the task it was opened for, so once her task's number has gone to another maker's task, it saves nothing.

### `submissions`: her test listings (built, schema version 2)

| Column | Meaning |
|---|---|
| `idempotency_key` | Primary key: the submission's key, a hash of her case, label and listing |
| `reference` | The test seller app's reference, such as `TEST-20261203-1`: India's date, then that day's count |
| `maker_id` | Her WhatsApp id |
| `listing` | Her listing facts as JSON, exactly as she approved them at G3 |
| `on_search` | The catalogue reply a buyer app would get for it, as JSON, checked with ONDC's rules before it is kept |
| `submitted_at` | When it was kept |

This is the test seller app's own record (`runtime/sandbox.py`) until a real seller app takes Angatlo on: nothing here is sent to ONDC, and she is told so. The same key always gets the same reference. `submission_days` keeps each day's last number, so a reference is never given out twice, even after a maker deletes hers. Like her shop profile, a test listing is kept only while she has a case here: deleting her case deletes her test listings in the same step. Both tables are new, so the file stays at version 2.

### `labels`: her drawn labels (built, schema version 2)

| Column | Meaning |
|---|---|
| `maker_id`, `label_hash` | Primary key: her WhatsApp id, and the hash of the corrected label she approves at G1 |
| `png` | The A6 label, the picture she is sent |
| `pdf` | The A4 sheet of four, the PDF she prints |
| `draft` | 1 when drawn without the official FSSAI logo; such a label is drawn again once the logo is bundled |
| `version` | The label design it was drawn with (`label_template.LABEL_VERSION`); a label from an older design is drawn again |
| `made_at` | When it was drawn |

A label is drawn once for each content, and sent from here (`runtime/labels.py`). Only her latest three are kept. Like her shop profile, a label is kept only while she has a case here: deleting her case deletes her labels in the same step. It is a new table, so the file stays at version 2.

### `web_lines` and `web_media`: her web chat (built 3 Dec, schema version 2)

`web_lines` holds her chat, both sides, one row per line:

| Column | Meaning |
|---|---|
| `id` | The line's number. A number is never used again, even after a delete, so her page asks for the lines after the last one it has. |
| `maker_id` | Her web maker id |
| `message_id` | Her page's id for one of her messages, unique for her: a message sent again shows once |
| `side` | Hers, the bot's, or a café helper's (from **Write to her**) |
| `kind`, `body`, `buttons`, `media_id` | What the line shows: text, buttons, or a file kept in `web_media` |
| `written_at` | When it was written |

`web_media` holds the files in her chat: her photos (saved again without their hidden data) and voice notes, and the bot's voice replies, label pictures and print sheets. Each row keeps the file with its type and size, so the caps can be checked. Both tables are deleted with her case, in the same step (`SqliteCaseStore.purge`). They are new tables, so the file stays at version 2.

### `phrase_translations`, `phrase_voices` and `phrase_corrections`: fixed messages, kept (built 3–4 Dec, schema version 2)

| Table | Key | Holds |
|---|---|---|
| `phrase_translations` | The English text's hash, and the language | The translation, kept only when every number and command came through it |
| `phrase_voices` | The text's hash, the language, and the voice (model, speaker and format) | The spoken audio |
| `phrase_corrections` | The English text's hash, and the language | The team's own words for it, from its language review. The bot sends these before Sarvam's translation |

Only fixed messages are kept: the catalogue's own texts with nothing of hers filled in (`runtime/phrases.py`). So these tables hold nothing about any maker, and a delete leaves them. The team reviews and corrects them, or forgets a language's kept translations, with `python -m angatlo.cli.phrases` (section 4.6).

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

Rendered labels are kept in the `labels` table, keyed by her number and the label's content hash. Audio and photos are deleted early ([section 9](#9-privacy-dpdp)). On the web chat, the files in her chat stay in `web_media` until she deletes her data, or until her chat has been idle for 30 days (longer when more than 100 chats are due at once, as each run deletes at most 100).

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
| `LABEL_REVIEW` | She checks the label and approves it (**G1**). "Change" opens a "Correct her label" task: a café helper corrects the name, ingredients, allergen line or maker's address, and only the changed lines are saved. The label is then drawn again for her to approve. | `PRICE_REVIEW`; `HELPER`, then `RENDERING`, after "Change" |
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
- **A message that fails runs again.** After a passing failure (Sarvam or the database busy), the server runs her message again after 2 s, then after 8 s. Only one message waits to run again at a time: another that fails meanwhile is given up at once. If it still fails, or fails for any other reason, she is asked to send it again (or a café helper is asked to reach her). A failed try lets go of the message's inbox claim, so the next try can claim it. If even letting go fails, the engine keeps the claim in mind, so the next try runs her message instead of dropping it as a repeat.
- **One maker at a time.** The worker claims messages one maker at a time, so her messages are handled in order.
- **Photo grouping.** Photos are grouped for 8 s before reading, so three photos sent together become one reading.
- **Outbox.** An `outbox` row records every send and action, with a unique key. After a crash, the worker finishes the pending rows and skips the done ones.
- **Optimistic locking.** Every case save checks the `version` ([section 5](#5-data-model-sqlite)).
- **Timeouts and retries.** Every outside call has a timeout. Calls retry with backoff and jitter: each wait is longer than the last, with a little randomness. Errors fall into 4 classes, and each class is handled in its own way.
- **Cache by content hash.** Renders, validations and readings are cached by the hash of what went in. A repeat costs nothing and gives the same answer.
- **Label reader failures.** Its JSON is validated. If that fails, it retries once, then a helper takes over.
- **Stale buttons.** An old button repeats the current step. It never approves anything new.
- **Sent again from the web chat.** Her page gives each message an id, and after a network drop sends it again with the same id. Her line is unique for that id, so a message sent again shows once and runs once. The engine's message id is `web-` and a hash, from which her id cannot be read: message ids are kept in the inbox table and can reach a log line.

## 8. Security

- **Webhook signature.** Every `POST /webhook` must carry a valid HMAC-SHA256 signature in `X-Hub-Signature-256`, made with the Meta app secret. It is checked against the raw body, before parsing. A bad signature is rejected.
- **Verify handshake.** `GET /webhook` echoes Meta's challenge only when the verify token matches.
- **A small public surface.** Only the current channel's routes and `/health` go through the tunnel, and there are no API docs: `/webhook` in WhatsApp mode, or her page, its files and `/chat/*` in web mode (and `/p/{token}`, if built). The helper console and the trace pages stay on 127.0.0.1 ([section 11](#11-network-exposure-the-127001-only-routes)).
- **The web chat's rules** ([ADR 0004](adr/0004-web-chat-channel.md), `webchat.py`):
  - Only the listed host names are served (127.0.0.1, localhost, `*.trycloudflare.com` and `ANGATLO_PUBLIC_HOST`), against DNS rebinding. A Host header that is not plainly a name, with or without a port, is refused before that check, which reads only a name's start and end (security review, 4 Dec).
  - She is known by a random secret in an HttpOnly, Secure cookie. Only a hash of it is kept.
  - Every POST must come from her own page: the Origin must match the Host, Sec-Fetch-Site must say same-origin when the browser sends it, and uploads carry a header of their own.
  - Photos and voice notes are taken only after she agrees. A file's type comes from its first bytes, and each photo is saved again from its pixels alone.
  - Her files go only to her own cookie, and are never cached.
  - Every answer carries the safety headers, with a Content-Security-Policy for this site alone.
  - Limits for one network address: messages and page reads a minute, new chats an hour, uploaded bytes an hour and a day, and what its messages may cost on Sarvam in an hour.
- **Secrets from the environment.** The WhatsApp token, the Meta app secret and the Sarvam and Gemini keys come from environment variables, loaded from a local `.env` file. The keys and the `.env` file are never committed. A `.env.example` lists the names only. In web mode, the WhatsApp keys are not needed.
- **Approvals bound to content.** Button ids carry content hashes, and the submission key is `hash(case, label, price)`.
- **Review.** A security review and a code-review agent pass happen on 10 Dec. The web chat had both on 3 Dec; what they left open is listed in [ADR 0004](adr/0004-web-chat-channel.md).

## 9. Privacy (DPDP)

India's Digital Personal Data Protection Act, 2023 (DPDP) shapes what we keep and for how long.

- **Consent first.** Nothing else happens before G0. The version of the notice she agreed to is stored.
- **Never stored:** Aadhaar, PAN or bank details. Angatlo does not ask for them. The GST step may tell her to enrol with her PAN, but it never asks for the number.
- **Deleted early.** Audio is deleted after transcription. Photos are deleted after reading. On the web chat, her photos and voice notes stay in her chat, so she can see them, until she deletes her data. A web chat left idle for 30 days (no new line, no new file, and no change to her case or shop) is deleted with everything linked to it, when the bot starts and then once a day ([ADR 0004](adr/0004-web-chat-channel.md), decision 11). Each run deletes at most 100 chats, so a backlog takes longer than 30 days to clear. A chat with a message still waiting to run is kept until that message has run. Deleted rows are overwritten in the database file and its write-ahead file. If the database is busy at that moment, the next delete or the next day's run tries again, and the helper console's top bar says since when until one finishes.
- **Purged.** Closed cases are purged after 30 days.
- **"Delete my data"** works at any time, from any state, after a confirm. It removes her case and everything linked to it, and any helper task that names her: on the web chat, her chat and its files too.
- **No name or number on the web chat.** She is known only by a random secret in a cookie on her phone, and the database keeps a hash of it. Her photos are saved again without their hidden data, such as the GPS position of her kitchen.
- **Logs** are JSON, with the case id and a hashed maker id, and never the message text.
- **Location.** Runtime data lives in `%LOCALAPPDATA%\Angatlo`, outside OneDrive, so it is never synced to the cloud.
- **User tests** run only with consent.
- **Gemini's free tier sees only test labels.** On the unpaid tier, Google may use what we send to improve its products, and its terms say not to send personal information. A home maker's label shows her name, address and phone number. See [open point 8](#13-open-points).

## 10. Observability

- **Logs.** Structured JSON lines. Every line has the case id and a hashed maker id, and never the message text.
- **Trace page.** `/trace/{case}` shows every step the agent took, from the `audit` table: what came in, the change of state, and the commands.
- **Cost.** The `Meter` port writes a `usage` row for each paid call, so the cost per case comes from real usage.
- **Work queues.** The `outbox` and `handoffs` tables show what is pending, what failed, and what waits for a helper.
- **Smoke test.** `python -m angatlo.cli.smoke` makes one real call to each paid Sarvam service, through the spend guard, and says which works.
- **Accuracy report.** `python -m angatlo.cli.evaluate` writes `docs/eval-report.md`.

## 11. Network exposure: the 127.0.0.1-only routes

- Meta (in WhatsApp mode) or makers' phones (in web mode) reach the machine through a tunnel.
- A tunnel forwards to a local port, so everything served on that port becomes public. Binding a route to 127.0.0.1 does not hide it from a tunnel that points at the same port.
- So the app runs two listeners:

  | Listener | Serves | Who can reach it |
  |---|---|---|
  | **Public.** The tunnel points here. | `/health`; `/webhook` in WhatsApp mode; her page, `/static/*` and `/chat/*` in web mode; and `/p/{token}` if it is built | Meta, or anyone with the web chat's link, through the tunnel |
  | **Local.** Bound to 127.0.0.1, on a different port. The tunnel never points here. | `/helper` and `/trace/{case}` | Only someone on this machine |

- Any other path on the public listener returns 404.

## 12. Testing

Each layer has its own kind of test. Fakes stand in for every port, so most tests need no network and no keys.

| Layer | Test | Runs |
|---|---|---|
| Pure core and domain | Unit tests, written test-first. The rules have 100% coverage, and the whole project at least 80%. | In CI |
| Adapters | Contract tests against official example payloads (`httpx.MockTransport`), plus HMAC signature tests and the button-length test | In CI |
| ONDC envelope | The frozen envelope passes the dockerised official validator. The test suite runs the in-house check against it. | Docker on the machine, and CI |
| The whole conversation | The golden conversation: the demo flow plus three failure branches (a blurry photo, a misheard answer, the helper's FSSAI check), on fakes | In CI |
| The web chat | Its routes over https (`TestClient`): the cookie, the same-site checks, every limit and size, messages sent again, byte ranges, the safety headers and the logs. Its adapter on a real SQLite file. A whole case on fakes, in Kannada, from the first message to delete, with the step her case is on at each stage (`tests/test_webchat_*.py`, `tests/test_progress.py`, `tests/test_phrases.py`, `tests/test_phrases_cli.py`, `tests/test_console_web.py`) | In CI |
| The chat page | Headless Edge at phone and laptop size, with a fake microphone: the first screen as a chat window in each language, with its picture at rest within five seconds and still when she asks for less motion, the chat on a phone 320 pixels wide and at 400% zoom, a top that keeps its height, the example, a photo seen large, starting in Kannada and in Tamil, a photo turned the right way up without its hidden data, a voice note, typing, a message that does not go, the label to print, her steps above the chat, what a screen reader is told, and delete. Any console error (a refused Content-Security-Policy is one), script error or failed answer fails the test (`tests/test_webchat_page.py`) | On the machine: `pytest -m render` |
| Real Sarvam services | The live smoke test, `python -m angatlo.cli.smoke`: translation, speech, hearing and a label read. Its tests use a stand-in for Sarvam (`tests/test_smoke_cli.py`) | On the machine, with real keys, before each live session |
| Label reader accuracy | `python -m angatlo.cli.evaluate` on the held-out labels, written to `docs/eval-report.md` | On the machine, on 9 Dec |
| End to end | A real phone completes the demo flow. `/trace/{case}` shows each step, and `/helper` resolves the handoff. | A real phone |

## 13. Open points

The plan leaves these for the code to settle:

1. The names of the 4 error classes.
2. Which port carries runtime translation (`mayura:v1`). The plan puts translation in `sarvam.py` but names no port for it.
3. **`Timers`: settled on 30 Nov.** Each timer is a row in the SQLite file (`runtime/timers.py`), so a pending timer survives a restart and fires at the next start. A scheduler thread sends due timers into the maker's own queue, behind her messages, and the core drops a timer that fires after she has moved on.
4. **Where her batch record is kept: settled on 4 Dec.** In `batches` (`SqliteBatches`): one entry a batch, with the label she last approved for it, deleted with her case (section 4.1).
5. What `/p/{token}` shows, if it is built.
6. How to drop an Aadhaar, PAN or bank number she sends by mistake, so that it is never stored.
7. **Rate limits on the public listener.** Each maker has the intake's limit of 20 messages a minute, on both channels. On 3 Dec the web chat added limits for each network address, including what its messages may cost on Sarvam ([ADR 0004](adr/0004-web-chat-channel.md)).
8. **The label reader: settled on 30 Nov.** Sarvam's reader won the bake-off by the agreed rule: no false passes on the 22 items marked missing or unclear, against one for Gemini's free tier (readers' instructions `bc1b6760dff1`). So real makers' photos are read by Sarvam, and Gemini's free tier stays with test labels only (see [section 9](#9-privacy-dpdp)).
9. **The barcode: decided on 29 Nov (path b).**
   - The pinned validator wants an EAN in each grocery item's `descriptor.code`, which home makers rarely have.
   - But ONDC's own spec calls the code optional, and its current Protocol Workbench accepts "5:" (others).
   - So Angatlo sends her EAN when the pack has a barcode, and otherwise a seller code made from the item id.
   - A GS1 India barcode is an optional upgrade. It costs ₹50,200 for the first year, and micro makers can get 80% back.
   - Done on 29 Nov: ONDC's hosted Workbench accepted all three test listings, including the one without a barcode.
   - See the [research](research/ean-barcode-path.md) and [ADR 0002](adr/0002-ondc-official-validator.md).
10. **The in-state delivery area: built on 2 Dec.**
    - The first live run found her listing said all of India while she was told it stays in her state.
    - The team leader chose her whole state by PIN code over a circle around her shop, since a circle can cross a state border.
    - Her listing now names her state's PIN codes (serviceability type 11) until she has GST registration, then all of India (type 12). See `areas.py` above.
    - The pinned validator accepts type 11 as 6-digit codes or ranges with the unit "pincode", and polygons (type 13) not at all (`utils/Retail/Search/on_search.ts`).
    - Checked on 2 Dec: the official validator (commit 4d13362, in Docker) accepted a type-11 area of sample codes, ranges and single codes together, and refused the same area with a 5-digit code (`pytest -m ondc_live`, `tests/test_catalogue.py`).
    - Then, with India Post's real directory (fetched through data.gov.in's API), the validator accepted every one of the 36 states' areas, and the demo conversation's own listing for Andhra Pradesh. See `src/angatlo/india_post/README.md`.
11. **The web chat's open points** ([ADR 0004](adr/0004-web-chat-channel.md)). There are no notifications yet. The quick tunnel's address changes each time it starts, and a fixed address is the team leader's decision. Web chats left idle for 30 days are now deleted, at most 100 a run (decision 11). The ADR also lists what the 3 Dec and 6 Dec reviews left open.

## 14. Glossary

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
| Quick tunnel | A Cloudflare tunnel started without an account. Its `trycloudflare.com` address changes each time it starts. |
| RET10 | ONDC's code for the grocery retail domain |
| Sandbox | A test destination. Nothing sent there goes live. |
| Web chat | Angatlo's chat page: the channel since 3 Dec, while Meta keeps WhatsApp restricted |

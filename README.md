# Angatlo

A voice agent that takes a home food maker from the label she already prints to a corrected label and an online (ONDC) test listing that passes. She chats with it on a web page in Kannada, Telugu, Hindi or English, by typing, tapping, speaking and sending photos. Built by team Progsolve for Tech4Bharat 2026, problem statement 6.3.

**Design rule:** the AI reads and explains, the rules engine decides, and the maker approves.

**Why a web chat:** Angatlo was built on WhatsApp, but Meta restricted its WhatsApp business on 2 Dec 2026. The web chat took WhatsApp's place behind the same port, so the agent, the voice, the label check and the helper console did not change. The WhatsApp code stays, switched off by one setting: `ANGATLO_CHANNEL=whatsapp` switches it back. See `docs/adr/0004-web-chat-channel.md`.

## Test it yourself

The live demo is at **https://angatlo.onrender.com**. There is no app and no login; it works on any phone or laptop.

1. Tap your language
2. Send photos of a food label
3. Answer by tap, typing or voice
4. Approve your label and your test listing

No food label at hand? Send this sample: [docs/sample-label.jpg](docs/sample-label.jpg), a mango pickle label we made up.

Good to know:

- The free server sleeps. The first page can take up to a minute.
- English is the quickest way to test. In the Indian languages, Angatlo also speaks its replies.
- On this demo the café helper's check is simulated, and the chat says so. The listing is a test listing: it is not sent to ONDC.
- Please do not send real personal details. Everything is wiped when the server restarts.
- The demo stops paid AI work after ₹50 a day (India time). Past that, replies come as English text and new label photos wait for a helper, so a new test cannot finish until the next day.

## What works today

- **The web chat:** she opens a link, or scans the QR code a laptop shows, and lands in a chat window: Angatlo's first message, a mango **Check my label** button and a three-picture example. She taps her language, or just types in it. The first screen is in English, Kannada, Telugu or Hindi, whichever her phone uses; seven more languages are one tap away. A globe button above the chat changes the language at any time, with her answers kept, and **Start a new chat** in the menu begins again from nothing. There is no login: a cookie on her phone keeps her chat. Above the chat she sees her four steps: label photos, questions, new label and sell online. **Delete my data** removes her case, her chat and her files (`webchat.py`, `adapters/webchat.py`, `templates/chat.html`). The page's pictures are drawn in it (`templates/chat_art.html`), and it uses Noto Sans, served by the bot itself (`static/chat.css`, `web_fonts.py`), so it asks no other site for anything.
- **Voice and translation:** Sarvam hears her voice notes, and translates and speaks the bot's English replies in her language (`adapters/sarvam.py`). Fixed messages are translated and spoken once per language, then reused (`runtime/phrases.py`). The team reviews and corrects them with `cli/phrases.py`.
- **The label reader:** Sarvam's Document AI reads her label photos (`adapters/label_reader_sarvam.py`), after a check that each photo is sharp and bright enough (`adapters/photo_check.py`). It was chosen in a bake-off on graded test labels (`cli/bakeoff.py`).
- **Label rules:** 15 FSSAI label checks, each citing its regulation (`rules/`).
- **Fixes:** each gap is sorted into what Angatlo can draft, what only she knows, what needs a lab, and what needs a café helper (`fixes.py`).
- **Her corrected label:** an A6 picture and an A4 print sheet, drawn by the laptop's Microsoft Edge with bundled fonts, so Kannada, Telugu and Hindi letters come out right (`adapters/render.py`, ADR 0003). Labels are drafts until the official FSSAI logo is added.
- **Money and paperwork:** a cost sheet with her lowest safe price, her FSSAI registration type, whether GST lets her sell beyond her state, and until when each batch may be sold, with her batch log (`costing.py`, `registration.py`, `channels.py`).
- **ONDC listing:** a RET10 catalogue builder whose output passes ONDC's own official validator, the log-validation-utility (`catalogue.py`, `tools/ondc_validator/`). ONDC's hosted Protocol Workbench accepted all three test listings on 29 Nov, including one without a barcode (`tests/fixtures/ondc/`). Her approved listing goes to Angatlo's test seller app on the laptop, never to ONDC, and she is told it is a test listing (`runtime/sandbox.py`).
- **The agent's brain:** one pure function, `step(case, event, now)`, decides every next step of the conversation. Approvals are tied to the exact label, price and listing she saw (`agent/`).
- **The café helper console:** at http://127.0.0.1:8001, on the laptop only, never through the tunnel (`console.py`). It lists the tasks waiting for a JanAI Café helper, with a **Write to her** box for web makers. `/cases` lists the latest cases with what each cost, and `/trace/{case}` shows every step of one case.
- **Spending:** a daily cap on what the bot spends on Sarvam (`SARVAM_DAILY_RUPEES`, `runtime/spend.py`), a limit for each case however long she chats (`SARVAM_CASE_RUPEES`), limits for each network address on the public link, and a report of what each case cost (`cli/cost_report.py`; the latest is `docs/cost-report.md`).

Paths are under `src/angatlo/` unless they say otherwise.

**Known limits:**
- No notifications: a reply that comes later, such as after a helper's check, waits in her chat until she opens the page.
- A quick Cloudflare tunnel gets a new address each time it starts, and a new address starts every maker's chat over. Her case stays in the helper console.
- WhatsApp stays off while Meta's restriction lasts.

The dates are in `docs/tasks.md`.

## Run it

The first time this version runs on a laptop where an older version of the bot has run, stop that bot and copy `%LOCALAPPDATA%\Angatlo\angatlo.db` somewhere safe first: the smoke test and the bot both upgrade that file, and an older bot then refuses it.

The full steps are in `TEAM-SETUP.md`, section 10. In short, in PowerShell from this folder:

```powershell
$env:PYTHONPATH = "src"
py -3.11 -m angatlo.cli.check   # are the keys in .env there, and do they work? Free.
py -3.11 -m angatlo.cli.smoke   # one real call to each Sarvam service, about ₹1.41
py -3.11 -m angatlo.app         # the bot, at http://127.0.0.1:8000
```

In a second window, open the tunnel: `cloudflared tunnel --url http://127.0.0.1:8000`. Open the `https://….trycloudflare.com` address it prints on the laptop: the page shows a QR code that a maker scans with her phone. The helper console is at http://127.0.0.1:8001.

If another program already uses port 8000, first run `$env:ANGATLO_PORT = "8010"`, and give the tunnel the same port.

## Deploy on Render

The web chat runs on Render's **free** plan from this repository's `Dockerfile` and `render.yaml` (a Blueprint). You open one link, paste one key and click Apply; nothing is built on your laptop.

1. Open `https://dashboard.render.com/blueprint/new?repo=https://github.com/Harshith029/angatlo` and sign in.
2. Give the Blueprint a name if it asks, and paste the Sarvam key into the `SARVAM_API_KEY` box. It is never stored in git.
3. Click **Apply**. The first build takes several minutes. The chat is then at `https://angatlo.onrender.com` (Render adds a suffix if the name is taken; its own `RENDER_EXTERNAL_HOSTNAME` is served either way).
4. To keep it awake, add the repository variable `ANGATLO_URL` (the address above) under Settings, Secrets and variables, Actions, Variables. `.github/workflows/keep-warm.yml` then asks for `/health` every 10 minutes until 31 Dec 2026.

What a visitor will notice on the free plan:

- **It sleeps** after 15 minutes without a visit, and waking takes about a minute, during which Render shows its own loading page. The keep-warm job makes this rare, not impossible.
- **Its disk is wiped** at every restart, deploy and sleep. Chats, her case, her labels and the helper's notes are lost then; a visitor with an old cookie simply gets a fresh, empty chat.
- **One small instance:** 0.1 CPU and 512 MB of memory, no scaling. The label is drawn by a light headless Chromium, one at a time.
- **There is no café helper.** With `ANGATLO_DEMO_HELPER=on`, a stand-in closes the FSSAI check and a failed listing check a few seconds after they open, with a made-up shop in Mysuru (example.com email, no real phone number), and tells her "In this demo, the café helper's step is simulated." Every other kind of task waits for a person, and nobody is there: it is a demo, not a service.
- **The Sarvam spend stops at ₹50 a day** (`SARVAM_DAILY_RUPEES`), and at ₹25 for one chat (`SARVAM_CASE_RUPEES`). Past either, replies are English text, and she is told plainly why her photos are not read: past the day's budget, that it starts again at midnight India time; past her chat's own, to start a new chat. The count is in the database, so a restart starts it again.

## Commands

Each runs as `py -3.11 -m angatlo.cli.<name>`, after `$env:PYTHONPATH = "src"`. The top of each file in `src/angatlo/cli/` says more.

| Command | What it does | Cost |
|---|---|---|
| `check [--offline]` | Checks each key in `.env`: is it there, in the right form, and does it work? It never prints a key. | Free |
| `smoke` | Before each live session: one real call to each Sarvam service the bot uses. | About ₹1.41, counted in the day's cap |
| `phrases sheet`, `apply`, `forget` | The team's review of the bot's fixed messages in Kannada, Telugu and Hindi (`TEAM-SETUP.md`, section 6). | Free. `sheet --fill` pays for translations not kept yet. |
| `cost_report` | What each case cost, as a Markdown report from the bot's database. It names no maker. | Free |
| `bakeoff template FOLDER`, `bakeoff run FOLDER` | The label reader bake-off on graded test labels. | About ₹2 a photo with Sarvam |
| `evaluate FOLDER --frozen VERSION` | The 9 Dec accuracy run on the held-out labels, with the bake-off's instructions frozen. The team runs it once. | About ₹90 for 15 labels |
| `photo_check PHOTO_OR_FOLDER` | Measures photos the way the photo check does, to tune its limits. Nothing leaves the laptop. | Free |
| `pincodes` | Keeps India Post's PIN code directory up to date (`src/angatlo/india_post/`). | Free |
| `whatsapp_guide` | The printed one-page guide, with a QR code that opens the WhatsApp chat. | Free |
| `whatsapp_profile` | Angatlo's WhatsApp profile. It sends nothing without `--apply`. | Free |

## Run the tests

```bash
python -m venv .venv
.venv\Scripts\activate          # on Linux or macOS: source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

If this folder is inside OneDrive, create the virtual environment somewhere outside it, because OneDrive syncing thousands of small files slows everything down.

`pytest` runs every test that works offline, in about two minutes. Two more sets are opt-in:
- `pytest -m render` starts the laptop's Microsoft Edge: it draws labels, and checks the chat page at phone and laptop sizes.
- `pytest -m ondc_live` needs the ONDC validator running locally. Follow `tools/ondc_validator/README.md` first.

## Documents

| What | Where |
|---|---|
| Product requirements | `docs/PRD.md` |
| Architecture | `docs/architecture.md` |
| Key decisions | `docs/adr/` |
| Build schedule | `docs/tasks.md` |
| Accounts, keys and how to run the bot | `TEAM-SETUP.md` |
| How to grade label photos | `docs/grading-guide.md` |
| What each case cost | `docs/cost-report.md` |
| Why a seller code stands in for a missing barcode | `docs/research/ean-barcode-path.md` |

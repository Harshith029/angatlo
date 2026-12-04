# Angatlo prototype: product requirements

- **Team:** Progsolve
- **Hackathon:** Tech4Bharat 2026, statement 6.3 (micro food processors)
- **Prototype due:** 13 Dec 2026, 11:59 pm
- **Source:** the build plan approved on 29 Nov 2026

Related: [Architecture](architecture.md) · [Tasks and schedule](tasks.md) · Decisions: [ADR 0001](adr/0001-rules-decide-ai-reads.md), [ADR 0002](adr/0002-ondc-official-validator.md), [ADR 0003](adr/0003-browser-rendering-for-indic-scripts.md), [ADR 0004](adr/0004-web-chat-channel.md) (the web chat, since Meta restricted WhatsApp on 2 Dec)

## 1. Summary

Angatlo is a WhatsApp voice agent for home food makers.

- She sends a voice note and photos of the label she already prints.
- Angatlo checks the label against the rules of FSSAI (the Food Safety and Standards Authority of India).
- It asks her, by voice and buttons, for whatever is missing.
- It sends back a corrected label, ready to print.
- It then builds a catalogue item for ONDC (the Open Network for Digital Commerce) that passes **ONDC's own validator**.
- On the way, it tells her where she may legally sell, warns her if her price is below cost, and works out when a batch stops being sellable on each sales channel.

**The headline is the ONDC go-live:** from the label she already prints to an ONDC catalogue item that passes ONDC's official check.

## 2. The problem

Statement 6.3 describes home-based food units, many of them run by women. They sell locally, at fairs and over WhatsApp. Five areas are handled informally: **registration, labelling, batch records, shelf life and costing.** Labels are printed locally or written by hand, batches are kept in memory, and prices are set by guesswork. Buyers in organised retail and e-commerce ask for labels that meet the rules and batches they can trace.

The statement names the hard part: the rules vary by product and by scale. To sell online, a maker runs into all of this at once:

1. **Her label.** FSSAI's labelling rules give 15 items to check, and which ones apply depends on the product. A spice mix needs no nutrition table, but a pickle does.
2. **The ONDC listing.** A packaged-food item on ONDC needs fixed fields in ONDC's exact format: the maker's name and address, the common name, the net quantity, the month and year of packing, customer care, the ingredients, nutrition, additives and the FSSAI licence number. FSSAI's order on the ONDC model (18 March 2026) also asks for a clear label image. ONDC's old validator also wants a barcode number (EAN), which home makers rarely have. But ONDC's own spec and its current Protocol Workbench accept a seller code instead ([research](research/ean-barcode-path.md)).
3. **Where she may sell.** Selling to another state needs GST (Goods and Services Tax) registration. Below the GST threshold and without registration, she may sell online only inside her own state, after a PAN enrolment.
4. **Shelf life left.** Food sold online must reach the buyer with enough shelf life left. FSSAI's rule for e-commerce food businesses asks for 30% of the shelf life or 45 days (the FSS Licensing and Registration Amendment Regulations, 2018, repeated in FSSAI's advisory of 3 Dec 2024). It covers ONDC and every other app. Her own sales run until the use-by date on her label. So a batch stops being sellable online before it stops being sellable by her.
5. **Her price.** Without a cost sheet, she may sell below cost.

## 3. Users

### Home food maker (the main user)

- Makes packaged food at home, such as sambar powder, spice mixes or pickles.
- Uses WhatsApp and prefers voice. Speaks Telugu, Hindi or English, or another Indian language.
- Answers by voice or by tapping buttons.
- Wants to know what is wrong with her label, fix it with little effort, sell online, and price without losing money.

### JanAI Café helper

- A helper at a JanAI Café, working in the `/helper` console on the Angatlo machine.
- Checks what a person must check, such as her 14-digit FSSAI number on FoSCoS (FSSAI's Food Safety Compliance System).
- Takes handoffs: a label the reader could not read, an ONDC error Angatlo does not know, or a maker who asks for a person.

### Buyer app or seller app (the ONDC network)

- A seller app puts her item in its catalogue. Buyer apps show it to shoppers.
- They need an item with every required field, in ONDC's format, with a clear label image.
- In this prototype, the item goes to a sandbox, clearly labelled. No live listing is made.

The team and the judges also use the `/trace/{case}` page, which shows every step the agent took.

## 4. Goals

1. **ONDC go-live.** Turn the label she already prints into an ONDC catalogue item that passes ONDC's official validator.
2. **A corrected label.** Check all 15 FSSAI label items, ask only for what is missing, and send back a label ready to print, as a PNG and a PDF. Indian scripts must print correctly.
3. **All five statement areas, as steps of one flow:**

   | Area | Where it happens in Angatlo |
   |---|---|
   | Registration | `fssai_tier()` says whether basic registration or a licence is needed. A café helper confirms her FSSAI number on FoSCoS. `gst_route()` gives her GST route. |
   | Labelling | The 15 label items, the questions, and the corrected label |
   | Batch records | Approving her label keeps the batch with its packing date and shelf life (a minimal batch log) |
   | Shelf life | The use-by date comes from her own shelf-life trial or a lab report. Freshness windows are worked out for her own sales and for online sales. |
   | Costing | The cost sheet, the lowest safe price, and a warning below it |

4. **Where she may legally sell.** For example: "in your state now, after a PAN enrolment; across India after GST registration". The ONDC delivery area is set to match.
5. **Freshness by channel.** From her shelf life and packing date, work out for each channel when a batch stops being sellable.
6. **Voice first, in her language.** Telugu, Hindi and English messages are written ahead and reviewed by teammates. Other languages are translated at runtime.
7. **She approves every key step:** consent (gate G0), the label (G1), the price (G2) and the submission (G3).
8. **Honest numbers.** Publish the label reader's false-pass rate, measured blind, and the real cost in ₹ per case.
9. **It really works.** Real WhatsApp, Sarvam and label-reader calls, end to end, on a real phone.

## 5. What makes Angatlo different

Other teams build with the same AI tools, so the obvious design will be common. Two fresh AI-generated designs, given only the public brief, both proposed a five-area WhatsApp coach. Neither mentioned ONDC, GST or channel freshness rules. Angatlo differs where it matters:

| The obvious design | Angatlo |
|---|---|
| An LLM answers from FSSAI PDFs (RAG), with a YAML rulebook | Fixed, tested rules decide, and each finding cites its clause. The AI only reads. |
| A buyer readiness page | An ONDC listing that passes ONDC's own validator |
| No ONDC, GST or channel freshness rules | The GST sales radius with a matching ONDC delivery area, and freshness windows per channel |
| A label PDF from ReportLab, which breaks Indic conjuncts | Labels drawn by a browser engine, with bundled Noto fonts |

All seven differences:

1. **An ONDC listing that passes ONDC's official validator**, run here in Docker. A rejection reason becomes the agent's next question.
2. **Where she may legally sell**, worked out from GST rules, with the listing's delivery area set to match.
3. **Freshness windows by channel**, from her shelf life and packing date.
4. **Rules decide, and the AI only reads.** The accuracy we publish is the false-pass rate on held-out real labels, measured blind.
5. **A photo check before any AI.** Plain blur and size checks ask for a retake in seconds, at zero AI cost.
6. **Labels that print Indian scripts correctly**, drawn by a browser engine with bundled Noto fonts.
7. **Cost per case, metered** from real API usage, and a `/trace/{case}` page that shows every step the agent took.

## 6. Non-goals for this prototype

- **A live ONDC listing.** The submission goes to a sandbox, clearly labelled.
- **Letting the AI decide the rules.** The AI only reads; fixed rules decide ([ADR 0001](adr/0001-rules-decide-ai-reads.md)).
- **Certifying her label.** Angatlo checks and helps. It stays on the support side, as statement 6.3 asks.
- **Making up a use-by date or nutrition values.** These come from her own shelf-life trial or a lab report.
- **Applying the 2027 and 2028 amendments early.** They are scheduled by date, not applied.
- **Filing FSSAI or GST registrations.** Angatlo tells her which one she needs.
- **Storing Aadhaar, PAN or bank details.**
- **Messages outside WhatsApp's 24-hour window** before Meta approves our message templates.
- **Stretch items in the MVP.** The passport and QR code, a "Why?" button and a recall drill come only after the MVP is solid (11–12 Dec).

## 7. Constraints

- **Deadline:** 13 Dec 2026, 11:59 pm. Only the team leader submits, from the HackCulture dashboard. The team aims to submit by 12 Dec.
- **Judging:** technical merit (architecture, quality of AI, a working prototype, innovation) and entrepreneurial potential.
- **AI providers:** any provider except Anthropic. Every provider sits behind an interface, so Lyzr can plug in if its credits arrive.
  - Sarvam does speech-to-text (`saaras:v4`, auto language), text-to-speech (`bulbul:v3`) and translation (`mayura:v1`).
  - Sarvam `sarvam-105b`, with a JSON schema, reads her free-form answers.
  - The label reader is Sarvam Document AI Extract or Google Gemini's free tier, chosen by a bake-off on 2 Dec.
  - Google may use data sent to Gemini's free tier, so that tier sees only test labels. If Gemini wins, real makers' photos need a decision first ([open point 8](architecture.md#13-open-points)).
- **WhatsApp:** the prototype uses a Meta test number, so the team registers the test phones first.
- **Machine:** it runs on Windows. Runtime data lives in `%LOCALAPPDATA%\Angatlo`, outside OneDrive.
- **Privacy:** India's Digital Personal Data Protection Act, 2023 (DPDP). See [Privacy](architecture.md#9-privacy-dpdp).

## 8. The demo journey

1. She agrees to a short privacy notice (gate G0).
2. She sends a voice note in Telugu ("I make sambar powder…") and 3 label photos.
3. A blurry photo gets a retake request within seconds. No AI is used for this check.
4. The agent replies by voice in Telugu: "3 things are missing, 1 is unclear."
5. She answers by voice and buttons. Each answer is read back with [Correct] / [Change] buttons, and the rules re-check after every answer.
6. Her FSSAI number goes to a café helper, who confirms it on FoSCoS from the console.
7. She gets back a corrected label as a PNG and a PDF, and approves it (gate G1, tied to the label's content hash).
8. She sees the cost sheet and her price. A warning appears if the price is below the lowest safe price. She approves the price (G2).
9. GST check: "in-state for now". The ONDC envelope passes the official validator, shown on screen.
10. She approves the submission (G3). It goes to a sandbox, clearly labelled.
11. Finally, she gets the freshness dates per channel, and the team shows the `/trace` timeline.

**Two products show two routes:**

- **A spice mix** (ONDC category "Masala & Seasoning") can be completed live, because spices need no nutrition table.
- **A pickle** shows the lab route: she uploads a photo of a lab report, or states her own shelf-life trial.

## 9. Success metrics

The plan sets no target numbers. We publish what we measure.

| Metric | What it means | How we measure it | When |
|---|---|---|---|
| **Label reader's false-pass rate** | How often Angatlo calls a label item fine when the blind human grade says it is missing or unclear | The bake-off on 5 graded photos picks the reader. Then `python -m angatlo.cli.evaluate` runs the frozen prompt on the 15 held-out labels and writes `docs/eval-report.md`: the false-pass rate and per-item agreement. | 2 Dec (bake-off) and 9 Dec (accuracy run) |
| **₹ per case** | What one maker's case costs in paid API calls | Metered from real API usage (the `usage` table) | Report on 9 Dec |
| **ONDC validator passes** | Whether the catalogue envelope passes ONDC's official validator | The validator runs in Docker at a pinned commit. Frozen passing envelopes stay in the test suite. No case reaches G3 without a pass. | Since 29 Nov (two frozen envelopes pass), then every case |
| **Time to a passing listing** | Time from her first message to the first envelope that passes the validator | Timestamps in the `audit` table, shown on `/trace/{case}` | First real phone run (3 Dec) and user tests (7–8 Dec) |

**How we count a false pass.** Two teammates grade each label's 15 items as fine, missing or unclear, from the photos alone, before seeing any AI result. A false pass is an item Angatlo calls fine (present, or not needed) that the graders marked missing or unclear. The rate is the number of false passes divided by the number of items the graders marked missing or unclear. We also publish the raw counts.

**Quality bars that must hold:**

- A blurry photo gets a retake request within seconds, with no AI call.
- The rules have 100% test coverage, and the whole project at least 80%.
- No button title is over 20 characters, and no message has more than 3 buttons. A test enforces both.
- The golden conversation (the demo flow plus three failure branches: a blurry photo, a misheard answer, and the helper's FSSAI check) passes on fakes in CI.

## 10. Top risks

| Risk | What we do about it |
|---|---|
| ONDC's validator rejects our envelope | Done early: on 29 Nov, a sambar powder envelope and a mango pickle envelope passed with no errors, and both are frozen as fixtures. |
| ONDC's old validator wants a barcode that home makers rarely have | Decided on 29 Nov: send her EAN when her pack has one, and otherwise a seller code ("5:"), which ONDC's spec and its current Workbench accept ([open point 9](architecture.md#13-open-points)). On 29 Nov, ONDC's hosted Workbench accepted all three test listings. |
| The in-state listing is not proven yet | The frozen envelopes list all of India. The in-state version must pass the validator during the 7–8 Dec GST radius work ([open point 10](architecture.md#13-open-points)). |
| The label reader is poor | The bake-off picks it, its JSON is validated, unclear items go to a helper, and the false-pass rate is reported honestly. |
| Windows, OneDrive and the event loop | Data stays outside OneDrive, and Playwright gets its own thread and loop. |
| Voice formats and the 30 s limit | The Sarvam audio round trip (1–3 Dec) proves them. PyAV transcodes, and long voice notes are split. |
| Button limits and translation errors | Reviewed, committed message texts, plus a length test |
| Lost or duplicated messages | The `inbox` and `outbox` tables, and photo grouping |
| Dead ends and false approvals | The lab route has ways out, and approvals are bound to the content hash. |
| Scope | A strict MVP cut by 6 Dec, with stretch goals only after 10 Dec |

# Barcode (EAN) path for ONDC home makers

- **Date:** 29 Nov 2026. All sources were read on this date.
- **Answers:** open point 9 in [architecture.md](../architecture.md), and the "barcode gap" risk in [ADR 0002](../adr/0002-ondc-official-validator.md).
- **Grades,** as the team uses them:
  - **A**: verified in a primary source;
  - **B**: a reliable secondary source;
  - **C**: our own assumption or arithmetic;
  - **D**: contradicted by another source;
  - **E**: unknown or not found.

## The question

Every grocery item we send to ONDC carries an item code, `descriptor.code`. The validator we pinned for the headline proof, ONDC's log-validation-utility at commit `4d13362`, accepts only `1:` followed by an 8- or 13-digit EAN barcode number for grocery (RET10). Most home makers have no barcode.

How can a real home maker list her products, and what does each route cost her?

## Short answer

1. **ONDC's own rules do not require a barcode for grocery.**
   - ONDC's retail specification calls the item code optional (A).
   - ONDC's current compliance tool, the **Protocol Workbench**, accepts an item code that starts with `1:` (EAN) or `5:` (others). This is in its grocery release rules, last updated on 26 Nov 2026 (A).
2. **Only the old validator insists on an EAN.** That is the log-validation-utility we pinned, and ONDC no longer hosts it (A).
3. **A GS1 barcode is real, but costly for a home maker.**
   - The smallest pack is 100 barcodes. It costs ₹50,200 for the first year, or ₹76,278 for three years (A).
   - The government can pay back 80%, up to ₹50,650, but only after she has paid in full, and only if her claim is approved and funds are available (A).
   - GS1 also asks a sole proprietor for a GST certificate (A).
4. **Recommendation: path (b).**
   - If she has no barcode, send `5:` and a seller code.
   - If her pack already has a GS1 barcode, send `1:` and her EAN.
   - Move the headline proof to ONDC's current tool, the Protocol Workbench. Keep the old validator's result as an extra for items that have an EAN.
   - Offer the GS1 route only when a maker wants supermarket shelves.

## What we found

### 1. What ONDC's own rules say

| # | Finding | Grade | Source |
|---|---|---|---|
| 1 | The validator we pinned rejects any grocery item code that is not `1:` plus 8 or 13 digits, including a missing code. This is true of both its 1.2.0 and its 1.2.5 rules. Only agriculture (AGR10), automobile parts (RET1A) and add-on (customization) items are exempt. | A | S1 |
| 2 | ONDC no longer hosts that validator; the commit we pinned removed the hosted service from its README. ADR 0002 still says ONDC hosts it, and that line is out of date. | A | S1 |
| 3 | ONDC's retail specification (B2C, version 1.2.5) marks the item code `required: Optional`. Its grocery notes say "optional; … 1 - EAN … 6 - others". The same notes call "others" type 5 in one place and type 6 in another. | A | S2 |
| 4 | The version 1.2.0 API contract also calls the code optional (page 43). We saw this only as a seller app's quote to ONDC, not the contract itself. | B | S5 |
| 5 | ONDC is retiring Pramaan as its compliance tool. Testing and compliance now run on the Protocol Workbench. | A | S3 |
| 6 | The Workbench's grocery release rules check that the item code matches `^(1\|5):`, so a `5:` code passes. This holds for both `release-eks-RET10-1.2.0` and `release-eks-RET10-1.2.5`, each committed on 26 Nov 2026. The rule has no "skip if missing" guard, so some code must be sent. | A | S4 |
| 7 | We believe the live Workbench runs these release branches, because its `DEPLOY.md` says `release-eks` branches deploy the release build. We have not run the live Workbench ourselves. | B | S4 |
| 8 | The Workbench's grocery rules list both our categories, "Masala & Seasoning" and "Pickles and Chutney", as valid. They also skip `other_FSSAI_license_no` and `importer_FSSAI_license_no` when they are absent, so those fields could be left out instead of sent as "NA". | A | S4 |
| 9 | In 2024, ONDC's reviewers asked several seller apps to send `1:EAN` for grocery. | A | S5 |
| 10 | An ONDC reviewer told a home-goods seller app (RET16) that an EAN "is mostly provided for packaged branded products", and that other products "may use other codes". | A | S6 |
| 11 | ONDC cleared one grocery seller app's logs (Dailybee, 1 Apr 2024) while asking why its items had no EAN. The app replied that the items were loose-packed and unbranded. | A | S7 |
| 12 | ONDC's reviewers reject placeholder codes: "placeholder values should not be provided" in the item code. | A | S8 |
| 13 | An ONDC reviewer told Dailybee that "value of statutory reqs can't be 'NA'". It is not clear which fields that meant. Today our catalogue sends "NA" for the two licence fields that do not apply. | A (the comment) / E (its scope) | S7 |
| 14 | The restaurant domain (RET11) does not check item codes at all. But its categories are dishes such as biryani, dosa and thali, and pickles and masalas belong in grocery. So RET11 is not a route. | A | S1 |

### 2. What a GS1 barcode costs a home maker

| # | Finding | Grade | Source |
|---|---|---|---|
| 15 | GS1 India's fee calculator (fee structure from 1 Oct 2026), for a turnover up to ₹5 crore and 100 barcodes:<br>• **1 year:** ₹27,000 registration + ₹13,000 subscription + ₹7,200 GST + ₹3,000 refundable deposit = **₹50,200**.<br>• **3 years:** ₹27,000 + ₹35,100 + ₹11,178 GST + ₹3,000 = **₹76,278**.<br>GS1's older fee PDFs (October 2025 and July 2024) now return "not found". | A | S9 |
| 16 | The smallest pack is 100 barcodes, and the number cannot be changed later. Registration takes 7–10 working days. Only the brand owner can apply. | A | S9 |
| 17 | GS1 asks for: a PAN card; a request letter on letterhead; a cancelled cheque; turnover proof (not needed for a new business); and, for a sole proprietor, a GST or VAT registration certificate. | A | S9 |
| 18 | The Ministry of MSME's Procurement and Marketing Support (PMS) scheme (guidelines of 26 Jul 2022) pays back 80% of GS1's one-time and annual fees for the first three years. It covers up to 100 barcodes, up to ₹50,650, for micro enterprises with Udyam registration. She claims at the MSME office after paying GS1. | A | S10 |
| 19 | Whether to pay the claim is up to the MSME office, and payment depends on the scheme's budget. GST is not paid back. | A (GS1) / B (Maharashtra) | S11, S12 |
| 20 | A government press release (31 Jul 2023) says the scheme covers "up to 1000" barcodes, not 100. | D (it conflicts with the 2022 guidelines) | S13 |
| 21 | Our estimate:<br>• over three years she pays ₹76,278 up front;<br>• 80% of the ₹62,100 in fees is ₹49,680, which is under the ₹50,650 cap;<br>• so she ends up paying about ₹26,600.<br>Leaving out the refundable ₹3,000 deposit, that is about ₹23,600, or roughly ₹7,900 a year. | C (our arithmetic; it assumes the claim is paid in full) | 15, 18 |
| 22 | We found no formal GS1 India and ONDC barcode programme for small sellers. | E | searches |

### 3. How live seller apps handle products without a barcode

| # | Finding | Grade | Source |
|---|---|---|---|
| 23 | Plotch told ONDC two things: it puts its own generated number ("PSIN") in the EAN field when a seller has none, and it used code 5 for products with no GTIN. We do not know whether ONDC approved the PSIN practice. | A (what Plotch said) / E (approval) | S14 |
| 24 | Kaarobari, a live ONDC seller app, lists the fields in its product form, and none of them is a barcode. It does not say what it sends as the item code. | B / E | S15 |
| 25 | We do not know whether buyer apps hide grocery items that have no EAN, or rank them lower. | E | not found |

## The three paths

| | (a) She buys GS1 barcodes | (b) A seller code `5:`, or her EAN if she has one | (c) Name the gap in the deck |
|---|---|---|---|
| Cost to her | ₹50,200 up front for year 1 (₹76,278 for 3 years); about ₹26,600 if the 80% refund is paid | Nothing | Nothing |
| Time | 7–10 working days, plus the refund claim | Immediate | – |
| Paperwork | PAN, a letter on letterhead, a cheque and a GST certificate (sole proprietor); Udyam for the refund | None | – |
| ONDC's current tool (Workbench) | Passes | Passes (rule `^(1\|5):`) | – |
| The old validator we pinned | Passes | Fails (it wants `1:` for grocery) | – |
| Risks | Cash up front, GST registration, and 100 codes for her 2–5 products | Some buyer apps may prefer EANs (unknown); our headline proof must move to the Workbench | Admits a blocker that (b) removes |

## Recommendation: path (b)

1. **The code rule.**
   - If her pack has a GS1 barcode (Indian ones start with 890), she reads out the 13 digits. We check the check digit, then send `1:` and the number.
   - Otherwise we send `5:` and a stable seller code for that product, using letters and digits only, for example `5:ANG0001`.
   - We never send a made-up EAN, because ONDC rejects placeholders (finding 12).
2. **The proof.**
   - Move the headline from "passes ONDC's log-validation-utility" to "passes ONDC's current compliance tool, the Protocol Workbench".
   - Run both fixtures, plus a new `5:` fixture, through the Workbench's RET10 1.2.0 rules.
   - Keep the old validator's zero-error result as an extra for items with an EAN.
   - Until the Workbench run is done, the claim stays as it is today.
3. **The GS1 route as an upgrade.** When a maker wants supermarket shelves, or GS1's DataKart product listing, Angatlo explains the cost, the 80% refund and the Udyam registration it needs.
4. **The deck line.** "Works with or without a barcode. ONDC's own specification and its current compliance rules accept a seller code. A GS1 barcode is optional, and micro makers can get 80% of its fee back."

## What changed in the code

The team leader chose path (b) on 29 Nov 2026, and these changes followed the same day.

- **`catalogue.py`.** A typed `ProductCode` sends either `1:` plus her EAN, or `5:` plus a seller code made from the item id (`seller_code()`). The in-house check:
  - follows the Workbench rule `^(1|5):`;
  - keeps the check-digit test for `1:` codes;
  - allows only English letters and digits in `5:` codes.
- **`runtime/listing.py`.** The seller profile's barcode is now optional. With no barcode, the listing gets a seller code.
- **Fixtures.**
  - The two barcode fixtures now use GS1 prefix 952, in place of the prefix-2 numbers. GS1 reserves 952 for demonstrations and examples, and its prefix list confirms that 200–299 are restricted-circulation numbers for use within a region (A, S16).
  - A third fixture, a gongura pickle with no barcode, sends `5:GONGURAPICKLE250G`. The old validator objects to that code and to nothing else.
- **Docs.** ADR 0002, open point 9, the PRD and the task list now record the decision.
- **The Workbench run (A).** On 29 Nov we posted all three fixtures to ONDC's hosted Protocol Workbench (<https://workbench.ondc.tech>), at the endpoint its own Validate button calls.
  - All three got an ACK, including the gongura pickle with no barcode.
  - In the same session the tool refused a copy with a GTIN item code, citing the rule `^(1|5):` and its RET10 1.2.0 rule guide, and refused a copy with no domain.
  - The replies, tied to the fixtures by fingerprint, are in `tests/fixtures/ondc/workbench_results.json`.
- **Not changed: the two licence fields still say "NA".**
  - The Workbench would let us leave them out (finding 8), and an ONDC reviewer pushed back on "NA" (finding 13).
  - But the old validator fails a food item that has no such fields.
  - Leave them out once a Workbench run replaces the old validator as our proof.

## Open questions

- Answered on 29 Nov: ONDC hosts the Workbench at <https://workbench.ondc.tech>, its schema check needs no sign-in, and it ACKed all three fixtures (see above).
- Still open: a way to run the Workbench's rules offline (E). The only compiler we found, the npm package `ondc-code-generator`, is published by an individual with no source repository, so we did not run it.
- Whether the main buyer apps hide items without an EAN (E).
- Whether ONDC approved Plotch's PSIN-in-the-EAN-field practice (E).

## Sources

- **S1** — ONDC-Official/log-validation-utility, commit `4d1336214435d1c3e125a0117832e21166c6843d`:
  - `utils/Retail/Search/on_search.ts`: the item-code check, where grocery needs `1:`;
  - `utils/Retail_.1.2.5/Search/on_search.ts`, lines 408–440: the same rule;
  - `utils/enum.ts`: `fnbCategories`, the restaurant category list;
  - the README change in that commit, which removed the hosted service.

  Our local copy is in `%LOCALAPPDATA%\Angatlo\vendor\ondc-log-validation-utility`; see [tools/ondc_validator/README.md](../../tools/ondc_validator/README.md).
- **S2** — ONDC-Official/ONDC-RET-Specifications, branch `draft-b2c-1.2.5`, commit `7a9c7e6955018ae8f758c22f3f78f7af7d8def4e` (8 Aug 2025):
  - `api/components/attributes/B2C/search/on_search.yaml`, lines 151–155;
  - `api/components/notes/on_search/on_search_Grocery.yaml`, line 25 and footnotes 42 and 53.
- **S3** — the Pramaan notice, "Pramaan is being deprecated as the QA / Compliance tool … Protocol Workbench", at <https://pramaan.ondc.org/beta/staging/gui/iframe/integrationreport/>, and the Protocol Workbench README at <https://github.com/ONDC-Official/automation-framework>.
- **S4** — ONDC-Official/automation-specifications:
  - branch `release-eks-RET10-1.2.0`, commit `602b3a99dbdb03be4707b9545825bc0baa728042` (26 Nov 2026), `config/validations/index.yaml`:
    - lines 542–546: the item code;
    - lines 584–617: the category list;
    - lines 692–697 and 740–744: the licence fields;
  - branch `release-eks-RET10-1.2.5`, commit `8fc43f99d6692c17be99e071239052d1b4b310b3` (26 Nov 2026), lines 739–743;
  - `DEPLOY.md` on `main`.
- **S5** — <https://github.com/ONDC-Official/v1.2.0-logs/issues/805> (GlobalLinker): ONDC reviewers' comments of 20 May 2024, and the seller app's quote from page 43 of the contract.
- **S6** — <https://github.com/ONDC-Official/v1.2.0-logs/issues/1709> (KNS Retail, a home-goods seller app): an ONDC reviewer's comment of 14 Jun 2024.
- **S7** — <https://github.com/ONDC-Official/v1.2.0-logs/issues/803> (Dailybee): the comment of 18 Mar 2024, and the clearance on 1 Apr 2024.
- **S8** — <https://github.com/ONDC-Official/v1.2.0-logs/issues/614> (Udyamwell).
- **S9** — <https://www.gs1india.org/register-for-barcodes>: documents, process and FAQ. We also ran the fee calculator for a turnover up to ₹5 crore and 100 barcodes, for 1 year and for 3 years.
- **S10** — Ministry of MSME:
  - PMS scheme guidelines dated 26 Jul 2022: <https://www.msme.gov.in/static/uploads/2026/06/89c36d04131a60b200a88177b91317c8.pdf>;
  - the scheme page: <https://www.msme.gov.in/offerings/schemes-and-services/details/marketing-promotion-schemes-1-QzMzETMtQWa>.
- **S11** — GS1 India's MSME page: <https://www.gs1india.org/msme>.
- **S12** — Maharashtra's MSME Commissionerate: <https://msme.maharashtra.gov.in/scheme/bar-code-assistance-under-procurement-and-marketing-support-pms-scheme/>.
- **S13** — Press Information Bureau, 31 Jul 2023: <https://www.pib.gov.in/PressReleasePage.aspx?PRID=1944295>.
- **S14** — <https://github.com/ONDC-Official/v1.2.0-logs/issues/950> (Plotch).
- **S15** — Kaarobari's grocery guide (September 2026): <https://kaarobari.com/en/guides/sell-groceries-online-ondc-network>.
- **S16** — GS1's prefix list, where 952 is "Used for demonstrations and examples of the GS1 system" and 200–299 are restricted-circulation numbers: <https://www.gs1.org/standards/id-keys/company-prefix>. Also GS1's Style Guide §2.18, which says prefix 952 "shall not be used to identify items in the 'real world'": <https://www.gs1.org/standards/gs1-style-guide/current-standard>.

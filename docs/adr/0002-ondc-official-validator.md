# ADR 0002: Check the ONDC listing with ONDC's own validator

- **Status:** Accepted
- **Date:** 29 Nov 2026, with the approved build plan
- **Related:** [Architecture](../architecture.md) · [PRD](../PRD.md) · [ADR 0001](0001-rules-decide-ai-reads.md)

## Context

- Angatlo's headline is the ONDC go-live. It takes her from the label she already prints to a catalogue item on ONDC (the Open Network for Digital Commerce).
- A packaged-food item on ONDC must carry fixed blocks of fields, named in ONDC's protocol schema:
  - the maker's or packer's name and address, the common name, the net quantity, the month and year of packing, and customer care;
  - the ingredients, nutrition, additives and the brand owner's FSSAI licence number.
- FSSAI's order on the ONDC model (18 March 2026) also asks for a clear label image.
- Our own `validate_item()` already checks those fields. But a check we write ourselves shares our own mistakes. If we misread the spec, our builder and our check agree, and both are wrong.
- ONDC publishes an official tool that checks messages against its specs: **ONDC-Official/log-validation-utility**.
  - Its README lists the retail domains RET10 to RET19, with versions 1.2.0 and 1.2.5.
  - It says the tool can be set up locally. ONDC no longer hosts it: the commit we pin removed the hosted service from its README. ONDC's compliance testing now runs on its **Protocol Workbench** ([research](../research/ean-barcode-path.md), finding 5).
- "Our listing passes ONDC's own validator" is a claim anyone can re-run. "Our listing passes our own check" is not.

## Decision

1. Run ONDC-Official/log-validation-utility locally, in **Docker, at a pinned commit** (`4d13362`), on 127.0.0.1:3006 only. The set-up steps are in [tools/ondc_validator/README.md](../../tools/ondc_validator/README.md).
2. Validate the full **`on_search` envelope for RET10, version 1.2.0**. In the tool's own terms, that is domain `ONDC:RET10`, version `1.2.0` and **flow 8**: a buyer's search plus our `on_search`. Flow 1 also expects incremental-refresh messages, so an `on_search` alone can never pass it.
3. Build that envelope in a new pure module, `catalogue.py`. As built on 29 Nov, it:
   - sets the category to one of the 29 categories in the validator's own table, such as "Masala & Seasoning" or "Pickles and Chutney". Any other category fails outright;
   - fills both statutory blocks for every item, because FSSAI's food rules and the Legal Metrology rules for packaged goods both apply;
   - fills "NA" for licence fields that do not apply;
   - sends her EAN as the item code (`1:`) when her pack has a barcode, and otherwise a seller code made from the item id (`5:`, ONDC's "others"). This is the barcode decision below;
   - sets the price to her approved price, and the MRP (maximum retail price) as the maximum. The price may not be above the MRP.
4. The `CatalogueValidator` port runs **both** checks: ONDC's validator over HTTP, and our stricter in-house check.
5. **A rejection becomes a question.**
   - A known error sends the case back to asking her (`ASKING`). The rejection reason becomes the next question.
   - An unknown error goes to a café helper (`HELPER`).
6. **Freeze the first passing envelopes** as test fixtures. This was planned for day 2 (30 Nov) and was done on 29 Nov: a sambar powder envelope and a mango pickle envelope, both with a barcode, pass with no errors. A third envelope, a gongura pickle with no barcode, records this validator's single objection, to its seller code. They sit in `tests/fixtures/ondc/`, with the validator's replies. The test suite runs the in-house check against them, and an opt-in live test (`pytest -m ondc_live`) posts them to the running validator.
7. Cache validation results by content hash.
8. After she approves the submission (gate G3), it goes to a **sandbox, clearly labelled**. We do not claim a live listing.

## Consequences

**Good**

- The headline rests on ONDC's own tool, not on our opinion.
- A pinned commit gives the same answer on every run, including on demo day.
- Running it locally means the demo depends on no hosted service. ONDC no longer hosts this tool anyway.
- Rejections turn into plain questions, so she is never left with an error code.
- The frozen fixture gives the tests a known-good envelope to check against.

**Costs and risks**

- Docker must run on the demo machine.
- A pinned commit does not pick up ONDC's later fixes. We move the pin on purpose, and check the fixture again when we do.
- The validator checks ONDC's message rules, not FSSAI's label rules. Those stay with the rules engine ([ADR 0001](0001-rules-decide-ai-reads.md)).
- The validator could have rejected our envelope. That is why it ran first, before the rest of the flow was built on top of it. It now passes.
- **The barcode, decided on 29 Nov (path b, [research](../research/ean-barcode-path.md)).**
  - This validator wants each grocery item's `descriptor.code` to be "1:" plus an 8- or 13-digit EAN, and home makers rarely have one.
  - ONDC's own spec calls the code optional, and ONDC's current Protocol Workbench accepts "1:" (EAN) or "5:" (others).
  - So Angatlo sends her EAN when her pack has a barcode, and otherwise a seller code. A seller-code listing gets exactly one objection from this validator: the item code.
  - On 29 Nov ONDC's hosted Workbench ACKed all three fixtures, including the one without a barcode. As controls, it refused a GTIN item code and a missing domain (`tests/fixtures/ondc/workbench_results.json`). So the headline holds for a maker with or without a barcode.
  - The barcode fixtures use GS1's demonstration prefix 952, never a real product.
- **The delivery area.** The frozen envelopes list the products for all of India (serviceability type 12). A maker without GST registration may sell only inside her state. So the in-state version, by pincode lists (type 11) or a circle around her location (type 10), must also pass the validator ([open point 10](../architecture.md#13-open-points)).
- **Quirks at the pinned commit.**
  - The first `on_search` after each start skips the schema checks, so the live test makes a throwaway post, and checks a deliberately broken copy, first.
  - A bug means offers are never checked.
  - The validator keeps one shared store, so logs must be posted one at a time.
  - The shop's PIN code must match the search city's STD code in the validator's own table.
- A sandbox submission is not a live listing, and the demo must say so.

## Sources

- **ONDC-Official/log-validation-utility:** <https://github.com/ONDC-Official/log-validation-utility>. Its README, read on 29 Nov 2026, lists retail RET10–19 with versions 1.2.0 and 1.2.5, and says the tool can be set up locally.
- **Our validator set-up:** [tools/ondc_validator/README.md](../../tools/ondc_validator/README.md), with the pinned commit, the Docker commands and why flow 8 is used. The frozen envelopes and the validator's replies are in `tests/fixtures/ondc/`.
- **ONDC protocol schema**, the source of the field names in `src/angatlo/ondc.py`: <https://github.com/ONDC-Official/py-protocol-layer> (`webserver/main/request_models/schema.py`).
- **FSSAI's order on the ONDC model**, 18 March 2026, which asks for a clear label image. It is noted in `src/angatlo/ondc.py`.
- **The build plan** approved on 29 Nov 2026: "An ONDC listing that passes ONDC's official validator."

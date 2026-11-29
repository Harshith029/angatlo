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
  - It says the tool can be set up locally. ONDC also runs it as a hosted service.
- "Our listing passes ONDC's own validator" is a claim anyone can re-run. "Our listing passes our own check" is not.

## Decision

1. Run ONDC-Official/log-validation-utility locally, in **Docker, at a pinned commit**.
2. Validate the full **`on_search` envelope for RET10, version 1.2.0**. In the tool's own terms, that is domain `ONDC:RET10` and version `1.2.0`.
3. Build that envelope in a new pure module, `catalogue.py`. It:
   - maps the product category to the block ONDC requires, mirroring ONDC's own table;
   - fills "NA" for licence fields that do not apply;
   - sets the price to her approved price, and the MRP (maximum retail price) as the maximum.
4. The `CatalogueValidator` port runs **both** checks: ONDC's validator over HTTP, and our stricter in-house check.
5. **A rejection becomes a question.**
   - A known error sends the case back to asking her (`ASKING`). The rejection reason becomes the next question.
   - An unknown error goes to a café helper (`HELPER`).
6. **Freeze the first passing envelope** as a test fixture on day 2 of the build (by 30 Nov). The test suite runs the in-house check against it.
7. Cache validation results by content hash.
8. After she approves the submission (gate G3), it goes to a **sandbox, clearly labelled**. We do not claim a live listing.

## Consequences

**Good**

- The headline rests on ONDC's own tool, not on our opinion.
- A pinned commit gives the same answer on every run, including on demo day.
- Running it locally means the demo does not depend on ONDC's hosted service being up.
- Rejections turn into plain questions, so she is never left with an error code.
- The frozen fixture gives the tests a known-good envelope to check against.

**Costs and risks**

- Docker must run on the demo machine.
- A pinned commit does not pick up ONDC's later fixes. We move the pin on purpose, and check the fixture again when we do.
- The validator checks ONDC's message rules, not FSSAI's label rules. Those stay with the rules engine ([ADR 0001](0001-rules-decide-ai-reads.md)).
- The validator might reject our envelope at first. That is why it runs on day 2, before the rest of the flow is built on top of it.
- A sandbox submission is not a live listing, and the demo must say so.

## Sources

- **ONDC-Official/log-validation-utility:** <https://github.com/ONDC-Official/log-validation-utility>. Its README, read on 29 Nov 2026, lists retail RET10–19 with versions 1.2.0 and 1.2.5, and says the tool can be set up locally.
- **ONDC protocol schema**, the source of the field names in `src/angatlo/ondc.py`: <https://github.com/ONDC-Official/py-protocol-layer> (`webserver/main/request_models/schema.py`).
- **FSSAI's order on the ONDC model**, 18 March 2026, which asks for a clear label image. It is noted in `src/angatlo/ondc.py`.
- **The build plan** approved on 29 Nov 2026: "An ONDC listing that passes ONDC's official validator."

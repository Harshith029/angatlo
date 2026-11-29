# ADR 0001: Rules decide, and the AI only reads

- **Status:** Accepted
- **Date:** 29 Nov 2026, with the approved build plan
- **Related:** [Architecture](../architecture.md) · [PRD](../PRD.md) · [ADR 0002](0002-ondc-official-validator.md)

## Context

- Angatlo tells a home food maker whether her label meets the rules of FSSAI (the Food Safety and Standards Authority of India), and what to fix.
- The worst mistake is a **false pass**: telling her an item is fine when it is not. She would then print and sell a label that still breaks the rules.
- The rules are written down. Regulations 4, 5 and 8 of the FSS (Labelling and Display) Regulations, 2020 set out what a label must show. Code can check them, and tests can prove the code is right.
- Which items apply depends on the product. For example, spices need no nutrition table, but pickles do.
- AI models are good at reading messy photos and free-form speech. But they can misread. And an AI asked "is this label legal?" can sound sure and still be wrong. Its answer cannot be tested the way a rule can.
- One option was to let a model read the FSSAI documents and decide (retrieval over documents, often called RAG). Its answers would be hard to test and hard to explain.
- The rules change. Two amendments made in 2026 take effect in July 2027 and July 2028.

## Decision

1. **The AI only reads.**
   - The label reader copies what it sees into a fixed `LabelReading`, with one field per label item. Its JSON is validated.
   - The answer parser turns her free-form answers into typed values. Plain parsers run first. The LLM (large language model) runs only when they cannot.
2. **Plain code decides.**
   - `check_label()` decides each of the 15 label items, and every finding cites its clause. For example, "Reg 5(7)" covers the FSSAI logo and the 14-digit number.
   - `sort_fixes()` sorts each gap by who fixes it: Angatlo drafts it, only she knows it, a lab, a café helper, or a retake of the photo.
3. **The rules choose the next question.** After every answer, `check_label(merge(reading, draft))` runs again.
4. **Rules carry dates.** Each rule gets an `effective_from` date. So the 2027 and 2028 amendments are scheduled, not applied early.
5. **A person checks when in doubt.** If the reader's JSON fails, it retries once, and then a café helper takes over. Unclear items go to a helper.
6. **We judge the reader by its false-pass rate**, on held-out real labels, measured blind.
   - A bake-off on 2 Dec picks the reader: Sarvam Document AI Extract or Google Gemini's free tier. The winner is the one that wrongly passes fewer label items on 5 graded photos.
   - On 9 Dec, the chosen reader runs with a frozen prompt on 15 held-out labels. The result goes in `docs/eval-report.md`.

## Consequences

**Good**

- Every decision can be tested and explained. The rules are kept at 100% test coverage.
- Changing the AI provider changes only the reading, never a decision. That is what lets a bake-off choose the reader, and lets Lyzr plug in later.
- Reader mistakes become numbers we can count and publish (the false-pass rate), not hidden judgement calls.
- Amendments can be coded ahead of time, and switch on by date.

**Costs and risks**

- Someone must keep the rules in step with FSSAI. Each change means new code and new tests.
- The rules can only judge what the reader puts into the fixed fields. Anything else on the label is not checked.
- The rules depend on facts she gives, such as the product category. A wrong category can give a wrong answer.
- The rules are only as good as our reading of the regulations. That reading was checked against FSSAI's compendium on 17 Nov 2026.

## Sources

- **FSS (Labelling and Display) Regulations, 2020**, regulations 4, 5 and 8. Checked on 17 Nov 2026 against FSSAI's compendium of these regulations and the amendments since.
- **FSSAI's list of amendments** to these regulations: <https://fssai.gov.in/food-law/regulations/amendments/labelling-display>. The two that are not applied yet are Amendment No. 5 (24 Mar 2026), in force from July 2027, and Amendment No. 6 (6 Nov 2026), in force from July 2028.
- **The code:** the 15 items and their clauses are in `src/angatlo/rules/items.py`. The decisions are in `src/angatlo/rules/label_rules.py`. The 8 allergen groups of regulation 5(14) are in `src/angatlo/rules/allergens.py`.
- **The build plan** approved on 29 Nov 2026: "Rules decide, and the AI only reads."

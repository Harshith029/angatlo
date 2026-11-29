# Angatlo

A WhatsApp voice agent that takes a home food maker from the label she already prints to an online (ONDC) listing that passes. Built by team Progsolve for Tech4Bharat 2026, problem statement 6.3.

**Design rule:** the AI reads and explains, the rules engine decides, and the maker approves.

## What works today

- **Label rules:** 15 FSSAI label checks, each citing its regulation (`src/angatlo/rules/`).
- **Fixes:** each gap is sorted into what Angatlo can draft, what only she knows, what needs a lab, and what needs a café helper (`src/angatlo/fixes.py`).
- **Money and paperwork:** a cost sheet with a lowest safe price, her FSSAI registration type, and whether GST lets her sell beyond her state (`costing.py`, `registration.py`).
- **ONDC listing:** a RET10 catalogue builder whose output passes ONDC's own official validator, the log-validation-utility. See `src/angatlo/catalogue.py` and `tools/ondc_validator/`.
- **The agent's brain:** one pure function, `step(case, event, now)`, decides every next step of the conversation. Approvals are tied to the exact label, price and listing she saw (`src/angatlo/agent/`).

**Coming next:**
- connections to WhatsApp, Sarvam (voice) and the label reader;
- the label renderer;
- the café helper console.

The dates are in `docs/tasks.md`.

## Run the tests

```bash
python -m venv .venv
.venv\Scripts\activate          # on Linux or macOS: source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

If this folder is inside OneDrive, create the virtual environment somewhere outside it, because OneDrive syncing thousands of small files slows everything down.

The live ONDC test needs the validator running locally. Follow `tools/ondc_validator/README.md`, then run `pytest -m ondc_live`.

## Documents

| What | Where |
|---|---|
| Product requirements | `docs/PRD.md` |
| Architecture | `docs/architecture.md` |
| Key decisions | `docs/adr/` |
| Build schedule | `docs/tasks.md` |
| Accounts and keys the team sets up | `TEAM-SETUP.md` |

# ONDC's official log validator, run locally

Angatlo's claim is that its catalogue listings pass ONDC's own validator,
[ONDC-Official/log-validation-utility](https://github.com/ONDC-Official/log-validation-utility).
This folder records exactly which version we ran, how to run it, and what it said.

ONDC no longer hosts this validator: the commit we pin removed `log-validation.ondc.org` from its README.
So we run it on this machine, in Docker.

## The pinned version

| What | Value |
|---|---|
| Repository | `https://github.com/ONDC-Official/log-validation-utility` |
| Commit | `4d1336214435d1c3e125a0117832e21166c6843d` (master, 7 Nov 2025). It only edits the README; the last code change is `8bb70af` (22 Aug 2025). |
| Local copy | `%LOCALAPPDATA%\Angatlo\vendor\ondc-log-validation-utility`, outside OneDrive |
| Docker image | `angatlo/ondc-log-validation-utility:4d13362`, built with the repository's own `Dockerfile` (`node:18-alpine`, Node 18.20.8) |
| Port | `3006`, bound to `127.0.0.1` only |
| Endpoint | `POST http://127.0.0.1:3006/api/validate` |

The repository has no lock file (`package-lock.json` is in its `.gitignore`), so npm picks the versions when
the image is built. On 29 Nov 2026 it picked: ajv 8.20.0, ajv-formats 2.1.1, ajv-errors 3.0.0, lodash 4.18.1,
lmdb 2.9.4, express 4.22.3, libsodium-wrappers 0.7.16 and typescript 4.9.5. To see the versions in your image:
`docker exec angatlo-ondc-validator npm ls --depth=0`.

## Commands (PowerShell)

### Set up once

```powershell
New-Item -ItemType Directory -Force "$env:LOCALAPPDATA\Angatlo\vendor"
```

```powershell
git clone https://github.com/ONDC-Official/log-validation-utility.git "$env:LOCALAPPDATA\Angatlo\vendor\ondc-log-validation-utility"
```

```powershell
git -C "$env:LOCALAPPDATA\Angatlo\vendor\ondc-log-validation-utility" checkout --detach 4d1336214435d1c3e125a0117832e21166c6843d
```

```powershell
docker build -t angatlo/ondc-log-validation-utility:4d13362 "$env:LOCALAPPDATA\Angatlo\vendor\ondc-log-validation-utility"
```

The validator signs every reply and answers HTTP 500 if it has no signing key. Make a throwaway key once.
It stays outside the repository, and its signatures prove nothing about who ran the check.

```powershell
node -e "const c=require('crypto');const k=c.generateKeyPairSync('ed25519');const d=Buffer.from(k.privateKey.export({format:'jwk'}).d,'base64url');const x=Buffer.from(k.publicKey.export({format:'jwk'}).x,'base64url');console.log('SIGN_PRIVATE_KEY='+Buffer.concat([d,x]).toString('base64'));console.log('SIGN_PUBLIC_KEY='+x.toString('base64'))" | Out-File -Encoding ascii "$env:LOCALAPPDATA\Angatlo\ondc-validator.env"
```

### Start it

```powershell
docker run -d --name angatlo-ondc-validator -p 127.0.0.1:3006:3006 -e PORT=3006 --env-file "$env:LOCALAPPDATA\Angatlo\ondc-validator.env" angatlo/ondc-log-validation-utility:4d13362
```

```powershell
curl.exe -s http://127.0.0.1:3006/health
```

The health check answers `Service is running`. Later, use `docker stop angatlo-ondc-validator` and
`docker start angatlo-ondc-validator`.

### Check the fixtures

Run these from the `angatlo` folder, with the Python that has Angatlo's dev extras installed.

```powershell
python -m pytest -m ondc_live
```

To rebuild both fixtures from `tests/test_catalogue.py` and save fresh validator replies:

```powershell
$env:ANGATLO_REFREEZE_ONDC_FIXTURES = "1"; python -m pytest -m ondc_live; Remove-Item Env:ANGATLO_REFREEZE_ONDC_FIXTURES
```

Then run `python -m pytest` to check that the frozen proof still matches the code.
To use a validator somewhere else, set `ANGATLO_ONDC_VALIDATOR_URL`.

## What we send

```json
{
  "domain": "ONDC:RET10",
  "version": "1.2.0",
  "bap_id": "buyer.example.org",
  "bpp_id": "seller.example.org",
  "flow": "8",
  "payload": {
    "search_full_catalog_refresh": "<tests/fixtures/ondc/buyer_search.json>",
    "on_search_full_catalog_refresh": "<one *.on_search.json fixture>"
  }
}
```

A pass looks like `{"success": true, "response": {"message": "Logs were verified successfully", "report": {}, ...}}`.

**Why flow 8, not flow 1.** In `shared/validateLogs.ts` every flow is a fixed list of calls, and a call missing
from `payload` is itself an error (`Missing required data of : ...`). Flow 1 lists four calls, including the
incremental-refresh pair `search_inc_refresh` and `on_search_inc_refresh`. Flow 8 ("Search only") lists just
`search_full_catalog_refresh` and `on_search_full_catalog_refresh`. A catalogue is an `on_search`, and an
`on_search` must answer a buyer's `search` with the same `transaction_id` and `message_id`. So we post that
pair as flow 8. An `on_search` posted alone under flow 1 can never get a clean report.

## What the validator checks, and what Angatlo copies

`src/angatlo/catalogue.py` builds the `on_search` (`build_on_search`) and runs the same rules first
(`validate_on_search`), so the agent can ask the maker to fix a fact before anything is published.

- **Category.** `category_id` must be one of 29 grocery categories (`constants/category.ts`,
  `groceryCategoryMappingWithStatutory`). Any other value fails. 'Pickles and Chutney' demands the prepackaged
  food block; 'Masala & Seasoning' demands the packaged commodities block. Angatlo fills both blocks for every
  item, because Indian law needs both sets of facts on packaged food.
- **Required fields** (`utils/index.ts`, `checkForStatutory`). Food block: `nutritional_info`,
  `additives_info`, `brand_owner_FSSAI_license_no`, `other_FSSAI_license_no`, `importer_FSSAI_license_no`, as
  non-empty text. Packaged block: `manufacturer_or_packer_name`, `manufacturer_or_packer_address`,
  `common_or_generic_name_of_commodity`, `month_year_of_manufacture_packing_import`. On RET10 the validator
  also needs all five food fields whenever the food block is sent (`on_search.ts`), whatever the category.
  A home maker has no other licence and imports nothing, so those two fields say `NA`.
- **Barcode: the one rule where we follow ONDC's newer tool instead.**
  - This validator wants `1:` plus an 8- or 13-digit EAN on every grocery item, and most home makers have no
    barcode.
  - ONDC's own spec calls the item code optional. ONDC's current compliance tool, the Protocol Workbench,
    accepts `1:` (EAN) or `5:` ("others") in its RET10 release rules of 26 Nov 2026.
  - So Angatlo sends her EAN when the pack has a barcode, and otherwise a seller code made from the item id,
    such as `5:GONGURAPICKLE250G`.
  - The evidence and the decision are in [docs/research/ean-barcode-path.md](../../docs/research/ean-barcode-path.md).
  - The barcode fixtures use GS1 prefix `952`, which GS1 reserves for demonstrations and examples. They are
    never real products.
- **Other checks Angatlo copies:**
  - item: a short and a long description; a selling price of at least 1 rupee and not above the MRP; a pack
    size of 1 or more in an ONDC unit; a stock count of `99` or `0`; a per-order limit of 1 or more; time to
    ship and return window as ISO 8601 durations; consumer care as `name,email,phone`;
  - shop: a 6-digit PIN code; a phone of 10 or 11 digits; an email that passes the schema's `email` format;
    hours as `HHMM`, closing after opening; days from 1 (Monday) to 7 (Sunday);
  - context: `bap_id` and `bpp_id` are plain ids, not URLs; each URI contains its id; `message_id` differs
    from `transaction_id`.
- **Digits.** The validator is JavaScript, where `\d` means 0-9 only. A voice answer in Telugu or Hindi can come
  back in that script's digits, so Angatlo's patterns spell out `[0-9]` and must match the whole text. Such a
  number fails the in-house check, exactly as it would fail in the validator.
- **Stricter than the validator, on purpose:** the EAN check digit (it catches a misheard digit), a non-empty
  product name (the validator accepts an empty one), and six-decimal GPS (see quirk 5).
- **Checks only the builder needs to get right:** the context echoes the buyer's search; timestamps in UTC
  with milliseconds; one serviceability tag per item category; one timing tag; a variant-group category for
  each item; the shop's PIN code must match the city's STD code in the validator's own table
  (`constants/AreacodeMap.json`).

## Upstream quirks we found

1. **No schema checks on the first request.** `schema/Retail/RET/on_search.ts` puts the providers' `required`
   list inside `properties`. AJV rejects the schema the first time it compiles it (`schema is invalid: ...
   bpp~1providers/items/properties/required must be object,boolean`). The validator catches that error, so the
   first `on_search` after each start gets no schema checks. AJV keeps the schema anyway, so later requests
   are schema-checked, though the providers' `required` list itself is never applied. The live test therefore
   posts once and throws the reply away. Then it posts a broken copy that must fail with a schema error and
   rule errors, and only then posts the fixtures.
2. **An inverted check.** `on_search.ts` runs `if (!offers) offers.forEach(...)`. Every catalogue without
   offers logs a `TypeError`, and offers are never checked. This is harmless here, because we send no offers.
3. **Shared state.** The validator keeps each run's state in one LMDB store, so post one log at a time.
4. **Area-code table errors.** For example, PIN 520001 (Vijayawada) is listed with STD `03472`.
   Guntur's 522001 and 522002 map to `0863`, which is correct.
5. **The GPS check never fails.** `checkGpsPrecision` (`utils/index.ts`) returns `1` or an object, and both are
   truthy, so `if (!checkGpsPrecision(gps))` never reports anything. We confirmed this live: a GPS with four
   decimal places passed. Angatlo checks the six decimal places itself.

## Results, 29 Nov 2026

Validator container restarted, one throwaway post, then the control and the fixtures:

| Log posted | Category | Block the validator demands | Errors |
|---|---|---|---|
| Broken copy of the sambar powder (control) | Masala & Seasoning | packaged commodities | 4: one schema error (`available count must be either 99 or 0 only`), the EAN length, the RET10 food fields, and the selling price above the MRP |
| `sambar_powder.on_search.json` (EAN `1:9521234000013`) | Masala & Seasoning | packaged commodities | 0 |
| `mango_pickle.on_search.json` (EAN `1:9521234000020`) | Pickles and Chutney | prepackaged food | 0 |
| `gongura_pickle.on_search.json` (no barcode: `5:GONGURAPICKLE250G`) | Pickles and Chutney | prepackaged food | 1: "code should have 1:EAN as a value". This is the only objection, and ONDC's current Workbench rules accept the code. |

The raw replies are in `tests/fixtures/ondc/*.validator_response.json`. The validator echoes the payload it
checked, and `tests/test_catalogue.py` asserts that this echo equals the fixture files, and that the fixtures
equal what `build_on_search` makes today.

Later the same day:
- A code review tightened the in-house check (the items under "Other checks" and "Digits"). The builder's
  output did not change, as the fixture tests show, and the live test passed again.
- The barcode decision (path b) was adopted. The barcode fixtures moved from prefix `2` to GS1's
  demonstration prefix `952`, and the seller-code fixture was added. All three were posted again.
- The live tests check each fixture's expected verdict: the two barcode fixtures must pass, and the
  seller-code fixture must fail on its item code alone.
- Then we ran **ONDC's own hosted Protocol Workbench**, its current compliance tool (results below).

## ONDC's Protocol Workbench (hosted by ONDC), 29 Nov 2026

ONDC's README for the Workbench points to <https://workbench.ondc.tech>. We used its schema-validation page,
which needs no sign-in. Its Validate button calls `POST https://workbench.ondc.tech/backend-ui/flow/validate/on_search`
with the payload, and so did we. It reads the domain and version (`ONDC:RET10`, `1.2.0`) from the payload's context.

| Payload | Reply |
|---|---|
| `sambar_powder.on_search.json` (EAN) | ACK |
| `mango_pickle.on_search.json` (EAN) | ACK |
| `gongura_pickle.on_search.json` (no barcode, `5:GONGURAPICKLE250G`) | **ACK** |
| Control: the sambar powder with item code `3:9521234000013` (a GTIN) | NACK: "ITEMS_DESCRIPTOR_CODE … must follow every regex in ["^(1\|5):"]" |
| Control: the sambar powder without `context.domain` | refused: "context should have domain" |

The replies are in `tests/fixtures/ondc/workbench_results.json`. Each is tied to its fixture by a SHA-256 of
the payload's canonical JSON. `tests/test_catalogue.py` checks that these fingerprints match today's fixtures,
so a changed fixture must be checked again.

To check a fixture again (this sends the sample data to ONDC's hosted service):

```powershell
curl.exe -s -X POST https://workbench.ondc.tech/backend-ui/flow/validate/on_search -H "Content-Type: application/json" --data-binary "@tests/fixtures/ondc/gongura_pickle.on_search.json"
```

## Files

- `tests/fixtures/ondc/buyer_search.json`: the buyer app's search that both catalogues answer (sample data).
- `tests/fixtures/ondc/*.on_search.json`: the three catalogues (two with a barcode, one without), exactly as
  `build_on_search` makes them.
- `tests/fixtures/ondc/*.validator_response.json`: the validator's raw replies.
- `tests/fixtures/ondc/workbench_results.json`: ONDC's hosted Protocol Workbench replies, with a fingerprint for
  each fixture and the two controls.
- `tests/test_catalogue.py`: the unit and fixture tests, plus the opt-in live test (`-m ondc_live`).

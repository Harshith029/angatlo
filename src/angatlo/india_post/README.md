# India Post's PIN codes by state

`state_pincodes.csv` lists each state and PIN code pair in India Post's All India Pincode Directory. `areas.py` reads it: until a maker has GST registration, her ONDC listing reaches only her own state's PIN codes (CGST Act, section 24(i)).

## Where it comes from

| What | Value |
|---|---|
| Source | India Post (Department of Posts), "All India Pincode Directory till last month", on data.gov.in, resource `5c2f62fe-5afa-4119-a499-fec9d604d5bd` |
| Licence | Government Open Data Licence - India. Attribution: Department of Posts, Government of India. |
| Fetched | 2 Dec 2026, through data.gov.in's API: `python -m angatlo.cli.pincodes --api` |
| Its date | The API gives 2025-10-03T04:04:14Z as the resource's update date. Its web page said "Updated On 10/08/2026" on 2 Dec 2026, and that it is updated monthly. |
| Fingerprint of the fetch | SHA-256 `494cab6d26c354d47ed9011bf51b4af76b5b3f97676ed424e641e3b5f35949a2`, over the records as canonical JSON; the same on both of the day's fetches |
| This file | 19,538 pairs, 345,346 bytes, SHA-256 `4e202acca57de934b6416ec927cc0589125db4e7382da4e82ff2ebbba2408824` |

## What was kept

- 165,627 rows were read, one per post office.
- 19,538 state and PIN code pairs were kept: 19,486 PIN codes in 36 states and union territories.
- 715 rows were skipped because their state was "NA".
- Each state has one spelling: the one India Post uses most for it.

## What `areas.py` leaves out of every area

Leaving a code out only narrows an area, never widens it.

- **52 PIN codes listed under two states**, such as Puducherry and Tamil Nadu, or Gujarat and Dadra and Nagar Haveli.
- **7 likely mistakes**, each the only code with its first two digits in its state:

  | PIN code | Listed under | Why it looks wrong |
  |---|---|---|
  | 504346 | Andhra Pradesh | 50 is Telangana's prefix |
  | 334002 | Chhattisgarh | 33 is Rajasthan's |
  | 612906 | Kerala | 61 is Tamil Nadu's |
  | 384316 | Rajasthan | 38 is Gujarat's |
  | 799001 | Telangana | Agartala, in Tripura |
  | 900056 | Uttar Pradesh | an Army Post Office code |
  | 900099 | West Bengal | an Army Post Office code |

## Checked

- The largest area, Gujarat's, has 1,005 codes, about 6,400 characters as ONDC ranges.
- ONDC's official validator (commit 4d13362, in Docker) accepted every state's area on 2 Dec 2026 (`pytest -m ondc_live`).

## To refresh it

India Post updates the directory monthly.

1. Put a data.gov.in API key in `.env` as `DATA_GOV_IN_API_KEY` (data.gov.in > My Account > Generate API key).
2. From the `angatlo` folder, run `$env:PYTHONPATH = "src"; py -3.11 -m angatlo.cli.pincodes --api`.
3. Update the numbers on this page, and run `pytest -m ondc_live` with the validator running.

The command refuses a fetch far smaller than the whole directory, and never leaves a half-written file.

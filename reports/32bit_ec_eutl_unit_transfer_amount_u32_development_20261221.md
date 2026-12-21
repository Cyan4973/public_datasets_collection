# EUTL transaction-line unit amount uint32 development

## Outcome

Accepted `ec_eutl_unit_transfer_amount_u32`, the per-line AMOUNT of the European Union Transaction Log (EUTL) public transaction extract. It is the corpus's first carbon-market registry ledger: each value is the number of EU ETS or Kyoto units (1 unit = 1 tCO2e) moved by one line of one registry transaction. That covers issuance, allocation, transfer, surrender, deletion and the other transaction types. No local, registry or downstream family covers this source.

## Source and rights

- Discovery: Union Registry public API `https://union-registry-data.ec.europa.eu/api/data-download`, entry `Transactions`.
- Object: `https://climate.ec.europa.eu/document/download/6be60240-c5ec-4389-a78a-b5a16d6b9849_en?filename=transactions_eutl_2026.zip`
- Bytes: 41,525,361
- SHA-256: `b19060b8df7c7053b4e8486f98e8fe47f67d4fc11bbb878ce145c4c4d273dcb2`
- Members (all zip method 14, LZMA):
  - `README.txt`
  - `transactions_EUTL_PUBLIC_ESD_20261006.csv` (not used)
  - `transactions_EUTL_PUBLIC_NOTESD_20261006.csv`: 1,528,479,625 B, 67 columns, 2,210,346 lines for 1,368,126 transactions
- Extract date: 2026-10-06. The public log runs three years behind, so transaction dates end in 2023.
- License: CC BY 4.0, under the European Commission reuse policy (Commission Decision 2011/833/EU). The Commission legal notice (`commission.europa.eu/legal-notice_en`) licenses EU-owned website content under CC BY 4.0. The footer "Legal notice" link of climate.ec.europa.eu, the site that hosts the zip, points to that same page. The extract carries no separate copyright notice.
- Personal data: the source CSV publishes account-holder names, account identifiers and addresses, as the Registry Regulation requires. The recipe emits only AMOUNT. TRANSACTION_DATE (year only) partitions the samples, and the unit-type columns drive the exclusion rule. No name, account or address field is stored, printed or logged.

## Shape and conversion

- Natural record: one EUTL transaction line. The only bulk object is one table, partitioned by TRANSACTION_DATE year into one sample per year, kept in published row order. Accepted single-table registry recipes use the same layout (HMLR PPD, Census CBP, FDIC SOD).
- Conversion: stdlib `zipfile` (LZMA), then `io.TextIOWrapper(utf-8)`, then `csv.reader`. Columns are found by header name. AMOUNT must match `[0-9]+` and fit uint32, and is stored unchanged as little-endian uint32. Nothing is scaled, clipped, sorted, differenced or deduplicated.
- Exclusion: lines of sovereign Kyoto units are skipped by unit category, never by value:
  - `AAU - Assigned Amount Unit` with `No supplementary unit type`: 8,751 lines
  - `RMU - Removal Unit`: 199 lines

  These hold the only uint32 overflows (3 lines, up to 15,813,089,338). They are also a distinct regime: national retirement, carry-over and cancellation, with medians of 90,420 and 1,677,460. Both counts are pinned in build and verify.
- Kept: phase-2 EU allowances labelled AAU with the "converted from an AAU" supplementary type, 1,046,480 lines with maximum 2,257,795,030.
- Kept unit types and their medians:

| unit type | lines | median |
|---|---|---|
| allowances, all phases (incl. EUAA, CHU/CHUA) | 1,818,465 | 8,000-14,043 |
| CER | 328,288 | 6,000 |
| ERU | 54,401 | 11,253 |
| tCER | 242 | |

  All kept lines share the same round-lot, heavy-tailed shape.
- Missing values: an empty AMOUNT is dropped and counted (none occur); zero is kept (none occur). A malformed field, an out-of-range year, a wrong row or column count, or a drift in the exclusion counts is fatal.

## Accepted output

- Source lines validated: 2,210,346 (all status Completed)
- Lines excluded (sovereign AAU/RMU): 8,950
- Primary samples: 19 (years 2005-2023)
- Primary values: 2,201,396
- Primary bytes: 8,805,584
- Minimum sample: 14,163 values (2005)
- Median sample: 70,053 values (2022)
- Maximum sample: 545,373 values (2009)
- Values above 65,535: 14.2%. Overall maximum: 2,257,795,030.
- Distinct values: 175,708. Most frequent: 10,000 at 3.4%.
- Aggregate decoded SHA-256 (year order): `42df7fbcced728036ef733a702e72e538bc00d682094abc8ecc84480cb3195bb`
- Strict v2: OK. Nearest neighbour is `sec_cns_fails_to_deliver_balance_shares_u32`, with:
  - fdist 0.1614 (threshold 0.15)
  - d_bf 0.025
  - c_top3 0.043
  - gap -2.77 vs -0.22

  Next neighbours are USGS pesticide u32 (0.306) and Wikimedia TTFB u32 (0.321).

## Judge checks

- `gate.py staging/ec_eutl_unit_transfer_amount_u32`: PASS, no warnings.
- `bash verify.sh` run by the judge: exit 0 in 23 s. It re-derived all 19 samples byte-exact without zipfile (own EOCD parse, raw LZMA1, own CRC32) and confirmed excluded counts [8751, 199] and the manifest totals.
- `sha256sum` of the local zip matches the pin. build.sh reads only local files.
- Byte inspection with `struct`: index min/max and sizes match all 19 samples. The per-year quantiles (q10, q50, q90, q99, max), round-lot share of 20-42% and log10 histograms are those of a genuine transaction ledger. Repeat-previous rate is 0.6-6.8%. The u32 width is honest (top byte used up to 2.26e9). The first 2015 values match the scout's independent range-GET probe.
- An independent full scan of the source CSV (judge script, about 19 s) confirmed the 67-column header with AMOUNT last, the per-unit-type distributions, and the transaction types of the excluded lines (5-1, 10-61, 3-0, 10-0, 5-0, 7-39, 4-0). The exclusion follows a real regime boundary, not width convenience.
- Rights: fetched the Commission legal notice. Confirmed that climate.ec.europa.eu/index_en (HTTP 200) has a footer "Legal notice" link to it, and that the Union Registry API lists the pinned zip URL. No credentials appear in any script. Holder, address and company patterns in all logs and build_report.json: 0 matches.
- Novelty: `novelty.py --url` (both hosts) and `--terms` (EUTL, union registry, emissions trading, allowance, EUA) found no relevant match. `--type/--instrument/--archive` returned 0 members, and the vocabulary has no carbon-registry ledger. Labelled `new_source`, not `new_modality`, because heavy-tailed transaction-quantity ledgers exist (SEC FTD, HMLR PPD, FERC EQR).
- Follow-ups (not blocking):
  1. download.sh refuses to run once the API advertises a newer extract, even if the pinned document URL still serves the pinned bytes. Consider falling back to the pinned URL when its size and sha256 match.
  2. The README says climate.ec.europa.eu pages come back empty to curl. In fact `index_en` returns HTML with the legal-notice footer, which makes the rights evidence stronger than the README states.

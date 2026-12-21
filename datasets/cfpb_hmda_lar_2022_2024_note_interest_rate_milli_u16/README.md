# cfpb_hmda_lar_2022_2024_note_interest_rate_milli_u16

Per-loan mortgage **note interest rate** (`interest_rate`) from the FFIEC/CFPB
**HMDA Snapshot National Loan-Level Dataset**, the privacy-modified public
Loan/Application Register (LAR), for activity years **2022 and 2024**. Each rate
is parsed exactly from its decimal text into integer milli-percent
(6.875% -> 6875, 6.99% -> 6990, 6.5 / 6.50 / 6.500 -> 6500) and stored as
little-endian uint16. There is one primary series. Each sample holds every kept
rate of one (year, state), in source row order. The scope is 2 years × (50 states
+ DC + PR) = 104 samples.

## Source

- Pages: https://ffiec.cfpb.gov/data-publication/snapshot-national-loan-level-dataset/2022
  and .../2024
- Files (HEAD and central-directory probe of 2026-12-21; both have Last-Modified 2025-11-21):

  | year | url | zip bytes | member | uncompressed | CRC-32 |
  |---|---|---|---|---|---|
  | 2022 | https://files.ffiec.cfpb.gov/static-data/snapshot/2022/2022_public_lar_csv.zip | 877,742,261 | `2022_public_lar_csv.csv` | 6,058,473,013 | 1375731785 |
  | 2024 | https://files.ffiec.cfpb.gov/static-data/snapshot/2024/2024_public_lar_csv.zip | 664,242,987 | `2024_public_lar_csv.csv` | 4,625,405,352 | 2535746951 |

  Each zip has a single Deflate member with a zip64 extra field and the
  data-descriptor flag. The local-header sizes are 0xFFFFFFFF or 0 and are never
  trusted. Both files have the same 99-column header, with header SHA-256
  `dbef6042…6063`, identical to the 2023 file.
- Field definition: https://ffiec.cfpb.gov/documentation/publications/loan-level-datasets/lar-data-fields
  (`interest_rate`: the interest rate for the covered loan or application,
  Reg C 12 CFR 1003.4(a)(21)). The definition is the same in both years.
- **The 2023 file is deliberately not used.** The accepted
  `cfpb_hmda2023_lar_closing_costs_f64` already downloads it, for four dollar
  closing-cost columns. This recipe uses different files and a different quantity:
  a rate in percent, not a dollar amount.

## Rights

HMDA loan-level data is published by CFPB on behalf of the FFIEC because the
Home Mortgage Disclosure Act (12 U.S.C. 2801 et seq.) and Regulation C
(12 CFR 1003.5(c)) require public disclosure. CFPB's legal notice
(https://www.consumerfinance.gov/privacy/website-privacy-policy/) states:
"Information created by the CFPB is in the public domain ... you may reproduce,
publish, or otherwise use it without the Bureau's permission. Please consider
appropriate citation to the Bureau as the source."

Caveat: there is no per-file license document. The grant rests on the site
notice plus the statutory public-release status, the same basis as the accepted
2023 HMDA recipe.

Privacy: these files are the public LAR, with Reg C public-disclosure modifications
already applied. The recipe reads only `interest_rate`, `state_code`,
`activity_year` and `action_taken`, and `action_taken` is only counted.
Only the rate is emitted.

## Conversion

1. `download.sh` fetches both zips with resumable curl
   (`-C -`, `--speed-limit 1024 --speed-time 120`, no `--max-time` on the bulk
   transfer) and checks each exact size and pinned zip SHA-256
   (2022 `df7ad5b5…59d4`, 2024 `9383890f…22c1`, pinned from the first full
   download on 2026-12-21; overridable via `EXPECTED_SHA256_<year>`). It then runs
   `hmda_rate.py validate`, which checks for one member with the pinned name,
   size and CRC-32 (streaming the whole member) and checks the header SHA-256.
2. `build.sh` streams each CSV through `zipfile` → `csv.reader` without
   extracting it. Column indexes come from each file's header by name. For every
   row it does the following:
   - Checks that `activity_year` equals the file year.
   - Treats `''`, `NA` and `Exempt` as missing and counts them.
   - Requires the token to match `^[0-9]+(\.[0-9]+)?$`. Negative and malformed
     tokens are counted, and more than 0.1% is fatal.
   - Converts the token to `int(whole)*1000 + int(frac.ljust(3,'0'))`. A token
     with more than 3 fraction digits is kept only if the extra digits are all
     zero. Otherwise it is dropped as **sub-milli** and counted, never rounded.
     The probe found about 0.06% such tokens, e.g. `7.9113` or `8.27625`.
   - Drops and counts values above 65535 (65.535%). More than 0.01% is fatal.
   - Drops and counts rows whose `state_code` is `NA` or blank. No pseudo-state
     sample is created.
   - Drops rows with GU, VI, AS or MP state codes and counts them per code.
   - Fails if any of the 104 (year, state) samples has fewer than 1,000 values.
   - Writes `samples/<id>/hmda_note_interest_rate_milli_u16/<year>_<STATE>.u16le.bin`.
     Index rows also carry `activity_year`, `state_code`, `min`, `max`,
     `zero_fraction`, `distinct_values` and `sha256`. All counts go to
     `filtered/<id>/ingest_stats.json`.
3. `verify.sh` is independent of `zipfile` and of build's arithmetic:
   - It parses the local header itself, inflates with `zlib.decompressobj(-15)`
     and checks the pinned CRC-32 and size itself.
   - It splits lines on bytes, using `csv` only for quoted lines, and parses
     values with `decimal.Decimal`.
   - It cross-checks every drop count against `ingest_stats.json` and compares
     every sample byte for byte.
   - It rejects constant samples, samples with fewer than 50 distinct values,
     samples with more than 50% zeros, and samples where one value fills more
     than 80%.
   - It checks the manifest totals.

## Homogeneity and scope notes

- One quantity, one unit (0.001 percentage point), one lattice and one Reg C
  field definition. The source text lattice is mostly eighths and quarters of a
  point plus .99/.49 pricing endings, and it is preserved exactly.
- **Rate-level shift between years:** 2022 was the year rates rose (probe modes
  6.125, 6.25, 5.75, and many sub-5% early-year loans). 2024 sits higher (probe
  modes 6.99, 6.125, 6.625, 6.5, 6.375, 6.875). Unit, scale and generation process
  are the same, so the two years stay in one series. The year is recorded
  per sample in the index.
- All action types that report a rate are kept:
  - originated (1)
  - approved but not accepted (2)
  - purchased (6): these can be seasoned loans with older, lower rates
  - approved preapproval (8)

  The column is also a natural mix of products: first liens, subordinate liens
  and HELOC-like open-end lines with higher rates, and genuine 0% assistance
  liens (about 1.6%), which are kept.
- Within a state, rows follow the national file order, which is grouped by
  reporting institution (LEI). They are not re-sorted.
- The source text formatting differs between the years. 2022 never writes
  bare integers (it writes `7.0`) and has at most 3 fraction digits. 2024 has
  bare integers and padded tokens with 4 to 8 fraction digits, such as `6.50000`.
  Exact conversion makes the integers the same either way: padded zeros are
  kept, and only tokens with nonzero sub-milli digits are dropped.

## Realized scope (build of 2026-12-21)

| year | LAR rows | kept rates | NA | Exempt | state NA/blank | GU/VI | sub-milli dropped | > 65.535% dropped |
|---|---|---|---|---|---|---|---|---|
| 2022 | 16,080,210 | 10,111,225 | 5,572,122 | 303,820 | 90,455 | 113 / 18 | 2,441 | 16 |
| 2024 | 12,229,298 | 7,584,342 | 4,227,794 | 285,158 | 128,386 | 114 / 36 | 3,468 | 0 |

- Kept by action_taken: 2022 is 8,152,785 originated, 389,506 approved but not
  accepted, 1,543,216 purchased and 25,718 preapproval. 2024 is 5,948,989,
  336,816, 1,267,293 and 31,244.
- No malformed, negative or blank-rate tokens were found. No quoted CSV lines
  were found. 2024 has 207,554 tokens with trailing zeros beyond 3 fraction
  digits, all kept exactly.
- 104 samples (52 per year), 17,695,567 uint16 values and 35,391,134 bytes.
  Values per sample range from 10,459 (2024 DC) to 977,974 (2022 CA), with a
  median of about 112k. Zero fraction per sample: median 0.44%, max 4.2%.
  Distinct values per sample: 471 to about 6,000.
- The extraction ratio is about 2.3% of the 1.54 GB download. The rate is one
  column of a 99-column per-loan table, and no leaner public source of
  per-loan note rates exists.

## Byte-level breadth (zlsim Strict v2, 2026-12-21)

The verdict is `OK`, with no redundant series, no sibling clones and no fill
warnings. The best depth-3 OpenZL ratio is 2.418 (top op
`zl.tokenize_numeric_sorted`) and the production gap is -0.19%. The nearest
family is `tr_train:air_wspm`, with fdist 0.170, d_bf 0.254 and c_top3 0.254,
so it is not a clone. Next come `sao_MAG` and `air_no2`/`air_o3`. The screener
had named `ons_cpi_local_price_quotes_consumables_pence_u16`,
`wa_fuelwatch_station_daily_ulp_price_u16` and OMIE intraday as likely clones,
but none of them is among the 10 nearest families.

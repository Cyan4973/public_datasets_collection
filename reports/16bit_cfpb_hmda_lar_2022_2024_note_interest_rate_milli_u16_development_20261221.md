# HMDA 2022 + 2024 note interest rate uint16 development

## Outcome

Accepted `cfpb_hmda_lar_2022_2024_note_interest_rate_milli_u16`. The recipe takes the per-loan mortgage note interest rate from the FFIEC/CFPB HMDA Snapshot National Loan-Level public LAR for activity years 2022 and 2024. Each rate is stored as an exact integer milli-percent in little-endian uint16.

This family is distinct from the accepted `cfpb_hmda2023_lar_closing_costs_f64`:
- That recipe stores four float64 dollar closing-cost columns from the 2023 file.
- This recipe stores a percent rate, a different quantity, at 16 bits, from the 2022 and 2024 files only. The 2023 file is deliberately not fetched, so no accepted file is re-sliced.

No interest-rate or mortgage family exists at 16 bits, locally or downstream.

## Source and rights

| year | file | zip bytes | zip SHA-256 | member | uncompressed bytes | CRC-32 |
|---|---|---|---|---|---|---|
| 2022 | https://files.ffiec.cfpb.gov/static-data/snapshot/2022/2022_public_lar_csv.zip | 877,742,261 | `df7ad5b5…59d4` | `2022_public_lar_csv.csv` | 6,058,473,013 | 1375731785 |
| 2024 | https://files.ffiec.cfpb.gov/static-data/snapshot/2024/2024_public_lar_csv.zip | 664,242,987 | `9383890f…22c1` | `2024_public_lar_csv.csv` | 4,625,405,352 | 2535746951 |

- Both files have the same pinned 99-column header (SHA-256 `dbef6042…6063`).
- Both objects have Last-Modified 2025-11-21.
- Rights: public domain. The CFPB legal notice states: "Information created by the CFPB is in the public domain ... you may reproduce, publish, or otherwise use it without the Bureau's permission."
- The public LAR is the statutory public disclosure required by HMDA and Regulation C (12 CFR 1003.5(c)). CFPB compiles and publishes it for the FFIEC.
- There is no per-file license document. This is the same basis as the accepted 2023 HMDA recipe.
- Privacy: the files are the privacy-modified public LAR, and only the rate is emitted.

## Shape and conversion

- The `interest_rate`, `state_code` and `activity_year` columns are found by name. They are columns 23, 3 and 0 in both years.
- Each token must match `^[0-9]+(\.[0-9]+)?$` and is converted exactly to `rate × 1000`.
- Tokens with more than 3 fraction digits are kept only when the extra digits are all zero: 207,554 tokens in 2024, none in 2022. Otherwise they are dropped as sub-milli, never rounded.
- Each sample holds one (year, state) in national-file row order. The national file is grouped by lender.
- Scope: 2 years × (50 states + DC + PR) = 104 samples.

| year | LAR rows | kept | NA | Exempt | state NA/blank | GU/VI | sub-milli dropped | >65.535% dropped |
|---|---|---|---|---|---|---|---|---|
| 2022 | 16,080,210 | 10,111,225 | 5,572,122 | 303,820 | 90,455 | 113 / 18 | 2,441 | 16 |
| 2024 | 12,229,298 | 7,584,342 | 4,227,794 | 285,158 | 128,386 | 114 / 36 | 3,468 | 0 |

Kept values by action_taken:

| year | originated (1) | approved, not accepted (2) | purchased (6) | preapproval (8) |
|---|---|---|---|---|
| 2022 | 8,152,785 | 389,506 | 1,543,216 | 25,718 |
| 2024 | 5,948,989 | 336,816 | 1,267,293 | 31,244 |

## Accepted output

- Primary series: `hmda_note_interest_rate_milli_u16`, uint16 little-endian, unit 0.001 percentage point
- Primary samples: 104 (52 per year)
- Primary values: 17,695,567
- Primary bytes: 35,391,134
- Values per sample: minimum 10,459 (2024 DC), median 114,391, maximum 977,974 (2022 CA)
- Distinct values per sample: 137 (2022 PR) to 6,053. The README says 471; the true minimum is 137.
- Zero share: 0.79% overall (2022 0.57%, 2024 1.08%); per sample, median 0.44%, maximum 4.17%. The README says "about 1.6%", which came from a probe; the measured value is 0.79%.
- Sub-milli dropped tokens: 5,909, or 0.033% of numeric tokens. The manifest says "~0.06%".
- Strict v2: OK. Best depth-3 ratio 2.418 (`zl.tokenize_numeric_sorted`), gap -0.19%. Nearest family `tr_train:air_wspm`: fdist 0.170, d_bf 0.254, c_top3 0.254.

## Judge checks

- `gate.py staging/<id>` passed with no warnings: values 17,695,567, bytes 35,391,134, 104 samples, median 112,328.5.
- `bash verify.sh` passed on my run (exit 0):
  - its own local-header parse and raw-zlib inflate reproduced both pinned member sizes and CRCs
  - row counts and every drop count matched `ingest_stats.json`
  - all 104 samples matched byte for byte
- Independent check (/tmp script: zipfile + csv + Decimal, first 300,000 rows per year): every state's re-derived prefix matched the stored sample, 51/51 in 2022 and 52/52 in 2024. Column 24 is `rate_spread` and is correctly not used.
- Bytes (struct):
  - 2022 CA median 4.375%, 2024 CA median 6.875%
  - 72-99% of values per sample on the eighth-point lattice, plus .99/.49 endings
  - 0.3-2.3% of values below 256, so the high byte is used and the width is honest
  - top value at 3.4% globally; no fill
  - 104 unique sample hashes and 104 unique 1,000-value prefixes
  - 27 values above 20% (maximum 60.000%), kept as reported
- Novelty: `novelty.py` crashes on an unrelated malformed URL in another recipe ("Invalid IPv6 URL"). I ran a copy from /tmp with a try/except around `urlparse`.
  - The URL matches only the 64-bit 2023 HMDA recipe.
  - type, instrument and archive returned 0 matches.
  - The vocabulary and the downstream 16-bit list have no rate or mortgage family.
- Rights: I re-read the CFPB public-domain notice myself. The FFIEC data page renders in JavaScript and shows no other terms.
- No credentials in any script. `build.sh` uses only `.data/downloads`.

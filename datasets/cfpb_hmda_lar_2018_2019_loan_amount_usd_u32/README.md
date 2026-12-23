# cfpb_hmda_lar_2018_2019_loan_amount_usd_u32

Per-record mortgage **loan amount** (`loan_amount`) from the FFIEC/CFPB
**HMDA Snapshot National Loan-Level Dataset**, the privacy-modified public
Loan/Application Register (LAR), for activity years **2018 and 2019**. The
public file discloses each amount in whole US dollars as the **midpoint of
its $10,000 interval**, so every value is exactly `10000*k + 5000`
(5,000 / 15,000 / ... / 205,000 / ... tens of millions). The integer is
stored unchanged as little-endian uint32. There is one primary series. Each
sample holds every kept amount of one (year, state), in published row order.
The scope is 2 years × (50 states + DC + PR) = 104 samples.

## Source

- Pages: https://ffiec.cfpb.gov/data-publication/snapshot-national-loan-level-dataset/2018
  and .../2019
- Files (HEAD, central-directory tail and first-MiB probes of 2026-12-23; both
  have Last-Modified 2025-11-21):

  | year | url | zip bytes | member | uncompressed | CRC-32 | DD flag |
  |---|---|---|---|---|---|---|
  | 2018 | https://files.ffiec.cfpb.gov/static-data/snapshot/2018/2018_public_lar_csv.zip | 823,719,647 | `2018_public_lar_csv.csv` | 5,856,369,323 | 2944868335 | 0x8 |
  | 2019 | https://files.ffiec.cfpb.gov/static-data/snapshot/2019/2019_public_lar_csv.zip | 980,129,414 | `2019_public_lar_csv.csv` | 6,816,270,981 | 1813827924 | 0x0 |

  Each zip has a single Deflate member with a zip64 extra field. The
  local-header sizes are 0xFFFFFFFF and are never trusted. Both files have
  99 columns. The 2019 header SHA-256 `dbef6042…6063` is identical to
  2022-2024. The 2018 header `a2d1719d…7a5a` differs only in naming column 23
  `loan_to_value_ratio` instead of `combined_loan_to_value_ratio`. Both are
  pinned per year, and columns are located by name (`loan_amount` is
  index 21, `state_code` index 3 in both).
- Zip SHA-256 (pinned from the first full download, 2026-12-23):
  2018 `a165341cc53205f4069ae50994b5adff4c679ffc9389a94d483154c70c8f67ce`,
  2019 `f1120b4a331e80e85a904a5c548309e3d3b9a5ce6882257ed7437b30bb4faad9`.
- Field definition: https://ffiec.cfpb.gov/documentation/publications/loan-level-datasets/lar-data-fields
  (`loan_amount`: the amount of the covered loan, or the amount applied for,
  Reg C 12 CFR 1003.4(a)(7)). Public disclosure modification: reported as
  the midpoint of the $10,000 interval in which the amount falls. The 2017
  and earlier LARs use a different unit (thousands of dollars, not
  midpoint-rounded) and are deliberately excluded.
- **Other HMDA files are not used.** 2023 feeds the accepted
  `cfpb_hmda2023_lar_closing_costs_f64`, and 2022/2024 feed
  `cfpb_hmda_lar_2022_2024_note_interest_rate_milli_u16`. This recipe uses
  different files (2018 and 2019, used by no other recipe) and a different
  quantity: the loan principal in dollars. No other LAR column is emitted.

## Rights

HMDA loan-level data is published by CFPB on behalf of the FFIEC because the
Home Mortgage Disclosure Act (12 U.S.C. 2801 et seq.) and Regulation C
(12 CFR 1003.5(c)) require public disclosure. CFPB's legal notice
(https://www.consumerfinance.gov/privacy/website-privacy-policy/) states:
"Information created by the CFPB is in the public domain and you may
reproduce, publish, or otherwise use it without the Bureau's permission.
Please consider appropriate citation to the Bureau as the source."

Caveat: there is no per-file license document. The grant rests on the site
notice plus the statutory public-release status, the same basis as the two
accepted HMDA recipes.

Privacy: these files are the public LAR, with the Reg C public-disclosure
modifications already applied by CFPB (including the $10k-midpoint rounding
of the amount). The recipe reads only `loan_amount`, `state_code`,
`activity_year` and `action_taken`. `action_taken` is only counted, and only
the amount is emitted.

## Conversion

1. `download.sh` fetches both zips with resumable curl. It uses curl's
   default UA, because the WAF rejects browser UAs. Flags are `-C -` and
   `--speed-limit 1024 --speed-time 120`, with no `--max-time` on the bulk
   transfer. It checks each exact size and the pinned zip SHA-256, then runs
   `hmda_loan_amount.py validate`. That checks for one member with the
   pinned name, size and CRC-32 (streaming the whole member) and checks the
   per-year header SHA-256.
2. `build.sh` streams each CSV through `zipfile` → `csv.reader` without
   extracting it. Column indexes come from each file's header by name. For
   every row it does the following:
   - Checks that `activity_year` equals the file year.
   - **Missing policy:** `''`, `NA` and `Exempt` loan_amount tokens are
     skipped and tallied per token, and the tally is logged. None are
     expected: Reg C partial exemptions (2018 EGRRCPA) do not cover loan
     amount, and the probes found none.
   - **Pinned corrupt rows:** a full scan of both files found exactly four
     corrupt loan_amount tokens, all on withdrawn (action_taken 4) or
     incomplete (5) applications. 2018 data row 3,925,528 (MA) has
     `2147483647`, which is INT32_MAX. 2019 rows 3,252,066 (CO), 5,854,170
     (MA) and 6,513,806 (LA) have `-1396245000`, `-1292105000` and
     `-894895000`. These look like 32-bit signed overflow somewhere in the
     filing or publishing pipeline. The true amount cannot be recovered,
     because v + 2^32 is off the lattice. The four rows are excluded and
     tallied, keyed by (year, 1-based data-row number, exact token)
     (`CORRUPT_ROWS` in the script). Build and verify abort if a pinned row
     does not carry its pinned token, or if the excluded count per year
     differs from the pinned count.
   - **Abort policy:** every other token must match `^[0-9]+$` and satisfy
     `value % 10000 == 5000` and `0 < value < 2^32`. Any violation aborts
     the build with the row number. Nothing is clamped, rounded or silently
     dropped.
   - Excludes rows whose `state_code` is `NA` or blank and logs their count.
     No pseudo-state sample is created. Rows with other two-letter codes
     (realized: GU, VI, AS, MH) are excluded and counted per code.
   - Fails if any of the 104 (year, state) samples has fewer than 1,000
     values.
   - Writes `samples/<id>/hmda_loan_amount_usd_u32/<year>_<STATE>.u32le.bin`
     and logs min, **max**, distinct count and mode fraction per sample.
     Index rows also carry `activity_year`, `state_code`, `min`, `max`,
     `distinct_values` and `sha256`. All counts, including per-action_taken
     counts and the per-year and global max, go to
     `filtered/<id>/ingest_stats.json`.
3. `verify.sh` is independent of `zipfile` and of build's arithmetic. It
   applies the same missing and abort policy:
   - It parses the local header itself, inflates with
     `zlib.decompressobj(-15)` and checks the pinned CRC-32 and size itself.
   - It splits lines on bytes, using `csv` only for quoted lines. 2019 has
     many lines with `""` empty fields.
   - It re-checks the lattice with `divmod` and the width with
     `int.bit_length()`, then packs the values with `struct`.
   - It cross-checks row, missing, excluded and kept counts against
     `ingest_stats.json` and compares every sample byte for byte.
   - It rejects constant samples, samples with fewer than 20 distinct
     values, and samples where one value fills more than 80%.
   - It checks the manifest totals.

The parser was self-tested on synthetic zip64 archives that use the real
2018 and 2019 headers, with quoted lines, NA tokens, NA and GU states, and
edge values 5,000 and 4,294,965,000. Build output matched the ground truth,
verify passed, and off-lattice or ≥ 2^32 tokens aborted as intended.

## Homogeneity and scope notes

- One quantity (loan principal), one unit (US dollars), one disclosure
  lattice (the $10,000 midpoint, fixed by the 2018+ public-LAR rule) and one
  generation process (institution LAR submissions in the FFIEC snapshot)
  across both years and all states.
- **All action types are included:** originated, approved not accepted,
  denied, withdrawn, incomplete, purchased, and preapproval denied or
  approved. The field definition and the lattice are identical for every
  action type, so no regime is bundled. Per-action counts are logged.
- The column is a natural mix of products: first liens, subordinate liens,
  HELOC-like open-end lines, reverse mortgages, and some commercial and
  multifamily loans in the multi-million tail. They all share the same
  field, unit and lattice.
- Within a state, rows follow the national file order, which is grouped by
  reporting institution (LEI). They are not re-sorted.
- Width: amounts reach tens of millions of dollars (the 2019 probe max was
  $46,865,000, above 2^24), so uint32 is the native width. Overflow is
  fatal, not clamped.

## Realized scope (build of 2026-12-23)

| year | LAR rows | state NA/blank excluded | territories excluded | corrupt excluded | missing tokens | kept values | max |
|---|---|---|---|---|---|---|---|
| 2018 | 15,119,651 | 200,081 | 276 (GU 228, VI 45, AS 2, MH 1) | 1 | 0 | 14,919,293 | $1,450,005,000 |
| 2019 | 17,545,457 | 187,998 | 6 (VI 4, AS 2) | 3 | 0 | 17,357,450 | $1,350,005,000 |

- 104 samples (2 years × 52 jurisdictions), 32,276,743 uint32 values,
  129,106,972 bytes. Values per sample range from 23,822 (2018 VT) through
  a median of about 213k to 2,129,611 (2019 CA).
- No `''`, `NA` or `Exempt` loan_amount tokens occur in either year.
- Kept rows by action_taken: 2018: 1 = 7,713,210, 2 = 335,879,
  3 = 2,534,570, 4 = 1,759,761, 5 = 541,033, 6 = 2,002,356, 7 = 14,501,
  8 = 17,983. 2019: 1 = 9,315,140, 2 = 398,002, 3 = 2,516,816,
  4 = 2,129,376, 5 = 706,909, 6 = 2,264,705, 7 = 11,467, 8 = 15,035.
- Each sample has 142 to about 1,570 distinct lattice values. The mode is
  usually $105,000 or $205,000, at 2-10% of the sample (PR has the highest
  mode share, 9.6% at $85,000). Per-sample maxima run from $7.2M (2018 PR)
  to $890M (2019 CA), with the national maximum at $1.45B (2018). The
  multi-hundred-million tail comes from multifamily or commercial loans
  reported under HMDA. These values are on the lattice and below 2^32, so
  they are kept as published.
- The download is 1,803,849,061 bytes, so about 7% is kept. The amount is
  one column of a 99-column per-record table, and no leaner public source
  of per-record HMDA amounts exists.

## Byte-level breadth

The Strict v2 neighbours to watch are
`hmlr_ppd_residential_sale_price_gbp_u32` and
`sba_foia_7a_loan_gross_approval_usd_u32`, both heavy-tailed u32 money
amounts. The exact `mod 10000 == 5000` lattice is the expected
differentiator: every value is 10000*k + 5000, so the low decimal digits
are fixed, but the binary low bits are not constant. The deterministic
gate passed with no warnings.

`tools/autocollect/strict_v2.py gate` (2026-12-23) returned verdict OK:
no redundant series, no fill or interleave warnings. Best depth-3
bruteforce ratio is 5.70 (top op `zl.range_pack`), production geomean
5.44, gap -3.3%. The nearest neighbour is
`earthscope_pb_borehole_strain_counts_i32` (fdist 0.366, d_bf 0.44),
followed by `encode_lrrnaseq_sequel2_bam_cigar_op_word_u32` (0.394) and
`fcc_prs_spectrum_auction_bid_price_usd_u32` (0.411, d_bf 0.71). Neither
HMLR sale prices nor SBA 7(a) approvals appear among the ten nearest
families.

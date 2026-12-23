# HMDA 2018–2019 public LAR loan amount uint32 development

## Outcome

Accepted `cfpb_hmda_lar_2018_2019_loan_amount_usd_u32`: the `loan_amount` column of the FFIEC/CFPB HMDA snapshot national public Loan/Application Register for activity years 2018 and 2019. Each amount is stored as published, in whole US dollars, as a native little-endian uint32.

This family is separate from the two accepted HMDA recipes, which use other files and other quantities:

- `cfpb_hmda2023_lar_closing_costs_f64` uses the 2023 file (closing costs, float64).
- `cfpb_hmda_lar_2022_2024_note_interest_rate_milli_u16` uses the 2022 and 2024 files (interest rate, uint16).

The 2018 and 2019 snapshot files are used by no other recipe. The accepted `sba_foia_7a_loan_gross_approval_usd_u32` already collects per-loan USD principal amounts at u32, so this is new content in a known modality, not a new modality or a new quantity. What sets it apart is the exact $10,000-midpoint disclosure lattice: every value is 10000k + 5000. Strict v2 confirms it is not a byte-level clone of SBA, HMLR or anything else.

## Source and rights

- Source: FFIEC HMDA Platform, Snapshot National Loan-Level Dataset (https://ffiec.cfpb.gov/data-publication/snapshot-national-loan-level-dataset/2019 and .../2018).
- 2018: `https://files.ffiec.cfpb.gov/static-data/snapshot/2018/2018_public_lar_csv.zip`
  - 823,719,647 bytes, SHA-256 `a165341cc53205f4069ae50994b5adff4c679ffc9389a94d483154c70c8f67ce`
  - Member `2018_public_lar_csv.csv`: 5,856,369,323 bytes, CRC-32 2944868335.
- 2019: `https://files.ffiec.cfpb.gov/static-data/snapshot/2019/2019_public_lar_csv.zip`
  - 980,129,414 bytes, SHA-256 `f1120b4a331e80e85a904a5c548309e3d3b9a5ce6882257ed7437b30bb4faad9`
  - Member `2019_public_lar_csv.csv`: 6,816,270,981 bytes, CRC-32 1813827924.
- Rights: CFPB legal notice (https://www.consumerfinance.gov/privacy/website-privacy-policy/): "Information created by the CFPB is in the public domain and you may reproduce, publish, or otherwise use it without the Bureau's permission." The public LAR is released by statute (HMDA, 12 U.S.C. 2801 et seq.; Reg C, 12 CFR 1003.5(c)). This is the same basis as the two accepted HMDA recipes, and the files carry no license document of their own.
- Privacy: the file is the privacy-modified public LAR, with the amount already rounded to its $10k midpoint by CFPB. Only the amount is emitted.

## Shape and conversion

- **Reading the files:** each CSV member is streamed out of its zip64 archive and never extracted to disk. Columns are located by header name (`loan_amount` at index 21, `state_code` at 3), and each year's 99-column header is pinned by SHA-256.
- **Values:**
  - Every token must be a decimal integer with value % 10000 == 5000 and 0 < value < 2^32.
  - It is stored unchanged: no offset, rescaling or clamping.
  - Any violation aborts both build and verify.
- **Missing tokens:** `''`, `NA` and `Exempt` are tallied; none occur in either year.
- **Corrupt rows:** four source rows carry 32-bit-overflow tokens and are excluded by (year, data row, exact token): 2018 row 3,925,528 = 2147483647; 2019 rows 3,252,066, 5,854,170 and 6,513,806 = negative values. All are withdrawn or incomplete applications. The run aborts if a listed row does not carry its listed token.
- **State exclusions:** rows with state_code NA or blank are excluded and counted (200,081 in 2018, 187,998 in 2019), as are territory rows (276 in 2018, 6 in 2019).
- **Samples:** each natural sample is one (activity year, state) partition of the per-loan table, for the 50 states, DC and PR, in published row order (grouped by lender). This is the per-state partition the accepted HMDA recipes use.
- **Action types:** all are kept, because the field definition and the lattice are identical for every type. Per-action counts are logged.

## Accepted output

- LAR rows read: 15,119,651 (2018) and 17,545,457 (2019).
- Kept values: 14,919,293 (2018) and 17,357,450 (2019).
- Primary samples: 104
- Primary values: 32,276,743
- Primary bytes: 129,106,972
- Values per sample:
  - Minimum: 23,822 (2018 VT)
  - Median: 213,422
  - Maximum: 2,129,611 (2019 CA)
- Value range: $5,000 to $1,450,005,000.
  - 84.4% of values are ≥ 2^16; 0.03% are ≥ 2^24.
  - 5,028 distinct values across the series.
  - Each sample has 142 to 1,570 distinct values.
- Mode share: $105,000 is the global mode at 4.3%. The highest per-sample share is 9.6%, for PR at $85,000.
- Aggregate decoded SHA-256 (samples concatenated in index order): `42e04da0a8bc53ecd7e527852bb41e5f9d04600924306984fb04fbe789dde9c3`
- Strict v2: OK.
  - best_bf 5.70 (top op `zl.range_pack`), production geomean 5.44, gap −3.29%.
  - Nearest neighbours: `earthscope_pb_borehole_strain_counts_i32` (fdist 0.366, d_bf 0.44, c_top3 0.53), then `encode_lrrnaseq_sequel2_bam_cigar_op_word_u32` (0.394) and `fcc_prs_spectrum_auction_bid_price_usd_u32` (0.411).
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py staging/<id>` passed with no warnings.
- **Verify:** I ran `verify.sh` myself and it exited 0 in 2.5 minutes. It parsed the zip local headers itself, inflated with raw zlib and matched both pinned CRCs and sizes. Its row, missing, corrupt, state-excluded and kept counts matched `ingest_stats.json` for both years, and all 104 samples matched byte for byte.
- **Download log:** the driver's run hit the cache, and both zip SHA-256s and member CRCs matched.
- **Bytes** (stdlib `struct`, run from `/tmp/autocollect/<id>/`):
  - All 104 files match their index sha256, count and min/max.
  - Every value is on the lattice.
  - I read quantiles, top-5 modes, adjacent-equality rates and first values for CA, TX, DC, PR and VT in both years. All are realistic for mortgage principal; nothing is degenerate or near-duplicate.
  - The u32 width is honest: most values are above 65,535.
- **Build only uses local files:** `build.sh` reads only the local zips through stdlib `zipfile`, and no credentials appear in any script.
- **License:** I fetched the CFPB notice myself and confirmed the public-domain sentence. It matches the basis of the accepted HMDA recipes.
- **Novelty:**
  - `novelty.py` crashes on a bracketed URL somewhere in the corpus, so I ran it through a `/tmp` wrapper that skips unparseable URLs.
  - It matched only the two HMDA recipes, on host and path prefix. Their `download.sh` files pin 2023 and 2022/2024 respectively, so the 2018 and 2019 files are unused.
  - `--type`, `--instrument` and `--archive` each returned 0. The vocabulary lists an SBA per-loan USD u32 family, which is why the label is `new_content_same_modality`.
- **Strict v2:** I read the driver's log (`zlsim_gate.20261223_005515.json`). HMLR and SBA are not among the ten nearest families.
- **Minor, non-blocking:** the script docstring lists "MP" among the territories, but the realized codes are GU, VI, AS and MH. Build's median (217,370, upper median) differs from the gate's (213,422); the README says "about 213k".

# USDA RMA Summary of Business crop insurance liability/indemnity 32-bit development

## Outcome

Accepted `usda_rma_sobcov_county_crop_coverage_liability_usd_u32`. The recipe has two native 32-bit series from the USDA Risk Management Agency "Summary of Business, State/County/Crop with Coverage Level" (sobcov) files, commodity years 1989-2025:

- Liability Amount (insured exposure) as uint32.
- Indemnity Amount (loss paid, signed) as int32.

These are the first crop-insurance and first USDA RMA material in the local corpus or downstream. The nearest administrative-dollar families are `census_cbp_county_naics_annual_payroll_kusd_u32`, `fdic_sod_branch_deposits_kusd_u32` and `usda_fgis_export_grain_lot_weight_lb_u32`. Strict v2 rated both series STRONG, with no clones.

## Source and rights

- Landing page: https://www.rma.usda.gov/tools-reports/summary-of-business/state-county-crop-summary-business
- Files: `https://pubfs-rma.fpac.usda.gov/pub/Web_Data_Files/Summary_of_Business/state_county_crop/sobcov_{1989..2025}.zip`
  - 37 archives, 80,001,729 bytes.
  - Byte size, Last-Modified and ETag are pinned in `resources.tsv`; SHA-256 is pinned in `checksums.sha256`.
- Layout: `SOB_State_County_Crop_with_Coverage_Level_1989_Forward.pdf` (5/28/2026).
  - Element 21 is "Liability Amount ($) 9(15): The maximum dollar amount of insurance for this crop unit line item".
  - Element 27 is "Indemnity Amount ($) S9(15): The total amount of the loss".
- Rights: a US federal government work (USDA RMA), with no copyright under 17 U.S.C. 105.
  - The files are published as anonymous downloads linked from an official .gov page.
  - There is no separate license sentence; the basis is the same as for the accepted FGIS, BOEM and FHWA recipes.
- Personal data: none. Rows are program aggregates by county, crop, plan and coverage level, and only two dollar columns are emitted.

## Shape and conversion

- **Natural record:** one commodity-year ZIP holding one pipe-delimited text member (`sobcovYY.txt` for 1989-2015, `sobcov_YYYY.txt` from 2016). There is no header, every row has 28 fields, and the layout is identical in every year.
- **Row meaning:** one row is one state x county x crop x insurance plan x coverage category x delivery type x coverage level line.
- **Values:** field 21 is parsed as an integer, range-checked to 0..2^32-1 and written as uint32 LE. Field 27 is parsed as a signed integer, range-checked to int32 and written as int32 LE. Every row is kept in published order, one sample per year and series.
- **Missing-value policy:** 45 of 4,011,941 rows are RMA "Not Reported" placeholder lines (2011+, 1-6 per year; nursery, clams, All Other Crops). Their Liability and Total Premium are blank and their indemnity is 0.
  - They are skipped from the liability series only, not zero-filled, and the indemnity series keeps their real 0.
  - Limits: at most 10 per file, 100 overall, none before 2011. Any other blank or malformed value is fatal.
- **Zeros:** zero liability means policies were sold but no premium-earning acreage was reported. They are genuine and kept.
- **Excluded:**
  - Premium, subsidy, acreage, count and loss-ratio columns (other quantities).
  - Commodity years 2026-2027 (in progress).
  - The finer sobtpu product.

## Accepted output

| series | samples | values | bytes | range | zero share |
|---|---|---|---|---|---|
| `usda_rma_sobcov_county_crop_coverage_liability_usd_u32` (uint32) | 37 | 4,011,896 | 16,047,584 | 0 .. 382,133,838 | 29.1% (15.7-41.8% per year) |
| `usda_rma_sobcov_county_crop_indemnity_usd_i32` (int32) | 37 | 4,011,941 | 16,047,764 | -140,308 .. 132,547,055 | 62.6% (47.4-73.9% per year) |

- Total: 74 primary samples, 8,023,837 values, 32,095,348 bytes.
- Sample size: smallest 29,743 values (1991), median 119,267, largest 155,676 (2025).
- Liability uses the upper bytes: 27-46% of values per year are >= 2^16, and up to 1.3% are >= 2^24.
- Strict v2 (driver):
  - Liability: best_bf 2.133, top op zl.sparse_num, gap -3.61%. Nearest family is `ons_brazil_geracao_usina_hourly_generation_kw_i32` (fdist 0.3325, d_bf 0.011, c_top3 0.056; not a clone because fdist is over 0.15).
  - Indemnity: best_bf 4.249, gap -10.44%. Nearest family is `jrc_ghsl_built_v_e2020_1km_volume_u32` (fdist 0.4779).
  - No redundant series, sibling clones, fill warnings or interleave warnings. Verdict STRONG.

**Known limitation:** RMA re-posts commodity years 2022-2025 about weekly, and older years occasionally. download.sh fails closed on size or SHA-256 drift, so a fresh download after a re-post needs a deliberate re-pin of `resources.tsv`, `checksums.sha256` and the manifest totals. Existing local builds are unaffected.

**Minor documentation imprecision (not blocking):**
- The manifest describes liability zeros as "about 22-33% of rows in the 1990 and 2025 probes". The realized per-year range is 15.7-41.8%, and 2025 is 36.2%.
- Negative indemnities already occur in 1989 (min -87), not only from 2018 as the builder summary says.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` PASS, no warnings.
- **verify.sh:** I ran it myself; it succeeded.
  - It uses an independent decoder: its own ZIP EOCD/central-directory/local-header reader, raw zlib with size and CRC checks, and an anchored 28-field bytes regex.
  - It matched all 74 samples byte for byte and matched every index field.
  - 45 placeholder rows were skipped, and the manifest totals and floors check out.
- **Scripts:**
  - build.sh reads only the local pinned ZIPs, after size checks and `sha256sum --check`.
  - download.sh is curl-only, resumable and stall-bounded, with a HEAD size check before each transfer and full semantic validation.
  - No credentials in any script.
- **Layout:** I read the layout PDF and confirmed the meanings and formats of elements 21 and 27. I also checked a raw 1989 row by arithmetic: indemnity 36,662 / premium 13,216 = 2.77, equal to the Loss Ratio field.
- **Bytes:** decoded with `struct` for 1989, 1995, 2003, 2012, 2021 and 2025. I checked:
  - quantiles, log10 histograms, mode shares, fractions above 2^16 and 2^24, and adjacent-equal rates
  - that every zero-liability row has Policies Earning Premium = 0
  - that there are no full-row duplicates
  - cross-year overlap of non-zero values (about 18%), which rules out near-duplicate samples
- **Novelty:**
  - `novelty.py --url <pubfs-rma path> --terms sobcov 'summary of business' 'crop insurance' 'risk management agency' indemnity pubfs-rma`: only the candidate itself matched.
  - `--type/--instrument/--archive`: 0/0/0.
  - `--vocabulary`: there is no crop-insurance type.
  - Tooling note: `novelty.py --url` crashes on the malformed corpus URL `https://www.exomol.com${links[0]}` (urlparse raises "Invalid IPv6 URL"). I ran it through a scratch wrapper in /tmp that skips unparseable corpus URLs; nothing in the repository was modified.
- **Rights:** I opened the RMA landing page myself. It is an official .gov USDA RMA page with no license or disclaimer text, so the basis is 17 U.S.C. 105, consistent with accepted precedent.

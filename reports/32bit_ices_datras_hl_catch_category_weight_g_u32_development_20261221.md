# ICES DATRAS IBTS recorded catch weight (grams) uint32 development

## Outcome

Accepted `ices_datras_hl_catch_category_weight_g_u32` after two repair cycles.

This is the first fisheries research-survey material in the corpus, and the downstream corpus has none either. Each value is a recorded catch weight in whole grams for one species (and SpecVal) in one standardized research bottom-trawl haul. The values are heavy-tailed, from 1 g to more than 22 t.

The two repairs fixed two problems:
- **Mixed units.** The first build mixed raw grams per haul with DataType C hauls, whose weights ICES adjusts to grams per hour of trawling. The fix joins the HH haul headers and drops C hauls.
- **Repeated values.** The second build emitted one value per (Sex, CatIdentifier) category. The ES, NO and GB-SCT labs repeat a single recorded total on every Sex row, and GB-SCT repeats it on every pseudocategory row. The fix collapses these repeats to one value per distinct weight per haul × species × SpecVal.

## Source and rights

- Source: ICES DATRAS anonymous download endpoint `https://datras.ices.dk/Data_products/Download/GetDATRAS.aspx?recordtype={HL,HH}&survey=S&year=Y&quarter=Q`.
- Scope: 488 (survey, year, quarter) triples resolved on 2026-12-20 by `discover.sh` from the DATRAS XML services `getSurveyList`, `getSurveyYearList` and `getSurveyYearQuarterList`. Surveys are the 13 IBTS-coordinated otter-trawl surveys (NS-IBTS, EVHOE, FR-CGFS, IE-IGFS, NIGFS, PT-IBTS, ROCKALL, SCOROC, SCOWCGFS, SP-ARSA, SP-NORTH, SP-PORC, SWC-IBTS), years up to 2025.
- Downloaded:
  - HL: 453 zips, 47,092,195 B; the other 35 quarters returned HTTP 204.
  - HH: 488 zips, 3,255,040 B.
- Pinning: per-zip size, sha256, row count, max DateofCalculation (HL) and DataType counts (HH) are recorded in inventories. Hashes are not pinned, because DATRAS rebuilds each zip on request and the data are periodically reprocessed.
- License: CC BY 4.0.
  - ICES Data Policy (October 2021): "All public data are under the Creative Commons (CC BY 4.0) licence".
  - Restricted categories are RDBES/InterCatch commercial catch, VMS/logbook, NGO-supplied bird/seal/cetacean data and VME. Trawl surveys are not among them.
  - DATRAS portal: "CC BY 4.0 (for open access data)"; raw data "can be freely downloaded according to the ICES Data policy".
- Citation: "ICES Database on Trawl Surveys (DATRAS), accessed 2026-12-20, ICES, Copenhagen, Denmark. https://datras.ices.dk".

## Shape and conversion

Each natural record is one survey-year-quarter: the published GetDATRAS file, holding several national vessels for NS-IBTS. Values come from the `CatCatchWgt` column of the HL `Table.csv`, read as UTF-8 with BOM. They are parsed with `int()` and written unchanged as little-endian uint32, in first-occurrence file order.

Per quarter, the build applies these steps in order:
1. De-duplicate rows by catch-category key, keeping the first occurrence. HL repeats `CatCatchWgt` on every length-class row.
2. Join each category to its HH haul on (Country, Ship, Gear, StNo, HaulNo). Keep DataType R/S/P and drop C. A missing match or another DataType is dropped and counted, and is fatal above 1% of the quarter.
3. Drop SpecVal 0, missing values (`-9`, `-900`, blank) and zeros.
4. Within each group (haul, SpecCodeType, SpecCode, SpecVal), keep only the first occurrence of each distinct weight.
5. Keep the quarter only if it has at least 1,000 values.

The documented side effect of step 4: in labs that weigh sexes separately, 464 genuinely equal per-sex weights are also collapsed (about 0.1%).

## Accepted output

- HL rows: 7,530,535. They de-duplicate to 1,078,001 categories: R 699,595, P 46,240, S 0, and C 332,165 (all dropped).
- Dropped among R/S/P categories:
  - 28,841 missing
  - 1,573 SpecVal 0
  - 99 zero
  - 1 whose haul has DataType `-9`
  - 0 without an HH match
- Weight conflicts (first occurrence kept): 103.
- Repeated weights collapsed: 67,969 (ES 54,864, NO 7,778, GB-SCT 4,863, GB 151, FR 145, NL 143, IE 12, GB-NIR 10, DK 3).
- Primary samples: 207 (NS-IBTS 39, SP-NORTH 34, NIGFS 31, EVHOE 27, SP-PORC 24, IE-IGFS 23, SCOWCGFS 23, SP-ARSA 6).
- Primary values: 604,880.
- Primary bytes: 2,419,520.
- Sample size: minimum 1,061, median 2,344, maximum 6,489 values.
- Value range: 1 to 22,642,960 g. The maximum is a Dutch herring haul in NS-IBTS 2011 Q1.
- Values above 65535: 3.97% overall (0.3% to 16.3% per sample); all 207 sample maxima exceed 65535.
- Aggregate decoded SHA-256 (samples concatenated in index order): `ad5cc95c358ef3d11efc286b5e2aad34fcc1cf8b4f004adcaedfede62c24ed6d`.
- Strict v2: OK. The nearest family is `tr_ood:hic_observed_counts_1mb_u32` (fdist 0.373, d_bf 16.4%, c_top3 37%). best_bf is 2.11 (top operation `zl.range_pack`) and gap_pct is -1.37.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I ran it myself. verify_ok; upper-byte share 0.0397; adjacent-equal pairs 0.0066 for the series and 0.0333 in the worst sample.
- **Local-only build:** `build.sh` calls only `datras.py build` on local zips, and datras.py imports no network module.
- **Independent re-derivation:** I wrote a minimal stdlib re-derivation from the raw HL and HH zips. It reproduces `NS-IBTS_2021_Q1.u32le.bin` byte for byte (4,329 values).
- **Raw rows:**
  - DataType C is per hour: 20-min DE hauls carry TotalNo values that are multiples of 3, so excluding C is correct.
  - The collapse keeps genuine size categories (NO haddock cat 1/2/3 = 83,380 / 344,960 / 435 g) and removes only per-sex and pseudocategory repeats (GB-SCT pseudocategories 21 and 22 both 712,000 g).
- **Bytes (all 207 samples, struct `<I`):**
  - 44,917 distinct values.
  - Decades 10^0 to 10^7, peaking at 10^2–10^3.
  - Mode 10 g at 5.2%.
  - Per-survey medians 428 to 2,690 g, with similar tails.
  - No duplicate sample hashes; at most 2% same-position matches between any two samples.
  - The 34 shared 8-grams are EVHOE runs of 10 g small-species weights.
- **Rights:** I opened the ICES Data Policy and DATRAS portal pages and confirmed CC BY 4.0 for open-access DATRAS data. No credentials appear in the scripts, and the data hold no personal fields.
- **Novelty:**
  - `novelty.py --url` crashes on a malformed URL in another recipe (a tool bug, not this recipe's defect).
  - A Grep of datasets/, staging/, attempts/ and pipeline/ finds `ices.dk` / `datras` only in this candidate.
  - Type/instrument/archive queries return 0/0/0.
  - The downstream `numeric_datasets` and `transformer/source_data` directories have no fisheries families.
- **Volume:**
  - 2.42 MB is comparable to the accepted `usda_fgis_export_grain_lot_weight_lb_u32` (2.31 MB) and `cftc_legacy_cot_futures_open_interest_u32` (2.98 MB).
  - The 1,000-value minimum drops 78 quarters holding 42,473 values, mostly SP-ARSA and SCOROC. Surveys without samples (FR-CGFS, PT-IBTS, ROCKALL, SWC-IBTS) have only C hauls, which I confirmed from the HH DataType counts.
- **Minor follow-ups (not blocking):**
  - The manifest `semantic_meaning` says "~30 min tows", but NIGFS hauls are mostly 15–20 min and SP-ARSA hauls about 60 min. Values remain raw grams per haul under each survey's protocol.
  - The dataset id still says `catch_category`; the README explains the per-lab semantics.

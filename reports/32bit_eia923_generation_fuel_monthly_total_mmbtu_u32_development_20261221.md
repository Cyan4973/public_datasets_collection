# EIA-923 monthly total fuel heat input uint32 development

## Outcome

Accepted `eia923_generation_fuel_monthly_total_mmbtu_u32`. It holds the native integer monthly total fuel heat input (`Tot_MMBtu`) of every combustible-fuel row in the US EIA Form EIA-923 "Power Plant Operations Report", Page 1 Generation and Fuel Data, for data years 2011–2025.

This is the first EIA-923 material in the corpus. The nearest EIA recipe, `eia930_ba_hourly_balance_mw_i32`, is a different form and quantity: hourly balancing-authority demand and generation in MW. This recipe stores the monthly heat content of fuel burned at each plant × prime mover × fuel combination.

## Source and rights

- Source: EIA-923 detailed data archives, `https://www.eia.gov/electricity/data/eia923/archive/xls/f923_<year>.zip`, 2011–2025.
- Download: 15 ZIP archives, 317,264,525 bytes. Each archive's size, SHA-256, inner `EIA923_Schedules_2_3_4_5*.xlsx` name, CRC32 and size are pinned in `sources.tsv`.
- License: US Government public domain. The EIA copyright and reuse page (https://www.eia.gov/about/copyrights_reuse.php) states: "U.S. government publications are in the public domain and are not subject to copyright protection." It allows use and distribution of EIA data, files and databases. The only exceptions are third-party material, photographs and the EIA logo, none of which apply to the data workbooks. The manifest citation provides the requested acknowledgment.
- Excluded: the 2008–2010 archives ship only BIFF `.xls` (no stdlib decoder), and the pre-2008 f906920 files have a different layout.

## Shape and conversion

- **Natural record:** one annual final release.
- **Sheet lookup:** the sheet named "Page 1 Generation and Fuel Data" is resolved through `workbook.xml` and its rels.
- **Header detection:** the header row is found by its text. It contains `Plant Id`, `Reported Fuel Type Code` and twelve `Tot_MMBtu<month>` columns, and sits at XML row ordinal 4 in 2011 and 2013 and 5 in the other years.
- **Sample layout:** the 12 monthly values of each kept row, row-major in published order, as little-endian `uint32`.

Row policy, identical for every year:

- **Fuel codes:** keep combustible codes from a fixed list (`ANT BIT LIG SUB RC WC SC SGC DFO RFO JF KER PC WO PG SGP NG BFG OG H2 AB MSB MSN MSW OBG OBL OBS BLQ LFG SLW TDF WDL WDS`). Drop `SUN WND WAT NUC GEO WH MWH OTH PUR`, whose MMBtu values are heat-rate equivalents, storage, waste heat or purchased steam. Any other code stops the build.
- **Plant 99999:** dropped (68–301 rows per year). These are EIA "State-Fuel Level Increment" imputation rows, not facilities.
- **Puerto Rico:** dropped (0 rows occur in the main sheet).
- **Placeholders:** a row with a `.` placeholder in any month is dropped whole (277–733 rows per year), so every kept row has exactly 12 months. Zeros are kept as genuine idle months.
- **Negative months:** a row with any negative month is dropped whole. Exactly 2 such rows exist in 15 years (2012 plant 2963 DFO, January = −6; 2023 plant 6264 DFO, May = −435), and both are listed in `ingest_stats.json`.
- **Integers only:** every kept cell is an exact integer in [0, 2^32−1]. No year has a non-integer or out-of-range cell.
- **Columns never read:** `Quantity`, `Elec_MMBtu`, `Netgen` and the annual totals are not read into the sample.

Caveats:

- `Tot_MMBtu` is compiled by EIA as reported quantity × heat content, not metered.
- Before 2025, monthly values for annual respondents are EIA allocations. They cannot be flagged, because the `Respondent Frequency` column exists only from 2025.

## Accepted output

| year | kept rows | values | distinct | zero fraction | max |
|------|-----------|--------|----------|---------------|-----|
| 2011 | 7,387 | 88,644 | 41,104 | 0.273 | 22,948,539 |
| 2012 | 7,535 | 90,420 | 41,719 | 0.292 | 21,764,862 |
| 2013 | 7,796 | 93,552 | 42,225 | 0.307 | 21,649,938 |
| 2014 | 7,633 | 91,596 | 42,563 | 0.294 | 20,683,497 |
| 2015 | 7,610 | 91,320 | 41,697 | 0.310 | 19,642,810 |
| 2016 | 7,829 | 93,948 | 42,031 | 0.328 | 19,665,224 |
| 2017 | 7,717 | 92,604 | 41,154 | 0.329 | 20,175,230 |
| 2018 | 7,666 | 91,992 | 41,432 | 0.333 | 19,410,709 |
| 2019 | 7,656 | 91,872 | 40,828 | 0.335 | 18,219,684 |
| 2020 | 7,531 | 90,372 | 40,029 | 0.339 | 18,206,272 |
| 2021 | 7,448 | 89,376 | 40,153 | 0.330 | 19,815,170 |
| 2022 | 7,502 | 90,024 | 40,033 | 0.333 | 21,272,241 |
| 2023 | 7,391 | 88,692 | 38,670 | 0.340 | 17,491,454 |
| 2024 | 7,229 | 86,748 | 38,311 | 0.333 | 18,330,260 |
| 2025 | 7,086 | 85,032 | 37,673 | 0.338 | 19,072,373 |

- Primary samples: 15
- Primary values: 1,356,192
- Primary bytes: 5,424,768
- Median sample: 90,420 values
- Values above 65,535: 25–26.5% per year. The maximum is below 2^25.
- Strict v2 verdict: OK. The nearest family is `ons_brazil_geracao_usina_hourly_generation_kw_i32` (fdist 0.363, d_bf 19%, c_top3 27%). best_bf is 2.62, top op `zl.sparse_num`, gap +0.39%. No redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I ran `verify.sh` myself. It passed: SHA-256 pins, an independent regex SpreadsheetML re-derivation matching all 15 samples byte for byte, index fields, manifest totals, uniqueness and degeneracy checks.
- **Own re-derivation:** I wrote my own zipfile + ElementTree re-derivation for 2011 and 2022. Both are byte-identical to the stored samples.
- **Column check:** for all 7,387 (2011) and 7,502 (2022) kept rows, the 12 emitted months add up exactly to the sheet's own annual `Total Fuel Consumption MMBtu` column, with 0 mismatches. That confirms the right columns in Jan..Dec order.
- **Bytes:** I decoded all samples with `struct`. Ranges and heavy tails fit plant-level MMBtu. The common small values 6 and 12 match the quantisation of 1–2 barrels of DFO. About 25% of rows are all zero (fuel never burned that year). Only 15–30 of about 5,500 nonzero rows repeat in the next year, so the years are not near-duplicates. The data is native integer, and uint32 is its honest width.
- **Rights:** I opened the EIA copyright page and confirmed the public-domain statement covers the data files. No credentials appear in any script, and no names or IDs are emitted.
- **Novelty:** the term search found nothing in the registry, ledger (other than this candidate) or downstream. Breadth keys gave 0/0/0. `novelty.py --url` crashes on a malformed URL in another recipe (tool bug), so I ran a manual grep for `eia923`, `f923_` and `electricity/data/eia923` across `datasets/`, `staging/`, `attempts/` and `pipeline/candidates.tsv`, which found only this candidate's ledger row. Downstream `le-u32` has no EIA-923 or plant fuel family.
- **Volume:** 15 samples is every xlsx release EIA has published. The 5.4 MB is plant-level monthly data at its native granularity, not an aggregate, from a 317 MB download.

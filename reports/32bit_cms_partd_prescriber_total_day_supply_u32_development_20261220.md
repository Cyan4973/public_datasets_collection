# CMS Medicare Part D prescriber total days' supply uint32 development

## Outcome

Accepted `cms_partd_prescriber_total_day_supply_u32`. The source is the CMS Medicare Part D Prescribers by Provider table, data years 2013-2024: all 12 annual releases, re-released on 2026-08-03 in the v20 schema.

Each sample is one data year's `Tot_Day_Suply` column: for every prescriber NPI with at least 11 Part D claims, the total days of drug supply over all fills that prescriber wrote. Values are stored as native little-endian uint32 integers in published row order.

This is the first data.cms.gov / Medicare claims source in the corpus. The closest local relatives are other heavy-tailed u32 administrative totals: `census_cbp_county_naics_annual_payroll_kusd_u32` and `fdic_sod_branch_deposits_kusd_u32`. Strict v2 measured the family as novel (OK).

## Source and rights

- **Catalog:** `https://data.cms.gov/data.json` (DCAT-US 3.0, catalog `accessRights: public`, publisher CMS).
- **Data:** the data.cms.gov data-api v1 endpoint for each pinned data-year dataset UUID (`scripts/years.tsv`). Requests use the projection `column=Prscrbr_NPI,Tot_Day_Suply`, 5,000 rows per page, 2,933 pages.
- **Order evidence:** 128 KB head and tail byte ranges of each pinned official CSV (`mup_dpr_ry<RR>_p04_v20_dy<YY>_npi.csv`, 563.8-786.1 MB each). The Content-Range total must equal the pinned size.
- **Download:** about 787 MB on disk. The driver run took 3,138 s, with HTTP 429s retried and validated.
- **License:** every distribution of every pinned dataset declares `"license": "https://www.usa.gov/government-works"`. Each dataset has `accessLevel: public` and publisher Office of Enterprise Data and Analytics (OEDA), part of CMS. These are US federal works with no copyright (17 U.S.C. 105). `download.sh` re-checks this on every run and writes `catalog_evidence.json`.
- **Privacy:** only the anonymous integers are emitted. NPI is downloaded only for the integrity checks, names and addresses are never fetched, and the source contains no patient-level data.

## Shape and conversion

- **Natural record:** one annual by-Provider release. One sample per data year; all 12 published years are taken.
- **Conversion:**
  - JSON pages are concatenated in offset order.
  - Each `Tot_Day_Suply` string must be a plain integer in 11..2^32-1 and is passed through `int()`.
  - Values are written with `struct.pack('<I')`.
  - NPI is never emitted.
- **Missing values:** none tolerated. Every row is kept, so value_count equals the pinned found_rows for every year.
- **Integrity checks in `download.sh`:**
  - pinned found_rows matches `/data/stats`
  - every page is exactly full
  - the probe at offset found_rows is empty
  - NPI is unique per year
  - NPI and value match the published CSV head and tail exactly (223-284 rows at each end)
- **Excluded:** Tot_Clms, Tot_Benes, the cost and decimal columns, suppressed sub-totals, and the by-Provider-and-Drug and by-Geography tables.

## Accepted output

| Item | Value |
|---|---|
| Primary series | `tot_day_suply_u32` |
| Samples | 12 (DY2013-DY2024) |
| Primary values | 14,636,994 |
| Primary bytes | 58,547,976 |
| Values per sample | min 1,049,299 (DY2013), median 1,222,765, max 1,416,883 (DY2024) |
| Value range | 11 to 7,528,400 days; per-year max 4,189,555 to 7,528,400 (23 bits) |
| Share above 65,535 | 18.3% to 20.3% per year |
| Distinct values | 208,302 to 269,256 per year |
| Top value share | at most 0.111% |

Aggregate decoded SHA-256, over the samples concatenated in index order: `ea978f90e5207ff30a81bc0f1be8c2836f5bf920a1c6f756c9d3a315758b3b72`.

Strict v2 measured breadth OK for `tot_day_suply_u32`:

| Metric | Value |
|---|---|
| best_bf | 1.826 |
| top operation | `zl.field_lz` |
| gap_pct | -7.57 |
| nearest family | `sec_midas_stock_day_cancel_messages_u32` |
| nearest fdist | 0.208 |
| nearest d_bf | 5.9% |
| nearest c_top3 | 9.45% |

There were no redundant series, no sibling clones, no fill warnings and no interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I ran it myself and it passed. All 12 samples were re-derived byte-exactly by the regex parser, and the index min/max/distinct and the manifest totals agree.
- **build.sh:** reads only the local download directory; no network.
- **Download log:** 12 `catalog_ok` lines and 12 `year_ok` lines (rows equal unique NPIs, CSV head/tail matched), no FATAL lines.
- **Bytes:**
  - I decoded all 12 samples with `struct '<I'`. Medians are 4,158-5,614 days, p90 158k-190k and p99 579k-727k, consistent with per-prescriber annual days' supply.
  - The width is honest: exact integers with about 20% above 16 bits.
  - Each year's rows form 5-8 NPI-ascending segments, so value order is effectively random.
  - Only 0.07% of NPIs common to DY2023 and DY2024 have identical values, so the years are not near-duplicates.
- **Rights:** I opened the downloaded `data.json` myself. All 6,900 distributions in the catalog, including every pinned one, carry the usa.gov government-works license. Pinned datasets are `accessLevel` public, published by OEDA/CMS.
- **Novelty:**
  - `novelty.py --url` crashes on a malformed corpus URL (a known tool bug). As a substitute I ran `--terms` and grepped the manifests directly.
  - Terms (medicare, prescriber, part d, partd, day_suply, data.cms.gov) match only this staging recipe and its ledger row.
  - No data.cms.gov host appears in any `datasets/` manifest.
  - The type/instrument/archive query returned 0/0/0.
  - Labelled `new_source`, not a new modality: heavy-tailed u32 administrative totals already exist.
- **Minor documentation nit (not blocking):** the manifest note on the `partd_by_provider_csv_ranges` resource says "~110" CSV rows were matched, but 223-284 were realized; the README states it correctly. The card title's "~3 million" maximum is superseded by the realized figures in the manifest and README.
- **Residual risk:** the API pages and catalog are mutable and not checksum-pinned. A future CMS re-release would trip the pinned found_rows and CSV-size checks rather than silently change the bytes.

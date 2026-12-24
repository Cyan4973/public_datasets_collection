# CMS Medicare Physician & Other Practitioners average submitted charge float64 development

## Outcome

Accepted `cms_physician_provider_service_avg_submitted_charge_f64`. The source is the CMS **Medicare Physician & Other Practitioners - by Provider and Service** table, data years 2013-2024: all 12 published annual releases.

Each sample is one data year's `Avg_Sbmtd_Chrg` column. That is the average submitted (billed) charge per service in USD, for each rendering provider NPI x HCPCS code x place of service (facility F or office O). Each sample covers the leading 1,000,000 rows of that year in published (NPI, HCPCS, POS) order. Values are stored as native little-endian IEEE-754 float64.

This is the second data.cms.gov source in the corpus, after `cms_partd_prescriber_total_day_supply_u32`. That recipe is a different table (Part D Prescribers by Provider) and a different quantity (integer days' supply, u32). This recipe is the first provider-billed healthcare charge family at any width. Strict v2 measured it as novel (OK).

## Source and rights

- **Catalog:** `https://data.cms.gov/data.json` (DCAT-US, catalog `accessRights: public`).
- **Data:** the data.cms.gov data-api v1 endpoint for each of the 12 pinned dataset UUIDs (`scripts/years.tsv`). Requests use the projection `column=Rndrng_NPI,HCPCS_Cd,Place_Of_Srvc,Avg_Sbmtd_Chrg`, 5,000 rows per page, 200 pages per year (2,400 pages in total). The pinned full-table `found_rows` (9,286,633 to 10,140,228) must match `/data/stats`.
- **Order evidence:** byte ranges of each pinned official CSV (2.91-3.25 GB each):
  - a 128 KB head;
  - 12 NPI-bisection probes of 16 KB each;
  - one window of about 7 MB around the last kept row.

  The Content-Range total must equal the pinned size. Each raw range is reduced at once to the four key/value fields, then deleted.
- **Download:** 1,137,092,748 bytes on disk, in 5,600 s (driver run).
- **License:** every distribution of every pinned dataset declares `"license": "https://www.usa.gov/government-works"`. Each dataset has `accessLevel: public` and publisher Office of Enterprise Data and Analytics (OEDA), part of CMS. These are US federal works with no copyright (17 U.S.C. 105). `download.sh` re-checks this on every run and writes `catalog_evidence.json`.
- **Privacy:** only anonymous dollar amounts are emitted. NPI, HCPCS and POS stay in the download cache for integrity checks only. Names and addresses are never kept. The source has no patient-level data, and CMS drops rows with fewer than 11 beneficiaries.

## Shape and conversion

- **Natural record:** one annual by-Provider-and-Service release, bounded to its leading 1,000,000 rows. Each table has about 9.3-10.1M rows; taking every row would mean 5-11 GB of JSON.
- **Subset:** the bounded subset is a contiguous low-NPI block, 1003000126 to about 1104xxxxxx (DY2019 stops at 1093924201). NPIs carry no information about specialty or location. The subset is disclosed in the README as not a random draw.
- **Conversion:**
  - JSON pages are concatenated in offset order.
  - Each `Avg_Sbmtd_Chrg` decimal string goes through `float()`, then `struct.pack('<d')`.
  - Nothing is re-sorted or remapped.
  - Index min and max come from the stored float64 values.
- **Missing values:** none tolerated. CMS suppresses by dropping rows, not by blanking cells. A blank, non-decimal or non-positive value, a short page, a duplicate key or an NPI order break is fatal in download, build and verify.
- **Integrity in `download.sh`:**
  - found_rows equals the pinned count;
  - every page holds exactly 5,000 rows;
  - each year has 1,000,000 unique (NPI, HCPCS, POS) keys, with 0 key-order breaks;
  - the CSV head matches the first API rows exactly, field by field, for 393-418 rows;
  - the CSV anchor window holds the last kept row preceded by 10,269-11,896 matching contiguous rows, and the next CSV row has the same NPI.
- **Excluded:**
  - `Avg_Mdcr_Alowd_Amt`, which is driven by the fee schedule;
  - `Avg_Mdcr_Pymt_Amt` and `Avg_Mdcr_Stdzd_Amt`, which are transforms of the allowed amount;
  - the integer counts;
  - the by-Provider and by-Geography tables.

## Accepted output

| Item | Value |
|---|---|
| Primary series | `avg_sbmtd_chrg_f64` (float64, little-endian, ieee754) |
| Samples | 12 (DY2013-DY2024) |
| Values | 12,000,000 (1,000,000 per sample) |
| Bytes | 96,000,000 |
| Distinct values per year | 288,275-317,838 |
| Whole-dollar values per year | 580,500-613,964 |
| Not float32-exact per year | 356,721-389,997 (35.7-39.0%) |
| Most frequent value share | 0.86-1.29% |
| Range | $0.00005 (DY2022) to $99,999.99 (DY2020-2024) |
| Median value | $126.19 (DY2013) to $180.00 (DY2024) |
| zlib-9 / xz (full DY2013, DY2024) | 2.19x / 3.14x, 2.13x / 3.10x |
| Strict v2 | OK, best_bf 2.45 (`zl.tokenize_numeric_sorted`), gap -4.34%. Nearest: `gigadb_cort_liver_imrt_beamlet_dose_influence_f64` (fdist 0.149, d_bf 0.34, c_top3 0.39), not a clone |

Per-year sha256 prefixes:

| Year | sha256 prefix |
|---|---|
| 2013 | 76bb453bc1e5a7a6 |
| 2014 | b76e2f563c5ed1fa |
| 2015 | 1fa23733ba1802cd |
| 2016 | edc67e0f60a1791d |
| 2017 | cd9cca5c94efbf91 |
| 2018 | 5d42ea445a055653 |
| 2019 | fe68c6dba5feb972 |
| 2020 | f3dd9064d4bbfcbc |
| 2021 | 34a0398efac1da13 |
| 2022 | 1b3f86ac5d05e088 |
| 2023 | 9e88c8688cf4f415 |
| 2024 | 70bce77c5af2a6ba |

## Judge checks

- **Mechanics:** `gate.py` PASS with no warnings. I re-ran `verify.sh` myself (28 s). It passed for all 12 years: its independent regex and Decimal parser rebuilt every page and every sample byte-for-byte against the index sha256.
- **Local build:** `build.sh` reads only the local JSON pages; it makes no network calls.
- **Bytes:** I decoded all 12 samples with `struct`.
  - Quantiles, exponents (2^-7 to 2^16), top values and runs (longest run of one value 12-34) look like natural billed-charge data.
  - Significant digits split into 1-4 digits (prices) and 10-11 digits (rational averages), which justifies float64.
  - Tails checked against the raw pages:
    - sub-$0.001 values are drug J-codes (J0881, J9271, J2777);
    - the $99,999.99 maxima are surgical codes (63685, 27130, 22869). I read this as a per-line charge ceiling in Medicare claims processing, not as an API cap or padding; I did not confirm that ceiling in a source.
- **Order and integrity:** the download log shows `year_ok` for all years, with 0 key-order breaks, 1,000,000 unique keys per year, and the head and anchor match counts stated above.
- **Rights:** I opened `catalog_evidence.json`. All 12 datasets carry the government-works license on every distribution, with accessLevel public and publisher OEDA. No credentials appear in any script.
- **Privacy:** the cached CSV extracts (271,715 lines) all have exactly 4 fields, and no raw CSV range files remain.
- **Novelty:** I ran `novelty.py` through a /tmp wrapper, because the tool crashes on an unparseable URL in another recipe (a tool bug).
  - The only overlap is a same-host match with the accepted Part D recipe, a different table and quantity.
  - There is no registry or downstream match for submitted charge or this table.
  - `--type`, `--instrument` and `--archive` returned 0 matches.
- **Breadth:** the driver's Strict v2 result is OK, with no redundant series, sibling clones, fill or interleave warnings.
- **Volume:** 12 samples is every published data year, the same shape as the Part D precedent. 96 MB is about the downstream per-family budget. The 1.14 GB download (about 12x the output) is acceptable for 96 MB of absolute signal.
- **Minor nit, not blocking:** the README's probe-based xz figure (about 2.8x) understates the measured full-sample xz ratio (3.1x).

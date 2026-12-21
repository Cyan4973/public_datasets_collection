# RDW passenger-car catalog list price uint32 development

## Outcome

Accepted `rdw_gekentekende_voertuigen_catalogusprijs_eur_u32`. It is built from the Dutch national vehicle register (RDW `kentekenregister`), published as RDW Open Data view `m9d7-ebf2`.

Each primary value is the `catalogusprijs` of one registered passenger car (`voertuigsoort = 'Personenauto'`). That is the manufacturer list price of the vehicle variant in whole euros, including VAT and BPM, as the register records it. One sample covers one first-admission calendar year, 2005-2025.

This is the first vehicle-price family. Neither the local corpus nor the downstream corpus has RDW material or vehicle list prices. The nearest local price family is `hmlr_ppd_residential_sale_price_gbp_u32` (house sale prices), but by bytes the closest family is `kepler_ffi_orig_raw_counts_i32` at fdist 0.28, which is not a clone.

## Source and rights

- Source: RDW Open Data Socrata SODA 2 API, view `m9d7-ebf2` ("Open Data RDW: Gekentekende_voertuigen", provenance `official`).
- Query: `$select=kenteken,catalogusprijs` with server-side `$where` on `voertuigsoort` and `datum_eerste_toelating_dt`. Paging is by keyset (`$order=kenteken`, `kenteken > last`, `$limit=50000`); `$offset` is never used.
- Download: 198 CSV pages, 153,224,919 bytes. All years were fetched against one register snapshot (`rowsUpdatedAt` 1797839681 = 2026-12-21T07:54:41Z, the same before and after each year).
- License: the view metadata has `licenseId` `PUBLIC_DOMAIN` and `license.name` "Public Domain". Its custom field `Licentie` reads "Creative Commons 0 (CC0)". Attribution is "Team Open Data RDW". `download.sh` re-checks the license on every run.
- Safety: access is anonymous with no token. `kenteken` is used only to order and page the query and is never written to samples or the index. The output holds no personal data.

## Shape and conversion

The register has no file partitions, so samples are first-admission-year cohorts. hmlr_ppd uses the same year-partitioned table convention. Within a year, values follow the register's natural key order (`kenteken`).

`catalogusprijs` is a native integer column; the server reports no non-integer values. Each value is stored with `int()` as little-endian uint32, with no clipping, scaling or remapping.

Empty prices are skipped and counted. A duplicate `kenteken` with a different price is fatal; there were none.

Years before 2005 are excluded because under 1% of cars have a price. 2026 is excluded because it is a partial year. In 2005-2009 only 40-65% of cars have a price. Those samples are a subset of the fleet chosen by the register, but they hold the same quantity and unit, and the README documents this.

## Accepted output

- Samples: 21 (years 2005-2025)
- Primary values: 8,571,048
- Primary bytes: 34,284,192
- Minimum sample: 82,926 values (2005)
- Median sample: 466,399 values (2024)
- Maximum sample: 572,393 values (2019)
- Register rows fetched: 9,323,661; empty prices skipped: 752,613
- Per-year min/max: 1-1,822 EUR / 589,412-9,689,076 EUR
- Distinct prices per year: 21,474-83,004
- Largest share of a single price in any sample: 1.97%
- Aggregate SHA-256 of the samples concatenated in year order: `3c03ffe11f388fdb7431cf45bc6d0fb31be2b427618f958f2b197d4e0fd3212e`
- Strict v2: OK. best_bf 2.213, top op `zl.tokenize_numeric_sorted`, gap_pct -6.42. Nearest is `kepler_ffi_orig_raw_counts_i32` (fdist 0.2815, d_bf 19.7%, c_top3 36.4%, not a clone).

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I re-ran `verify.sh` and it passed. It re-derives all 21 samples with an independent byte-regex parser (no csv module) and matches bytes, sha256, min/max, distinct counts and null accounting against the counts `download.sh` recorded.
- **Download log:** every year succeeded on attempt 1. Fetched rows and non-null counts equal the server `count(*)` and `count(catalogusprijs)` both before and after paging.
- **Live re-probe:** I queried the 2019 aggregate again. It returned 572,393 prices, min 1,822, max 8,644,619, which equals the built 2019 sample exactly.
- **Bytes (read with `struct`):**
  - Yearly medians rise from €18-22k (2005-2010) to €44k (2023-2025). p99 runs from about 100k to 166k.
  - Between 2.5% and 14% of values exceed 65,535, so u16 is not enough. No value reaches 2^24, and the width is honest.
  - The tails are tiny and plausible: at most 23 cars a year above €1M, at most 33 below €1k. No sub-population appears in other units such as cents or guilders.
  - Prices repeat at the exact model-variant level, which is genuine structure. 20-34% of prices end in 0 and only 0.2-0.6% are round thousands.
  - Adjacent equal values are 0.2-0.7%, rising to 5.5% in 2015, which fits fleet batches.
  - Nothing is degenerate, a proxy, or concatenated.
- **Rights:** I opened the downloaded `view_metadata.json` and re-fetched it live. Both PUBLIC_DOMAIN and the CC0 custom field apply to this exact view. No script contains credentials, and `build.sh`, `verify.sh` and `rdw.py` make no network calls.
- **Novelty:**
  - `novelty.py --url opendata.rdw.nl` found no URL matches.
  - The terms rdw, catalogusprijs, kenteken and gekentekende matched nothing outside this staging recipe ('rdw' hits are substring noise).
  - `--type`, `--instrument` and `--archive` each returned 0.
  - The vocabulary and the downstream search (car_price, used_car, vehicle_price, msrp) found no vehicle-price family.
  - `novelty.py` crashes when `--url` is given a full https URL ("Invalid IPv6 URL"), so I used the host-only form.
- **Homogeneity:** one field, one vehicle class, one unit and lattice, one generation process. The partially populated 2005-2009 cohorts have the same distribution shape and zlib ratio (about 1.8) as later years.
- **Volume:** the recipe takes every priced passenger car in every usable year, 34.3 MB out of 153 MB downloaded. 21 samples follows the ~20 guidance.

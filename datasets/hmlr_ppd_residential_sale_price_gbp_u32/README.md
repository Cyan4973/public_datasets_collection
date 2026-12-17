# HM Land Registry Price Paid Data: category A sale prices (GBP), uint32

This recipe takes the price paid, in whole pounds sterling, for every standard
(PPD category A) property transfer in the HM Land Registry Price Paid Data
yearly files for 2006 to 2025 (England and Wales). It writes one little-endian
`uint32` sample per yearly publication file, in the file's own row order.

- Source: https://www.gov.uk/government/statistical-data-sets/price-paid-data-downloads
  (files `http://prod.publicdata.landregistry.gov.uk.s3-website-eu-west-1.amazonaws.com/pp-YYYY.csv`,
  which 301-redirects to `prod1.publicdata...`)
- Column definitions: https://www.gov.uk/guidance/about-the-price-paid-data
- License: Open Government Licence v3.0. Required attribution: "Contains HM
  Land Registry data © Crown copyright and database right 2021. This data is
  licensed under the Open Government Licence v3.0." The OGL does not cover the
  third-party (Royal Mail / Ordnance Survey) rights in the address fields.
  This recipe never emits addresses, postcodes, GUIDs or dates; only the price
  is written.

## Scope

- Years: exactly 2006-2025, 20 files of about 3.29 GB combined (HEAD sizes on
  2026-12-16, files Last-Modified 2026-11-27). 1995-2005 are left out because
  all 31 years (5.46 GB) exceed the autocollect 5 GB per-candidate download
  cap. The most recent contiguous 20 years were taken instead.
- Rows: only PPD category `A` with record status `A`. Category B (repossessions,
  buy-to-lets identified by a mortgage, transfers to non-private individuals,
  property type "Other") is a few hundred rows a year in 2006-2012, then rises from late 2013 to about 16% of rows in 2017-2025 (2,345,773 rows overall),
  and is a different pricing regime. It is dropped and counted per year
  (`category_b_dropped` in the index and `filtered/<id>/ingest_stats.json`).
- Realized output (build of 2026-12-16, files Last-Modified 2026-11-27):
  20 samples, 17,100,407 values, 68,401,628 bytes. Per year: 0.63 M (2009)
  to 1.33 M (2006) values.

## Layout

```
samples/hmlr_ppd_residential_sale_price_gbp_u32/ppd_category_a_price_gbp_u32/pp-YYYY.bin
index/hmlr_ppd_residential_sale_price_gbp_u32/samples.jsonl
filtered/hmlr_ppd_residential_sale_price_gbp_u32/ingest_stats.json
downloads/hmlr_ppd_residential_sale_price_gbp_u32/observed_resources.tsv
```

## Scripts

- `download.sh`: curl with `-L -C -`, retries and stall detection into `.part`
  files. Each file is checked against the HEAD Content-Length and ETag, and a
  stale `.part` is discarded when the ETag changed. It is then fully parsed by
  `scripts/ppd.py validate` (16 fields, `{GUID}` in column 0, integer prices,
  transfer dates in the file's year, category in {A,B}). The upstream files are
  republished monthly, so no sha256 is pinned. The observed size, ETag,
  Last-Modified and sha256 are logged and kept in `observed_resources.tsv`.
- `build.sh`: `scripts/ppd.py build` parses each file with `csv.reader`, keeps
  category A prices (`1 <= price < 2^32`, never clamped; more than 100 invalid
  prices per file is fatal), and writes `<I` arrays plus the index (with
  per-year min/max computed from the stored uint32 values, and sha256).
- `verify.sh`: `scripts/ppd.py verify` re-derives every sample with an
  independent byte-level parser (no `csv` module) and compares bytes, sha256
  and min/max. It rejects constant or degenerate samples (fewer than 1,000
  distinct values, or one value filling 50% or more) and checks the manifest
  totals.

## Notes

- The data has a pronounced round-number lattice: most prices are multiples
  of £1,000, and about half are multiples of £5,000. This is genuine pricing
  behaviour. Nominal levels drift upward over the 20 years, but unit, lattice
  and process stay the same.
- Realized lattice: 77.7% of kept prices are multiples of £1,000 and 54.0%
  are multiples of £5,000. A tiny nominal-price tail is kept as published:
  362 of the 17.1 M values (0.002%) are below £10,000, and some years have a
  minimum of £1. Nothing is clamped or imputed.
- File row order follows HM Land Registry's internal transaction-ID batches,
  not dates. It is preserved as published.

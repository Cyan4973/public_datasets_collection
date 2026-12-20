# medicaid_nadac_weekly_drug_unit_cost_f64

CMS publishes the NADAC (National Average Drug Acquisition Cost) every week.
Each NDC row carries a `nadac_per_unit` value: the survey-based average
invoice price, in USD per pricing unit (EA, ML or GM), that retail community
pharmacies pay. data.medicaid.gov hosts one CSV per calendar year that
concatenates all of that year's weekly releases (`As of Date`).

This recipe emits the `nadac_per_unit` column of **the first weekly release in
each calendar month, January 2022 to December 2026** (60 samples of about 25-29k
values each), as little-endian IEEE-754 float64. Rows stay in source order.

Realized build (2026-12-20): 60 samples, 1,690,451 values, 13,523,608 bytes,
24,893-30,574 values per sample, 0 dropped rows, every selected release 100%
in NDC-description order. Five annual SHA-256 hashes are recorded in
`manifest.toml`.

## Source and license

- DCAT metastore: `https://data.medicaid.gov/api/1/metastore/schemas/dataset/items?show-reference-ids=false`
- Annual CSVs (pinned by URL, size and MD5; see `manifest.toml`): 2022, 2023
  (12-27-2023 stamp), 2024 (12-25-2024), 2025 (12-31-2025), 2026 (12-16-2026
  snapshot). About 633 MB in total.
- License: each annual DCAT record has `"accessLevel": "public"` and
  `"license": "https://www.usa.gov/publicdomain/label/1.0/"` (US Government
  public domain). `download.sh` re-checks this every run.

## Scope choices

- **Years 2022-2026 only.** Row order splits the files into two regimes. The
  2013-2021 files are not ordered by NDC description: in the first 600 rows,
  0-4% of prices equal the previous row's. The 2022-2026 files are sorted by
  NDC description within each release: about 70-75% of prices equal the
  previous row's, because the NDCs of one drug group share one rate. That
  makes them a different compression regime, so only the sorted era is kept.
  build and verify check that at least 99% of adjacent rows in each release
  are in description order.
- **One release per month, not all ~260 weeks.** Consecutive weekly releases
  repeat most prices, because weekly updates touch only some groups and the
  monthly survey refreshes the rest. Taking the earliest `As of Date` of each
  month keeps the samples from being near-duplicates.
- **Width.** The values are DECIMAL(10,5). The schema range (up to
  99,999.99999, i.e. 9,999,999,999 in 1e-5 units) does not fit u32 fixed-point,
  and only a small share of values are binary32-exact, so float64 is kept.
- **Excluded:** `corresponding_generic_drug_nadac_per_unit` (a mostly empty
  derived sibling), NDC, dates, pricing unit and flags. The samples are not
  split by pricing unit: it is the same published field, with the same
  semantics and lattice.

## Pipeline

- `download.sh`: fetches the metastore and checks the license and identity of
  each of the 5 records. It then curl-resumes each CSV into a `.part` file,
  enforces the exact byte size and MD5, and runs
  `scripts/nadac.py validate-download`, which checks the header columns, at
  least 1,000,000 rows, at least 48 as-of dates, all dates in the file's year,
  at most 0.5% unparseable rows, and at least 20,000 rows per release.
- `build.sh`: finds columns by normalized header (header names drift between
  `NADAC_Per_Unit` and `NADAC Per Unit`) and parses dates written as
  MM/DD/YYYY or ISO. It groups rows by `As of Date` in stable source order: the
  2022 file splices the 02/09/2022 release into the middle of the 01/05/2022
  block, and the grouping undoes this. It then selects the earliest date per
  month and writes `samples/<id>/nadac_per_unit_f64/nadac_as_of_<date>.bin`,
  plus `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: makes an independent second pass with `csv.DictReader`, applies
  the same missing-value policy, and compares the bytes exactly. It also
  checks the index fields, sha256, the stored min/max, finite non-negative
  values, at least 1,000 distinct values per sample, a dynamic range of at
  least 1e4, and that the manifest totals match.

## Missing values

A row is dropped, and counted in the index field `dropped_rows`, if its
`nadac_per_unit` is blank, is not a plain non-negative decimal, or is not
finite. The run fails if any selected release drops more than 0.5% of its rows,
or if any `As of Date` cannot be parsed.

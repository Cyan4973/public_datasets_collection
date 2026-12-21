# MSHA Mines Quarterly Coal Production (short tons), 2000-2025, uint32

Quarterly coal production reported by US coal-mine operators to the Mine
Safety and Health Administration (MSHA Form 7000-2), per mine x extraction
subunit x calendar quarter, from the MSHA Open Government Data file
`MinesProdQuarterly.txt`. One little-endian `uint32` sample per calendar year
2000-2025, rows ordered by (MINE_ID, SUBUNIT_CD, CAL_QTR) within the year.

- Source page: https://arlweb.msha.gov/OpenGovernmentData/OGIMSHA.asp
- Resource: https://arlweb.msha.gov/OpenGovernmentData/DataSets/MinesProdQuarterly.zip
  (about 54.4 MB, one deflated member of 264 MB, refreshed weekly upstream)
- Field definitions: https://arlweb.msha.gov/OpenGovernmentData/DataSets/MineSProdQuarterly_Definition_File.txt
- License: US Government work, public domain (17 U.S.C. 105). DOL copyright
  page https://www.dol.gov/general/aboutdol/copyright: "Materials created by
  the federal government are generally part of the public domain and may be
  used, reproduced and distributed without permission."

## What is kept

The upstream table has one row per mine ID x subunit x calendar quarter,
holding `AVG_EMPLOYEE_CNT`, `HOURS_WORKED` and `COAL_PRODUCTION` (tons, Oracle
NUMBER(9)), plus `COAL_METAL_IND`. The sample holds `COAL_PRODUCTION` only:

- `COAL_METAL_IND = 'C'` only. Metal/non-metal operators (`'M'`, 88% of
  rows) are not required to report production.
- Extraction subunits only: 01 underground, 03 strip/quarry/open pit,
  04 auger, 05 culm bank/refuse pile, 06 dredge, 12 other mining.
- `CAL_YR` 2000-2025. The partial current year (2026) is dropped.

Non-extraction subunits (02 surface at underground, 17 independent shops or
yards, 30 mill/preparation plant, 99 office workers) are dropped. In the
whole file (2026-12-18 version) not one of their 195,057 coal rows has a
positive tonnage. They are blank in 2000-2002 (22,577 rows) and a structural
`0` from 2003. Keeping them would add about 57% not-applicable zeros whose
encoding changes in 2003, so these rows are dropped in every year. A positive
value on such a row is counted, and if more than 50 appear the build fails
(the subunit meaning would have changed upstream).

Zeros on extraction subunits are genuine non-producing quarters and are kept.

Contractor Employment/Production (Quarterly) is a separate reporting stream
and is not used. Hours and employee counts are other quantities and are not
collected.

## Realized output (authoring build, file Last-Modified 2026-12-18)

| year | values | zero frac | max |
|---|---|---|---|
| 2000 | 7,243 | 0.328 | 19,185,506 |
| 2001 | 6,683 | 0.265 | 19,574,246 |
| 2002 | 6,585 | 0.285 | 19,061,923 |
| 2003 | 6,557 | 0.340 | 20,713,401 |
| 2004 | 6,768 | 0.317 | 21,759,483 |
| 2005 | 7,316 | 0.340 | 23,116,231 |
| 2006 | 7,458 | 0.346 | 23,730,083 |
| 2007 | 7,269 | 0.351 | 24,695,888 |
| 2008 | 7,525 | 0.348 | 26,910,690 |
| 2009 | 7,616 | 0.384 | 26,074,489 |
| 2010 | 7,368 | 0.404 | 31,354,008 |
| 2011 | 7,375 | 0.380 | 28,695,174 |
| 2012 | 7,132 | 0.423 | 28,835,372 |
| 2013 | 6,684 | 0.461 | 29,664,283 |
| 2014 | 5,707 | 0.414 | 30,671,497 |
| 2015 | 5,339 | 0.463 | 30,245,955 |
| 2016 | 4,776 | 0.526 | 26,672,031 |
| 2017 | 4,544 | 0.483 | 27,813,485 |
| 2018 | 4,255 | 0.447 | 26,324,161 |
| 2019 | 3,940 | 0.437 | 24,179,515 |
| 2020 | 3,602 | 0.504 | 18,368,736 |
| 2021 | 3,313 | 0.485 | 17,731,412 |
| 2022 | 3,355 | 0.437 | 16,198,237 |
| 2023 | 3,427 | 0.437 | 16,925,059 |
| 2024 | 3,161 | 0.427 | 17,298,296 |
| 2025 | 2,902 | 0.436 | 17,396,197 |

Total: 26 samples, 147,900 values, 591,600 bytes, median 6,571 values per
sample. The overall zero fraction is 0.390, and 23.8% of values exceed 65,535.
The population is small (0.6 MB) because it is the complete US coal-mine
population over 26 years.

## Sample order

Upstream row order is not uniform. CAL_YR 2000-2002 (the first ~296k lines)
are sorted by (MINE_ID, SUBUNIT_CD, CAL_QTR): about 70% of adjacent kept rows
share a mine-subunit. CAL_YR 2003-2026 follow in an unordered export order:
0.0-0.2% of adjacent kept rows share a mine-subunit, and MINE_ID is
non-decreasing only about half the time. That order carries no information
and may change with the weekly refreshes.

Each sample therefore gathers the kept rows of one `CAL_YR` and sorts them by
the upstream key (MINE_ID, SUBUNIT_CD, CAL_QTR), compared numerically. The
key is unique within a year (duplicates are fatal), so the order is total and
deterministic. Sorting is a no-op on 2000-2002 and gives every year the same
serialization: blocks of up to four consecutive quarter values per
mine-subunit, in ascending mine ID then subunit. After sorting, 0.68-0.73 of
adjacent values share a mine-subunit in every year. Nothing is deduplicated
and no value changes. `build_report.json` records per year whether file
order already equalled key order (true only for 2000-2002 in the 2026-12-18
file) and the adjacent same-mine-subunit fraction before and after sorting.

## Reproducibility caveat

MSHA rewrites the zip weekly and publishes no checksum, so no sha256 is
pinned. `download.sh` records the served Last-Modified, ETag and
Content-Length (`downloads/<id>/upstream_headers.txt`) and the local sha256
(`downloads/<id>/SHA256SUMS`). `build.sh` copies them into
`index/<id>/build_report.json`. Instead of a pin, validation checks for a
single member named `MinesProdQuarterly.txt`, a full CRC inflate, the exact
header, more than 2,000,000 lines, the full row policy, and 1,500-12,000 kept
rows for every year 2000-2025. Late reports and revisions can shift historical
counts slightly. When they do, update `sample_count` and `total_size_bytes` in
the manifest from `build_report.json`. `verify.sh` enforces that they match.

## Scripts

- `download.sh`: HEAD for metadata, then a resumable curl into a `.part`
  file. A stale partial from an earlier weekly version is discarded. The file
  is then validated (`scripts/msha.py validate`).
- `build.sh`: runs the parser self-test on synthetic zips, then
  `scripts/msha.py build`.
- `verify.sh`: `scripts/verify_msha.py` re-derives each sample independently:
  whole-member read, its own CRC check, a byte-level field split, and its
  own per-year key sort, asserting strictly increasing keys. It compares bytes and checks the index (including min/max of the stored
  dtype), the year set, per-year bounds, constancy, single-value fill below
  80%, at least 100 distinct values per sample, presence of values above
  65,535, the floors and the manifest totals.

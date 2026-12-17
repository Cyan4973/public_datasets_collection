# BLS QCEW 2024 county total / UI-taxable quarterly wages (int64)

Administrative payroll totals from the U.S. Bureau of Labor Statistics
Quarterly Census of Employment and Wages (QCEW), 2024 NAICS-based quarterly
"by area" files. Each county member CSV lists every ownership x industry x
aggregation-level cell of the county, with the four quarters adjacent. Two
primary series are emitted per county:

| series | source column | meaning |
|---|---|---|
| `total_qtrly_wages_i64` | `total_qtrly_wages` | total wages paid in the quarter (USD) |
| `taxable_qtrly_wages_i64` | `taxable_qtrly_wages` | wages subject to state UI tax (USD) |

They are different quantities, not symmetric siblings. Taxable wages decay
within each Q1-Q4 run as workers reach the UI wage base, and they are 0 for
most government cells.

## Source and license

- Archive: `https://data.bls.gov/cew/data/files/2024/csv/2024_qtrly_by_area.zip`
  (414,158,609 bytes, Last-Modified 2025-09-02). This is the only file downloaded.
- Layout: https://www.bls.gov/cew/about-data/downloadable-file-layouts/quarterly/naics-based-quarterly-layout.htm
- License: U.S. Government work, public domain. The BLS copyright page
  (https://www.bls.gov/opub/copyright-information.htm) says "everything that
  we publish ... is in the public domain" and "You are free to use our public
  domain material without specific permission". BLS asks to be cited as the
  source.
- Access: www.bls.gov returns 403 to scripted clients. data.bls.gov serves the
  archive to a descriptive User-Agent. BLS's site policy
  (https://www.bls.gov/bls/pss.htm) reserves the right to block robots
  "that do not contain information that can be used to contact the owner".
  `download.sh` therefore sends
  `openzl-public-datasets-collection/1.0 (+https://github.com/facebook/openzl; ...)`.
  Set `BLS_USER_AGENT` to use your own contact information.

## Selection

- Members: county equivalents only, 3,143 members whose 5-digit code does not
  end in `000` (statewide or US000) or `999` (unknown county) and does not
  start with `72` or `78` (Puerto Rico and Virgin Islands). Codes with letters
  (C-coded MSAs/CSAs, USCMS/USMSA/USNMS) are excluded.
- Rows: only rows with an empty `disclosure_code` are kept.
  - `N` rows are confidentiality suppressions, published as 0. They are
    35-75% of the rows in small and mid-size counties; kept, they would make
    the series mostly zero filler.
  - `-` rows are placeholders for quarters with zero establishments: every
    field is 0.
  - Both kinds are dropped from both series, so the two series stay row-aligned.
- Samples: every county member is emitted, in both series, with no size
  threshold. The smallest county (Loving County, TX) keeps 12 disclosed rows;
  the median county keeps 1,025. Per-county row accounting (rows, kept,
  dropped `N`, dropped `-`) is in `index/<id>/build_report.json`.
- Not emitted:
  - employment levels, establishment counts and contributions: they stay in
    the 32-bit range;
  - `avg_wkly_wage`: derived;
  - `lq_*` and `oty_*`: derived ratios and changes;
  - all text columns.

## Conversion

`int()` on the decimal cell, stored unchanged as little-endian int64
(`array('q')`). Values keep the file's row order. There is no scaling,
differencing or reordering. Any blank or non-integer wage cell is fatal, even
in a dropped row.

Width: the dollar fields are unbounded integers. Large-county aggregates reach
about 1e11, so int32 overflows and int64 is the smallest native integer type
that holds them. Most cells are below 2^32, though. As built, 1,981 of
4,667,628 total-wage values (0.042%, in 140 counties) and 173 taxable-wage
values (0.0037%, in 45 counties) are at or above 2^32. The top three bytes of
every value are always zero. In practice this is mostly 32-bit-range data,
stored as int64 because the source column is unbounded.

## Integrity

`download.sh` resumes with curl into a `.part` file, then checks:

- the exact size;
- the end-of-central-directory record;
- a pinned sha256 of the central directory, which pins every member's name,
  size and CRC32;
- the entry count (4,452) and the county member count (3,143);
- a full parse of three county members.

It records the whole-file sha256 in `downloads/<id>/SHA256SUMS` and checks it
against the pinned value
`d42be9780722c6d2ed68cdce3a8ecf2021cee7efe636c7137cdf7daad2040c10`
(from the first download, 2026-12-16). Python's
`zipfile` checks each member's CRC32 as it is read during the build.

## Realized scope (build 2026-12-16)

- 3,143 county members were scanned and all 3,143 were emitted.
- Each series has 3,143 samples and 4,667,628 values (37,341,024 bytes).
  The primary total is 74,682,048 bytes.
- Values per sample: minimum 12 (Loving County, TX), median 1,025, maximum
  9,549.
- `total_qtrly_wages_i64`: zero share 0.69% (31,973 values); 1,981 values
  are at or above 2^32; the maximum is 129,688,688,848 (New York County, NY).
- `taxable_qtrly_wages_i64`: zero share 22.4% (1,047,279 values), mostly
  government cells; 173 values are at or above 2^32; the maximum is
  31,570,570,467 (King County, WA).

## Scripts

- `scripts/qcew.py`:
  - `selftest`: runs on a synthetic in-memory zip;
  - `validate`: used by `download.sh`;
  - `build`: streams members, never extracting the 4.6 GB of CSV text.
- `scripts/verify_qcew.py`: an independent re-derivation. It reads each member
  as a whole buffer and parses it line by line. It compares the sample bytes,
  index fields and min/max (computed from the stored int64 values) and checks
  that exactly all 3,143 county members are emitted in both series. It also
  rejects constant samples, any single value filling 80% or more of a series,
  floor violations and manifest total mismatches.

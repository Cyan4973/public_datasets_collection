# USAspending USDA financial-assistance federal action obligation (int64 cents)

One homogeneous signed int64 series: the `federal_action_obligation` of every
U.S. Department of Agriculture (toptier agency code 012) financial-assistance
prime transaction, from the USAspending.gov Award Data Archive "Full" files,
stored as exact US cents. One sample per fiscal-year archive, rows in the
published order.

## Source

- Portal: <https://www.usaspending.gov/download_center/award_data_archive>
- Files: `https://files.usaspending.gov/award_data_archive/FY<YYYY>_012_Assistance_Full_<YYYYMMDD>.zip`,
  regenerated monthly under a new date. `download.sh` resolves the current
  name per fiscal year with
  `POST https://api.usaspending.gov/api/v2/bulk_download/list_monthly_files/`
  `{"agency":14,"fiscal_year":<YYYY>,"type":"assistance"}` and takes only the
  single `FY<YYYY>_012_Assistance_Full` entry (never the `FY(All)_..._Delta` file).
- Each zip holds 1..n CSV parts `FY<YYYY>_012_Assistance_Full_<date>_<n>.csv`
  (1,000,000 rows max each), UTF-8, CRLF, RFC 4180 quoting, a pinned
  116-column header. `federal_action_obligation` is column 6 and
  `assistance_type_code` column 85.
- Definition (public data dictionary, `/api/v2/references/data_dictionary/`):
  "Amount of Federal government's obligation, de-obligation, or liability, in
  dollars, for an award transaction."
- The server sends `accept-ranges: none` and answers Range requests with 416.
  Downloads are whole-file with stall detection and fresh retries, never `-C -`.

## Scope (realized)

16 fiscal years: FY2007–FY2017 and FY2022–FY2026, about 2.36 GB of zips at
authoring (see `resources.tsv`). FY2018–FY2021, the four largest archives
(385, 399, 439 and 520 MB: the trade-aid and COVID farm-relief years), are
**not** taken so the download stays well under the 5 GB driver cap. The API
lists no USDA assistance archive before FY2007. FY2027 is still in progress
and is not taken.

## Filter

Kept: `assistance_type_code` ∈ {02 block grant, 03 formula grant, 04 project
grant, 05 cooperative agreement, 06 direct payment for specified use, 10
direct payment with unrestricted use, 11 other financial assistance}, plus the
newer FABS codes that appear in FY2015+ files: F001 GRANT, F002 COOPERATIVE
AGREEMENT, F006 DIRECT PAYMENT FOR SPECIFIED USE, F007 DIRECT PAYMENT WITH
UNRESTRICTED USE and F010 OTHER FINANCIAL ASSISTANCE.

Dropped and counted per code:
- 07 direct loan, 08 guaranteed/insured loan, 09 insurance, F003 DIRECT LOAN
  and F004 LOAN GUARANTEE. For these types the obligation field holds loan
  subsidy cost or liability, not grant or payment funds.
- F009 SALE, EXCHANGE, OR DONATION OF PROPERTY AND GOODS, which is non-cash
  (2 rows in total).
- `-1`, published as "NOT SPECIFIED" (117 rows in FY2008, 1 in FY2009).

The data dictionary does not define the F-codes, so each one is mapped by the
`assistance_type_description` published in the same row. Both build and
verify check that description verbatim on every F or `-1` row, and any
mismatch is fatal. Any other code (including the unseen F005 and F008) is
fatal. Blank codes are dropped and counted; none were seen. Single-digit codes
would be zero-padded and counted; none were seen.

Realized totals over 16 years: 21,666,390 data rows, with 0 malformed rows, 0 blank codes, 0 zero-padded codes and 0 blank amounts on kept rows.

| Code | Rows | Kept or dropped |
| --- | --- | --- |
| 02 | 991 | kept |
| 03 | 141,328 | kept |
| 04 | 343,560 | kept |
| 05 | 74,164 | kept |
| 06 | 8,445,085 | kept |
| 10 | 9,319,911 | kept |
| 11 | 1,776,696 | kept |
| F001 | 2,898 | kept |
| F002 | 1,170 | kept |
| F006 | 13,436 | kept |
| F007 | 57,216 | kept (all FY2026) |
| F010 | 2,531 | kept |
| 07 | 800,057 | dropped |
| 08 | 671,061 | dropped |
| 09 | 9,065 | dropped |
| F003 | 2,777 | dropped |
| F004 | 4,324 | dropped |
| F009 | 2 | dropped |
| -1 | 118 | dropped |

That leaves 20,178,986 kept values. Per-year counts are in the sample index
and in `filtered/<id>/ingest_stats.json`.

Per-year realized values. The negative share varies by era: 0.3–1% in
FY2007–FY2011 and FY2016, 3–9% in the other years. Every year has negatives
and values with |v| ≥ 2^31.

| FY | Values | Neg % | \|v\|≥2^31 | FY | Values | Neg % | \|v\|≥2^31 |
|---|---|---|---|---|---|---|---|
| 2007 | 34,915 | 0.66 | 34 | 2015 | 663,026 | 7.02 | 422 |
| 2008 | 43,761 | 0.94 | 53 | 2016 | 825,104 | 0.99 | 477 |
| 2009 | 114,359 | 3.03 | 131 | 2017 | 853,112 | 7.99 | 417 |
| 2010 | 1,665,451 | 0.29 | 505 | 2022 | 3,043,890 | 3.62 | 1,174 |
| 2011 | 1,542,627 | 0.43 | 499 | 2023 | 2,066,060 | 4.85 | 1,172 |
| 2012 | 1,089,875 | 2.91 | 452 | 2024 | 1,498,008 | 8.70 | 1,085 |
| 2013 | 1,167,449 | 5.65 | 378 | 2025 | 2,619,274 | 4.91 | 1,170 |
| 2014 | 1,100,455 | 5.84 | 398 | 2026 | 1,851,620 | 4.19 | 1,155 |

Output: 16 samples, 161,431,888 bytes. Minimum −200,000,000,000 cents
(FY2023); maximum 760,178,678,713 cents (FY2015).

## Conversion

`zipfile` → CSV parts in numeric part order → `csv.reader(strict=True)` →
header must equal the pinned 116 names → `Decimal(token) * 100` with an
integrality check → `array('q')`, written little-endian. Zeros and negatives
(de-obligations) are kept. There is no sorting and no deduplication. Only the
amount column is written. Recipient names and every other text field are never
emitted.

## Missing values

- A row with a field count other than 116 is malformed. It is dropped and
  counted, and the build fails if more than 0.01% of a year's rows are
  malformed.
- A blank amount on a kept row is dropped and counted. The build fails if more
  than 1% of kept rows have a blank amount.
- An amount that is not plain decimal text, or that has fractional cents,
  fails the build.

## Verification

`verify.sh` re-derives every sample independently:

- its own ZIP central-directory and ZIP64 parse, with raw zlib inflate and
  CRC-32 and length checks
- latin-1 decoding, with columns found by header name
- a string-arithmetic cents parser instead of Decimal

It then compares every value and every filter, missing and malformed count
with the index. It rejects degenerate samples (fewer than 1000 values, fewer
than 500 distinct values, or one value filling more than 50%). The series must
contain negatives and at least one |value| ≥ 2^31; years that lack either are
reported. Finally it checks the manifest `sample_count` and `total_size_bytes`
against the output.

## Refresh semantics

USAspending regenerates the archives every month, and late corrections can
change a few rows. The exact objects used are recorded in
`downloads/<id>/provenance/FY<YYYY>.json` (name, size, ETag, Last-Modified,
sha256, member CRCs) and in the index (`source_zip`, `source_sha256`). A newer
regeneration is treated as a refresh: `download.sh` replaces the older zip,
and the manifest totals must then be refreshed.

## License

The data is a U.S. Government work (17 U.S.C. 105), recorded as
`LicenseRef-USGov-PD`, the same basis as the accepted FEC and IRS recipes.
The data.gov catalog lists the publisher as the Bureau of the Fiscal Service
(Department of the Treasury), with access level "public" and a null license
field. The usaspending-api code is CC0. That is context only; it does not
license the data.

## Scripts

- `download.sh`: resolves each year, downloads it, validates it and writes
  provenance (curl only)
- `build.sh` → `scripts/usasp.py build`
- `verify.sh` → `scripts/usasp_verify.py`
- `resources.tsv`: the fiscal-year list, with names, sizes and ETags at
  authoring (informational, because the archives are regenerated)

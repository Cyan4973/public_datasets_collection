# ec_eutl_unit_transfer_amount_u32

EU Emissions Trading System, European Union Transaction Log (EUTL) public
transaction extract: the `AMOUNT` of every line of every non-ESD registry
transaction, i.e. the number of units (EUA, EUAA, CER, ERU, AAU, tCER, ...;
1 unit = 1 tCO2e) moved from one registry account to another. Lines of sovereign Kyoto units
(plain AAU, RMU) are excluded (see Scope). One sample per `TRANSACTION_DATE`
year 2005-2023, in published file order within the year, stored as
little-endian `uint32`.

Realized: 19 samples, 2,201,396 values, 8,805,584 bytes.

## Source and license

- Discovery API: `https://union-registry-data.ec.europa.eu/api/data-download`
  (Commission Union Registry public website). The JSON entry named
  `Transactions` points at the current zip:
  `https://climate.ec.europa.eu/document/download/6be60240-c5ec-4389-a78a-b5a16d6b9849_en?filename=transactions_eutl_2026.zip`
  (41,525,361 bytes, sha256
  `b19060b8df7c7053b4e8486f98e8fe47f67d4fc11bbb878ce145c4c4d273dcb2`, pinned
  from the 2026-12-21 driver download).
- Extract date 2026-10-06. README.txt in the zip says so, and the member name
  `transactions_EUTL_PUBLIC_NOTESD_20261006.csv` carries the same date.
- License: CC BY 4.0, under the European Commission reuse policy (Commission
  Decision 2011/833/EU). The Commission legal notice
  <https://commission.europa.eu/legal-notice_en> (fetched 2026-12-21) says:
  "Unless otherwise indicated (e.g. in individual copyright notices), content
  owned by the EU on this website is licensed under the Creative Commons
  Attribution 4.0 International (CC BY 4.0) licence. This means that reuse is
  allowed, provided appropriate credit is given and changes are indicated."
  The extract has no separate copyright notice. The climate.ec.europa.eu pages
  render client-side and come back empty to curl, so this europa.eu-wide
  notice is the rights evidence.
- Attribution: European Commission, DG CLIMA, EUTL public data, transactions
  extract of 2026-10-06. The change made here is that only the AMOUNT column is
  kept, split by year.

## Zip layout (pinned in `scripts/pins.json`)

| member | method | CRC32 | uncompressed |
|---|---|---|---|
| README.txt | 14 (LZMA) | b82d9848 | 719 |
| transactions_EUTL_PUBLIC_ESD_20261006.csv | 14 | 3f9bced1 | 739,157 (not used) |
| transactions_EUTL_PUBLIC_NOTESD_20261006.csv | 14 | 2da1d91b | 1,528,479,625 |

README.txt states that the NOTESD file "holds 2,210,346 lines (not counting the
header line) for 1,368,126 distinct transactions". A transaction is split into
several lines by originating registry, unit type, supplementary unit type,
original period, LULUCF code, project, track and expiry date. The CSV is UTF-8,
fully quoted for strings, with 67 columns ending in `TRACK, EXPIRY_DATE,
AMOUNT`. The card said 66 columns; the probe found 67.

## Pipeline

- `download.sh` fetches the data-download JSON and requires its `Transactions`
  URL to equal the pinned URL. It then downloads the zip with curl (`-C -`,
  stall-based abort) and checks the pinned size, the central directory
  (names, method 14, CRC32, sizes), the README line-count sentence and extract
  date, and the NOTESD header. Finally `zipfile.testzip()` decodes every member
  in full and checks CRC32. Any mismatch is fatal, which means upstream published
  a new extract and the pins must be reviewed. The sha256 is pinned too
  (checked by download.sh and build.sh) and also written to
  `downloads/<id>/SHA256SUMS`.
- `build.sh` streams the NOTESD member (stdlib `zipfile` ZIP_LZMA →
  `io.TextIOWrapper(utf-8, newline='')` → `csv.reader`, so quoted names and
  addresses with commas or newlines are handled). It looks up `AMOUNT` and
  `TRANSACTION_DATE` by header name and writes
  `samples/<id>/amount_u32/eutl_notesd_<YEAR>.bin`, plus `index/<id>/samples.jsonl`
  and `index/<id>/build_report.json` (per-year counts, empties, zeros, median,
  max, distinct values, share above 65,535, sha256, and status, unit-type and
  transaction-type counts).
- `verify.sh` re-derives everything without zipfile. It parses the EOCD and
  local header itself, decodes the raw LZMA1 stream with
  `lzma.LZMADecompressor(FORMAT_RAW)`, checks CRC32 and size itself, and
  re-parses the CSV. It then compares bytes and index fields and checks the row
  count, constancy, < 80% single-value fill, >= 5% of values above 65,535,
  floors, the 1 GB cap and the manifest totals.

## Scope: sovereign Kyoto units excluded

The first full build found 3 AMOUNT lines above uint32. All of them were
`AAU - Assigned Amount Unit` with supplementary type
`No supplementary unit type`: (2008, type 1-0), (2021, 10-0) and (2023, 5-0),
up to 15,813,089,338. Plain AAU (8,751 lines) and `RMU - Removal Unit`
(199 lines) are Kyoto Protocol units held by states (national assigned
amount issuance, carry-over, cancellation and retirement), a different regime
from the units ETS participants move. Lines matching either rule
(`exclude_units` in `scripts/pins.json`) are skipped, with the counts
pinned (8,751 / 199). Nothing is clipped or widened.

Phase-2 EU allowances are also labelled `AAU - Assigned Amount Unit`, but they
carry the supplementary type "Allowance issued for the 2008-2012 period and
subsequent 5-year periods and is converted from an AAU". There are 1,046,480
such lines, with a maximum of 2,257,795,030, which fits. They are **kept**.

Kept lines by unit type:

| unit type | lines |
|---|---|
| EU/CH allowances (all phases) | 1,818,465 |
| CER | 328,288 |
| ERU (from AAU and from RMU) | 54,401 |
| tCER | 242 |
| **total** | **2,201,396** |

The public log stops at 2023, because transactions are published with a
three-year lag. The year set 2005-2023 is pinned.

## Realized samples

| year | values | median | max |
|---|---|---|---|
| 2005 | 14,163 | 11,118 | 1,496,999,990 |
| 2006 | 57,762 | 10,000 | 669,211,305 |
| 2007 | 44,741 | 14,585 | 498,883,742 |
| 2008 | 147,281 | 9,375 | 2,257,795,030 |
| 2009 | 545,373 | 8,000 | 1,028,482,840 |
| 2010 | 338,908 | 6,772 | 219,083,503 |
| 2011 | 122,283 | 10,000 | 231,687,176 |
| 2012 | 112,003 | 12,073 | 204,000,000 |
| 2013 | 107,486 | 13,832 | 178,213,323 |
| 2014 | 108,846 | 11,306 | 89,450,000 |
| 2015 | 95,987 | 10,000 | 98,052,000 |
| 2016 | 57,861 | 13,899 | 127,204,000 |
| 2017 | 55,066 | 13,498 | 111,943,000 |
| 2018 | 59,211 | 14,838 | 91,483,602 |
| 2019 | 62,352 | 11,562 | 111,603,663 |
| 2020 | 68,623 | 11,205 | 110,647,552 |
| 2021 | 76,406 | 8,000 | 63,432,000 |
| 2022 | 70,053 | 10,000 | 73,797,325 |
| 2023 | 56,991 | 9,322 | 51,792,975 |

- No AMOUNT is empty or zero.
- 14.2% of all values are above 65,535.
- The median sample has 70,053 values.
- All kept rows have status `Completed`.

## Breadth (zlsim strict_v2, 2026-12-21)

The verdict is OK and not redundant. The nearest neighbour is
`sec_cns_fails_to_deliver_balance_shares_u32` (SEC fails-to-deliver share
quantities):

- feature distance 0.161 (threshold 0.15);
- compression loss 0.025 (threshold 0.05);
- c_top3 0.043 (threshold 0.10).

So the two compress alike, and only the feature distance keeps them apart. The
next neighbours are much farther: USGS pesticide use u32 at 0.306 and Wikimedia
TTFB u32 at 0.321. The USDA RMA liability family is at 0.417.

## Missing values and range

- An empty `AMOUNT` is dropped and counted per year. None appeared in the
  59,433-line probe.
- `0` is kept.
- The following are fatal, with no clipping and no widening:
  - a non-decimal, signed or fractional AMOUNT, or an AMOUNT above 4,294,967,295;
  - a malformed date, or a year outside 2004-2026;
  - a row with a field count other than 67;
  - a row total other than 2,210,346;
- excluded sovereign-unit counts other than the pins, or a year set other than
  2005-2023.
- If a kept line's AMOUNT overflows uint32, build prints the offending
  (year, TRANSACTION_TYPE, UNIT_TYPE_DESCRIPTION) groups and fails. This
  happened for plain AAU and led to the Scope rule above.

## Personal data

The source publishes account holder names, account IDs and addresses under the
EU Registry Regulation. Only `AMOUNT` is emitted. The year of `TRANSACTION_DATE`
is used only to partition. The scripts never store, print or log any name,
account or address field. The reports contain only transaction-type, unit-type
and status category counts.

## Probe evidence (2026-12-21, author phase, 2 MiB prefix)

- A range GET of the first 2 MiB of the zip, decoded with raw LZMA1, gave 59,433
  lines. All have status `Completed`. Years in the prefix run from 2009 to 2023,
  and the rows are not date-sorted. Unit types are Non-Kyoto Unit (52,643),
  ERU (6,753) and tCER (37).
- AMOUNT in that prefix: median 13,926, 23.4% above 65,535, maximum 82,301,137,
  no zeros or empties. The most frequent values are 10,000, 50,000, 5,000,
  100,000, 20,000, 1,000 and 1.
- The build reader (zipfile) and the verify reader (raw LZMA) agree exactly on a
  synthetic LZMA zip that wraps the real prefix.

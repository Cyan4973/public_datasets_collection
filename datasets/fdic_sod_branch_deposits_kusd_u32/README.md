# fdic_sod_branch_deposits_kusd_u32

FDIC Summary of Deposits (SOD): the deposits booked at every branch office of
every FDIC-insured institution as of June 30, one sample per survey year
1994-2026 (33 samples). Values are `DEPSUMBR` in whole thousands of US dollars,
stored as little-endian `uint32`. Rows are sorted by (institution `CERT`,
branch number `BRNUM`).

## Source and license

- API: `https://api.fdic.gov/banks/sod` (FDIC BankFind Suite; docs at
  <https://api.fdic.gov/banks/docs/>). Anonymous, no key. The old host
  `banks.data.fdic.gov` redirects here.
- License: U.S. public domain. FDIC's DCAT catalog
  <https://www.fdic.gov/data.json> (fetched 2026-12-20), dataset "Branch Office
  Deposits", distribution "Branch Office Deposits API" (accessURL
  `https://api.fdic.gov/banks/sod`), declares
  `"license": "https://www.usa.gov/publicdomain/label/1.0/"` and
  `"rights": ["This distribution is publicly accessible. It may be copied,
  published, distributed, transmitted, cited, and adapted consistent with the
  stated license."]`.

## How the download works

The API caps each request at `limit=10000` rows. Offset paging is not
deterministic here: `sort_by=ID` is rejected ("No mapping found for [ID]"), and
`sort_by=CERT` has ties inside each bank, so rows can be duplicated or dropped
at page edges. The recipe therefore never pages. Each survey year is split into
CERT ranges of at most 10,000 rows, and each range is fetched in one request:

```
https://api.fdic.gov/banks/sod?filters=YEAR%3A<y>%20AND%20CERT%3A%5B<lo>%20TO%20<hi>%5D&fields=CERT%2CBRNUM%2CDEPSUMBR&limit=10000&offset=0&format=json
```

JSON output is used rather than CSV so that `meta.total` and the rows come from
the same response. (The CSV output adds an `ID` column and puts the columns in
the order `BRNUM,CERT,DEPSUMBR`.)

`scripts/discover.py` (curl and `limit=0` count queries) generated the pins:

- `scripts/years.tsv`: the row total for each year 1994-2026. YEAR 1993 and 2027
  return 0 rows. The year totals add up to the API grand total of 2,898,836
  (index `sod_1789738734553`, created 2026-09-18).
- `scripts/shards.tsv`: one line per (year, cert_lo, cert_hi, expected_rows),
  from bisecting CERT over [0, 99999] until each shard holds at most 10,000
  rows. That gives 599 shards (13-24 per year, 2-9,985 rows each). Every
  shard count was then re-queried directly.

For each shard, `download.sh` checks that:

- the response echoes the expected filter;
- `meta.total` and the number of rows both equal the pin;
- each row's fields are exactly `CERT, BRNUM, DEPSUMBR, ID`, and the three
  numbers are integers;
- CERT is inside the shard range and BRNUM >= 0;
- `ID` splits into three decimal parts equal to (YEAR, CERT, BRNUM) as integers
  (in the 2022 survey, part of the rows have a zero-padded CERT, e.g.
  `2022_00014_0`: 42,277 of 79,172 rows in the pinned shards. Other years,
  2023-2026 included, are unpadded, e.g. `2023_628_0`);
- (CERT, BRNUM) is unique;
- `0 <= DEPSUMBR <= 2^32-1`.

It then checks that each year's rows add up to the pinned year total. Any count
drift is fatal: if FDIC revises the data, rerun `discover.py` and update the
pins. Requests are paced 0.5 s apart. Existing valid shards are skipped on
rerun. The shards total about 238 MB of JSON (about 82 bytes per row).

## Build

For each year, `scripts/sod.py build` concatenates the shards, sorts them by
(CERT, BRNUM) as integers, and writes `DEPSUMBR` as `array('I')` LE to
`samples/fdic_sod_branch_deposits_kusd_u32/depsumbr_kusd_u32/sod_<YEAR>.bin`.
Every row is kept. Per-year statistics go to `index/<id>/build_report.json`.

Missing values: none are expected. On 2026-12-20 the queries `NOT DEPSUMBR:*`
and `DEPSUMBR:[* TO -1]` both returned 0 rows. A null, non-integer, negative or
over-range value is fatal. Zeros are real reported values for offices that hold
no deposits, and they are kept (2,392 of the 77,770 rows in 2023).

## Verify

`scripts/verify_sod.py` uses its own reader: a dict keyed by (CERT, BRNUM) and
`struct.pack('<I')`. It re-derives every sample byte for byte and checks:

- the index fields and sha256;
- the exact 1994-2026 year set and the pinned totals;
- no constant sample, no single value above 80% fill, at least 30% distinct
  values, and at least 5% of values above 65,535;
- the floors, the 1 GB cap, and the manifest totals.

## Scope

- 33 samples, 2,898,836 values, 11,595,344 bytes. Samples range from
  75,859 (2026) to 99,550 values.
- The content is heavy-tailed. Across all years 29.1% of values are above
  65,535: 13.1% in 1994, rising to 58.4% in 2026. So the upper bytes of
  `uint32` are genuinely used. 3.9% of all values are zeros.
- Within an institution, the main office (BRNUM 0) holds the largest value in
  77-87% of multi-office institutions: 7,173 of 8,230 in 1994, falling to
  2,718 of 3,515 in 2026. This is checked against the downloaded shards.
- The yearly maximum grows from 14,277,594 in 1994 to 759,452,554 in 2026, the
  overall maximum. It is not always a main office. Checked against the shards,
  with the office names and BKMO from small API probes:
  - 1994-2004 and 2012-2014: a main office (BRNUM 0). This is Citibank
    (CERT 7213) in 1994, 2002-2003 and 2012-2014. It is CERT 628 in 1995,
    1997-2000 and 2004, CERT 624 in 1996, and CERT 27374 in 2001.
  - 2005-2011 and 2015-2018: JPMorgan Chase (CERT 628) branch BRNUM 3586, a
    New York branch with BKMO=0. It is named "Park Avenue Branch" in 2010 and
    "Madison And 48th St Branch" in 2017.
  - 2019-2026: CERT 628 branch BRNUM 544, "Madison And 47Th St Branch", New
    York, with BKMO=0. It holds 593,070,013 in 2023 and 759,452,554 in 2026.
  - CERT 628's main office (BRNUM 0, Columbus OH, BKMO=1) reports 0 in every
    year from 2005 to 2026.
- `CERT` and `BRNUM` are opaque identifiers. They are used only for ordering
  and uniqueness checks, and are not emitted.

## Nearest relatives / risks

- `census_cbp_county_naics_annual_payroll_kusd_u32` is also a heavy-tailed
  uint32 in $1,000 in administrative order. It holds payroll in a nested
  county x NAICS hierarchy, whereas this recipe holds a balance-sheet amount per
  branch. Strict v2 may still judge the two close on bytes.
- The data is annual and revisable. The pins describe the index as served on
  2026-12-20.

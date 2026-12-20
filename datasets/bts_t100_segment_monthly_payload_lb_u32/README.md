# BTS T-100 Segment monthly available payload (pounds), UInt32

US DOT Bureau of Transportation Statistics (BTS), TranStats database
"Air Carrier Statistics (Form 41 Traffic) - All Carriers", table
**T-100 Segment (All Carriers)** (`T_T100_SEGMENT_ALL_CARRIER`). Each row
covers one carrier, one non-stop segment (origin, destination), one aircraft
type, configuration and service class, in one month. `PAYLOAD` is the
available payload capacity of all departures performed on that segment, in
pounds. It is the per-aircraft payload times the number of departures, so the
values form a lattice of aircraft capacities times departure counts.

- Series: `payload_lb_u32`, uint32 little endian, one sample per data year
  1990-2025 (36 samples).
- Rows kept: U.S. carriers only (`DATA_SOURCE` `DU` or `IU`). Foreign-carrier
  rows report `PAYLOAD` = 0 in early years (in 1990, all 30,424 of them are 0).
  Keeping them would mix a not-collected placeholder into the stream.
- Order inside a sample: `UNIQUE_CARRIER, ORIGIN, DEST, AIRCRAFT_TYPE,
  AIRCRAFT_CONFIG, CLASS, DATA_SOURCE, MONTH, PAYLOAD`. This keeps each
  carrier's routes together and each segment's run of months contiguous.
- License: US Government work, public domain (17 U.S.C. 105).

## Acquisition

T-100 has no static bulk file (it is absent from `transtats.bts.gov/PREZIP/`).
`download.sh` therefore drives the ASP.NET form at
`DL_SelectFields.aspx?gnoyr_VQ=FMG&QO_fu146_anzr=Nv4%20Pn44vr45`. For each year:

1. GET the form with a fresh cookie jar.
2. `scripts/form_fields.py` extracts `__VIEWSTATE`, `__VIEWSTATEGENERATOR` and
   `__EVENTVALIDATION`. It checks that every requested checkbox exists and
   that the year is offered, then writes a curl `--config` file.
3. POST with the columns `YEAR MONTH UNIQUE_CARRIER ORIGIN DEST AIRCRAFT_TYPE
   AIRCRAFT_CONFIG CLASS DATA_SOURCE PAYLOAD`, plus `cboYear=YYYY`,
   `cboPeriod=All`, `cboGeography=All` and `chkDownloadZip=on`.
4. Require `Content-Type: application/zip`. Then `scripts/validate_year.py`
   checks:
   - the zip members and their CRCs
   - the exact header set
   - YEAR, and that all 12 months are present
   - PAYLOAD matches `^\d+\.\d\d$` and is below 2^32, and at most
     max(25, 0.01% of rows) values have nonzero hundredths
   - DATA_SOURCE takes only known values
   - row-count plausibility: at least 100k rows, of which at least 80k are
     U.S.-carrier rows
5. Compute a canonical sha256 of the rows, sorted, in a fixed column order.
   It does not depend on the zip name, zip timestamps, or the server's row
   and column order. Compare it with the pin in `resources.tsv`, and record it
   in `downloads/<id>/canonical_sha256.tsv`.

Requests are spaced and retried up to 6 times, each retry with a fresh form.
A pin mismatch (an upstream revision) is fatal unless `T100_ALLOW_REVISION=1`.
1990 was pinned from two identical probe fetches on 2026-12-20. The other 35
years were pinned from the full download of 2026-12-20 (36 zips, 90,709,310
bytes).

## Realized output (2026-12-20)

36 samples, 12,603,269 uint32 values, 50,413,076 bytes. Each year has between
195,286 values (1991) and 517,739 (2025). 2002 has one row dropped as
non-integer (see below). Row counts jump in 2002 (283k -> 427k source rows),
when small certificated and commuter carriers start appearing in T-100.

## Non-integer payload anomaly

PAYLOAD is integer pounds written with a `.00` suffix. The first full run
found exactly one exception: 2002, line 153,276, carrier 6C, WLK-OTZ, aircraft
type 035, September, `22132.50`, out of 426,920 rows. It was identical on all 6
retries, so it is a source value, not a transfer error. Build and verify drop
U.S.-carrier rows whose PAYLOAD has nonzero hundredths (rounding would
invent a value) and record the count per year as
`non_integer_payload_rows_dropped`. The canonical sha still covers every row.
A year with more than max(25, 0.01% of rows) such values fails download,
build and verify.

## Build and verify

- `build.sh` (`scripts/build.py`): reads each local zip with the `csv` module,
  filters, sorts by tuple key, and writes uint32 with `array('I')`. It writes
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` (`scripts/verify.py`) uses an independent path: a plain `\r\n` /
  `,` splitter (quoted fields are rejected), a separator-joined string sort
  key, and `struct` packing. It checks:
  - every sample matches byte for byte
  - index fields: counts, min/max, sha256
  - the canonical shas in the download ledger
  - manifest `sample_count` and `total_size_bytes`
  - the floors
  - degeneracy: it rejects a sample with fewer than 1,000 values, fewer than
    1,000 distinct values, one value at 50% or more, or fewer than 20% of
    values above 65535 (width honesty)

## Probe facts (2026-12-20)

1990: 227,311 rows, 196,887 U.S.-carrier rows, 584 U.S. zeros, maximum
21,253,002, 43,730 distinct values, 78.9% of values above 65535. A scout probe
of 2019 (four columns) returned 487,923 rows with maximum 44,286,000.

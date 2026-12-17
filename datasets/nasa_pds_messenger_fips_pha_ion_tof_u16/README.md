# MESSENGER EPPS/FIPS pulse-height-analysis ion time-of-flight codes (uint16)

Raw time-of-flight (TOF) channel codes of every ion event analysed by the
MESSENGER Fast Imaging Plasma Spectrometer (FIPS, part of EPPS) in Mercury
orbit. Source: NASA PDS PPI Node, data set
`MESS-E/V/H/SW-EPPS-2-FIPS-RAWDATA-V2.0`, daily PHA EDR tables
`DATA/FIPS_PHA/<year>/<ddd_ddd_MON>/FIPP_PyyyydddEDR_V1.DAT` (fixed 38-byte
big-endian rows, structure in `LABEL/FIPS_PHA.FMT`).

## Scope

- Mercury-orbit phase only: products from 2011 DOY 084 (first product after
  orbit insertion on 2011-03-18) to 2015 DOY 120, which is 1,484 daily products.
- Stubs listed below 100 KiB are dropped (3 products), leaving 1,481. The
  recipe keeps every 12th, starting with the first: **124 daily products**,
  2011-03-26 .. 2015-04-26, all labelled `MERCURY ORBIT` .. `MERCURY ORBIT YEAR 5`.
- Download: 1,668,952,520 bytes (DAT 1.8–75.8 MB, median 10.8 MB, plus labels
  and the FMT). Whole files are fetched because there is no server-side column
  projection.
- Output: 124 samples, 43,913,518 values, 87,827,036 bytes.

## Series

| series | role | content |
|---|---|---|
| `fips_pha_time_of_flight_u16` | primary | `TIME_OF_FLIGHT` (column 7, START_BYTE 23, 4-byte MSB unsigned) of every row, in file order, one sample per daily product, little-endian uint16 |

The code is 11-bit (0..2047). Every value is checked on every row, so
narrowing the 4-byte source field to uint16 loses nothing. Probes put the
proton peak near 65–75 channels; the peak moves with the E/q step of each
~1-minute sweep. Realized output (124 samples, 43,913,518 values): range
46..2047 with 1,986 distinct codes, quantiles p10/p50/p90/p99 = 65/75/223/1682.
Overall 8.98% of values exceed 255. Per sample the share above 255 runs from
1.3% to 69.8%, with a median of 3.7%, and 2047 is reached in most days. The
first sample (2011-03-26, scan type 0 only) has a high-TOF-heavy distribution
(min 121, 33% above 255). Per-sample maximum, distinct count and share above
255 are in the index; the totals are in `build_summary.json`.

These columns are left out on purpose:
- `STEP_NUM`, `PRIORITY_DECIMATION` and `FIPS_SCANTYPE` are different
  quantities or mode flags.
- `X` and `Y` are derived positions.
- `WEDGE`, `STRIP` and `ZIGZAG` are mostly the 9999 NA sentinel.
- `MET` is a timestamp.

Per-sample index metadata records the MET range, MET back-steps, scan-type
counts, distinct values and the fraction above 255.

## Missing values

`TIME_OF_FLIGHT` has no documented fill value; the FMT uses 9999 as NA only
for the position and anode columns. Any TOF value above 2047, the 9999
sentinel included, is fatal in both build and verify. Nothing is filtered or
remapped.

## Scripts

- `discover.sh` resolves the plan and writes `sources.tsv`. It is
  metadata-only and not run by the driver. It reads the year listings, then
  the month listings (directory names are discovered, never hard-coded), the
  selected labels, and `CHECKSUM.TXT` for the MD5s.
- `download.sh` validates the pinned plan (sha256 of `sources.tsv`, URLs,
  sizes). It then fetches the FMT, the labels and the DATs with resumable curl
  into `.part` files, checks each file's size and MD5 against `CHECKSUM.TXT`,
  and validates the FMT layout and every label (`FILE_RECORDS == ROWS ==
  size/38`, `FIPS_PHA.FMT`, data set ID, Mercury-orbit phase).
- `build.sh` (`scripts/fips_pha.py`) decodes with `struct.iter_unpack` and
  writes the samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/build_summary.json`.
- `verify.sh` (`scripts/verify_fips_pha.py`) re-derives every sample with an
  independent strided-byte decoder and byte-compares it with the output. It
  also re-checks MD5s, labels, FMT, index fields and manifest totals, and
  rejects degenerate samples (fewer than 50 distinct values, or one value
  above 80%) and duplicates.

## License

NASA PDS public archive data under the NASA SMD open scientific data policy
(https://science.nasa.gov/researchers/science-data/science-information-policy/).
This is the same rights basis as the accepted MESSENGER NS and GRS recipes.

## Risks

- Width honesty: most events are protons below 256, but the 11-bit tail is
  genuine.
- Strict v2 neighbours are likely the MESSENGER NS pulse heights, LRO CRaTER
  and NICER PI event streams.

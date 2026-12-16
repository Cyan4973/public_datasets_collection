# NESO Great Britain system frequency, 1 s, monthly files (integer mHz, uint16)

This recipe collects the electrical frequency of the Great Britain synchronous
power system, as published by NESO (National Energy System Operator, formerly
National Grid ESO). NESO publishes it on its CKAN data portal as "System
Frequency" (`system-frequency-data`), one file per calendar month with one
reading per second and 0.001 Hz resolution. The recipe keeps January and July of
every year from 2014 to 2026, except three months whose values sit on a coarser
2.5 mHz lattice (see "Resolution regime" below).

- Source page: https://www.neso.energy/data-portal/system-frequency-data
- API: `https://api.neso.energy/api/3/action/package_show?id=system-frequency-data`
  (155 monthly resources, 2014-01 to 2026-11, at probe time 2026-12-16)
- License: NESO Open Data Licence v1.0, based on OGL v3.0
  (https://www.neso.energy/data-portal/neso-open-licence). `package_show` reports
  `license_id = "ESO"` and `license_title = "NESO Open Data Licence"`.
  `download.sh` re-checks both on every run. The licence grants a "worldwide,
  royalty-free, perpetual, non-exclusive licence" to "copy, publish, distribute
  and transmit", "adapt" and "exploit the Information commercially and
  non-commercially". The one condition is attribution: **"Supported by National
  Energy SO Open Data"**.
- Access: anonymous HTTPS. Resource URLs return a 302 to presigned Cloudflare R2
  URLs. HEAD returns 403 after the redirect, so liveness is checked with a
  one-byte range GET.

## Scope

There are 23 pinned monthly files, listed in `sources.tsv`:

- 2014-01, 2014-07, 2015-01, 2015-07, 2016-01, 2016-07, 2017-01, 2017-07
- 2019-07, 2020-01, 2020-07, 2021-01, 2021-07, 2022-01, 2022-07, 2023-01, 2023-07
- 2024-01, 2024-07, 2025-01, 2025-07, 2026-01, 2026-07

Of these, 21 are plain CSVs. Two (2020-07 and 2021-07) are single-member
deflate ZIPs holding the same CSV. The download is 1,695,883,829 bytes in total,
plus a roughly 50 KB `package_show` JSON.

- Each month has about 2.68 M values (31 days × 86,400 s, less any gaps).
- The expected primary output is about 61.6 M uint16 values, at most
  123,206,400 bytes. The manifest scope is updated to the realized figures after
  the build.
- January and July give a winter and a summer month per year across 13 years.
  This spans the large changes in GB generation mix and inertia over that
  period. Neither month has a DST transition.
- Other NESO feeds (demand, frequency response, interconnectors) are not mixed in.

## Resolution regime (why three months are left out)

Range probes of every January and July file took three 100 KB windows at 25%,
50% and 75% of the file, plus the ZIP heads inflated from a 64 KiB range. They
show two regimes:

- **1 mHz lattice** (all 23 pinned months): every last millihertz digit occurs
  at about 10%. `fine_digit_share` is the share of values whose last digit is 1,
  3, 4, 6, 8 or 9. It reads 0.594 to 0.608 in every pinned month. Each 100 KB
  window holds about 250 to 400 distinct values.
- **2.5 mHz lattice** (2018-01, 2018-07, 2019-01): last digits are only
  0/2/5/7, from multiples of 2.5 mHz truncated to 1 mHz. `fine_digit_share` is
  0.002 to 0.015, with about 150 distinct values. File sizes suggest this regime
  covers roughly 2017-12 to early 2019.

These are different quantization regimes of the same quantity. Following the
homogeneity policy, the 2.5 mHz months are **not downloaded**.
`excluded_months.tsv` records their resource ids, sizes, ETags and probe
statistics. The same rule is also enforced on the data, identically in build and
verify:

- **Lattice rule**: every file-date day with at least 3,600 kept values must
  have `fine_digit_share >= 0.40`.
- **Coverage rule**: kept values must cover at least 90% of the month's
  calendar seconds.

A month that fails either rule is excluded by `build.sh` and logged in
`filtered/<id>/build_summary.json`. `verify.sh` rejects it if it is indexed and
requires every passing month to be indexed.

The two timestamp formats come from two publication eras: `f-YYYY-M.csv` for
2014-2019 and `fnew-YYYY-M.csv` for 2020 onward. Both eras have the same 1 s
cadence (the probes found only +1 s steps), the same 0.001 Hz resolution, the
same token style and the same value distribution, so the recipe treats them as
one regime.

## Conversion

1. `download.sh`
   - Fetches `package_show` and checks the licence fields and that every pinned
     resource id is still listed with its pinned URL.
   - Fetches each month resumably into a `.part` file
     (`curl -C - --retry 10 --speed-limit 1024 --speed-time 120`, retried in a
     loop, never `--max-time`).
   - Checks the byte size and MD5 against the pinned R2 ETag. Single-part R2
     ETags are MD5s; this was confirmed on a small NESO resource.
   - Checks the header `dtm,f`. For ZIPs it also checks that the archive has
     exactly one member with the pinned name, size and CRC32, and reads the
     member through so the CRC is verified.
   - Scans every line (exactly one comma per row, at least 2,000,000 rows).
   - Only then renames the file into place. A file that fails validation is
     moved to `<file>.rejected`.
2. `build.sh` (`scripts/neso_frequency.py build`)
   - Parses each file with byte slicing. Timestamps come in three formats,
     converted to seconds with any offset applied:
     - 2014: `DD/MM/YYYY HH:MM:SS`, UK local time
     - 2015-2019: `YYYY-MM-DD HH:MM:SS +HHMM`
     - 2020 onward: `YYYY-MM-DD HH:MM:SS`, GMT
   - Converts each `f` token exactly to integer mHz: integer part × 1000, plus
     the fraction right-padded to 3 digits. Float is never involved.
   - Writes the month's values in row order as raw little-endian uint16 to
     `samples/<id>/gb_system_frequency_1s_mhz_u16/<YYYY-MM>.bin`.
   - Writes `index/<id>/samples.jsonl` with the required fields, plus the month,
     source resource id and filename, sample SHA-256, stored-dtype min/max,
     distinct values, row and drop counts, duplicate-timestamp rows, gap
     statistics, coverage, minimum daily `fine_digit_share`, a decimals
     histogram and the first and last timestamps.
3. `verify.sh` (`scripts/neso_frequency.py verify`)
   - Re-derives everything through an independent path: the `csv` module,
     `datetime.fromisoformat`, regex plus `decimal.Decimal` (asserting that
     `Decimal(f) * 1000` is integral with at most 3 decimals), and
     `struct.pack('<H')`.
   - Byte-compares every sample and re-checks every index statistic and both
     month rules.
   - Rejects degenerate months (fewer than 100 distinct values or a range under
     100 mHz) and byte-identical samples.
   - Checks the manifest `sample_count` and `total_size_bytes`.

## Missing values

- Gaps are kept as gaps: missing seconds are neither filled nor interpolated.
  Gap counts and missing seconds are index metadata only.
- Duplicate-timestamp rows are kept as published, and counted.
- Blank and null-like tokens are dropped and counted, as are values outside
  47-52 Hz.
- More than 0.5% dropped rows in a month is fatal.
- Malformed rows, backwards timestamps, signs, exponents, or more than 3
  decimals are fatal.

## Realized build (2026-12-16)

- All 23 months pass both month rules: 2,678,400 rows each, full coverage, 0
  gaps, 0 duplicate timestamps, 0 dropped rows. That gives 61,603,200 values
  and 123,206,400 bytes.
- Per-month min/max range from 49,569 to 50,352 mHz, with 434 to 691 distinct
  values. The minimum daily fine-digit share is 0.583 to 0.598, so every month
  is on the native 1 mHz lattice.
- The files have no timestamp gaps, but some months contain flat runs that are
  probably value-hold fills by the publisher during telemetry outages. They
  are kept as published, not detected or removed. Runs longer than 60 s:
  - 2020-07: 73 s, 1,202 s
  - 2021-07: 476 s
  - 2022-01: 1,618 s
  - 2022-07: 1,556 s
  - 2026-07: 364 s, 97 s

  Together they total 5,386 s, or 0.009% of all values. Every other month's
  longest constant run is at most 21 s.

## Notes

- The width is native: integer mHz values are about 49,500 to 50,500, well
  inside uint16. The representation is `derived_operational_numeric` (decimal
  Hz to fixed-point mHz, lossless), following the accepted integer
  millimagnitude convention.
- The nearest local family is `fingrid_nordic_grid_frequency_10hz_f32`, which
  differs on every axis:
  - operator: Fingrid, not NESO
  - synchronous area: Nordic, not GB
  - cadence: 10 Hz, not 1 Hz
  - resolution: 10 µHz, not 1 mHz
  - width: float32, not uint16

  No 16-bit grid-frequency family exists locally or downstream.
- Some resources were re-uploaded by NESO on 2026-12-07: 2019-07, 2020-01,
  2021-01 and 2022-01. Their pinned ETags are from 2026-12-16. If NESO
  re-uploads again, the MD5 check fails and `sources.tsv` must be re-pinned
  with `discover.sh`.

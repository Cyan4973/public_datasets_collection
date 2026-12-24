# JWST EDB: ACS commanded attitude quaternion q1 (float64)

One UTC day per sample of the JWST Engineering Database (EDB) telemetry mnemonic
`SA_ZPTQCMD1`. The EDB dictionary describes it as the "Quaternion command input
into the pointing control law - q1" (subsystem ACS, sqlDataType `float`, i.e. SQL
double). It comes from the public MAST JWST EDB API and each day is stored as raw
little-endian float64 at the native telemetry cadence of about 1.024 s.

- Source: `https://mast.stsci.edu/jwst/api/v0.1/Download/file?uri=mast:jwstedb/SA_ZPTQCMD1-<YYYYMMDD>T000000-<YYYYMMDD>T235959.csv`
- License: MAST data-use policy. NASA mission data at MAST are public domain
  (CC0). EDB telemetry is not exclusive-access data, an HLSP, DSS or GSC.
- Scope (realized): 176 days, the 1st, 11th and 21st of every month from
  2022-02-01 to 2026-12-11 (`days.tsv`, now pinned). 14,948,979 values in total,
  81,447-94,923 per day (median 84,375), 119,591,832 bytes of primary output
  from 965,260,760 bytes of CSV. Two nominal days were replaced:
  2022-07-21 -> 2022-07-22 (constant command, 1 distinct value) and
  2026-11-01 -> 2026-11-03 (2026-11-01 had 22 distinct values, 2026-11-02 had 1).

## What the numbers are

This is the commanded attitude, the setpoint the onboard pointing control law
tracks. It is not a star-tracker or gyro measurement. During science dwells it
is piecewise constant. Between pointings it follows smooth onboard-generated
slew and settle profiles, and small dither and mosaic steps appear in between.
Across the realized 176 days, the fraction of adjacent repeats is 49-99% (median 81%) and the number of distinct values is 555-39,910 per day (median about 15.7k).
q2-q4 (`SA_ZPTQCMD2..4`) are symmetric siblings and are not emitted. Neither
are the time and MJD columns (proxies).

The MAST CSV prints the double with 10 fixed decimals, so the stored values
lie on a 1e-10 decimal lattice. That lattice is an export artifact. No value
is float32-exact.

On some days a second packet stream carrying the same mnemonic is interleaved
at about 8.2 s, which gives about 95k rows instead of about 84.4k. Rows are
kept as recorded, in time order, with no resampling.

## Rules

- Kept rows: exactly those whose `theTime` date equals the requested day. The
  API returns one boundary row from before the window start, and it is
  dropped, so adjacent days never overlap.
- Fatal (malformed): the header is not exactly
  `theTime,MJD,euvalue,sqldataType`, any row has a type other than `float`,
  time goes backwards, MJD is inconsistent with `theTime`, or a value is not
  finite.
- Unusable day (fewer than 80,000 kept rows, a value outside [-1, 1], or fewer
  than 64 distinct values): it is replaced by the next calendar day, up to 5
  days later. Replacements are recorded in
  `downloads/<id>/download_plan.tsv` and `rejected_days.tsv`.
- January 2022 is excluded because commissioning telemetry ran at 4.096 s and
  then 2.048 s cadence, a different sampling regime. Probes showed 1.024 s
  from 2022-02-01.
- Pins: after the first download, the source day, kept rows, CSV bytes and
  SHA-256 are frozen into `days.tsv`. From then on any deviation is fatal,
  because the EDB export could be regenerated.

## Scripts

- `download.sh`: runs the selftest and a liveness check (a one-minute window,
  since the endpoint ignores Range). It checks the dictionary record and the
  policy evidence on a best-effort basis, then fetches each day whole into a
  `.part` file with curl `--retry` and a stall timeout (`--speed-limit`), with
  no `--max-time`. It validates each day with `scripts/edb_day.py` and applies
  the replacement rule.
- `build.sh`: runs the selftest and `scripts/build.py`. It writes
  `samples/<id>/sa_zptqcmd1_q1_f64/<YYYYMMDD>.f64` and
  `index/<id>/samples.jsonl`, with min/max computed from the stored doubles.
- `verify.sh`: runs `scripts/verify_check.py`, an independent csv/Decimal
  re-derivation. It checks the sample bytes, the 10-decimal lattice, the
  ranges, degeneracy, duplicates, the pins, the index and the manifest totals.

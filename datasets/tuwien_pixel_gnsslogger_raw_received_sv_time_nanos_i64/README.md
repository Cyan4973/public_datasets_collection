# TU Wien Pixel GnssLogger Raw ReceivedSvTimeNanos (int64)

Source: TU Wien Research Data record
[y6gxm-6mg51](https://researchdata.tuwien.at/records/y6gxm-6mg51),
"Smartphone GNSS and Sensor Data with RTK Reference Trajectory"
(J. Dürnberger, 2026, DOI 10.48436/y6gxm-6mg51), **CC-BY-4.0** (record API
`metadata.rights` = `cc-by-4.0`, public record and file access).

The deposit has 42 measurement sessions recorded on five days
(2025-12-02 to 2026-01-15). In each session a Pixel 7 Pro (Broadcom BCM4776)
and a Pixel 9a (Samsung S.LSI SPOTNAV) ran Google GnssLogger v3.1.1.1 on
Android 16, mounted side by side with a Leica GS18 RTK rover. Everything sits
in one 651 MB `collected_data.zip` (599 entries).

## What is collected

- One series, `received_sv_time_nanos_i64`: the `ReceivedSvTimeNanos` column
  of GnssLogger `Raw` records. This is Android
  `GnssMeasurement.getReceivedSvTimeNanos()`, the satellite transmit time of
  the received signal in ns of week-based system time, as measured by the
  chipset. It is the code-phase observable that pseudoranges are built from,
  not a record timestamp.
- Rows kept: GPS (1), QZSS (4), BeiDou (5) and Galileo (6) with
  `State & (TOW_DECODED 8 | TOW_KNOWN 16384)`, so every value is the full,
  unambiguous time of week. GLONASS (time-of-day scale), SBAS, and signals
  that are not TOW-resolved are excluded. QZSS is not visible from Vienna, so
  in practice the rows are GPS, BeiDou and Galileo.
- One sample per session log (84 = 42 sessions x 2 phones), int64
  little-endian, in file order (epoch-major blocks of 20-50 signals). BeiDou
  values are 14 s (14e9 ns) lower than GPS/Galileo in the same epoch because
  BDT lags GPST. Expect roughly 4k-35k values per log, about 1M values
  (~8-10 MB) in total; the manifest totals are set from the realized build.

## Chipset homogeneity

Both phones report the same API quantity, unit and scale through the same
logger version. Probes on 4 log prefixes and 2 full logs found a geometric
trailing-zero distribution (full-nanosecond resolution, no low-bit
quantization) on both chipsets, and implied signal travel times of 60-135 ms
for every kept row. The two phones are therefore kept in one series.
The differences are in tracking (the Pixel 9a resolves TOW on fewer signals,
and its logs are somewhat smaller), not in value encoding.

## Pipeline

- `download.sh` checks the record JSON (id, license, zip size and md5) and
  range-GETs the zip's last 128 KiB. It checks the central-directory SHA-256,
  re-derives `members.tsv` and requires it to equal the pinned copy. Then it
  range-GETs each of the 84 members (local header + DEFLATE data, 406.7 MB in
  total), resuming partial members with sub-range requests. Each member is
  inflated and checked: the DEFLATE stream must end at the member boundary,
  and size, CRC-32 and the GnssLogger header must match. Compressed ranges are
  kept under `downloads/<id>/members/`.
- `build.sh` (`scripts/build_samples.py`) inflates each member, maps the
  `# Raw` header columns by name, applies the row policy and writes the samples,
  `index/<id>/samples.jsonl` (with per-log epoch and constellation counts and
  row statistics) and `filtered/<id>/ingest_stats.json`.
- `verify.sh` (`scripts/verify_samples.py`) does not import the build code. It
  re-inflates every member with its own header walk, re-parses it with the csv
  module, applies the same policy and requires byte equality with every sample.
  It then checks the index fields, duplicates, degeneracy, the floors and the
  manifest totals.

## Row policy (build and verify)

A candidate row is dropped and counted if `ReceivedSvTimeNanos` is empty or
not an integer, lies outside `[0, 604800e9)`, lacks the receiver clock fields,
or implies a signal travel time outside (0, 0.3 s). The travel time is
`(TimeNanos + TimeOffsetNanos - FullBiasNanos - BiasNanos) mod week`, minus
14e9 ns for BeiDou, minus the value, taken mod week. A log fails the build if
it drops more than 1% of its candidate rows, has fewer than 1,000 values, or
has a `# Version:` header that is neither Pixel 7 Pro/BCM4776 nor Pixel 9a/S.LSI.
Every session must yield exactly one log per phone.

## Device naming follows the log header, not the directory

In two sessions (`10_12_2025/dataset_10` and `18_12_2025/dataset_23`) the
deposit swaps the logs between the `Pixel_7pro` and `Pixel_9a` directories:
the file under `Pixel_7pro/` has a `Model: Pixel 9a ... S.LSI` header and vice
versa. The per-log value counts agree with the header (the Pixel 7 Pro logs
track ~1.6x more signals in every session). Samples are therefore named
`<date>_<dataset>_<device>.bin` from the header's device. The index keeps
both `device` (from the header) and `device_dir` (from the zip path). The build
reports 4 directory/header mismatches. verify.sh detects the device
independently and requires the header-derived sample path.

## Notes

- Five member names carry a `(1)` suffix (simultaneous starts on both phones).
  Their CRCs and sizes differ from their siblings, and the device header
  identifies which phone each log came from.
- The phones' RINEX (`.25o`) and NMEA files and the rover data in the same zip
  are not used.

## Realized output

84 samples (42 sessions x 2 phones), 1,051,563 int64 values, 8,412,504 bytes.
Per log: min 4,248, median 11,042, max 33,652 values. Of 1,189,068 Raw rows,
1,051,563 were candidates and 0 were dropped. The trailing-zero distribution
over all values is geometric (P(tz=k) ~ 2^-(k+1)) and identical for both
chipsets (Pixel 7 Pro 655,826 values, Pixel 9a 395,737 values).

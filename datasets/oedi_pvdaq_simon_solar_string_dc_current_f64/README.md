# NREL PVDAQ system 9069 (Simon Solar Farm): combiner STRING 01 DC current, float64

What the material looks like: the measured DC current (A) of one
combiner-box input channel, every 15 minutes for 6.5 years. Each sample is
one channel's complete record of about 201k values. The data follow a
**diurnal zero/ramp structure**:

- 49.1% of all values are exact `0.0` (per combiner 0.139-0.671, median
  0.512). Most zeros are night readings, but 9.58% of all values lie in whole
  all-zero days: plant-wide outages and multi-month dead or disconnected
  combiner stretches, which the source also writes as `0.0` (see "Missing
  values" below);
- each day is a smooth irradiance-shaped ramp from 0 up to 8-20 A and back,
  on a 0.01 A decimal lattice;
- 9.76% of non-zero values are computed-double artifacts such as
  `0.1499999999999999` or `0.4699999999999999`: distinct float64 values a
  few ulp away from the nearest 2-decimal double;
- there are occasional sample-and-hold stale runs, e.g. the first about 2,500
  rows of several channels hold one value (10.27 or 12.17 A) through 26 days,
  including nights, before live data begins.

This is not household or appliance metering: the material is PV plant SCADA
telemetry, physically bounded by string short-circuit current and dominated
by the day/night cycle.

Source: DOE 2023 Solar Data Prize, PVDAQ system 9069 "Simon Solar Farm"
(38,687 kW DC, fixed tilt 20 deg, azimuth 180 deg, multi-Si modules, 19
modules per string, Social Circle GA, timezone code 5 = UTC-5 without DST).
It is published by NREL on the public OEDI S3 data lake under
`pvdaq/2023-solar-data-prize/9069_OEDI/`.

## License

CC BY 4.0. OEDI submission 4568 ("Photovoltaic Data Acquisition (PVDAQ)
Public Datasets", DOI 10.25984/1846021) lists
`s3://oedi-data-lake/pvdaq/2023-solar-data-prize/` as a resource, and its
JSON-LD declares `"license": "https://creativecommons.org/licenses/by/4.0/"`
(re-checked 2026-12-20). The OEDI PVDAQ documentation
(`openEDI/documentation/pvdaq.md`) says: "All Data for PVDAQ and DOE Solar
Data Prize is covered under the DOI:10.25984/1846021". Attribute NREL / PVDAQ
and cite the DOI.

## What is collected

- Channel: `Combiner DC Input_<II.CC>.01_DC CURRENT STRING 01 (A)`, one CSV
  per combiner box `II.CC`. There are 30 groups with 7 combiners each, except
  group 30, which has 4: 207 combiners in total. The metadata Metrics entry
  for this channel says `units "A"`, `aggregation_type "sample"`,
  `calc_scale 1.0`, `calc_offset 0.0`.
- Selection: every other STRING 01 file in sorted key order (indices 0, 2,
  ..., 206), which is 104 combiners spread across all 30 groups. Two of them
  (14.06, 16.06) are rejected as partially dead (see below), so 102 samples
  are emitted. This is
  552,241,618 bytes of download including the metadata JSON (all 207 files
  would be 1.10 GB). Each selected CSV is 5.17-5.63 MB.
  `scripts/discover.sh` regenerates `sources.tsv` from the bucket listing.
- Only STRING 01 is emitted. The other string positions (02-13) of the same
  combiners are sibling clones of the same regime. Combiner DC Output and
  Inverter DC Input are sums at a different scale (a different quantity).
  Power, irradiance, environment and meter channels are different
  quantities. All of these are excluded.
- Note on scale: daytime currents reach about 18-20 A, while the module
  datasheet Isc is 8.5 A. So a combiner "STRING" input most likely carries
  a harness of about two parallel 19-module strings. The channel is still one
  physical measurement point with a uniform scale across combiners.

## Format and conversion

Each CSV is ASCII with CRLF line endings, laid out as
`measured_on,<metric key>`. The key looks like
`combiner_dc_input_01.01.01_dc_current_string_01_(a)_o_151942`, and its
suffix is the per-channel metric id. Each row is `YYYY-MM-DD HH:MM:SS,<value>`
at a 15-minute cadence, from 2016-02-17 18:15 to 2022-08-01 00:00. Build
matches the header on the `combiner_dc_input_<II.CC>.01_dc_current_string_01_(a)`
prefix and requires the full key to exist in the metadata Metrics table with
units `A`.

The conversion is `float(value_text)` -> `struct.pack('<d')`, with rows in
file order. There is no rounding to centi-amps, no scaling and no
resampling. Each sample is written to
`samples/<id>/string_01_dc_current_f64/combiner_<II.CC>_string_01.bin`.
Index min/max are computed from the stored doubles.

## Missing values and degenerate records

- Rows whose value cell is empty, non-numeric, NaN or infinite are dropped
  and counted in `filtered/<id>/build_stats.json`. They are never filled.
  The three probed files had no such rows. Time gaps (a few tens of 30-min to
  9-h gaps per file) are left as they are.
- A whole channel record is rejected, and listed with its reasons in
  `build_stats.json`, when any of these holds:
  - one value is >= 80% of values (the gate's fill warning);
  - non-zero share < 20% (dead string);
  - fewer than 100 distinct values;
  - non-zero constant runs of >= 96 rows (24 h) cover more than 10% of
    values (dominant stale hold);
  - timestamps are not strictly increasing;
  - fewer than 1000 values remain;
  - `dead_day_share > 0.30` (reason `dominant_dead_days`, partially dead
    record). A calendar day (`measured_on` date) is all-zero when it has at
    least 48 rows and every value is exactly `0.0`; `dead_day_share` is the
    number of values in all-zero days divided by all values. It is recorded
    in every index row and in `build_stats.json`. This rejects 14.06 (0.386)
    and 16.06 (0.606; it reads exactly 0.0 from 2019-02-20 to the end of its
    record, 77.3% one value, just under the fill threshold).
- Zeros are kept as published, neither dropped nor filled. Most are night
  readings, but not all. The source also writes `0.0` for:
  - plant-wide outage days: all 102 kept combiners read 0 A all day on 14
    days (2018-07-29..08-01, 2019-01-28..02-02, 2019-11-21,
    2022-05-20..22);
  - multi-month dead or disconnected combiner stretches. For example, 29-36
    combiners of groups 13-14 and 19-27 are dark for most of 2020-03..06,
    2021-03..05, 2021-11 and 2022-01..07; about 20 combiners of groups 13-18
    and 29-30 are dark for most of 2018-12..2019-01.

  These states cannot be told apart from a real 0 A reading. Of all kept
  values, 9.58% lie in whole all-zero days; per combiner the share is
  0.007-0.278 (median 0.036).
- `verify.sh` re-parses every CSV with the `csv` module, re-applies the same
  policy and thresholds, and checks:
  - sample bytes, sha256, index fields and stored min/max;
  - no constant or duplicate samples, and a plausible range (-1 to 60 A);
  - manifest totals;
  - float64 width honesty: fewer than 10% of non-zero values may be
    float32-exact.

## Width honesty

Most values print with 1-2 decimals, so a reviewer could argue for u16
centi-amp codes. But the source representation is the historian's float64
text. Over the realized output, 9.76% of non-zero values are computed
doubles (`0.1499999999999999` and similar). Each is a distinct float64 value
next to, but not equal to, the nearest 2-decimal double: 92.9% of them sit
1-3 ulp away and the rest 7-29 ulp. Only 3.95% of non-zero values are
float32-exact. A centi-amp integer code or float32 cannot reproduce these
values, so float64 is the lossless native representation. Rounding to
2 decimals would change the data.

## Realized scope

Realized output (rebuild 2026-12-20): 102 samples from 104 downloaded CSVs.
2 records were rejected (`dominant_dead_days`: 14.06, 16.06) and 0 cells
were dropped. There are 20,530,980 float64 values, which is 164,247,840
bytes. Each sample holds 201,056-202,494 values.

- Per-combiner zero share is 0.139-0.671 (median 0.512); over all values it
  is 49.1%. The low-zero combiners (07.07, 03.01, 29.01) often read a small
  non-zero night offset (0.19-0.46 A) instead of exact zero. That is a
  sensor offset, kept as published.
- Whole all-zero days hold 9.58% of all values; per combiner 0.007-0.278
  (median 0.036).
- Top-value share equals the zero share in every sample (max 0.671).
- Stale-hold share (non-zero runs of 96 rows or more) is 0-0.043 (median
  0.006).
- Each sample has 1,728-2,083 distinct values (median 1,801). The
  per-combiner maximum is 17.77-23.4 A, and the minimum is 0.0 everywhere.
- Over all non-zero values, 3.95% are float32-exact, and 9.76% are
  long-repr computed doubles off the 2-decimal doubles.

## Probe evidence (2026-12-20)

- The bucket listing (4 pages, ListObjectsV2) has 207 STRING 01 CSVs, all
  with single-part MD5 ETags. Full downloads of 01.01, 15.04 and 30.04
  matched their ETags byte for byte.
- In those three files: 201,306-202,494 rows, no empty cells, no negative
  values, max 18.45-20.13 A, 1,759-2,083 distinct values. Packed f64
  compresses 7.2-8.0x with zlib and 10.6-11.8x with xz.
- Metadata JSON: system_id 9069, "Simon Solar Farm", modules_per_string 19
  for all 40 inverter entries.

## Scripts

- `download.sh`: liveness range GET, then curl `-C -` with stall-based
  `--speed-limit/--speed-time`, exact size + MD5 ETag per file, file count
  and byte total, then a semantic check of headers against metadata
  (`scripts/semantic_check.py`). It records SHA-256 in
  `downloads/<id>/download_plan.tsv`.
- `build.sh` -> `scripts/build.py`; `verify.sh` -> `scripts/verify.py`.
- `scripts/discover.sh` documents how `sources.tsv` was resolved. It is not
  part of the download path.

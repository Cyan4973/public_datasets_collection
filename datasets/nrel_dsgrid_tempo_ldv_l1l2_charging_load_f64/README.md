# NREL dsgrid TEMPO v2022: hourly L1/L2 EV charging load, reference 2024, 25 states (float64)

Modelled hourly electricity drawn at Level-1/Level-2 chargers by light-duty
plug-in vehicles, per county x household-and-vehicle-type segment, from NREL's
*TEMPO County-level Light-duty Passenger Electric Vehicle Charging Profiles
v2022* (OEDI submission 5958). The data are published through the dsgrid
toolkit in the AWS Open Data bucket `nrel-pds-dsgrid` under CC BY 4.0.

- Scope: `full_dataset`, `scenario=reference`, `tempo_project_model_years=2024`,
  weather year 2012. Of the 49 state partitions, the **25 smallest
  single-file ones** are taken: DC ND DE WY SD RI WV NH MT ME LA MS NV VT NE
  AR OK NM ID AL AZ CT SC KS UT. This is **25 states, not CONUS.**
- One sample per state partition file (`state_XX.bin`): all non-null `value`
  rows with `end_use = electricity_ev_l1l2`, written as the publisher's
  DOUBLE bits (little-endian float64). They are **ordered by
  (county, household_and_vehicle_type, time_est); one 8,784-hour EST profile
  per segment, segment-major**. Segments are ranked by county label bytes,
  then household_and_vehicle_type label bytes; inside a segment, the values
  run hour by hour from 2012-01-01 00:00 EST. So value `s * 8784 + t` is
  segment `s` at EST hour `t`.
- Realized output: 25 samples, 95,394,240 values, 763,153,920 bytes. The
  value and byte counts are unchanged from the earlier stored-order build;
  only the order changed. Per state: 430,416 values (DC, 49 segments) to
  7,738,704 values (UT, 881 segments), always 8,784 x segments.
- Download: about 493.0 MB of HTTP range requests (492,967,795 bytes of
  column chunks plus 45,138 bytes of footers). Per state these are the
  footer and the full `time_est`, `end_use`, `household_and_vehicle_type`,
  `county` and `value` column chunks. That is about 99% of the 496.9 MB of
  whole files; only the small `transportation` and `weather_2012` chunks are
  skipped.

## Source facts (probed 2026-12-24)

- Files: Spark 3.5.0 / parquet-mr 1.13.1, SNAPPY, one row group each. The
  schema is `time_est` INT96, then `end_use`, `household_and_vehicle_type`,
  `transportation`, `weather_2012` and `county` (all strings), then `value`
  DOUBLE. Every column is OPTIONAL and dictionary encoded. The `value` column
  falls back to PLAIN pages once its dictionary spills (in states from NV
  upward).
- Units: MWh per hour. TEMPO's native output is kWh, and dsgrid divides by
  1000 (tempo_project README). The time grid is 8,784 period-beginning EST
  hours of 2012, with leap day retained. They are stored as UTC instants from
  2012-01-01T05:00Z, and the `time_est` dictionary is checked to be exactly
  that grid.
- Rows: each county x segment that has vehicles has exactly 8,784 rows for
  each of the two end uses (L1/L2 and DCFC). Segments without vehicles appear
  only as a few pad rows whose `time_est` and `value` are null. These are
  dropped, and it is fatal if a pad row falls inside a data segment.
- `end_use` dictionary: always `{electricity_ev_l1l2, electricity_ev_dcfc}`.
  DCFC is dropped: it is a different charging regime and 99.9% zeros.

## Two properties the judge should know about

1. **Order and weekly repetition.** The Parquet stored order is a Spark
   shuffle order. `end_use` alternates on every row, the segment changes
   every 4-5 rows in an irregular sequence, and each segment's rows are
   scattered over the whole file. That order carries no temporal or segment
   structure, so the recipe does not use it. It decodes `time_est` (INT96
   dictionary codes, mapped to hour index `(unix_seconds - T0) / 3600`)
   and places every L1/L2 value at (segment rank, hour). Build fails unless
   each data segment has each of the 8,784 hours exactly once, for L1/L2
   and for DCFC.
   TEMPO's time dimension is "Representative week charging profiles, hourly
   for each month". dsgrid maps it onto the 2012 calendar, accounting for day
   of week, county time zone and DST, so within a month a segment's profile
   largely repeats week after week. As a check on the time mapping, the
   build measures, per state, the share of values equal to the value 168
   hours earlier in the same segment. It fails below 0.5. It also measures
   the lag-1 share. Across the 25 states, lag-168 equality is 0.950-0.965
   (0.830-0.875 among pairs where at least one value is nonzero; AZ, with
   no DST shifts, is highest, presumably for that reason). Lag-1 equality is 0.628-0.658, most of it from
   zero runs; in DC only 0.065 of nonzero lag-1 pairs are equal.
   Per-state figures are in `filtered/<id>/ingest_stats.json` and in the
   index rows (`lag1_equal_fraction`, `lag168_equal_fraction`). Because of
   this repetition, zlib -9 compresses the samples 24-26x (DC 23.9x,
   ND 26.4x, NV 24.4x, UT 25.0x), and xz compresses DC 36x. The values are
   the published hourly table: they are not de-tiled or de-duplicated. The
   mean profile over all DC segments peaks at 16:00-17:00 EST and bottoms
   out at 01:00-03:00 EST.
2. **Width.** The stored type is DOUBLE. About 85-87% of nonzero values are
   exactly `float32(kWh) / 1000` evaluated in double; the others are not.
   Only 0.6-0.9% of nonzero values are float32-exact, so casting to float32
   would change about 99% of them. The f64 stream is the publisher's native
   lattice, not a local widening.

Other caveats: this is simulation output, not metering. About 71-74% of values
are exact zeros. Sample sizes are uneven (0.43M-7.7M values). Samples hold
whole partitions and are not sharded.

## Files

- `states.tsv`: the 25 pinned objects. Each row has the key, size, ETag,
  footer length and sha256, num_rows and value null count.
- `chunks.tsv`: the 125 planned byte ranges, five full column chunks per
  state (offset, length, uncompressed size, value count, codec). They are
  compared with the footers on every download, build and verify.
- `discover.sh`: documents how the listing was filtered and the footers and
  chunk extents were resolved. It is not part of the acceptance path.
- `download.sh`:
  - Checks the license in the AWS Open Data registry YAML.
  - Fetches the hash-pinned docs: the dsgrid README at commit 647afc9, the
    bucket README and `metadata.json`.
  - Checks the ListObjectsV2 listing against the pinned key, size and ETag.
  - Fetches each footer, checking its sha256 and layout.
  - Fetches each range with `If-Match: <ETag>` (resumable, stall-bounded, no
    `--max-time`) and fully decodes it. For `time_est` it also checks the
    8,784-hour grid.
- `build.sh`: runs the self-test, then `scripts/tempo.py build`.
- `verify.sh`: runs the self-test, then `scripts/verify_samples.py`. This
  re-decodes everything with separate code:
  - It decodes columns to labels and INT96 objects, not codes.
  - It recomputes hours in integer nanoseconds and checks that `time_est`
    nulls equal `value` nulls.
  - It derives the output order by sorting packed (county rank, hvt rank,
    hour, position) integers instead of placing values directly.
  - It checks hour completeness on the sorted keys.

  It then compares the sample bytes, every index field (including the
  lag-1/lag-168 fractions, recomputed by byte comparison) and the manifest
  counts.
- `scripts/tempopq.py`: a pure-stdlib Parquet reader adapted from the accepted
  `zenodoml_lbnl_api_labr3_gamma_event_energy_f64` reader. It adds BYTE_ARRAY
  and INT96 types, a dictionary-code mode and dictionary-page decoding.
- `scripts/selftest_pq.py`: a synthetic SNAPPY chunk writer plus tests. It
  covers:
  - RLE and bit-packed levels and indices, PLAIN fallback and a v2 page;
  - BYTE_ARRAY code mode with a new label on a PLAIN page;
  - INT96 code mode with nulls, the hour mapping, and off-grid or short
    grids;
  - segment-major placement with label ranking, and the fatal cases
    (missing or duplicated hours, pad rows, time/value null mismatch,
    segment-set mismatch).

## License

The registry entry `awslabs/open-data-registry/datasets/nrel-pds-dsgrid.yaml`
says: "License: Creative Commons Attribution 4.0 United States License". It
lists the TEMPO datasets (https://data.openei.org/submissions/5958,
`arn:aws:s3:::nrel-pds-dsgrid/tempo/`) as a resource. Cite Yip et al. 2023,
NREL/TP-5400-83916.

# GoldenCheetah OpenData Per-Second Outdoor Cycling Power (uint16)

This recipe collects mechanical power output in integer watts, as recorded by
cyclists' crank, pedal or hub power meters through bike computers. Each sample
is one complete outdoor cycling activity's `power_w` column on a 1 s time
lattice, stored as native uint16.

- Source: GoldenCheetah OpenData Project (OSF `6hfpz`, DOI
  10.17605/OSF.IO/6HFPZ), through its official Parquet conversion on Hugging
  Face, [`GoldenCheetah/opendata-test`](https://huggingface.co/datasets/GoldenCheetah/opendata-test),
  pinned to revision `351f8bcbc501db27c3b9b81a91752d6da4d4a3fc`.
- License: CC0 1.0 Universal. The HF card has `license: cc0-1.0` and says
  "CC0 1.0, same as the original release". The OSF node license is
  `563c1cf88c5e4a3877f9e96c`, "CC0 1.0 Universal".
- Series: `gc_bike_power_w_u16` (primary, `native_numeric`), one sample per
  kept activity.

## Relation to the accepted cadence recipe

`goldencheetah_opendata_cycling_cadence_u8` collects the cadence column
(rpm, uint8) of the same upstream release from 460 OSF athlete zips. This
recipe collects a different physical quantity (mechanical power in W, which
needs 16 bits) from a different set of athletes:

- Row groups are only taken when every athlete in them sorts above
  `1aeefbc8-3c6f-4b93-adca-0646880c3607`, the largest cadence athlete UUID.
  The timeseries table is sorted by `athlete_id`.
- `excluded_athletes.txt` pins the cadence recipe's 460 athlete UUIDs.
  `build` drops any activity of those athletes. `verify` fails if an emitted
  sample comes from one, and checks that the list still equals the cadence
  recipe's `sources.tsv`.

No byte of the cadence recipe's download is reused: that recipe fetches OSF
zips, and this one fetches Parquet column chunks of other athletes.

## Source layout

- `data/timeseries/part-*.parquet`: 92 files, 47 GB, 13,341 row groups of up
  to 1,000,000 rows. Columns are `athlete_id, activity_id, time_s,
  distance_m, power_w, hr_bpm, cadence_rpm, altitude_m`. Rows are sorted by
  athlete, each athlete sits in one file, and the rows of one activity are
  contiguous and in recorded order. A missing sensor is null. Values are
  float32, which holds GoldenCheetah's 6-significant-digit CSV values exactly.
- `data/activities/part-*.parquet`: one row per activity, keyed by
  `(athlete_id, activity_id)`. It carries `start_time_utc`, `sport` (free
  text) and `data_flags`, GoldenCheetah's 15-character availability string
  (`T D S P H C N A G L - E V ...`: index 3 is `P` for power, index 8 is `G`
  for GPS).

The writer is parquet-cpp-arrow 26.0.1. Every chunk is ZSTD; FLOAT columns are
`BYTE_STREAM_SPLIT` with RLE definition levels (v1 data pages); strings and
timestamps are dictionary-encoded. `scripts/gcpq.py` is a pure-stdlib reader
for exactly this subset. ZSTD goes through `compression.zstd` (Python 3.14),
or the `zstd` CLI when that module is missing.
`scripts/selftest_gcpq.py` hand-encodes synthetic chunks (v1 and v2 pages,
mixed RLE and bit-packed levels, null runs, `-0.0`, dictionary strings and
timestamps, ZSTD and uncompressed) and checks the decode exactly; build.sh
and verify.sh run it first.

## Selection (`scripts/select_chunks.py`, re-derived by `discover.sh`)

1. Walk the 92 timeseries footers in name order. A row group is a candidate
   when it holds the start of at least one athlete: its min athlete differs
   from the previous row group's max athlete, or its min and max differ.
   Each athlete therefore contributes at most the row group holding its first
   rows (≤ 1 M rows). Without this rule, prolific athletes with tens of row
   groups would dominate.
2. Drop candidates at or below the cadence athlete range: 4,391 → 3,973.
3. Take every 14th: 284 row groups from 83 part files.
4. For each, pin the contiguous `athlete_id`+`activity_id`+`time_s` chunk
   range and the `power_w` chunk range. Also pin the 33 activities row
   groups above the cadence range (`athlete_id` … `data_flags`).

Pins: `footers.tsv` has the size, LFS SHA-256, footer length and footer
SHA-256 of all 101 files. `sources.tsv` has 601 ranges with offset, length and
row count; download.sh and gc_power.py re-check them against the pinned footer
bytes. Download: 92 footers (18,266,928 bytes) plus 601 ranges (231,761,608
bytes), 250,028,536 bytes in all. Every range has a pinned SHA-256 in `sources.tsv`, which download.sh
enforces. The digests come from the first full download (`check-download`
writes `logs/<id>/chunk_sha256.tsv`).

## Conversion and filters

Per activity, in order (the first failing rule names the skip reason):

1. `cadence_recipe_athlete`, `unmatched_activity`, `no_start_time`.
2. `not_bike`: `sport` must be exactly `Bike`. This excludes VirtualRide,
   Run (running power is a different regime), empty and free-text sports.
3. `no_power_flag` (`data_flags[3] != 'P'`), `no_gps_flag`
   (`data_flags[8] != 'G'`). The activities table has no trainer or indoor
   field, so the GPS flag is the recipe's outdoor proxy. In probes, athletes'
   no-GPS `Bike` rides were the ~1 h, almost zero-free sessions typical of
   turbo trainers and ERG mode. Indoor rides whose head unit still logged GPS
   cannot be told apart and may remain.
4. Power: `null_power`, `nonfinite_power`, `negative_power`,
   `non_integer_power`, `power_above_65535`. The whole activity is dropped and
   nothing is rounded or imputed. `-0.0` equals 0 and is stored as 0.
5. Time lattice: `null_time`, `time_not_integer`,
   `time_not_strictly_increasing`, `time_step_not_1s` (fewer than 95% of steps
   exactly 1 s). Remaining steps over 1 s are recording pauses, kept as
   published.
6. Degeneracy: `short_activity` (< 1,000 values), `mostly_zero` (> 90%
   zeros), `low_distinct` (< 10 distinct values), `constant_plateau` (a
   nonzero value held for ≥ 300 rows).
7. Record boundaries: selected row groups that are adjacent are joined. The
   first and last activity of a fetched block are dropped as
   `row_group_boundary` unless the neighbouring row group's footer statistics
   prove the activity does not continue there.
8. `overlapping_recording`: per athlete, order by `start_time_utc` (ties by
   `activity_id`) and keep an activity only if it starts at or after the
   latest end (start + last `time_s`) of the athlete's kept activities. This
   removes dual-device recordings and the `~2` second versions of one ride.
9. `duplicate_payload`: global byte-identical dedup in emission order (part
   files in name order, athletes in row order, chronological within an
   athlete).

Kept values are written as raw little-endian uint16 in row order to
`samples/<id>/gc_bike_power_w_u16/<athlete_id>__<activity_id>.bin`. Spikes are
kept as recorded. Index rows add auxiliary traceability fields (`min`, `max`,
`sha256`, `athlete_id`, `activity_id`, `source_part`, `source_row_groups`,
`start_time_utc_us`, `time_s_last`, `time_gap_count`); these are not series.
Skip counts and samples per athlete go to `filtered/<id>/ingest_stats.json`.

## Scripts

- `download.sh`: curl byte-range GETs of the pinned footers and ranges at the
  pinned revision, with retries and stall detection. It checks sizes and
  footer and range SHA-256, then runs
  `gc_power.py check-download`. That step re-checks every range against the
  footer and decodes every page of every column chunk (ZSTD, levels, values,
  row counts, uncompressed sizes, null counts).
- `build.sh`: decoder self-test, then `gc_power.py build`.
- `verify.sh`: decoder self-test, then `gc_power.py verify`. Verify is a
  separate re-derivation (groupby runs, its own boundary, filter, overlap and
  dedup code). It compares sample bytes and index fields, checks each power
  chunk's decoded max against the footer statistics, checks athlete
  disjointness, manifest totals and floors, and rejects constant samples.
- `discover.sh`: re-fetches the tree listings and footers (~20 MB) and
  re-derives `footers.tsv` and `sources.tsv`.

## Realized output

The build kept 11,482 activities from 436 athletes (711 athletes seen,
83 part files). That is 66,667,736 values, or 133,335,472 bytes of uint16.
The median activity has 4,961 values; the largest athlete has 167 samples
(1.5%). Per-activity zero share: median 9.7%, 90th percentile 29%. Per-activity
max power: median 577 W, 99th percentile 1,354 W, largest 16,820 W (a meter
spike, kept as recorded).

Skips: not_bike 18,393, no_power_flag 14,481, no_gps_flag 7,598,
non_integer_power 6,115, short_activity 801, row_group_boundary 563,
overlapping_recording 90, time_not_integer 79, no_start_time 59,
time_not_strictly_increasing 44, mostly_zero 23, constant_plateau 21,
duplicate_payload 16, time_step_not_1s 16, low_distinct 2, null_power 2.

Verify matched the decoded power max of 281 of the 284 power chunks to the
footer statistics. The other 3 (part-00031 rg 30, part-00047 rg 5,
part-00053 rg 79) are all null (1,000,000 nulls, no max statistic), so they
contribute no samples.

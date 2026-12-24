# GoldenCheetah OpenData cycling power uint16 development

## Outcome

Accepted `goldencheetah_hf_opendata_cycling_power_w_u16`. It holds per-second mechanical power output (integer watts) from cyclists' crank, pedal or hub power meters, one sample per outdoor cycling activity, taken from the CC0 GoldenCheetah OpenData release through its official Hugging Face Parquet conversion.

This family is distinct from the accepted `goldencheetah_opendata_cycling_cadence_u8`:
- It measures a different physical quantity (power in W rather than pedalling rate in rpm), from a different sensor class (power meter rather than cadence sensor), at a width the quantity needs (16 bits).
- It comes from different upstream files: Parquet column chunks on Hugging Face rather than OSF athlete zips.
- Its athletes are disjoint from the cadence recipe's. Every selected row group sorts above the largest cadence athlete UUID `1aeefbc8-…`, `excluded_athletes.txt` pins the cadence recipe's 460 UUIDs, build drops them, and verify fails on any match and checks the list against the cadence `sources.tsv`.

## Source and rights

- Source: Hugging Face `GoldenCheetah/opendata-test`, revision `351f8bcbc501db27c3b9b81a91752d6da4d4a3fc` (lastModified 2026-11-26, public, not gated, author GoldenCheetah). It is a Parquet conversion of OSF `6hfpz` (DOI 10.17605/OSF.IO/6HFPZ), and the card states that no records were removed.
- Upstream size: 92 timeseries parts (46,950,388,626 bytes, 13,341 row groups) and 9 activities parts.
- Fetched: 92 footers (18,266,928 bytes) and 601 byte ranges (231,761,608 bytes), 250,028,536 bytes in all. `footers.tsv` pins each file's size, LFS SHA-256 and footer SHA-256. `sources.tsv` pins each range's offset, length, row count and SHA-256.
- License: CC0 1.0. The card YAML has `license: cc0-1.0`, and its License section reads "CC0 1.0, same as the original release". The OSF node license is `563c1cf88c5e4a3877f9e96c`, CC0 1.0 Universal.
- Safety: athletes appear only as random UUIDs. The fetched columns hold no GPS coordinates, and the athletes table (gender, birth year) is never fetched.

## Shape and conversion

- Natural record: one GoldenCheetah activity, i.e. one contiguous `(athlete_id, activity_id)` run in the timeseries table, with its `power_w` column in recorded row order.
- Selection: walk the timeseries row groups in order and keep those that hold the start of at least one athlete, so each athlete contributes at most its first row group. Keep only candidates above the cadence UUID range (3,973 of 4,391), then take every 14th. That gives 284 row groups in 83 part files, plus the 33 activities row groups above the cadence range.
- Decode: a pure-stdlib Parquet reader handles ZSTD pages, RLE/bit-packed definition levels, `BYTE_STREAM_SPLIT` FLOAT and dictionary strings and timestamps. A 30-case synthetic self-test runs before build and verify.
- Join and filters:
  - Activities are joined on `(athlete_id, activity_id)` and kept only if `sport == 'Bike'` exactly, with `P` at `data_flags[3]` and `G` at `data_flags[8]`.
  - Power values must all be integers in 0..65535, with no nulls or NaN; otherwise the whole activity is dropped and nothing is rounded or imputed.
  - `time_s` must be a strictly increasing integer lattice with at least 95% 1 s steps.
  - Degenerate activities are dropped: fewer than 1,000 values, more than 90% zeros, fewer than 10 distinct values, or a nonzero plateau of 300+ rows.
  - Activities cut by a row-group boundary are dropped unless the footer statistics prove them complete.
  - Same-athlete overlapping recordings and global byte-identical duplicates are removed.
- Output: integer watts copied unscaled to little-endian uint16, one file per activity.
- Skip counts: not_bike 18,393; no_power_flag 14,481; no_gps_flag 7,598; non_integer_power 6,115; short_activity 801; row_group_boundary 563; overlapping_recording 90; time_not_integer 79; no_start_time 59; time_not_strictly_increasing 44; mostly_zero 23; constant_plateau 21; duplicate_payload 16; time_step_not_1s 16; low_distinct 2; null_power 2.
- Caveats, disclosed in the README and manifest:
  - "Outdoor" is a GPS-flag proxy, so indoor rides whose head unit logged GPS may remain.
  - The selection leans toward each athlete's earliest activities.

## Accepted output

- Series: `gc_bike_power_w_u16` (primary, `native_numeric`, uint16 LE)
- Samples: 11,482 activities from 436 athletes (711 seen) in 83 part files
- Primary values: 66,667,736
- Primary bytes: 133,335,472
- Sample size: minimum 1,000 values, median 4,961, maximum 49,979
- Per-activity max power: median 577 W, p99 1,354 W, largest 16,820 W (a meter spike, kept as recorded)
- Zero share: 14% overall; per activity, median 9.7% and p90 29%
- Largest athlete: 167 samples (1.5%)
- Ride years: 2012–2020, mostly 2017–2020
- Strict v2: OK. Nearest family is `zenodo_sanger_abif_i16` (fdist 0.249, d_bf 0.017, c_top3 0.084), best bruteforce ratio 2.58 (`zl.delta_int`), production gap +1.97%. There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** I ran `gate.py` myself: PASS with no warnings.
- **verify.sh:** I reran it: OK in 2:57. The output covers the self-test, the byte-exact re-derivation by the separate implementation, the index fields, the manifest totals, 281/284 power chunks matching the footer max statistics (the other 3 are all-null), 0 cadence athletes, and the exclusion list matching the cadence `sources.tsv`.
- **Pins:** all 601 `sources.tsv` ranges carry SHA-256 pins. A `sha256sum -c` spot check of 6 cached chunks passed. `build.sh` reads only `.data/downloads`, and the Python scripts do no network I/O.
- **Decoder:** I read the BYTE_STREAM_SPLIT re-interleave and the null-count and uncompressed-size checks against the footer.
- **Bytes** (my own `struct` scripts in `/tmp/autocollect/<id>/`):
  - Random samples show plausible 100–450 W riding with exact-zero coasting runs.
  - Values routinely exceed 255, so the 16-bit width is honest.
  - A prefix-hash scan found 0 cross-sample near-duplicates.
  - Minority device artefacts are kept as published: about 0.7% of activities are dominated by integer-rounded linear ramps (smart-recording interpolation, mostly one athlete), about 4% are very steady ERG-like rides (nonzero CV < 0.15), and about 4% are dominated by repeated steps (sub-1 Hz held values).
  - These share the family's unit, integer lattice and 1 s grid, and the accepted cadence sibling did not filter indoor rides at all.
- **Rights:** I fetched the HF card at the pinned revision and the revision API metadata. CC0 is confirmed for the whole release, the repository is public and ungated, and the sub-normal source values the card mentions appear as 0.
- **Novelty:**
  - `novelty.py --terms` matches only the cadence recipe and its downstream OOD mirror. `--type cycling_mechanical_power`, `--instrument` and `--archive` each return 0, and the vocabulary has `exercise_cadence` but no cycling power.
  - `novelty.py --url` crashed on another recipe's malformed URL (a tooling bug), so I grepped the manifests directly for GoldenCheetah and 6hfpz.
  - Same-source distinct-quantity precedents exist: the NICER pi/detector pair and the OLMo telemetry families.

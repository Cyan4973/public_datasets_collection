# GeoNet Seismic Benchmark P-phase pick time int64 development

## Outcome

Accepted `geonet_benchmark_seismic_phase_pick_arrival_time_us_i64` after one repair round. It is the first seismic phase-arrival pick-time family in the corpus.

Each value is the absolute UTC time of the P-wave arrival picked on one station trace of a located New Zealand earthquake, stored as int64 microseconds since 1970-01-01. The pick is made either by a GeoNet analyst (`manual`) or by the SeisComP picker (`automatic`). Other 64-bit timestamp families already exist: BGP receive times, lightning strokes, HiSPARC triggers, Borg events, and USGS per-event origin times. This family differs from them:
- It is a per-station measurement nested inside events.
- It is locally unsorted: 46–48% of consecutive deltas are negative within event blocks.
- It mixes automatic picks on the sample grid with free-µs manual picks.

The repair round removed an S-phase series that had been mislabelled auxiliary. It also replaced an incorrect "lattice" description with a sample-grid share that the build computes and verify recomputes.

## Source and rights

- Source: GeoNet Seismic Benchmark Dataset, GNS Science / Earth Sciences NZ (2025), DOI https://doi.org/10.21420/1phs-2j16.
- Files: `s3://geonet-open-data/seismic-products/benchmark-dataset/event_dataset/metadata/metadata_events_<YYYY>.csv`, 2013–2025. There are 13 objects totalling 1,760,350,629 bytes, fetched over anonymous HTTPS.
- Pins: `download.sh` pins each file's S3 versionId, size and multipart ETag, recomputed locally over 8 MiB parts. The per-file sha256 is recorded in `download_inventory.tsv` and rechecked by verify.
- License: CC BY 3.0 NZ.
  - The GNS catalogue record 50e570b2-4b0c-48ae-8cd0-7ad9a17cb0d5 names this exact prefix and `metadata_events_2013.csv`, and states "licensed under a Creative Commons Attribution 3.0 New Zealand License".
  - The AWS Open Data registry entry `geonet.yaml` (bucket `arn:aws:s3:::geonet-open-data`) and the GeoNet AWS page carry the same CC3 grant, with a request to acknowledge GeoNet and its sponsors.
  - The citation, sponsor acknowledgement and modification notice are in the manifest and README.

## Shape and conversion

- Natural record: one published annual event-metadata CSV, one row per event and station trace, ordered chronologically by event. Every event forms exactly one contiguous block (0 re-entries). There are 11–96 block-to-block origin-time inversions per year.
- Primary field: `trace_P_arrival_time`, ISO-8601 UTC text with 6 fractional digits.
- Conversion: `calendar.timegm(Y,M,D,h,m,s)*1_000_000 + int(frac.ljust(6,'0'))`, in exact Python integers, written as little-endian int64. Published row order is kept, with no sorting, deduplication or delta coding.
- Missing values: empty cells are dropped and counted (80,717, 2.7%). A non-conforming timestamp, a value outside the file year ±1 day, a row without 63 fields, or a header change is fatal.
- Not emitted: `trace_S_arrival_time`, `source_origin_time`, `trace_start_time`, the `*_arrival_sample` columns, and the float and categorical metadata.
- Structure statistics, recorded per year in `build_stats.json` and the index field `sample_grid_fraction`:
  - All rows are 100 Hz.
  - Automatic picks lie on their own trace's sample grid (within ±5 µs): 93.8–97.3% of them in 2013–2023 and 99.97–99.99% in 2024–2025.
  - Manual picks are on the grid at 0.1–8.9%, about chance.
  - The on-grid share of all P picks is 0.70–0.91 in 2013–2023, then 0.287 in 2024 and 0.175 in 2025, as the manual share rises to 71.4% and 82.6%.

## Accepted output

- Primary series: `p_arrival_time_us_i64` (int64, little-endian, `derived_operational_numeric`)
- Samples: 13 (2013–2025)
- Primary values: 2,903,927
- Primary bytes: 23,231,416
- Minimum sample: 83,138 values (2014)
- Median sample: 247,172 values (2016)
- Maximum sample: 317,075 values (2025)
- Exact duplicates: 5,626 (0.19%). All are coincident picks at different stations of the same event; there are 0 same-station duplicates.
- Value range: 1,357,001,506,509,457 to about 1.767e15 µs (51 bits)
- Aggregate decoded SHA-256 (samples concatenated in year order): `9df80f518d6a2767a29a3ec0f1008394a4b7724b48bcecb43b0f03bdb89b88f6`
- Strict v2: OK.
  - Own best_bf is 2.494 (top op `zl.delta_int`) and the production gap is −1.48%.
  - The nearest family is `tr_train:capella_cphd_arp_pos_ecef_f64` at fdist 0.131. It is not a clone because the compression ratios differ widely: d_bf 2.76, c_top3 2.79, and gap −75.75%.
  - No redundant-series, sibling-clone, fill or interleave flags were raised.

## Judge checks

- **Gate:** `gate.py` passes with no warnings. I ran `verify.sh` myself: verify OK in 27 s, an independent regex/fromisoformat/struct re-derivation that matches all 13 samples byte for byte and recomputes `sample_grid_fraction`.
- **Local build and download provenance:** `build.sh` reads only local files. The current `download.sh` (mtime 06:15) predates the driver's download run (06:20–06:25, 13 files, listing drift 0).
- **Bytes:** I decoded 5 years with `struct '<q'`. All sha256 values match the index, every value lies inside its file year, and the delta and ms-bin distributions match the documented structure.
- **Third parser on 2024:** I wrote my own fromisoformat parser and ran it on the 2024 CSV. It reproduces `2024.bin` exactly. Travel time (pick minus origin) has median 14.0 s, p99 81.8 s and maximum 183.5 s. 100% of picks lie inside their trace window, and the on-grid share is 0.287446, matching the index.
- **Duplicates (2025):** I classified the duplicates in the 2025 source. All 1,430 same-event duplicates fall on different stations, and none on the same station. Rows are not duplicated.
- **README check:** the README table matches `build_stats.json` value for value.
- **Rights:** I fetched `geonet.yaml` and the GNS catalogue XML myself. CC BY 3.0 NZ covers the exact objects.
- **Novelty:** `novelty.py --url` crashes on a committed URL (Invalid IPv6 URL, a tool bug), so I grepped the repository layers and the downstream trees by hand for the GeoNet host and DOI prefix. There were no real hits. The terms, type, instrument and archive searches also found no match. The USGS `usgs_quake_time_ms` series (per-event origin times) is a different quantity and is not among the Strict v2 neighbours.
- **Homogeneity:** the mix of manual and automatic picks is intrinsic to every annual sample and is documented. Unit, scale and epoch are unchanged across years.
- **Volume:** the 1.3% extraction ratio is tolerated. The kept signal is a large raw per-pick column, not an aggregate, and there is no leaner bulk source. The 13 samples are the full upstream population.
- **Cosmetic follow-up (not blocking):** the header comment in `build.sh` still mentions `trace_S_arrival_time`. The code and all documentation are P-only.

# ea_hydrology_gw_logger_head_maod_mm_i32

Hourly groundwater head (mm above Ordnance Datum Newlyn) from Environment Agency (England) borehole
pressure loggers, qualified sub-daily logged series of the EA Hydrology API. One int32 sample per
measure (one borehole), covering its full published history before 2026-12-01.

- Source: Environment Agency Hydrology API, https://environment.data.gov.uk/hydrology/doc/reference
- License: Open Government Licence v3.0. Every API response carries
  `"license":"http://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/","licenseName":"OGL 3"`.
  `download.sh` checks this block on both listings. Attribution: "Contains Environment Agency
  information (c) Environment Agency and/or database right."
- Series: `gw_logged_hourly_head_maod_mm_i32`, int32, little-endian, one file per kept measure.

## Scope and selection

- `discovery_selection.tsv` (pinned, sha256-checked) lists the 371
  `-gw-logged-i-subdaily-mAOD-qualified` measures whose station has a published `datum` >= 80 m,
  ordered by notation (station GUID). The list comes from
  `measures.json?observedProperty=groundwaterLevel&period=900` (exactly the 1,084 logged measures)
  joined to `stations.json?observedProperty=groundwaterLevel` (3,617 stations), both fetched on
  2026-12-24. `discover.sh` / `scripts/discover.py` reproduce the selection. The datum is the
  borehole reference level, and heads sit below it, so stations with a lower datum cannot keep
  every head >= 65.536 m. Stations without a datum (172) or with datum 0.0 (15) are not requested.
- **Collected scope: `measures.tsv` is the first 124 rows of `discovery_selection.tsv`.**
  `download.sh` checks both sha256 values and the prefix relation. On the first full download run
  (2026-12-24), 124 measures were fetched. From 03:19 local time the EA Hydrology service
  (`environment.data.gov.uk/hydrology/*`, nginx) answered HTTP 403 to every request from this
  client: readings, listings and documentation pages alike. The block was still in place 2.7 h
  later. The flood-monitoring API on the same host still answered 200. The scope was frozen at
  the measures already complete instead of pressing a publisher that had started refusing us.
  Station GUIDs are random UUIDs, so the prefix is a pseudo-random third of the selection with
  respect to geography and aquifer. It is not a curated subset. Extending to all 371 later only
  needs a longer `measures.tsv` prefix and a slower re-run.
- Manual "dipped" measures (`-gw-dipped-i-mAOD-qualified`) are never requested.
- Realized: 49 samples kept of 124 measures. Rejected: 37 `coarse_lattice_segment` (a 10 mm or
  5 mm resolution era, see below), 34 `min_below_65536`, 2 `no_kept_values`, 2 `too_few_values`,
  0 `non_hourly_cadence`, 0 copies (no pair at or above 5%). 5,322,744 int32 values, 21,290,976
  bytes, median 79,893 values per sample (min 18,537, max 262,523).
- Kept aquifers: Chalk 24 (+1 "Chalk Group (undivided)"), blank 14, Upper Greensand 6, Inferior
  Oolite 2, Great Oolite 1, Pleistocene Sands and Gravels 1. Data span 1975-01 to 2026-11. Kept
  quality: Good 4.49 M, Unchecked 0.55 M, Estimated 0.29 M. Dropped rows in kept measures: empty
  2.29 M, off-hour 1.90 M, Suspect 0.20 M, Missing (valued) 6.4 k.

## Download

`download.sh` handles one measure at a time (`JOBS=1`). The EA fair-use note asks bulk users to
keep, ideally, one non-batch request in flight.

- Request: `readings.csv?_limit=2000000&max-date=2026-12-01&_projection=dateTime,value,quality`.
  The projection is 7-17x faster server-side than the default view, with identical
  dateTime/value/quality content (checked on 220,739 rows).
- The gateway returns HTTP 502 after about 120 s on slow queries. When that happens the date
  window is halved recursively (`mineq-date` inclusive, `max-date` exclusive) down to 4 days.
  Other failures retry the window up to 4 times.
- Raw gzip bodies are kept, at about 5 bytes per row. Each window is validated: exact header, 3
  fields per row, dateTime inside the window and non-decreasing, plain decimal values, and a row
  count below `_limit`. `DONE.json` per measure records each window's sha256, rows and quality
  counts, and the windows must chain from the open start to the cutoff.
- Requests are spaced by `PAUSE_S` (default 5 s). HTTP 403 or 429 (publisher throttling or
  block) is never retried. It stops the whole run at once, and the remaining measures are
  deferred to a later run. The first run used a 1 s spacing and 4 retries per window, kept
  retrying after the 403s began, and lost the second half of its budget to them.
- The run stops starting new measures after `RUN_BUDGET_S` (default 19,200 s) and exits 1.
  Re-running skips complete measures. Server latency varies a lot: the same projected full
  history took 4 s once and 119 s an hour later. A complete pull may therefore need more than one
  run.
- Not used: the batch API (`/hydrology/data/batch-readings/batch`). It rejects date filters
  (HTTP 500), serves cached histories of unknown age, and its queue did not move during a
  3-minute probe.

## Build rules

Rows that are dropped become gaps. Gaps are never filled.

- Empty value (quality `Missing`): dropped.
- Quality not in {Good, Estimated, Unchecked}: dropped. This covers `Suspect` and anything else.
  Estimated (EA infill) and Unchecked readings are kept and counted.
- dateTime not at `HH:00:00`: dropped (`off_hour`). The EA says logged groundwater "may be a mix
  of 15min and hourly intervals". Probes show hourly-only, 15-min-only and mixed histories, and a
  few early eras clocked at HH:10, HH:25 or HH:54. Keeping only on-the-hour instants gives every
  sample one hourly lattice. 15-minute eras keep 1 reading in 4.
- Values are converted exactly: `Decimal(value) * 1000` must be integral. Otherwise the whole
  measure is rejected; values are never rounded. The source drops trailing zeros, so on a mm
  series `154.33` and `154.326` are both mm values (1- and 2-decimal strings are trailing-zero
  drops, not a coarser resolution in themselves).

A measure is rejected whole (never clipped) when any of these holds:

- a kept dateTime is duplicated
- fewer than 10,000 kept values
- any kept value is below 65,536 mm or above 2^31-1
- fewer than 100 distinct values
- one value holds more than 50% of the sample
- `coarse_lattice_segment`: split the kept values into index-aligned blocks of 168 (one week of
  hourly values; `values[168*i:168*(i+1)]`, trailing partial block ignored). If any block consists
  only of multiples of 5 mm, the measure is rejected. EA logger histories are not uniformly 1 mm:
  many boreholes have eras published at 10 mm (cm) or 5 mm resolution. Such measures are excluded
  whole, never trimmed, rounded or rescaled, following the `bro_gld_groundwater_level_logger_mm_i16`
  precedent (cm segments excluded whole). Kept samples have a multiple-of-10 share of 0.09-0.45
  (0.105 overall, about the 0.10 of pure mm data); the 0.448 is `032b439b`, mm-lattice steps with
  long flat runs at round values.
- `non_hourly_cadence`: fewer than half of the consecutive kept steps are exactly 3600 s. This
  enforces the one-hourly-lattice claim (kept samples: 99.2-100% exact hourly steps). It is
  checked after the coarse rule, so `4079ae95` (70% 6-hourly, with cm eras) counts as coarse.

Copy rule: measures are taken by decreasing kept count. A measure is dropped when at least half
of its midnight readings are identical (same date, same value) to those of an already retained
measure. `filtered/duplicates.tsv` lists every pair at or above 5%.

## Outputs

- `samples/<id>/gw_logged_hourly_head_maod_mm_i32/<station-guid>.bin`
- `index/<id>/samples.jsonl`. Required fields, plus measure, station, datum, aquifer, first/last
  dateTime, min/max, distinct count, mode share, zero-delta fraction, gap runs, missing hours,
  multiple_of_10_share, multiple_of_5_share, hourly_share,
  dropped-row counts by reason, kept quality mix, decimal-place mix, source windows, and sha256.
- `filtered/<id>/measure_decisions.tsv` and `filtered/<id>/duplicates.tsv`

`verify.sh` re-derives every sample independently. It uses line splitting and string arithmetic
for the mm conversion, with no csv or Decimal. It recomputes the copy rule from exact pair
counts, checks every window body against `DONE.json`, compares samples byte for byte, and checks
the index, floors and manifest totals. On every emitted sample's bytes it also asserts that no
168-value block is all multiples of 5 mm and that the gcd of nonzero first differences is 1.

## Caveats

- The EA revises the data, so quality codes and values change over time. Window hashes are local
  integrity records, not cross-run pins.
- Unchecked (recent, not yet quality-controlled) readings are kept. They can contain logger
  artefacts that the EA would later flag.
- Isolated published spikes are kept as published (no outlier filter). 12 of 49 samples have a
  largest hourly step above 5 m (largest 22.37 m). Example: `2b1257fe…_SU28_65B` has one-hour
  dips of -12.8 m and -22.4 m in 2023-11 and 2024-02 that recover the next hour. Other large
  steps cross unfilled gaps (logger resets or datum changes).
- The scope is 124 of 371 selected measures because the EA service returned HTTP 403 to this
  client (still so on 2026-12-24).
- Nearest families:
  - `bro_gld_groundwater_level_logger_mm_i16`: Dutch BRO hourly heads relative to NAP. These fit
    in 16 bits; this family's heads do not.
  - At 32 bits: `ndbc_dart_bpr_water_column_height_mm_i32`,
    `usbr_rise_daily_reservoir_storage_af_u32` and
    `hubeau_hydrometrie_qmnj_daily_mean_discharge_ls_u32`.

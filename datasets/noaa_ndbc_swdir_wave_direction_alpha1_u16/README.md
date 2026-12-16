# NOAA NDBC Historical Spectral Wave Mean Direction (alpha1) 2022, UInt16

Per-frequency mean wave direction (`alpha1`) from NOAA National Data Buoy
Center directional wave buoys. For each hourly directional wave spectrum, NDBC
publishes the mean direction (whole degrees clockwise from true north, the
direction waves come FROM) in each of 47 frequency bands from 0.0200 to
0.4850 Hz. Each primary sample is one station-year grid (hours x 47 bands) for
calendar year 2022, emitted row-major as stored in little-endian `uint16`.

- Source: <https://www.ndbc.noaa.gov/data/historical/swdir/> (`<station>d2022.txt.gz`)
- Format reference: <https://www.ndbc.noaa.gov/faq/measdes.shtml>
  (`#YY MM DD hh mm alpha1_1 (freq_1) alpha1_2 (freq_2) ...`)
- License: U.S. Government public domain. NWS disclaimer
  (<https://www.weather.gov/disclaimer>): "The information on National Weather
  Service (NWS) Web pages are in the public domain, unless specifically noted
  otherwise, and may be used without charge for any lawful purpose ...".

## Scope

- Product: `swdir` (alpha1) only. `swdir2` (alpha2), `swr1`, `swr2`, `swden`
  and `stdmet` are deliberately not used.
- Year: 2022, all 102 station files in the listing (pinned with exact sizes
  and server last-modified times in `scripts/pinned_files_2022.tsv`;
  58,502,238 bytes total).
- One series, `swdir_alpha1_deg_u16`, one sample per retained station-year.

## Probe facts (2026-12-16)

- Listing: 102 `d2022` files; per-file HEAD sizes 47,823 .. 816,310 bytes.
- `46026d2022.txt.gz`: one header line, 10,173 rows x 47 bands, plain integer
  tokens, min 0, max 359, 360 distinct values, no 999.
- `41025d2022.txt.gz`: 634 rows (partial year), excluded by the row floor.
- The header of 2022 files is a single `#YY  MM DD hh mm .0200 ... .4850` line
  (no units line); the parser tolerates extra `#` lines anyway.

## Policy (identical in build and verify)

- Header: band labels must equal the canonical 47-band list exactly, else the
  file is excluded (`band_layout`). Homogeneous lattice only; nothing is padded.
- Every data row: 5 date/time tokens (year 2022) + exactly 47 tokens, else
  the file is excluded (`row_shape`).
- Tokens must be `N` or `N.0` with value in 0..360 or 999, else the file is
  excluded (`token`).
- Missing values: the NDBC sentinel 999 is kept verbatim as stored value 999.
  No rows are dropped and nothing is imputed. Files with 999 in at least 50% of
  values are excluded (`missing_fraction`).
- Files with fewer than 1000 data rows are excluded (`short_year`).
- Exclusions and reasons are written to
  `filtered/<id>/ingest_stats.json`. `verify.sh` re-derives each exclusion and
  each sample with its own parser and checks they match.

## Outputs

- `samples/<id>/swdir_alpha1_deg_u16/<station>_2022.bin`: uint16 LE, shape
  `[rows, 47]` row-major.
- `index/<id>/samples.jsonl`: standard fields plus `station_id`, `rows`,
  `bands`, `shape`, `missing_999_count`, `min`/`max` (stored values, may be
  999), `min_present`/`max_present`, `distinct_values`, `sha256`.

## Run

```bash
bash staging/noaa_ndbc_swdir_wave_direction_alpha1_u16/download.sh
bash staging/noaa_ndbc_swdir_wave_direction_alpha1_u16/build.sh
bash staging/noaa_ndbc_swdir_wave_direction_alpha1_u16/verify.sh
```

`download.sh` checks each file's exact size, gzip integrity, the NDBC header,
a 2022 first row, and writes `downloads/<id>/SHA256SUMS`. When the sha256
column of `pinned_files_2022.tsv` is filled, mismatches are fatal.

## Notes and caveats

- Two native direction conventions coexist in 2022: most stations write
  0..359, but 14 stations (41008, 44005, 44027, 46035, 46060, 46061, 46070,
  46073, 46076, 46077, 46080, 46081, 46082, 46083) write 1..360 (north = 360,
  no 0). Values are kept verbatim per station; nothing is remapped.
- Circular quantity with a 359 -> 0 (or 360 -> 1) wrap. Low-energy bands (especially the
  lowest frequencies) carry noisy near-uniform directions; energetic bands are
  coherent. This mixture is the nature of the published product.
- Relation to existing recipes: `noaa_ndbc_wave_spectral_density_f64` uses
  the `swden` files (energy density, float64) and `noaa_ndbc_stdmet_historical`
  the bulk met files. `swdir` is a different file family and quantity (the
  directional moment per band, integer degrees) at a different width.
## Realized output (build 2026-12-16)

- 101 samples (station-years), 37,498,339 values, 74,996,678 bytes.
- Excluded: `41025d2022.txt.gz` (short_year, 634 rows). No other exclusions.
- No 999 sentinel appears in any of the 2022 files (missing fraction 0).
- Rows per sample 1,024 .. 10,851 (median value count 408,759). Some stations
  have more than 8,760 rows because they add extra records during part of the
  year. For example, 46086 has 8,628 rows at :40 and 2,223 extra rows at :10.
  Rows are kept as stored, and so the time axis is not always evenly spaced.
- Every sample has 360 distinct stored values. The union has 361 values
  (0..360), because of the two conventions noted below.
- The first build excluded 14 files on value 360. That range check was too
  strict, so the range was widened to 0..360 in both parsers.

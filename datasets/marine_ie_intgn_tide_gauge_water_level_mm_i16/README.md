# Irish National Tide Gauge Network: 5-minute water level above LAT (int16 mm)

Observed sea level above Lowest Astronomical Tide (`Water_Level_LAT`) from the
Marine Institute (Ireland) Irish National Tide Gauge Network, published on the
Marine Institute ERDDAP server as dataset `IrishNationalTideGaugeNetwork`.
Each sample is one station's calendar year of 5-minute readings, stored as
signed int16 little-endian **millimetres**.

## Attribution and license

Data: Marine Institute (Ireland), *Irish National Tide Gauge Network Real Time
Data*, ERDDAP dataset `IrishNationalTideGaugeNetwork`
(ie.marine.data:dataset.2774),
<https://erddap.marine.ie/erddap/tabledap/IrishNationalTideGaugeNetwork.html>.
License: **Creative Commons Attribution 4.0** (ERDDAP global attribute
`license = Creative Commons Attribution 4.0 (https://creativecommons.org/licenses/by/4.0/)`,
`license_URL = https://creativecommons.org/licenses/by/4.0/legalcode`).
`download.sh` fetches the info page and stops if that attribute changes.

## Scope

- Stations: 20 primary gauges (Aranmore, Ballycotton, Ballyglass, Buncranna,
  Castletownbere, Dingle, Dublin Port, Dunmore East, Galway Port, Howth Water
  Level 1, Inishmore, Killybegs, Kilrush Lough, Malin Head, Roonagh Pier,
  Rosslare, Skerries, Sligo, Union Hall, Wexford).
- Excluded: the secondary or duplicate sensors `Galway Port 2`,
  `Howth Water Level 2` and `Union Hall Harbor 2`, plus
  `Kinvara - Unreferenced`, which has no LAT datum. All four have zero
  `Water_Level_LAT` values in the window. The column `Water_Level_OD_Malin`
  uses a different datum and is never requested. The separate river-gauge
  dataset is not used.
- Years: 2019–2025. During 2018 the network moved from 6-minute sampling (and
  15-minute sampling at Castletownbere) to 5-minute sampling. For example,
  Aranmore 2018 is 6-minute until March. 2019 is the first year that is
  5-minute throughout. 2026 is still in progress.
- Completeness: a station-year is kept only if it has at least 80% of its
  5-minute slots (105,120, or 105,408 in leap years). This removes
  commissioning years and years with long outages.
- Removed after the first full download, because their responses fail the
  quality policy below: Sligo 2019 (legacy 6-minute cadence until April),
  Killybegs Port 2021 (1.4% off-grid rows), Dublin Port 2020 (5.6% dropouts
  at -3.2 to -3.4 m), Ballyglass Harbour 2024 (11.9% stuck at -30.659 m),
  Ballyglass Harbour 2025 (stuck at -0.661 m for months), Kilrush Lough 2024
  and 2025 (sensor drift to -1.8..-3.6 m on 5-9% of the year).
- Result: 97 station-years in `scripts/station_years.tsv`, about 9.74 M
  values and about 19.5 MB of output (median about 103 k values per sample).

## Pipeline

1. `download.sh` makes one ERDDAP tabledap CSV query per planned station-year,
   requesting only `time,Water_Level_LAT` (about 2.4–2.8 MB each, about
   262 MB in total). It pauses 2 s between queries and retries 4 times with
   curl retries inside each attempt. Each response goes through
   `scripts/intgn_build.py validate` before it is accepted. That check rejects:
   - HTML or ERDDAP error bodies
   - a header other than `time,Water_Level_LAT` / `UTC,metres`
   - timestamps outside the year or not strictly increasing
   - more than 0.1% of rows off the 5-minute grid
   - values that are not on the 1 mm lattice
   - non-missing counts below 98% of the pinned count
   - more than 5% of the non-missing rows dropped (off-grid, out-of-window or stuck)
   - completeness below 80%

   ERDDAP generates responses per query, so the recipe pins the query plan and
   per-query counts (taken from `orderByCount("station_id")` on 2026-12-16).
   The sha256 of each file is recorded locally in `collection_checksums.sha256`.
2. `build.sh` re-checks those checksums, then calls `scripts/intgn_build.py build`.
   That step converts each value to integer mm with an exactness check, applies
   the missing-value policy below, and writes
   `samples/<id>/water_level_lat_mm_i16/<year>_<station_slug>.bin` (int16 LE)
   plus `index/<id>/samples.jsonl` and `filtered/<id>/build_stats.json`.
3. `verify.sh` runs `scripts/intgn_verify.py`. It re-derives every sample with
   an independent integer-string parser and compares it byte for byte. It also
   checks the index fields (sizes, min/max, dropped counts, sha256), plan
   coverage and manifest totals. It rejects samples with fewer than 100
   distinct values or a range under 1 m.

## Missing values

- NaN or empty values (ERDDAP's rendering of `_FillValue -9999`) and a literal
  `-9999` are dropped.
- Rows off the 300 s grid are dropped (19 rows in total: Ballycotton 2019,
  Galway 2022).
- Values outside [-1000, 7000] mm above LAT are dropped as logger dropouts.
  Examples: readings of about -30 m when a sensor loses submergence (e.g. 48
  readings of -30.253 m at Dublin Port 2023), -1.540 m stuck at Howth 2024,
  -1.694 m stuck at Sligo 2025, a 13.7 m fault at Dunmore East 2024-10-20.
  QC_Flag does not mark any of these. The bound 7000 mm sits above the highest
  plausible value (6.747 m at Galway during Storm Debi, November 2023).
- Maximal runs of 36 or more identical consecutive kept values (3 h) are
  dropped as stuck-sensor output. Natural runs at drying piers (Roonagh,
  Inishmore) reach at most 20. On the current data every such run is already
  outside the window, so this rule is a guard.
- If off-grid, out-of-window and stuck drops together exceed 5% of a
  station-year, the build fails.
- **No despiking.** Isolated transient glitches inside the window are kept as
  published: single-sample negative spikes at Dublin Port 2019 (down to
  -0.965 m), the edges of the Dunmore East 2024-10-20 fault ramp (up to
  6.553 m), and a short negative offset at Union Hall 2024-01-18.
- **Gaps are dropped, not gap-marked.** A sample is the time-ordered sequence
  of kept readings. `gap_count`, `completeness`, the per-reason drop counts,
  `time_first_utc` and `time_last_utc` are recorded in the index.
- `QC_Flag` is not used. Its values are 0 = unknown and 1 = good; there is no
  "bad" value. Recent years and some stations (Dublin Port, Roonagh, Skerries,
  Buncranna) are almost entirely "unknown", so filtering on it would remove
  whole stations rather than bad data.

## Homogeneity

The series has one quantity (water level above LAT), one unit and lattice
(1 mm), one cadence (5 min), one network, and one processing chain (the Marine
Institute real-time pipeline). Typical values range from about -0.3 m to about 6.2 m.
Negative values happen during negative surges, hence signed int16.

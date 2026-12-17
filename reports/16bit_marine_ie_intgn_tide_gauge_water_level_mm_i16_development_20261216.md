# Irish National Tide Gauge Network water level int16 development

## Outcome

Accepted `marine_ie_intgn_tide_gauge_water_level_mm_i16`. Each sample is one station's calendar year of observed 5-minute coastal sea level above Lowest Astronomical Tide (LAT), from the Marine Institute (Ireland) Irish National Tide Gauge Network. Values are stored as signed int16 little-endian millimetres, which is the source's declared 1 mm resolution.

Tide-gauge water level already exists in the local corpus, but only at 64 bits:
- `noaa_coops_water_level` and `noaa_tides_water_level`: NOAA CO-OPS observations.
- `noaa_stofs2d_glo_adcirc_station_water_level_f64`: modelled ADCIRC output.

This recipe is a different agency and network. It is observed in-situ pressure-sensor data on a native integer lattice and is the first water-level family at 16 bits. Novelty kind: `new_content_same_modality`. Measured Strict v2 breadth: **OK**. The nearest family is `local:canoe_ouster_os1_128_ambient_nir_u16` (fdist 0.3157, d_bf 0.34). best_bf is 2.20 with top operation `zl.delta_int`, and the Transformer gap is +0.01%.

## Source and rights

- **Source:** Marine Institute ERDDAP 2.32.0 tabledap dataset `IrishNationalTideGaugeNetwork` (ie.marine.data:dataset.2774). It is queried anonymously, one query per pinned station and calendar year, requesting only `time,Water_Level_LAT`.
- **Variable metadata:**
  - `Water_Level_LAT`: float, metres, `resolution = 1 mm`, `_FillValue = -9999`, `time_sampling = 5 mins`, `sea_level_datum = Lowest Astronomical Tide`.
  - SDN code `SDN:P01::ASLVLTPG`: fixed in-situ pressure sensor.
- **License:** CC BY 4.0. The ERDDAP global attributes are:
  - `license = Creative Commons Attribution 4.0 (https://creativecommons.org/licenses/by/4.0/)`
  - `license_URL = https://creativecommons.org/licenses/by/4.0/legalcode`

  These are dataset-level attributes, so they cover the exact data objects. `download.sh` re-fetches the info page and aborts if the license, units, resolution or fill attribute changes.
- **Attribution:** to the Marine Institute (Ireland), in both the manifest and the README.
- **Pinning:** ERDDAP responses are generated per query, so there are no upstream checksums. The plan is pinned in `scripts/station_years.tsv` (97 rows) with per-query non-missing counts; download requires at least 98% of each. Local sha256 values for the downloaded files are recorded and re-checked by `build.sh`.

## Shape and conversion

- **Natural record:** one station-calendar-year of 5-minute readings, in time order. Gaps are dropped, not gap-marked, and per-sample `gap_count` and per-reason drop counts are recorded in the index.
- **Conversion:** decimal metres → `Decimal × 1000`. The result must be an exact integer, with a float residual below 1e-6, and inside int16; it is then packed as `<h`. This is the same pattern as the accepted `neso_gb_system_frequency_1s_mhz_u16`.
- **Missing values and quality policy:**
  - NaN, empty and -9999 values are dropped.
  - Rows off the 300 s grid are dropped (19 in total), capped at 0.1% per station-year.
  - Values outside [-1000, 7000] mm are dropped as logger dropouts (13,404 in total). Examples are -30 m readings when a sensor loses submergence, stuck -1.540 m at Howth 2024, stuck -1.694 m at Sligo 2025, and a 13.7 m fault at Dunmore East.
  - Runs of 36 or more identical values are treated as stuck; this guard dropped nothing on this data.
  - Total drops are capped at 5% of a station-year, and at least 80% of slots must be kept.
  - No despiking: isolated in-window glitches are kept as published.
- **Excluded:**
  - `Water_Level_OD_Malin`, which uses a different datum.
  - `QC_Flag`, which has no "bad" value and is mostly "unknown" in recent years.
  - The secondary or unreferenced sensors (Galway Port 2, Howth 2, Union Hall 2, Kinvara).
  - Pre-2019 6-minute and 15-minute cadence years.
  - Seven station-years that failed the quality policy; they are listed in the manifest.

## Accepted output

| Item | Value |
|---|---|
| Stations | 20 |
| Years | 2019–2025 (12/12/14/13/15/16/15 samples per year) |
| Primary samples | 97 |
| Primary values | 9,743,284 |
| Primary bytes | 19,486,568 |
| Sample size, min / median / max | 85,344 / 103,204 / 105,026 values |
| Completeness range | 0.812–0.992 |
| Value range | -965 to 6,747 mm |
| Distinct values | 6,502 |
| Dropped values | 13,404 out-of-window, 19 off-grid, 0 stuck, 0 NaN |
| Gap breaks | 21,264 |
| Download size | 262,213,878 CSV bytes |
| SHA-256 over the ordered per-sample SHA-256 values | `2650b84f18d7adf4a3e5c6bd2c6980de9254559658fb9785b1b38a798054df06` |

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I ran `verify.sh` myself: 0 errors. The independent integer-string re-derivation matches byte for byte, and the index, plan and manifest totals agree.
- **Bytes:** I unpacked 13 samples spread across years and coasts with `struct '<h'`.
  - All are smooth semidiurnal tides on the 1 mm lattice: sd 420–1,209 mm, median absolute 5-minute delta 15–48 mm, zlib-9 ratio 1.17–1.41.
  - Jumps over 800 mm are 0.019% of values, at most 0.6% at Dublin Port 2019. These are the documented glitches plus drying-pier re-submergence.
  - Drying-pier floors at Roonagh and Inishmore are negligible: the longest identical run is 20.
  - All 97 sample and source SHA-256 values are unique.
  - A time-aligned comparison of every station pair in 2023 and 2025 found no copies. The closest pair is neighbouring Dublin Port vs Howth, with 0.6% exact matches.
- **Width:** honest. The source is float32 metres at a declared 1 mm resolution, so int16 mm is lossless narrowing to the native lattice, not widening.
- **Rights:** I read the downloaded ERDDAP info CSV myself and confirmed the CC BY 4.0 global attribute. A grep of the scripts found no credentials, `build.sh` makes no network calls, and `__pycache__` is gitignored.
- **Novelty:**
  - `novelty.py --url/--terms` found no erddap.marine.ie or registry matches. I ran it through a `/tmp` wrapper because another recipe's bracketed URL crashes `urlparse` inside `novelty.py`; that is a tooling issue, not part of this recipe.
  - `--type water_level` lists three 64-bit NOAA families only.
  - The instrument line and archive have no matches.
  - The Strict v2 output from the driver had no redundant series, sibling clones, fill warnings or interleave warnings.

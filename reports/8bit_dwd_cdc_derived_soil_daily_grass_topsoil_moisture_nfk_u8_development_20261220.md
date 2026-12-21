# DWD CDC derived soil: AMBAV topsoil moisture (BFGL01_AG) uint8 development

## Outcome

Accepted `dwd_cdc_derived_soil_daily_grass_topsoil_moisture_nfk_u8`, built from the DWD Climate Data Center product
`derived_germany/soil/daily/historical`, version v2.

Each sample is one station's daily record of BFGL01_AG: soil moisture in the 0-10 cm layer, under grass, on DWD's standard loamy-silt soil (wilting point 13 vol%, field capacity 37 vol%). The unit is integer percent of plant-available water capacity (% nFK). DWD's agrometeorological water-balance model AMBAV computes the values from hourly station weather. The recipe declares the series as `derived_operational_numeric`: a pinned DWD-published model product, stored unchanged.

This family is distinct from the other DWD CDC recipes. `dwd_cdc_woodland_fire_danger_wbi_level_u8` uses the `fire_danger_index/` subtree and has five ordinal levels. `dwd_cdc_grids_germany_daily_frost_depth_cm_u8` holds `grids_germany` AMBETI rasters. The hourly and sub-daily observation recipes are station observations. It is also distinct from the other soil-moisture families: `esacci_sm_combined_daily_soil_moisture_f32` is a satellite volumetric grid and `ukceh_cosmos_uk_tdt_soil_vwc_30min_i16` is in-situ TDT. Novelty kind: new content in a known modality, the first modelled % nFK station series and the first soil moisture at 8 bits.

## Source and rights

- Source: https://opendata.dwd.de/climate_environment/CDC/derived_germany/soil/daily/historical/
- Listing of 2026-12-20: 493 station `.txt.gz` files, 223,694,829 bytes. 485 are dated 01-Feb-2026 (data to 2025-12-31), 4 are dated 01-Feb-2025 and 4 are dated 13-Mar-2024.
- Pinning: file name and exact size for all 493 files, sha256 for the 17 authoring probes, and a per-file sha256 inventory written at download.
- Description PDF `BESCHREIBUNG_derived_ermany_soil_daily_historical_de_v2.pdf` (sha256 `164411957935...`). It defines "Bodenfeuchte unter Gras bei lehmigem Schluff zwischen 0 - 10cm (BFGL01_AG) in %nFK" and states that all soil-moisture values come from AMBAV.
- License: CC BY 4.0. `Terms_of_use.txt` at the CDC root (sha256 `85a0a5765c17...`, Status May 2024) says: "The Creative Commons BY 4.0 - Licence "CC BY 4.0" apply". dwd.de/copyright extends CC BY 4.0 to all freely accessible DWD geodata, including location-referenced weather and climate information. The PDF's older GeoNutzV clause is also attribution-only. Attribute Deutscher Wetterdienst.

## Shape and conversion

- Natural record: one station file, i.e. one station's complete daily model record.
- Parsing: gzip, then latin-1 text, `;`-separated tokens padded with spaces, each row ending in `eor`.
  - BFGL01_AG is located by header name. The 33-token header is identical in all 493 files.
  - Every row must have the header width, the file's station id and a strictly increasing valid date, or the build stops.
- Values: integers 0..255 are written unchanged as uint8.
- Missing values: whole-row model-missing days (`-9999`) are dropped and counted. Any other token stops the build.
- Calendar gaps are counted in the index and never filled.
- Excluded columns: the other 30 data columns (deeper layers, other soils and crops, soil temperatures, frost/thaw depths, evapotranspiration). Adding them would create sibling clones or mixed units.
- Excluded stations: those with fewer than 1,000 values, namely 860 (731), 19856 (329) and 20098 (365).

## Accepted output

- Station files validated: 493 (5,459,116 rows)
- Missing values dropped: 1,323 `-9999`, in 6 files: 5 kept stations plus 19856
- Calendar gaps: 11 multi-year holes, 32,145 days, in 10 stations
- Primary samples: 490
- Primary values = bytes: 5,456,368
- Minimum sample: 1,096 values
- Median sample: 12,784 values (a full 1991-01-01..2025-12-31 record; 331 stations are complete)
- Maximum sample: 12,784 values
- Value range: 1..129, with all 129 distinct values present. Mode 114 (3.31%); 65.4% of values are above 100 % nFK.
- Lowest per-sample distinct count: 83 (station 3307)
- Aggregate decoded SHA-256, samples concatenated in index order: `de4e023fb27be0cc132952db670f89438ea2f4b68305a16f8dbc13abca2cd4ff`
- Strict v2 verdict STRONG:
  - best_bf 1.868, top operation `zl.delta_int`, gap -0.05%
  - nearest family `ncei_idd_ionosonde_hourly_critical_frequency_u8:foes_0p1mhz_u8`: fdist 0.439, d_bf 0.18, c_top3 0.33
  - no redundant-series, sibling, fill or interleave flags

## Judge checks

- `gate.py staging/<id>`: PASS, with no warnings.
- `verify.sh`, run by me: passed in 42 s. It is an independent csv-module re-derivation that compares bytes, sha256, index fields and manifest totals.
- `build.sh` / `soil.py` read only local `plan.tsv` and `historical/*.txt.gz`. No network calls and no credentials in any script.
- Bytes, from my own scratch scripts under `/tmp/autocollect/<id>/`:
  - A third positional parser matches the stored bytes exactly for stations 379 (364 `-9999` dropped), 2323 (5,114-day gap), 3307, 44, 13710 (stale file) and 5149 (2 gaps).
  - In 8 random stations, deltas are dominated by -1..-6 per day with positive rain jumps, and values sit on winter plateaus at 104..129.
  - No duplicate sample hashes.
  - Shared 20-value windows: 99.9% of windows are unique to one station, and the most-overlapping pair (3442/5300) shares 3.6%.
  - xz ratio 1.62, xz on deltas 1.88.
  - Full records hold exactly 12,784 values, the day count of 1991..2025.
- Headers: identical in all 493 files, including the 8 stale-dated v2 files.
- Totals: `ingest_stats.json`, the index and the manifest agree on 490 samples, 5,456,368 bytes, 1,323 dropped values and 32,145 gap days.
- Rights: I read the downloaded `Terms_of_use.txt` (hash matches the pin) and the dwd.de/copyright page. Both give CC BY 4.0 with attribution, with no exclusion for DWD model products.
- Novelty: `novelty.py` (a /tmp copy patched around an unrelated malformed URL in another recipe) finds no prior use of derived_germany/soil, BFGL01 or AMBAV. Breadth-key queries return 0/0/0. The soil-moisture neighbours are at f32 and i16 and come from different generation processes.
- Remaining caveats, judged acceptable:
  - This is the 8th DWD CDC u8 recipe, but its bytes are measured distinct.
  - The series is modelled rather than measured, as is the accepted WBI family.
  - Volume is modest (5.46 MB) and extraction is 2.4%, but it is the complete natural population of the column. DWD offers no per-column download.
  - 11 multi-year in-file gaps are concatenated within the station record and recorded in the index.

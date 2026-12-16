# HRSL v1.5 general population float64 development

## Outcome

Accepted `dataforgood_hrsl_v15_population_density_f64`. It holds native float64 persons-per-cell estimates from the Meta / CIESIN High Resolution Settlement Layer (HRSL) v1.5 `hrsl_general` layer, at 1 arcsecond (~30 m) on EPSG:4326.

This is a new source for the `gridded_population_count` measurement type. The only existing family is `jrc_ghsl_pop_e2020_1km_population_grid_f64`, which differs:

- **GHSL:** a continuous modelled disaggregation on a 1 km Mollweide grid, with 0 and -200 NoData kept in place.
- **HRSL:** census-unit counts spread evenly over building-detected 30 m cells. The result is masked, piecewise-constant, 6-decimal streams with long runs and low cardinality.

Strict v2 measured the recipe STRONG. Its nearest family is `tr_train:ndbc_atmp` (fdist 0.767, d_bf 2.0, c_top3 2.38), not GHSL. best_bf is 245.7 and gap_pct is -0.03.

## Source and rights

- Bucket: `https://dataforgood-fb-data.s3.amazonaws.com/hrsl-cogs/hrsl_general/v1.5/`. This is the anonymous AWS Open Data public bucket.
- Mosaic: `hrsl_general-latest.vrt`, 110,123 B, ETag `f03af751516f1543792607b31db60146`, SHA-256 `8b14b44a…076e`. It references 237 tiles: 156 under v1.5 and 81 under v1.1. Only v1.5 tiles named in the VRT were candidates.
- Pinned tiles: 20 files, 827,946,593 bytes, each pinned by size, S3 ETag and Last-Modified (2021-07 to 2023-04). download.sh records SHA-256 per file, and build and verify enforce it.
- License: CC BY 4.0. The AWS Open Data Registry entry `dataforgood-fb-hrsl.yaml` states `License: https://creativecommons.org/licenses/by/4.0/` and lists `arn:aws:s3:::dataforgood-fb-data/hrsl-cogs/` as the COG resource. download.sh re-fetches the entry and fails if the CC BY 4.0 URL disappears.
- Citation: Meta and CIESIN, Columbia University (2022), High Resolution Settlement Layer. Source imagery © 2016 Maxar.

## Shape and conversion

**Natural record.** Each natural record is one producer COG tile, a 10x10-degree "global lattice" mosaic of up to 36032x36032 cells.

**Layout assertions.** Only IFD0 (full resolution) of each little-endian BigTIFF is read. For every file the build asserts:

- the pinned raster size
- BitsPerSample 64 and SampleFormat 3
- Deflate compression, Predictor 1
- 256x256 internal tiles
- GDAL_NODATA `nan`
- a 1-arcsecond pixel scale

**Order.** Tiles are inflated and walked in TIFF tile-index order (north to south, west to east), rows top to bottom inside each tile, with edge padding trimmed.

**Kept cells.** Cells that are finite and > 0 are copied bit-exactly as little-endian float64.

**Dropped cells.**

- NaN NoData cells are dropped. They mean "no building" and make up 99.56% of the 24.7G cells.
- Exact 0.0 cells are dropped: 1,575,782 cells, 1.4% of finite cells, in 13 of 20 tiles (12.4% in Egypt `20_lon_30`).
- Negative or infinite values are fatal.

**Fill rule.** A tile is excluded if its top value covers at least 80% of kept cells, if it has fewer than 100,000 kept cells, or if it has fewer than 5 distinct values. No tile was excluded.

## Accepted output

- Primary series: `hrsl_general_v15_population_f64` (float64, little-endian, ieee754)
- Samples: 20 (all pinned tiles kept, 0 excluded)
- Primary values: 107,638,365
- Primary bytes: 861,106,920
- Minimum sample: 724,999 values (Papua New Guinea `-10_lon_140`)
- Median sample: 4,870,135 values
- Maximum sample: 13,488,450 values (South Africa N `-30_lon_20`)
- Distinct values per tile: 80 (Saudi Arabia) to 41,499 (Brazil)
- Largest top-value share: 17.6% (Afghanistan)
- Float32-exact values: 2,194
- Value range: 0.002223 to 9,465.68 persons per cell
- SHA-256 over the per-sample SHA-256 list, in index order: `3d5c0e72d11d06ee9fec14cf9d6b7608169f148ea4bd9841c1ba45d6864bfdc5`

**Known limitations.**

- The zero-cell and NaN positions cannot be recovered; the samples are masked streams, not rasters.
- The densest tiles (India, Western Europe, Java, Thailand) were left out to stay under 1 GB, so dense urban regimes are under-represented.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I ran it myself and it exited 0 ("verify ok samples=20 bytes=861106920 values=107638365"), re-deriving every sample byte for byte with the recipe's separate verifier.
- **Independent decode:** a minimal BigTIFF IFD0 decoder I wrote myself (struct.iter_unpack, not the recipe's code) reproduced two samples exactly:
  - `-10_lon_140` (724,999 values)
  - `20_lon_30` (4,256,820 values; its 603,533 zero cells match the index)
- **Bytes:**
  - Values are plausible persons per 30 m cell, with per-tile medians of about 1.4–10.7.
  - Values are 6-decimal decimal-rounded doubles: 100% of sampled values in most tiles, about 93% in Brazil and Finland, which carry producer float tails.
  - Almost none are float32-exact, so float64 is the honest native width.
  - The structure is piecewise constant, with mean run lengths from 5.0 (Brazil) to 211 (Afghanistan).
  - Strict v2 reports no fill, sibling-clone or interleave warnings.
- **Rights:** I read the downloaded registry YAML. Its CC BY 4.0 license covers the `hrsl-cogs/` ARN. No credentials appear in any script, and build.sh and verify.sh make no network calls.
- **Novelty:** `novelty.py` URL and term searches (hrsl, high resolution settlement, dataforgood, ciesin, worldpop, landscan, gridded population) match only this staging recipe and its ledger row. `--type gridded_population_count` finds only the GHSL family, and nothing matches downstream.
- **Provenance:** the download log has no WARN lines, so the VRT SHA matched and all 20 files are still referenced by the latest VRT.

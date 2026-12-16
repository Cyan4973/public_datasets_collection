# NOAA OCS BlueTopo 4 m bathymetry elevation float32 development

## Outcome

Accepted `noaa_ocs_bluetopo_4m_bathymetry_elevation_f32`. It holds band 1 (Elevation) of the NOAA Office of Coast Survey National Bathymetric Source BlueTopo compiled bathymetric surface, for the 4 m BH tile class, as native little-endian float32. One sample is one whole tile.

This family is distinct from the accepted NOAA bathymetry-adjacent recipes:
- `noaa_dcdb_rainier_em304_kmall_mrz_soundings_f32` holds raw per-beam multibeam soundings, not a grid.
- The NOAA topobathy lidar recipes hold per-point classification, intensity or GPS time.

It is also distinct from the accepted land elevation rasters:
- `skadi_srtm_hgt` is int16.
- `nasa_pds_mola_megdr_i16` is int16.
- `mapzen_terrarium_3dep_z12_elevation_fixed_i32` is int32, 1/256 m fixed point.

It is the first gridded native-float32 elevation raster in the corpus, and the first seafloor-regime one. Novelty is `new_content_same_modality`. Strict v2 measured it **STRONG**:
- Nearest family `gdelt_goldstein` at fdist 0.65.
- Depth-3 best_bf 22.95, with `zl.tokenize_numeric_sorted` as the top op.
- Transformer gap −11.38%.
- No redundant series, sibling clones, fill warnings or interleave warnings.

## Source and rights

- Source: the anonymous NODD bucket `s3://noaa-ocs-nationalbathymetry-pds/BlueTopo/` (`https://noaa-ocs-nationalbathymetry-pds.s3.amazonaws.com/`), not requester-pays. Product page: https://nauticalcharts.noaa.gov/data/bluetopo.html
- Pinned objects: 44 keys `BlueTopo/<tile>/BlueTopo_<tile>_<YYYYMMDD>.tiff`, with size, S3 ETag (32 plain MD5, 12 multipart) and LastModified recorded in `sources.tsv`. Download is 304,904,153 bytes. Per-file SHA-256 is recorded in `download_plan.tsv` and re-checked by build and verify.
- License: CC0-1.0 / U.S. public domain.
  - The BlueTopo FAQ says: "BlueTopo is free and in the U.S. public domain. There are no restrictions on the BlueTopo products".
  - The OCS Data Licensing page dedicates Coast Survey data under CC0-1.0, and states that NOAA products built from CC0 or CC-BY provider data "will be publicly released with no restrictions on their use".
  - Every tile carries TIFF Copyright tag 33432 = `https://creativecommons.org/publicdomain/zero/1.0/`.
  - As an extra precaution, only tiles whose Contributor raster attribute table lists `cc0-1.0` for every source are selected. 6 stride candidates with a cc-by-4.0 contributor were skipped.

## Shape and conversion

- Natural record: one BlueTopo BH tile GeoTIFF. IFD 0 is a classic little-endian TIFF with 3 pixel-interleaved float32 samples (Elevation, Uncertainty, Contributor), Deflate, predictor 1, 512×512 internal tiles, 4.0 m ModelPixelScale and GDAL_NODATA `nan`.
- Conversion, in pure stdlib:
  - inflate each internal tile to exactly 512·512·12 bytes;
  - take every third uint32 word (sample 0);
  - crop the edge padding to ImageWidth × ImageLength;
  - write the full raster row-major (north to south, west to east).
  Float32 bit patterns are copied unchanged, and NaN no-data (`0x7fc00000`) stays in place. Any layout deviation fails.
- Excluded:
  - Uncertainty, a sibling band in a coarser regime.
  - Contributor, a categorical id raster.
  - Overview IFDs.
  - The BF2 (8 m), BC2 (16 m) and BJ5 tile classes.
- Selection: from 10,857 latest-issue BH keys sorted bytewise, take every 100th key (109 candidates). Keep a candidate only if the layout matches the pin, band-1 GDAL STATISTICS_VALID_PERCENT is at least 90, and every contributor is cc0-1.0. This leaves 44 tiles: SE Alaska 4, Pacific coast 7, Texas and Gulf 3, Great Lakes 7, Florida to Maine 22, Puerto Rico 1.
- Vertical datum: NAVD88 height for 43 tiles and local MSL height for the Puerto Rico tile `BH55M4ZH`, recorded per sample as `vertical_crs`.

## Accepted output

- Primary samples: 44 (series `bluetopo_4m_elevation_f32`)
- Primary values: 154,073,044, of which 147,364,336 are valid and 6,708,708 are NaN (95.6% valid)
- Primary bytes: 616,292,176
- Minimum sample: 2,333,336 values. Median: 3,529,778. Maximum: 4,291,068.
- Elevation range: −1,424.69 m (continental-slope tile BH44P5CB) to +284.33 m (Lake Superior shore tile BH4Q45JG). 26 tiles are entirely ≤ 0 and 6 entirely > 0.
- 100% of valid values are exactly cm-rounded in every tile.
- Distinct values per tile: 411 to 63,607.
- Equal row neighbours: min 0.6%, median 20.5%, max 54%, 22.4% weighted.
- Dominant single value: at most 6.4% of any tile.

## Judge checks

- `python3 tools/autocollect/gate.py staging/noaa_ocs_bluetopo_4m_bathymetry_elevation_f32` passes with no warnings.
- I re-ran `bash verify.sh` and it passed. It runs the self-test, re-derives all 44 rasters byte-for-byte through an independent path, spot-checks 64 pixels per tile, and matches valid fraction and exact float32 min/max against the producer's GDAL band statistics. The download, build and verify logs are present under `.data/logs/<id>/`.
- My own decoder (separate code that reads the TIFF tags with struct) reproduced `BH4TG56N.bin` byte-for-byte. In the same tile, sample 1 spans 4.56–6.66 m (Uncertainty) and sample 2 holds integer contributor ids, which confirms that band 0 is Elevation.
- Byte inspection of 6 tiles:
  - the only NaN pattern is `0x7fc00000`;
  - float exponents fit each tile's depth range;
  - vertical-neighbour |Δ| ≈ horizontal |Δ|, rising sharply at width±k, so the row-major layout and crop are correct;
  - short row and column runs look like smooth cm-step bathymetry.
- Rights: I fetched the BlueTopo FAQ and the OCS data-licensing page and read the quotes myself. TIFF tag 33432 holds the CC0 URL on 3 local tiles. All 105 contributor rows of `BH4JV577.tiff.aux.xml` are `cc0-1.0`. No credentials appear in any script.
- Novelty:
  - `novelty.py --terms` and `--type`/`--instrument`/`--archive` show no BlueTopo or NBS source locally, in the registry, in the ledger or downstream.
  - `novelty.py --url` crashes on a corpus-side bracketed URL (a tool issue), so I replaced it with a host grep, which found no prior use.
  - The nearest same-type families are int16 and int32 land DEMs.
  - `pgc_arcticdem_v41_mosaic_dem_elevation_f32` (ledger: ready_for_download) is a not-yet-accepted float32 DEM. It will face Strict v2 against this family.
- Noted for the future: BlueTopo re-issues tiles under new `_YYYYMMDD` keys. `download.sh` stops on a HEAD size or ETag mismatch, and `discover.sh` re-pins the selection.

# NOAA OCS BlueTopo 4 m compiled bathymetry: Elevation band (float32)

Native little-endian float32 per-cell elevation (metres, positive up) from
band 1 "Elevation" of the NOAA Office of Coast Survey **National Bathymetric
Source BlueTopo** GeoTIFF tiles of the 4 m **BH** tile class. One sample is one
whole tile, cropped to its true size and written row-major. NaN no-data cells
stay in place.

- Source: anonymous NODD bucket `s3://noaa-ocs-nationalbathymetry-pds/BlueTopo/`
  (`https://noaa-ocs-nationalbathymetry-pds.s3.amazonaws.com/`), product page
  <https://nauticalcharts.noaa.gov/data/bluetopo.html>.
- License: CC0-1.0 / U.S. public domain. The BlueTopo FAQ says: "BlueTopo is free and in the U.S.
  public domain. There are no restrictions on the BlueTopo products". OCS Data
  Licensing says: "NOAA products, including those created in whole or in part with
  the Provider's Data, will be publicly released with no restrictions on their
  use". Each TIFF's Copyright tag 33432 holds the CC0 URL. As a precaution, the
  selection also keeps only tiles in which every contributing source is
  `license_name = cc0-1.0` in the Contributor raster attribute table.
- Output: 44 samples, 154,073,044 float32 values, 616,292,176 bytes. The
  download is 304,904,153 bytes.

## Material

BlueTopo is NOAA's compiled "best available" bathymetric surface. It merges
NOAA hydrographic multibeam and single-beam surveys, USACE channel surveys,
topobathy lidar and gridded models onto a UTM (NAD83) grid. NOAA Vyperdatum
transforms the result to a vertical datum, and values are stored
centimetre-rounded. Coarser contributors are upsampled or interpolated, which
produces blocks of repeated values. Each GeoTIFF has 3 float32 samples per
pixel: Elevation, Uncertainty and Contributor id. Only **Elevation** is
emitted:

- Uncertainty is a sibling band with a much coarser value regime, so it is
  left out.
- Contributor is a categorical source-id raster (a proxy, not a measured quantity), so it is not emitted.

Tile classes in the bucket (listing of 2026-12-16): BH4 8,093, BH2 2,192 and
BH5 573 tiles are 4 m. BF2 (519, 8 m), BC2 (282, 16 m) and BJ5 (20) are other
resolution regimes and are excluded. Every selected tile's ModelPixelScale is
checked to be 4.0 m.

The vertical datum is NAVD88 height for the CONUS, Alaska and Great Lakes tiles,
and local MSL height for the one Puerto Rico/USVI tile (`BH55M4ZH`). It is
recorded per sample as `vertical_crs` in `samples.jsonl`. The quantity, unit
(m), cm lattice and compilation process are the same everywhere.

## Selection (`discover.sh`, pinned in `sources.tsv`)

1. ListObjectsV2 of `BlueTopo/` returned 23,358 keys. Keep
   `BlueTopo/BH??????/BlueTopo_BH??????_YYYYMMDD.tiff`, taking the latest issue
   per tile id (one stale older issue, BH4ZZ5G4, is dropped). Sort bytewise,
   which gives 10,857 keys.
2. Take every 100th key (indices 0, 100, …, 10800), giving 109 candidates.
3. For each candidate, range-read the first 32 KB, which holds IFD 0 with the
   GDAL band statistics, and fetch the ~10 KB `.tiff.aux.xml`. Keep a candidate
   only if all of these hold:
   - the layout matches the pin
   - band-1 `STATISTICS_VALID_PERCENT` is at least 90
   - every contributor is cc0-1.0

   This left 44 tiles. 59 candidates failed the valid-percent rule and 6 had a
   cc-by-4.0 contributor.

The byte-sorted tile ids run roughly west to east, so the 44 tiles cover:

| Region | Tiles |
| --- | --- |
| SE Alaska (UTM 8N) | 4 |
| Pacific coast, Washington to California | 7 |
| Texas and the Gulf | 3 |
| Great Lakes (Superior, Michigan) | 7 |
| Florida and the Atlantic coast up to Maine | 22 |
| Puerto Rico | 1 |

Tiles measure 1,109–2,026 × 2,095–2,134 cells. Elevation ranges run from
−1,424.69 m (a continental-slope tile) to +284.33 m (a Great Lakes shore in
NAVD88).

BlueTopo tiles are re-issued under new `_YYYYMMDD` keys over time. If a pinned
key disappears, or its HEAD size or ETag changes, `download.sh` stops. Re-run
`discover.sh` and update `sources.tsv`, the expected totals and the manifest.

## Decode (`scripts/bluetopo.py`, pure standard library)

The source is a classic little-endian TIFF. The decoder checks IFD 0
strictly:

- BitsPerSample 32,32,32 and SampleFormat 3,3,3
- SamplesPerPixel 3 and PlanarConfiguration 1
- Compression 8 (Deflate) and Predictor 1
- 512 × 512 tiles, with no empty tile
- ModelPixelScale 4.0 × 4.0
- GDAL_NODATA `nan`

Any deviation fails. Each tile is zlib-inflated to exactly 512·512·12 bytes and
viewed as uint32. Every third word (sample 0) is taken, edge padding is cropped
to ImageWidth × ImageLength, and the raster is written row-major. This is a
bit-exact copy: NaN keeps its stored pattern `0x7fc00000`. Overview IFDs are
ignored.

`verify.sh` checks the output in three ways:

- It re-derives every raster with an independent path (streaming
  `decompressobj`, `memoryview` striding, absolute-coordinate placement) and
  spot-checks 64 pixels per tile from struct-unpacked triples.
- It checks that the decoded valid fraction is within 0.02 of the producer's
  GDAL `STATISTICS_VALID_PERCENT`, and that float32 min/max exactly equal GDAL
  `STATISTICS_MINIMUM/MAXIMUM`, all pinned in `sources.tsv`.
- It rejects degenerate rasters: a value filling 80% or more of a tile, fewer
  than 100 distinct values, a range under 0.5 m, or a valid fraction under 90%.

The self-test runs before download, build and verify. It covers synthetic
GDAL-style 3-band Deflate TIFFs with edge padding and an overview IFD. It also
checks rejection of predictor 2, LZW, planar 2, 8 m pixels, integer samples,
non-NaN nodata, BigTIFF and corrupt Deflate, plus S3 multipart-ETag arithmetic.

Index min/max ignore NaN and are taken from the stored float32 values.

## Statistics reported by build

The build reports these per tile in the log, in `samples.jsonl` and in
`filtered/<id>/ingest_stats.json`, along with valid-weighted aggregates:

- the fraction of exactly cm-rounded values
- the number of distinct values
- the fraction of valid row neighbours that are equal

Authoring probe on one non-selected tile (BH42L5HJ, Pacific NW, 1533 × 2121):

- 95.23% valid
- 3,263 distinct values over 3.10 M valid cells
- 100% cm-rounded
- 38.4% equal row neighbours
- min/max identical to GDAL's statistics

Realized build over the 44 selected tiles (2026-12-16):

- 147,364,336 valid cells and 6,708,708 NaN cells (95.6% valid overall)
- 100% cm-rounded in every tile
- distinct values per valid cell: min 0.0001, median 0.0011, max 0.018
  (411 to 63,607 distinct values per tile)
- equal row neighbours: min 0.6%, median 20.5%, max 54%, 22.4% weighted.
  Deep or steep tiles (BH4TG56N at −290 to −178 m: 0.6%) behave like a smooth
  DEM; shallow shelf tiles with coarse contributors (BH4V25B5: 51%) are
  run-heavy.
- the most common single value per tile covers at most 6.4% of its cells

## Scripts

- `discover.sh`: listing, header and aux probes, then selection. It produces
  `sources.tsv`. For audit only; it is not called by `download.sh`.
- `download.sh`: HEAD pin check, resumable curl, then size, ETag, layout and
  full-inflate validation. Writes `download_plan.tsv` with SHA-256.
- `build.sh` / `verify.sh`: local files only. Logs go to
  `.data/logs/noaa_ocs_bluetopo_4m_bathymetry_elevation_f32/`.

# ArcticDEM v4.1 32 m mosaic DEM-count uint8 development

## Outcome

Accepted `pgc_arcticdem_v41_mosaic_dem_count_u8`. It contains the native uint8 per-pixel count layer of the Polar Geospatial Center (PGC) ArcticDEM v4.1 32 m mosaic. Each value is the number of SETSM stereo strip DEMs that contributed to one 32 m mosaic pixel. The strip DEMs come from Maxar WorldView-1/2/3 and GeoEye-1 stereo pairs.

This is the corpus's first PGC/ArcticDEM material and its first stereo-DEM observation-count raster. The 8-bit geospatial-raster modality already exists (WorldCover, JRC GSW occurrence, CTrees canopy height), so this is a new quantity from a new source, not a new modality.

## Source and rights

- Source: AWS Open Data bucket `pgc-opendata-dems`, prefix `arcticdem/mosaics/v4.1/32m/` (us-west-2), read over anonymous HTTPS.
  - The listing of 2026-12-16 holds 2,485 `*_32m_v4.1_count.tif` keys (2,314,698,809 bytes), last modified 2023-07-08.
  - ETags are plain MD5s.
- License: CC BY 4.0.
  - AWS registry entry `pgc-arcticdem.yaml`: `License: "Creative Commons Attribution 4.0 International (CC BY 4.0)"` for `arn:aws:s3:::pgc-opendata-dems/arcticdem/mosaics/`.
  - PGC STAC collection `arcticdem/mosaics/v4.1/32m.json`: `"license": "CC-BY-4.0"`.
- Citation: Porter et al. 2023, "ArcticDEM - Mosaics, Version 4.1", doi:10.7910/DVN/3VDC4W, with the NSF-OPP acknowledgement. Both are recorded in the manifest.

## Shape and conversion

- Natural record: one ArcticDEM v4.1 32 m mosaic tile, 100 km × 100 km in EPSG:3413, 3131 × 3131 px.
- Selection: sort the 2,485 count keys by byte order, take indices 0, 32, …, 2464 (78 candidates), and keep the tiles whose PGC `density.txt` is ≥ 0.65. This leaves 60 tiles.
- Pinning: keys, sizes, ETags and densities are pinned in `sources.tsv`. `download.sh` checks size and ETag with a HEAD request before the transfer, and size, MD5 and COG layout after it.
- Decoding is pure standard-library Python:
  - little-endian BigTIFF parse;
  - IFD 0 must be 8-bit, SampleFormat 1, LZW, Predictor 1, 512² tiles, GDAL_NODATA "0";
  - GDAL block leader/trailer checks;
  - table-based TIFF-LZW decode (MSB-first, early change), with edge-tile padding cropped off.
- Output: the raster is written unchanged as raw row-major uint8.
- Zeros: 0 means no contributing DEM (it is also the GDAL nodata value). It is kept in place, so spatial adjacency is preserved.

## Accepted output

| Measure | Value |
|---|---|
| Primary samples | 60 |
| Values per sample | 9,803,161 (all samples) |
| Primary values / bytes | 588,189,660 |
| Download bytes | 66,942,976 |
| Zero fraction per tile | 0.000–0.337 (median 0.020) |
| Mean valid count per tile | 1.78–37.5 (median 8.5) |
| Distinct values per tile | 8–101 (median 25) |
| Maximum per tile | 7–100 (median 24) |
| Largest single-value share in a tile | 0.476 (tile 47_72, value 2) |

Strict v2 verdict: OK.
- Nearest family: `opendata_bcn_bicing_station_bikes_available_u8:mechanical_bikes_available_u8` (fdist 0.185, d_bf 0.71, c_top3 0.86), not a clone.
- best_bf 32.5, top op `zl.range_pack`, gap_pct -1.16.
- No redundant, sibling-clone, fill or interleave flags.

## Judge checks

- `gate.py staging/pgc_arcticdem_v41_mosaic_dem_count_u8`: PASS, no warnings.
- I ran `verify.sh` myself: `verify ok samples=60 total_bytes=588189660`.
  - It re-decodes every tile with byte equality.
  - It cross-checks 12 tiles per image with the bit-serial reference decoder.
  - It re-checks SHA-256 and MD5.
- `build.sh` uses only local files.
- I wrote an independent decoder (3-byte-window bit reader, dict LZW table) and decoded tiles 35_12, 47_72 and 32_44 in full. All three are byte-identical to the emitted samples.
- I compared those rasters with PGC's GDAL-generated 1565² overview IFD. Agreement is 0.92–0.98 (nearest neighbour) and 0.97–0.997 (non-zero mean ±1), which confirms tile placement and cropping.
- Edge columns and rows match their neighbours 94–99.5%, so there are no padding artifacts.
- Upper histogram tails taper with no saturation spike. Per-pixel change rates of 1.4–9% give integer plateaus bounded by strip seams.
- License: I fetched the AWS registry YAML and the PGC STAC collection myself; both state CC BY 4.0 and cover the exact objects. The STAC item confirms the `count` asset is uint8 with nodata 0. No credentials appear in any script.
- Novelty:
  - `novelty.py --url` (bucket path, bucket name, registry URL): no matches.
  - `--terms` arcticdem / polar geospatial / setsm: no matches.
  - `--type`, `--instrument` and `--archive`: 0 each.
  - `transformer/source_data/u8` has no DEM-count family.
  - Precedent for a published observation-count map as a primary series: `wmap_n_obs_f32`.
- Caveats noted, none blocking:
  - The builder's summary misstates the download size as 655 MB; the log shows 66,942,976 bytes.
  - The README's "Strict v2 must be re-run on the full build" note is now satisfied, since the driver re-ran it with verdict OK.
  - The card proposed dropping zeros; the recipe keeps them, which is the better choice.

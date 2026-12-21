# ArcticDEM v4.1 32 m mosaic maxdate int16 development

## Outcome

Accepted `pgc_arcticdem_v41_mosaic_dem_maxdate_days_i16`. It holds the native int16 `*_maxdate.tif` layer of the Polar Geospatial Center ArcticDEM v4.1 32 m mosaic. Each value is the acquisition date of the newest SETSM stereo strip DEM (Maxar WorldView-1/2/3, GeoEye-1) kept for one 32 m pixel, in integer days since 2000-01-01, with 0 = no contributing DEM.

This is a new quantity for the corpus, taken from an already-collected product. The accepted siblings `pgc_arcticdem_v41_mosaic_dem_count_u8` (per-pixel strip count) and `pgc_arcticdem_v41_mosaic_dem_elevation_f32` (surface elevation) read different files from the same tile directories. Both explicitly exclude the maxdate and mindate layers. No date raster of this kind exists locally or downstream.

## Source and rights

- Source: the public AWS Open Data bucket `s3://pgc-opendata-dems/arcticdem/mosaics/v4.1/32m/`, read over anonymous HTTPS. It holds 2,485 `*_32m_v4.1_maxdate.tif` keys, 1,237,404,491 bytes, LastModified 2023-07-08.
- Pinned objects: 46 COGs, 27,288,795 bytes. Each key is pinned in `sources.tsv` with its size, single-part MD5 ETag, PGC density and STAC `end_datetime`. Per-file SHA-256 is recorded at download time.
- License: CC BY 4.0. The AWS Open Data registry entry `pgc-arcticdem.yaml` grants it for `arn:aws:s3:::pgc-opendata-dems/arcticdem/mosaics/`. The PGC STAC collection `32m.json` and the per-tile STAC items also say `"license": "CC-BY-4.0"`.
- Required attribution: Porter et al. 2023, "ArcticDEM - Mosaics, Version 4.1", doi:10.7910/DVN/3VDC4W, and "DEMs provided by the Polar Geospatial Center under NSF-OPP awards 1043681, 1559691, 1542736, 1810976, and 2129685". Both are carried in the manifest.

## Shape and conversion

- **Natural record.** One 100 km × 100 km mosaic tile: IFD0 of `<tile>_32m_v4.1_maxdate.tif`, a 3131 × 3131 raster.
- **Tile selection.** Sort the keys by byte order, take every 44th index (0, 44, …, 2464; 57 candidates), and keep those with PGC density ≥ 0.65. That leaves 46 tiles; the 11 dropped are coastal or edge tiles. The stride of 44 instead of the sibling's 32 keeps the output under 1 GB.
- **Decode path.** A little-endian BigTIFF COG with 512 × 512 LZW tiles, predictor 1, SampleFormat 2 (int16) and GDAL_NODATA 0. The BigTIFF parser and both LZW decoders are imported, not copied, from the accepted count recipe. The layout is re-pinned to 16-bit signed. Edge padding is cropped, and values are written row-major as raw little-endian int16, unchanged. Nodata 0 stays in place.
- **Checks in build and verify.** Build and verify fail on:
  - any negative value;
  - any valid value outside 2557..8612 days;
  - nodata above 35% of a tile;
  - any single value filling 80% or more of a tile;
  - fewer than 6 distinct values;
  - a valid fraction more than 0.03 from PGC density;
  - the STAC `end_datetime` day missing from the raster, or more than 0.1% of pixels after it (epoch check);
  - duplicate rasters.

## Accepted output

| Item | Value |
|---|---|
| Primary samples | 46 |
| Primary values | 450,945,406 |
| Primary bytes | 901,890,812 |
| Sample shape | 3131 × 3131 int16, 9,803,161 values each (min = median = max) |
| Valid range | 3371..7978 days (2009-03-25 to 2021-11-04) |
| Nodata fraction | 0.000 to 0.334 per tile |
| Largest single-value share | 0.378 (64_30) |
| Distinct values per tile | 24 to 1,449 |
| Download | 27,288,795 bytes |

Strict v2 (driver): verdict STRONG.
- best_bf ≈ 1,530 (top op `zl.range_pack`), gap_pct −3.73, mode share 0.386.
- Nearest family: `tum_rgbd_depth_u16` at fdist 0.472 (d_bf 5.02, c_top3 3.30, not a clone).
- No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Mechanics.** `gate.py` passes with no warnings.
- **Reproducibility.** I ran `verify.sh` myself and it passed: 46 samples, 901,890,812 bytes. Every tile re-decodes byte-equal, and 12 tiles per image are cross-checked with the reference decoder. `build.sh` and `verify.sh` make no network calls (grep of the scripts and the imported sibling module). `download.latest.log` shows the driver fetched all 46 files with MD5 = ETag.
- **Independent decode.** I wrote a standalone BigTIFF IFD parser and TIFF-LZW decoder in `/tmp`, sharing no code with the recipe. On 20_47, 71_49 and 34_16, tiles 0, 6, 24, 42 and 48 (corners, cropped edges and centre) match the emitted samples with 0 row mismatches. The IFD0 tags confirm int16, LZW, 512 × 512 tiles, 32 m pixel scale and nodata '0'.
- **Bytes, 10 samples (via array/struct).**
  - No negatives, and every valid value is above 255, so the 16-bit width is used honestly.
  - Patches of constant date, with mean horizontal runs of 39 to 326 pixels.
  - Year shares: 2020 is 37%, 2021 is 41%.
  - Month shares: February 19%, April 28%, December 0.1%, which fits spring snow-cover stereo collection and polar night.
  - Weekdays are roughly uniform.
- **Epoch, checked against STAC strip lists.**
  - In 45_65 and 38_16, every distinct raster value equals an acquisition date in the tile's STAC `pgc:pairname_ids`. Shifts of ±1 day or ±1 year match only a handful of values.
  - In 16_40, 20_47 and 71_49, values off the strip-date list cover 0.02%, 0.12% and 0.004% of valid pixels. These are seam or unlisted-strip residue in the native product, not a second regime.
  - 16_40's maximum, 7531, equals its STAC `end_datetime` of 2020-08-14.
- **Rights.** I fetched the AWS registry YAML, which says CC BY 4.0 for the mosaics ARN. The STAC collection and a tile item also say CC-BY-4.0. There are no credentials in any script and no personal data.
- **Novelty.**
  - `novelty.py --url` crashes on a malformed URL in an existing manifest (tool bug), so I ran it through a tolerant `/tmp` wrapper. It matched only at the shared `32m/` directory level against the two siblings, and both exclude maxdate by name.
  - `--type` and `--instrument` return 0 matches. `--archive` matches only `count_u8`.
  - The downstream registry has only the count and elevation families.
- **Primary status.** The values are an ordinal elapsed-time quantity with magnitude, not a flag, mask, ID or calendar decomposition. Two accepted per-pixel rasters are the precedent: `usgs_lcmap_conus_v13_scstab_spectral_stability_days_u16` (elapsed days) and `pgc_arcticdem_v41_mosaic_dem_count_u8` (lineage count). The screened-out MCD64A1 burn date differed in two ways: it was 91% fill, and its values were day-of-year codes.
- **Non-blocking notes.**
  - The `build.sh` header comment names `arcticdem_maxdate.py` where it means the sibling `arcticdem_count.py`.
  - The script docstring describes the epoch check more strictly than the code, which allows up to 0.1% of pixels after `end_datetime`. The manifest and README describe the implemented rule correctly.
  - A future `mindate` recipe from the same tiles should be screened as a likely sibling of this one.

# Geomorpho90m geomorphon landform uint8 development

## Outcome

`opentopography_geomorpho90m_geomorphon_landform_u8` is accepted. It holds 24 whole 5x5-degree Geomorpho90m 3-arc-second geomorphon ("geom") tiles, stored as native uint8 landform class codes.

This is the corpus's first terrain-morphometry or landform classification family at any width. It is not a new modality: categorical uint8 geo rasters already exist (ESA WorldCover land cover, HydroSHEDS D8 flow direction, MRMS precipitation flags). The quantity is new: a DEM-derived classification of local relief form from the line-of-sight ternary pattern. Its texture has much higher frequency than patchy land cover.

## Source and rights

- Files: the OpenTopography Community DataSpace `OTDS.012020.4326.1` (doi:10.5069/G91R6NPX), S3 prefix `dataspace/OTDS.012020.4326.1/raster/geom/`. The prefix holds 57 per-block `geom_90M_<block>.tar.gz` objects (listing not truncated).
- Pinned archives:
  - `geom_90M_n30e060.tar.gz`: 224,589,551 B, sha256 `dbe75229abee671fe22f3ead0d0d4f93b90d311bd3319c6bc8b1d718a0a2bd51`
  - `geom_90M_n30e090.tar.gz`: 300,084,475 B, sha256 `4d5e4d06a0588a26479f1eff2cf0da897119f564faadd58ac6eaeda1f7b09be6`
  - `geom_90M_n30w120.tar.gz`: 287,953,589 B, sha256 `5dd5dc8c65bc1b9ad839b5f1b2f606d6bc71466aa8f1e58d2c96d0179681129a`
  - Total download: 812,627,615 B.
- License: CC BY 4.0.
  - The grant comes from the authors' PANGAEA record 899135, which says "License: Creative Commons Attribution 4.0 International (CC-BY-4.0)".
  - The record's abstract says all Geomorpho90m variables "are readily available at resolutions of 3 and 7.5 arc-seconds under the WGS84 geographic system".
  - The Sci Data paper's Data Records section (Amatulli et al. 2020, 7:162) lists the 3-arcsec WGS84 product at the OpenTopography repository (doi:10.5069/G91R6NPX).
  - The OpenTopography page lists "Use License: Not Provided" and asks only for acknowledgement.
  - The TIFF tags (`Artist = Giuseppe Amatulli`, `ImageDescription = geom ... resolution 3 arc-seconds`) identify the files as the authors' own.
- Caveat: the input MERIT-DEM is dual-licensed CC BY-NC 4.0 / ODbL 1.0. The recipe relies on the authors' CC BY grant for the derived layer. Even under the ODbL option, the worst case is an open license this corpus already accepts.

## Shape and conversion

- Natural record: one Geomorpho90m 5x5-degree GeoTIFF tile, 6000 x 6000 cells at 1/1200 degree. That is the producer's file unit in the MERIT tiling. The tars group up to 36 tiles per block, and the recipe never shards or concatenates tiles.
- Decoding:
  - Pure-stdlib streaming of gzip and tarfile; nothing is extracted to disk. Zero-size self hard links are skipped.
  - Classic TIFF or BigTIFF IFD parse.
  - 6000 single-row Deflate strips are inflated and concatenated, north to south.
- Fatal checks:
  - Size, BitsPerSample 8, SampleFormat 1, Compression 8, Predictor 1.
  - PlanarConfiguration 1 or 2 (equivalent for a single band).
  - GDAL_NODATA '0', pixel scale, a tie point matching the tile name, and ImageDescription starting with `geom `.
  - Strip length, and any value above 10.
- The output bytes are the producer's values, unchanged. Nodata 0 stays in place.
- Selection: a tile qualifies with at least 95% nonzero cells and no class above 60%. Qualifying tiles are sorted by name, and 24 are taken evenly spaced (floor((i+0.5)n/24)).
- The 27 rejected tiles are flat Kazakh steppe, West Siberian and Great Plains tiles (class 1 at 61-91%), plus Pacific, Hudson Bay and Bohai/Yellow Sea nodata tiles.

## Accepted output

- Tiles scanned: 108 (3 blocks x 36). Qualifying: 81. Selected: 24.
- Selected tiles: 15 in Central/East Asia (n30e060, n30e090) and 9 in western/central North America (n30w120).
- Primary samples: 24.
- Primary values and bytes: 864,000,000. Every sample is exactly 36,000,000 values.
- Nodata cells in selected tiles: 0. All 10 classes are present in every tile.
- Largest class per tile: 23.7% (n35e110) to 58.0% (n35e060).
- Aggregate class shares:

| class | name | share |
|---|---|---|
| 1 | flat | 29.97% |
| 2 | peak | 0.52% |
| 3 | ridge | 6.14% |
| 4 | shoulder | 4.35% |
| 5 | spur | 9.52% |
| 6 | slope | 29.29% |
| 7 | hollow | 8.30% |
| 8 | footslope | 5.19% |
| 9 | valley | 6.53% |
| 10 | pit | 0.18% |

- Strict v2: OK.
  - best_bf 4.749 (top op `zl.sparse_num`), transformer gap -0.73%.
  - Nearest family: `tr_train:gas_label`, fdist 0.243, d_bf 1.94, c_top3 1.96.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py staging/<id>` PASS with no warnings: 24 samples, median 36,000,000 values, width 8.
- **Verify:** I ran `verify.sh` myself and it exited 0.
  - It re-checks archive sizes and SHA-256 against the manifest pins.
  - It re-derives 108/81/24 with an IFD parser and inflater that share no code with the builder.
  - Every sample SHA-256, histogram, min/max and fill limit matched, and the manifest totals matched.
- **Local-only scripts:** I read build.sh, geom.py and verify_geom.py. They read local files only, with no network imports, and contain no credentials.
- **Byte inspection** (stdlib, 6 samples):
  - Values are only 1..10.
  - Neighbouring cells are equal 55-76% of the time horizontally and 47-66% vertically. Horizontal equality rises with latitude, as expected on a geographic grid.
  - zlib-9 gives 0.186-0.278 and xz 0.165-0.253 on 4.2 MB slices.
  - Equality between tile pairs is at chance level (0.10-0.22), so there are no duplicates.
  - Edges and centre rows look natural.
- **Spot decode:** I decoded `geom_90M_n45w115` from the n30w120 tar with my own minimal TIFF reader. Its SHA-256 `26427d7e...3182` matches the index, and I confirmed its tags myself (tie point -115/50, Artist, ImageDescription, GDAL_NODATA).
- **Rights:** I opened the PANGAEA text export (CC BY 4.0, 3-arcsec in the abstract), the Sci Data full text via Europe PMC PMC7256046 (Data Records names OpenTopography for 3-arcsec), and the OpenTopography portal ("Not Provided", acknowledgement only).
- **Novelty:** `novelty.py` with the URLs and distinctive terms found no recipe, registry, downstream or downstream-registry match. `--type/--instrument/--archive` returned 0 for all three. The vocabulary has no terrain-morphometry type.
- **S3 listing:** 57 geom archives, which matches the manifest. The card's 60 was a scout estimate.

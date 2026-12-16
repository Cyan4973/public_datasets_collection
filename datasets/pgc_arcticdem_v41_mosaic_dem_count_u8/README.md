# ArcticDEM v4.1 32 m mosaic: per-pixel stereo-DEM observation count (uint8)

Native uint8 count layer of the Polar Geospatial Center (PGC) ArcticDEM v4.1
mosaic. Each value is the number of SETSM stereo strip DEMs that contributed
elevations to one 32 m mosaic pixel. The strip DEMs come from Maxar
WorldView-1/2/3 and GeoEye-1 stereo pairs. Each sample is one whole mosaic
tile: 3131 x 3131 pixels, 100 km x 100 km in EPSG:3413. It is decoded from
PGC's Cloud-Optimized GeoTIFF `<tile>_32m_v4.1_count.tif` and emitted
unchanged as a row-major raw uint8 raster.

- **Why it is a primary series.** The count is a published geophysical
  product layer (STAC asset `count`), not a mask or helper array. It records
  how many independent elevation observations stack up per pixel. That
  number reflects the Maxar acquisition history, SETSM matching success over
  each surface, and the strip footprints, which gives seam-bounded plateaus
  of integer counts. WMAP observation-count maps are a precedent.
- **Value 0** means no contributing DEM: ocean, outside the land/ice
  footprint, or a coverage gap. PGC also declares 0 as GDAL nodata, but it
  is a true count of zero. It is **kept in place**, so each sample keeps the
  full 2D raster and its row adjacency. Zeros are never dropped.
- **Only the 32 m v4.1 count layer** is used. No REMA, no 2 m or 10 m
  mosaics, and no dem/mad/maxdate/mindate/datamask/browse layers.

## Source and license

- Bucket: `s3://pgc-opendata-dems/arcticdem/mosaics/v4.1/32m/`, read over
  anonymous HTTPS at `https://pgc-opendata-dems.s3.us-west-2.amazonaws.com/`.
  The listing of 2026-12-16 holds 27,326 keys, including 2,485
  `*_32m_v4.1_count.tif` files (2.31 GB). They were last modified
  2023-07-08, and their ETags are plain MD5s.
- License: CC BY 4.0, from the AWS Open Data registry entry
  `awslabs/open-data-registry/datasets/pgc-arcticdem.yaml`:
  `License: "[Creative Commons Attribution 4.0 International (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/)"`.
  The PGC STAC collection `arcticdem/mosaics/v4.1/32m.json` also says
  `"license": "CC-BY-4.0"`.
- Required citation (PGC acknowledgement policy): Porter, C., Howat, I.,
  Noh, M.J., Husby, E., Khuvis, S., Danish, E., Tomko, K., Gardiner, J.,
  Negrete, A., Yadav, B., Klassen, J., Kelleher, C., Cloutier, M., Bakker,
  J., Enos, J., Arnold, G., Bauer, G., and Morin, P., 2023, "ArcticDEM -
  Mosaics, Version 4.1", https://doi.org/10.7910/DVN/3VDC4W, Harvard
  Dataverse, V1.
- Required acknowledgement: "DEMs provided by the Polar Geospatial Center
  under NSF-OPP awards 1043681, 1559691, 1542736, 1810976, and 2129685."

## Selection rule

The rule is implemented by `scripts/arcticdem_count.py select` and
reproduced by `discover.sh`:

1. Sort the 2,485 count keys by byte order.
2. Take indices 0, 32, 64, ..., 2464, which gives 78 candidates.
3. Keep the candidates whose PGC `density.txt` (valid-pixel fraction) is at
   least 0.65, i.e. at most 35% zeros. This keeps **60 tiles**.

The other 18 candidates are coastal or edge tiles with more zeros, and they
are skipped rather than padded. In the build, the density must match the
decoded non-zero fraction within 0.03; on 9 probe tiles it matched exactly.

- Download: 66,942,976 bytes.
- Output: 60 x 9,803,161 = 588,189,660 bytes.

Keys, sizes, ETags, LastModified and densities are pinned in `sources.tsv`.

Before pinning, the smallest overview (391 x 391) of every selected tile was
probed with range requests:

- the most frequent value covers at most 0.50 of a tile (48_71, count 2);
- each tile has at least 8 distinct values;
- per-tile maxima range from 7 to about 100. The low end is in the
  northern Urals and western Siberia (tiles 46_69-48_71, 55-60 E,
  60-64 N), where pixels mostly have 1-3 overlapping DEMs. The high end is
  in Northwest Territories (35_12), Baffin Island (21_30), and interior and
  eastern Greenland (27_42, 24_47). Bounding boxes come from the per-tile
  STAC items.

Realized full-resolution statistics are printed by the build and stored in
`filtered/<id>/ingest_stats.json`.

| tile | sorted index | COG bytes | PGC density | overview distinct | overview max | overview top value |
|---|---|---|---|---|---|---|
| 11_38 | 32 | 1,625,332 | 0.885 | 50 | 49 | 0@0.116 |
| 13_38 | 64 | 1,433,461 | 0.904 | 46 | 46 | 0@0.096 |
| 17_32 | 160 | 2,078,819 | 0.903 | 66 | 65 | 0@0.096 |
| 19_41 | 224 | 876,634 | 1.000 | 23 | 24 | 9@0.158 |
| 20_39 | 256 | 1,193,866 | 1.000 | 35 | 35 | 13@0.124 |
| 21_30 | 288 | 2,174,865 | 0.985 | 77 | 82 | 25@0.068 |
| 22_24 | 320 | 1,244,285 | 0.709 | 57 | 60 | 0@0.291 |
| 23_17 | 352 | 856,586 | 0.915 | 22 | 23 | 6@0.217 |
| 23_69 | 384 | 589,603 | 0.830 | 23 | 22 | 1@0.419 |
| 24_47 | 416 | 1,822,408 | 0.792 | 98 | 97 | 0@0.208 |
| 25_38 | 448 | 1,588,253 | 1.000 | 63 | 69 | 15@0.099 |
| 27_42 | 544 | 1,800,346 | 1.000 | 73 | 82 | 18@0.093 |
| 28_71 | 608 | 812,095 | 0.670 | 19 | 18 | 0@0.328 |
| 29_39 | 640 | 1,197,286 | 1.000 | 33 | 40 | 15@0.121 |
| 30_64 | 704 | 1,062,910 | 0.961 | 23 | 22 | 8@0.107 |
| 32_12 | 768 | 890,912 | 0.725 | 21 | 20 | 0@0.275 |
| 32_44 | 800 | 1,988,074 | 0.663 | 96 | 95 | 0@0.338 |
| 33_23 | 832 | 852,640 | 0.731 | 29 | 30 | 0@0.268 |
| 33_66 | 864 | 1,025,116 | 0.883 | 16 | 15 | 4@0.138 |
| 35_12 | 928 | 869,016 | 0.962 | 101 | 100 | 8@0.185 |
| 35_68 | 960 | 773,352 | 0.926 | 16 | 15 | 2@0.372 |
| 38_16 | 1056 | 700,842 | 0.957 | 24 | 24 | 7@0.138 |
| 39_18 | 1088 | 1,082,071 | 0.759 | 28 | 31 | 0@0.240 |
| 41_67 | 1152 | 781,705 | 0.980 | 19 | 18 | 5@0.158 |
| 42_70 | 1184 | 638,007 | 0.996 | 12 | 11 | 2@0.303 |
| 43_69 | 1216 | 591,788 | 0.998 | 17 | 16 | 2@0.272 |
| 44_68 | 1248 | 599,724 | 0.993 | 18 | 17 | 2@0.353 |
| 45_69 | 1280 | 560,592 | 0.975 | 21 | 20 | 2@0.353 |
| 46_69 | 1312 | 421,745 | 0.964 | 10 | 9 | 2@0.419 |
| 47_72 | 1344 | 427,365 | 0.979 | 8 | 7 | 2@0.475 |
| 48_71 | 1376 | 451,056 | 0.997 | 11 | 10 | 2@0.504 |
| 49_68 | 1408 | 767,685 | 0.981 | 21 | 20 | 2@0.237 |
| 50_61 | 1440 | 1,079,714 | 0.899 | 21 | 21 | 7@0.164 |
| 52_16 | 1504 | 802,347 | 0.998 | 21 | 21 | 8@0.169 |
| 52_72 | 1536 | 758,381 | 0.955 | 25 | 24 | 2@0.226 |
| 53_61 | 1568 | 889,953 | 0.900 | 36 | 37 | 9@0.142 |
| 54_50 | 1600 | 1,376,525 | 0.904 | 89 | 90 | 11@0.110 |
| 55_67 | 1664 | 1,304,324 | 0.807 | 13 | 12 | 0@0.193 |
| 56_53 | 1696 | 1,600,488 | 0.888 | 37 | 41 | 11@0.166 |
| 57_23 | 1728 | 1,763,198 | 0.881 | 92 | 92 | 0@0.118 |
| 57_69 | 1760 | 895,535 | 0.997 | 15 | 14 | 4@0.185 |
| 58_52 | 1792 | 1,140,507 | 0.983 | 38 | 39 | 7@0.176 |
| 60_52 | 1888 | 1,104,279 | 0.989 | 33 | 33 | 9@0.193 |
| 61_31 | 1920 | 1,476,542 | 0.871 | 69 | 74 | 0@0.128 |
| 61_63 | 1952 | 848,209 | 0.995 | 18 | 17 | 4@0.208 |
| 62_43 | 1984 | 1,607,824 | 0.984 | 41 | 42 | 14@0.114 |
| 63_26 | 2016 | 1,209,349 | 0.989 | 48 | 47 | 7@0.165 |
| 63_58 | 2048 | 844,120 | 0.985 | 13 | 12 | 2@0.259 |
| 64_42 | 2080 | 1,283,501 | 0.991 | 20 | 21 | 12@0.137 |
| 65_28 | 2112 | 1,175,920 | 0.994 | 25 | 24 | 8@0.120 |
| 65_60 | 2144 | 991,834 | 0.991 | 21 | 20 | 2@0.221 |
| 66_48 | 2176 | 985,259 | 0.992 | 23 | 22 | 8@0.194 |
| 67_36 | 2208 | 1,159,957 | 0.990 | 27 | 26 | 8@0.157 |
| 68_58 | 2272 | 1,156,081 | 0.997 | 20 | 19 | 5@0.155 |
| 69_50 | 2304 | 1,186,226 | 0.989 | 24 | 23 | 9@0.143 |
| 70_45 | 2336 | 1,112,090 | 0.998 | 22 | 21 | 7@0.176 |
| 71_41 | 2368 | 1,348,952 | 0.973 | 29 | 28 | 8@0.127 |
| 72_38 | 2400 | 1,314,994 | 0.988 | 29 | 28 | 10@0.176 |
| 73_42 | 2432 | 1,378,939 | 0.995 | 37 | 36 | 7@0.141 |
| 76_24 | 2464 | 1,369,489 | 0.970 | 36 | 35 | 6@0.095 |

## Scripts

- `discover.sh` is for audit only and is never called by the other scripts.
  It lists the bucket with ListObjectsV2 continuation tokens, fetches
  `density.txt` for the stride candidates, and prints `sources.tsv`. It
  reproduced the pinned file byte-for-byte on 2026-12-16.
- `download.sh` runs the decoder self-test, a liveness range GET, and for
  each tile:
  - a HEAD check of the pinned size and ETag;
  - a resumable `curl -C - --retry 10 --speed-limit 1024 --speed-time 120`
    into a `.part` file;
  - then exact size, MD5 = ETag, and a layout check (`check-file`): BigTIFF
    magic 43, 3131 x 3131, 8-bit, SampleFormat 1, LZW, predictor 1, 512 x
    512 tiles, `GDAL_NODATA` 0, overview IFDs, block leader/trailer, and an
    LZW decode of the first and last tile.

  SHA-256s go to `downloads/<id>/download_plan.tsv`.
- `build.sh` runs the self-test, then decodes IFD 0 of each tile in
  parallel (about 0.5 s per tile). It writes
  `samples/<id>/arcticdem_32m_dem_count_u8/<tile>.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs the self-test, then:
  - re-decodes every tile and requires byte equality;
  - re-decodes 12 tiles per image, all four corners included, with an
    independent bit-serial LZW decoder;
  - recounts zeros;
  - re-checks SHA-256/MD5, index fields, manifest totals, the density match
    and the degeneracy rules.
- `scripts/arcticdem_count.py` is the pure-stdlib decoder, adapted from the
  accepted `ctrees_ca2020_naip_tree_height_u8` COG decoder: no predictor,
  nodata 0, a fixed 3131 x 3131 size and MD5 ETags. Its self-test covers:
  - synthetic LZW streams (KwKwK, clear codes, 12-bit codes) and a known
    early-change vector;
  - synthetic GDAL-style BigTIFF COGs with edge tiles, leaders/trailers and
    an overview;
  - rejection of predictor 2, nodata 255, a wrong size, a corrupt leader and
    classic TIFF.

Build and verify fail if:
- a tile has more than 35% zeros;
- one value fills 80% or more of a tile;
- a tile has fewer than 6 distinct values or a maximum below 4;
- the valid fraction differs from the PGC density by more than 0.03;
- two rasters are duplicates.

## Caveats

- The 32 m mosaic is PGC's coarsest product, generated alongside the 2 m and
  10 m mosaics. The count here is the native uint8 layer PGC publishes at
  32 m, not a local resampling.
- Mean counts differ a lot between regions: about 2 in the northern
  Urals tiles, and tens in heavily revisited Canadian Arctic and Greenland
  tiles. This is the natural range of one quantity from one
  generation process, not a mix of regimes.
- Early Strict v2 gate on 9 probe tiles: verdict `OK`. The nearest family is
  `opendata_bcn_bicing_station_bikes_available_u8` (fdist 0.16, d_bf 0.55,
  so not a clone). The gate must be re-run on the full build.

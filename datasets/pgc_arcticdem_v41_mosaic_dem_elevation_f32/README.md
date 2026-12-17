# ArcticDEM v4.1 32 m mosaic: surface elevation (native float32, 1/128 m lattice)

Native IEEE float32 elevation layer of the Polar Geospatial Center (PGC)
ArcticDEM v4.1 mosaic. Each value is the surface elevation, in metres above
the WGS84 ellipsoid, of one 32 m mosaic pixel. PGC derives it from SETSM
stereo-photogrammetry strip DEMs of Maxar WorldView-1/2/3 and GeoEye-1
imagery, co-registered and blended into 100 km tiles. Each sample is one
whole mosaic tile: 3131 x 3131 pixels, 100 km x 100 km in EPSG:3413. It is
decoded from PGC's Cloud-Optimized GeoTIFF `<tile>_32m_v4.1_dem.tif` and
emitted bit-exactly as a row-major raw little-endian float32 raster.

- **Structured float32.** Every valid value is an exact multiple of
  1/128 m, so its low mantissa bits are zero. The build checks this on every
  value of every tile and fails on any deviation. Values reach the low
  thousands of metres, so they cannot round-trip through float16. This is a
  quantized float regime. It is not noisy full-mantissa float data like
  centimetre-rounded decimal DEMs.
- **Nodata -9999** (GDAL_NODATA, also the STAC `nodata`) is **kept in
  place**, so each sample keeps the full 2D raster. Realized nodata is 0 in
  12 of the 21 tiles, 3 to 50,048 pixels (at most 0.51%) in eight more, and
  246,222 pixels (2.51%) in 46_69.
- **Only the 32 m v4.1 DEM layer** is used. No REMA, no 2 m or 10 m mosaics,
  no strip DEMs, and no count/mad/maxdate/mindate/datamask/browse layers.
- **Relation to the accepted `pgc_arcticdem_v41_mosaic_dem_count_u8`.**
  That recipe uses the `*_count.tif` file of the same tile directories, which
  holds the uint8 number of contributing strip DEMs. This recipe uses
  `*_dem.tif`, a different file holding a different quantity, at a different
  width. The 21 tiles here are a subset of the count recipe's 60 tile ids,
  because both strides start from the same sorted key list.

## Source and license

- Bucket: `s3://pgc-opendata-dems/arcticdem/mosaics/v4.1/32m/`, read over
  anonymous HTTPS at `https://pgc-opendata-dems.s3.us-west-2.amazonaws.com/`.
  The listing of 2026-12-16 has 2,485 `*_32m_v4.1_dem.tif` files (55.6 GB,
  1.4-34 MB each), last modified 2023-07-08.
- ETags: 2,191 of these files are S3 multipart uploads. A HEAD with
  `?partNumber=1` returned `Content-Length: 8388608` and
  `x-amz-mp-parts-count`, and every listed part count equals
  ceil(size / 8 MiB). The recipe therefore recomputes the S3 ETag (MD5 of
  the concatenated 8 MiB part MD5s, then `-N`) and compares it with the
  pinned value. All 21 selected files are multipart uploads.
- License: CC BY 4.0, from the AWS Open Data registry entry
  `awslabs/open-data-registry/datasets/pgc-arcticdem.yaml`:
  `License: "[Creative Commons Attribution 4.0 International (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/)"`.
  The PGC STAC collection `arcticdem/mosaics/v4.1/32m.json` and each
  per-tile STAC item also state `"license": "CC-BY-4.0"`. The item's `dem`
  asset declares `data_type: float32`, `unit: meter` and `nodata: -9999`.
- Required citation (PGC acknowledgement policy): Porter, C., Howat, I.,
  Noh, M.J., Husby, E., Khuvis, S., Danish, E., Tomko, K., Gardiner, J.,
  Negrete, A., Yadav, B., Klassen, J., Kelleher, C., Cloutier, M., Bakker,
  J., Enos, J., Arnold, G., Bauer, G., and Morin, P., 2023, "ArcticDEM -
  Mosaics, Version 4.1", https://doi.org/10.7910/DVN/3VDC4W, Harvard
  Dataverse, V1.
- Required acknowledgement: "DEMs provided by the Polar Geospatial Center
  under NSF-OPP awards 1043681, 1559691, 1542736, 1810976, and 2129685."

## Selection rule

The rule is implemented by `scripts/arcticdem_dem.py select` and reproduced
by `discover.sh`:

1. Sort the 2,485 DEM keys by byte order.
2. Take indices 32, 96, 160, ..., 2464 (i % 64 == 32), which gives 39
   candidates.
3. Keep the candidates whose PGC `density.txt` (coverage fraction) is at
   least 0.95. This keeps **21 tiles**.

The density.txt figure counts strip-DEM coverage, not valid pixels in the
32 m DEM layer. The DEM is often more complete: 38_16 has density 0.957 and
no nodata pixels, and 35_12 has density 0.962 and no nodata pixels. The
filled pixels are on the same 1/128 m lattice. Build and verify therefore
only require the valid fraction to be at least density - 0.03.

The other 18 candidates have densities from 0.013 to 0.915 (coastal, edge
or void-heavy tiles). They are skipped rather than padded.

- Download: 580,066,527 bytes.
- Output: 21 x 9,803,161 x 4 = 823,465,524 bytes, under the 1 GB cap.

A plain stride is used, so terrain is not chosen by hand. Tile centroids
from the STAC items:

| tile | sorted index | COG bytes | PGC density | centroid lat, lon | region |
|---|---|---|---|---|---|
| 19_41 | 224 | 14,459,919 | 1.000 | 70.33, -43.67 | Greenland ice sheet |
| 21_30 | 288 | 25,602,293 | 0.985 | 69.76, -73.30 | Baffin Island |
| 27_42 | 544 | 13,249,931 | 1.000 | 77.51, -38.66 | Greenland ice sheet (north) |
| 35_12 | 928 | 28,687,120 | 0.962 | 63.66, -124.08 | Northwest Territories (Mackenzie Mts.) |
| 38_16 | 1056 | 27,213,082 | 0.957 | 67.55, -129.17 | Northwest Territories |
| 42_70 | 1184 | 29,858,318 | 0.996 | 63.21, 47.91 | NE European Russia |
| 44_68 | 1248 | 29,218,181 | 0.993 | 64.81, 52.25 | Komi |
| 46_69 | 1312 | 28,379,372 | 0.964 | 63.66, 55.92 | Komi / northern Urals foreland |
| 48_71 | 1376 | 29,451,075 | 0.997 | 61.58, 58.82 | northern Urals |
| 52_16 | 1504 | 29,633,093 | 0.998 | 65.39, -160.14 | western Alaska (Seward Peninsula) |
| 57_69 | 1760 | 30,429,327 | 0.997 | 60.26, 75.07 | West Siberian plain |
| 60_52 | 1888 | 26,566,974 | 0.989 | 69.32, 104.47 | Central Siberian plateau (north) |
| 61_63 | 1952 | 27,983,078 | 0.995 | 62.42, 87.34 | Krasnoyarsk Krai |
| 63_26 | 2016 | 31,014,386 | 0.989 | 65.65, 167.80 | Chukotka |
| 64_42 | 2080 | 28,725,888 | 0.991 | 68.51, 131.35 | Yakutia (Verkhoyansk) |
| 65_60 | 2144 | 29,654,167 | 0.991 | 61.66, 96.48 | Central Siberian plateau |
| 67_36 | 2208 | 31,008,778 | 0.990 | 65.55, 144.64 | Yakutia (Indigirka) |
| 68_58 | 2272 | 28,614,040 | 0.997 | 60.55, 102.53 | Angara region |
| 70_45 | 2336 | 27,726,968 | 0.998 | 62.95, 126.33 | Yakutia (Lena) |
| 72_38 | 2400 | 32,012,128 | 0.988 | 61.41, 139.54 | Okhotsk / Magadan uplands |
| 76_24 | 2464 | 30,578,409 | 0.970 | 54.95, 159.93 | Kamchatka |

COG sizes run from 13 MB (smooth ice sheet) to 32 MB (rough terrain) for
39.2 MB of raw float32 each. Siberia dominates because it dominates
ArcticDEM's land tiles. The density filter removes most coastal tiles.

## Decoding

IFD 0 of each COG is a 3131 x 3131 float32 band (BitsPerSample 32,
SampleFormat 3) with LZW compression (5), the floating-point predictor (3),
512 x 512 tiles (7 x 7 = 49, TileOffsets LONG8) and `GDAL_NODATA` `-9999`.
All 21 pinned headers were checked by range request. Per tile:

1. Check the GDAL block leader (uint32 size) and trailer (the last 4 bytes
   repeated).
2. TIFF-LZW decode (MSB-first 9-12-bit codes, Clear 256, EOI 257, early
   change) to exactly 1,048,576 bytes.
3. For each 2,048-byte row (512 samples), undo the byte-wise horizontal
   differencing (running sum mod 256). Then de-interleave the 4 byte planes
   (plane k = big-endian byte k, plane 0 = sign/exponent) into float32 and
   write each sample little-endian.
4. Crop edge-tile padding to 3131 x 3131. GDAL pads edge tiles with 0.0,
   which the crop removes.

Authoring probe: tiles 0, 24 and 48 of 27_42 and tile 24 of 72_38 were
range-fetched. The fast decoder and the independent reference decoder
(bit-serial LZW plus explicit-loop predictor undo) agreed byte for byte.
All valid values were on the 1/128 m lattice. Ranges were 2,450.06-2,512.93
m (Greenland, about 7,000 distinct values per 512 x 512 tile) and
926.91-1,716.84 m (72_38, 76,076 distinct). Roughly 0.8% of values are
integral metres.

## Scripts

- `discover.sh` is for audit only and is never called by the other scripts.
  It lists the bucket with ListObjectsV2 continuation tokens, fetches
  `density.txt` for the stride candidates, and prints `sources.tsv`.
- `download.sh` runs the decoder self-test, a liveness range GET, and for
  each tile:
  - a HEAD check of the pinned size and ETag;
  - a resumable `curl -C - --retry 10 --speed-limit 1024 --speed-time 120`
    into a `.part` file, with no hard time bound;
  - then the exact size, the recomputed S3 ETag, and `check-file`. That
    check covers the full layout (magic 43, 3131 x 3131, 32-bit float, LZW,
    predictor 3, 512 tiles, nodata -9999, overview IFDs, leader/trailer). It
    also fully decodes the first, central and last tile, with no NaN allowed
    and every valid value required on the 1/128 m lattice.

  SHA-256s go to `downloads/<id>/download_plan.tsv`.
- `build.sh` runs the self-test, then decodes IFD 0 of each tile in
  parallel (`ARCTICDEM_WORKERS`, default 6). It writes
  `samples/<id>/arcticdem_32m_dem_elevation_f32/<tile>.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`. Index
  rows carry `min`/`max` (including -9999 when present), `valid_min`/
  `valid_max`, `nodata_count`, `distinct_values` and `sha256`. All
  statistics are read back from the stored float32 values.
- `verify.sh` runs the self-test, then:
  - re-decodes every tile and requires byte equality;
  - re-decodes 8 tiles per image, all four corners included, with the
    independent reference decoder;
  - re-checks the lattice, NaN absence and the nodata count in the integer
    bit domain (a separate implementation from the float-domain check in
    build);
  - re-checks SHA-256/ETag, index fields and statistics, manifest totals,
    the density floor and the degeneracy rules.
- `scripts/arcticdem_dem.py` is the pure-stdlib decoder. Its BigTIFF and
  LZW parts are copied from the accepted count_u8 recipe; it adds the
  predictor-3 step, the float32 checks and multipart ETags. Its self-test
  covers:
  - LZW round trips and a known early-change vector;
  - a hand-checked predictor-3 vector and random predictor-3 round trips;
  - synthetic float32 BigTIFF COGs with edge tiles, decoded by both paths;
  - lattice checks that must flag a single off-lattice, subnormal or NaN
    value;
  - rejection of predictor 1/2, integer SampleFormat, nodata 0/nan, a wrong
    size, a corrupt leader and classic TIFF;
  - the multipart ETag helper.

## Failure rules (build and verify)

Build or verify fails on any of the following:

- a layout deviation, a sparse tile, an LZW error, or a leader/trailer
  mismatch;
- any NaN or inf, or any valid value off the 1/128 m lattice;
- a nodata fraction above 0.08, or a valid fraction more than 0.03 below
  the pinned PGC density;
- one value filling 50% or more of a tile, fewer than 5,000 distinct values,
  or a valid span under 20 m;
- elevations outside -1000..10000 m;
- duplicate rasters;
- totals that differ from the manifest.

## Realized build (2026-12-16)

- 21 samples, 205,866,381 float32 values, 823,465,524 bytes; gate PASS.
- Every valid value is on the 1/128 m lattice. No NaN or inf.
- Valid ranges per tile go from 2,282-2,644 m (north Greenland ice sheet,
  46,124 distinct values) to 78-3,536 m (Kamchatka, 264,153 distinct values).
  Distinct values per tile range from 11,370 (West Siberian plain) to
  264,153. About 0.8% of values are integral metres.
- Valid minimums slightly below 0 m (21_30, 57_69, 61_63) are WGS84
  ellipsoidal heights, not errors.

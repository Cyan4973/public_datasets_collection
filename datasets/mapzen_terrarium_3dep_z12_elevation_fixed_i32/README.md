# AWS Terrain Tiles Terrarium z12, Interior CONUS (NED/3DEP 1/3"), Int32

324 Mapzen/Tilezen **Terrarium** elevation tiles at zoom 12 over interior CONUS.
Each tile is decoded from its 24-bit RGB-packed fixed-point encoding to one
256x256 little-endian int32 raster of elevation in **1/256 m** units.

```sh
bash staging/mapzen_terrarium_3dep_z12_elevation_fixed_i32/download.sh   # 324 PNGs, 35,762,458 bytes
bash staging/mapzen_terrarium_3dep_z12_elevation_fixed_i32/build.sh
bash staging/mapzen_terrarium_3dep_z12_elevation_fixed_i32/verify.sh
```

## Source and rights

- Bucket: `s3://elevation-tiles-prod` (AWS Open Data, us-east-1), anonymous HTTPS.
  Objects: `terrarium/12/<x>/<y>.png`, pinned by S3 `versionId`, size and MD5
  ETag in `sources.tsv`. Terrain tiles v1.1 (built 2017Q3; Last-Modified 2017-11).
- The AWS registry entry names
  [joerd `docs/attribution.md`](https://github.com/tilezen/joerd/blob/master/docs/attribution.md)
  as the License. That document says: "3DEP (formerly NED) are several public
  domain datasets released by USGS: *All 3DEP products available through The
  National Map are in the public domain and may be used without restriction.*"
  Credit line: "3DEP data courtesy of the U.S. Geological Survey."
- Every selected tile's `x-amz-meta-x-imagery-sources` header lists only
  `ned13/...` images (NED/3DEP 1/3 arc-second), so no SRTM, ETOPO1, INEGI,
  NRCAN or other terms are involved.
- Caveat: the tile product has no separate formal license file. Rights rest on
  the attribution document plus the public-domain source. `skadi_srtm_hgt` from
  the same bucket was accepted on the same basis.

## Selection rule (`discover.sh`, HEAD requests only)

1. Regular z12 lattice: x = 628 + 16i (≤ 1292), y = 1400 + 16j (≤ 1752), i.e.
   966 tiles about 0.94° apart over the CONUS bounding box.
2. Keep tiles whose `x-amz-meta-x-imagery-sources` lists **only** `ned13/`
   images (422). This drops any tile touching ocean or topobathy, SRTM/GMTED,
   ETOPO1, Mexican or Canadian sources, or **1/9 arc-second** (`ned/ned19_*`)
   lidar patches. At z12 the joerd table mixes those in.
3. PNG ≥ 50,000 bytes (401). This drops hydro-flattened water surfaces: a Lake
   Michigan tile is ned13-only but a constant 1,001-byte PNG.
4. Interior buffer: all four lattice neighbours (±16 tiles, ≈ 1°) must be US
   NED land (only `ned13/` or `ned/ned19` sources, ≥ 50 KB) (326). This keeps a
   buffer of about 1° from coasts, the Canadian border and the Great Lakes.
5. Border-proximity exclusions (324), added after the first build. NED 1/3″
   source cells along the Rio Grande extend into Mexico, so rule 4 does not
   buffer the Mexican border everywhere:
   - 12/836/1672 (31.28–31.35° N, 106.5° W) lies about 45 km south of Ciudad
     Juárez, inside Mexico. 11% of its pixels sit on whole-metre flats, against
     a median of 0.4% for the other tiles.
   - 12/916/1720 (27.61–27.68° N, 99.45° W) is within about 10 km of the Rio
     Grande at Laredo.

   By tile-centre coordinates, every remaining tile is at least about 50 km
   from an international border.

The result spreads over the Cascades, Sierra Nevada, Great Basin, Colorado
Plateau, Rockies, Great Plains, Ozarks, Gulf coastal plain interior,
Appalachians and New England. Realized decode range: 4.67–3,711.45 m
(codes 1,196..950,132). Every tile uses all 256 low-byte values. Corpus-wide,
the most frequent low-byte value covers 0.45% of pixels. The share of
whole-metre pixels (low byte 0) is at most 1.8% per tile, median 0.40%, close
to the uniform 1/256 = 0.39%.

## Decode

Strict pure-stdlib PNG decode (`scripts/terrarium.py`):
- check the signature and every chunk CRC
- IHDR must be exactly 256x256, depth 8, colour type 2, compression/filter 0,
  non-interlaced
- IDAT chunks must be contiguous; concatenate them
- zlib-inflate to exactly 256·769 bytes; reverse filters 0–4 with bpp = 3

The Terrarium formula is `elev_m = R*256 + G + B/256 − 32768`
([formats.md](https://github.com/tilezen/joerd/blob/master/docs/formats.md)).
The stored value is the exact fixed-point integer behind it:

    code = R*65536 + G*256 + B − 8388608        (int32 LE, code/256 = metres)

Samples are row-major (north→south, west→east), one `z12_x<x>_y<y>.bin` per
tile (262,144 bytes).

The build first runs a self-test: synthetic PNGs using every filter type and a
mixed sequence, multiple IDAT chunks, terrain and noise images, both unfilter
implementations, plus rejections (bad CRC, truncation, colour type 6, filter
type 5).

Fatal per-tile checks in both build and verify:
- a value outside −100..4500 m
- one value covering > 50% of pixels
- > 0.1% of pixels at exactly 0 m
- < 1000 distinct codes
- a hollow fractional byte: < 200 distinct low-byte values, or > 5% of
  pixels with low byte 0 (whole-metre data)

A frequent non-zero low byte is allowed. A hydro-flattened lake or reservoir
surface is a single code, which reaches up to 17.3% of a tile. It is bounded by
the 50% mode check instead. The first build used a stricter "any low-byte value
> 5%" rule. It flagged 11 tiles: 10 lake/reservoir tiles and the Mexican tile
above.

`verify.sh` re-decodes every tile with a separate, pixel-oriented unfilter. It
compares the result byte for byte with the samples, re-checks the index
(fields, min/max, sha256), rejects duplicate payloads and requires the corpus-wide
low byte to stay spread (no value > 1%).

## Scope

324 samples × 65,536 values = 21,233,664 int32 values, 84,934,656 bytes.
The 35,762,458 bytes downloaded are all kept. PNG filter types in the source
rows: 1 (Sub) 4,187, 2 (Up) 7,988, 4 (Paeth) 70,769. Types 0 and 3 are never
used, so only the synthetic self-test exercises them.

## Contrast with nearest families

- **`skadi_srtm_hgt`** (16-bit, same bucket): one SRTM 1″ tile in unprojected
  lat/lon HGT format, big-endian int16, integer metres. This recipe differs in
  every respect:
  - source DEM: USGS NED/3DEP 1/3″ instead of SRTM radar
  - grid: Web-Mercator z12 resampling instead of the native geographic grid
  - encoding: 24-bit fixed point with a fully used 1/256 m fractional byte
    instead of integer metres
  - width: 32-bit
  - scope: 324 tiles spread over CONUS instead of one tile.
- **`nasa_pds_mola_megdr_i16`**: Mars, 16-bit integer metres.
- **32-bit lidar families** (`usgs_3dep_nc_geiger_laz_x_i32`,
  `swisstopo_swisssurface3d_alps_las_z_i32`): per-point scaled LAS integer
  coordinates in point order, not gridded rasters. Neither appears among the
  10 nearest Strict v2 neighbours.
- The bucket's `geotiff/` product carries the same resampled elevations as
  float32. This recipe uses only the Terrarium encoding.

## Caveats

- Derived product: elevations were resampled by joerd from 10 m NED to the
  Mercator grid, so the series is declared `derived_operational_numeric`.
  Terrarium is a stable, machine-facing format consumed directly by renderers
  (MapLibre/Mapbox `raster-dem` with `encoding: terrarium`, Tangram).
- Only 3 of the 4 bytes are used. The top byte is always 0x00 (no pixel is
  below sea level; the minimum is 4.67 m).
- Flat-water patches (reservoirs, rivers) inside tiles are genuine NED
  hydro-flattening and are kept unless they exceed the 50% flat-fill check.

## Strict v2 (zlsim gate)

Verdict OK, no sibling clones, no fill or interleave warnings. best_bf 3.08
(top op `zl.range_pack`), production geomean 3.10, gap −5.67%.

The nearest neighbour is `tr_train:active_matter_concentration_f32`. Its
feature distance of 0.137 is below the 0.15 threshold, but it is not a clone:
d_bf 0.58 and c_top3 0.62, against thresholds of 0.05 and 0.10. The next
nearest is the local `the_well_active_matter_concentration_f32` at fdist 0.205.

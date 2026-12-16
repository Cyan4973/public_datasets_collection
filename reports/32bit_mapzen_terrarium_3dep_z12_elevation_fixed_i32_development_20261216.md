# AWS Terrain Tiles Terrarium z12 (USGS NED/3DEP 1/3″) fixed-point elevation int32 development

## Outcome

Accepted `mapzen_terrarium_3dep_z12_elevation_fixed_i32`. It collects zoom-12 Mapzen/Tilezen **Terrarium** Web-Mercator elevation tiles over interior CONUS. The only source behind every tile is USGS NED/3DEP 1/3 arc-second. Each tile is decoded to the exact Terrarium fixed-point integer, in units of 1/256 m.

This is the first 32-bit gridded DEM raster in the local corpus, and downstream has none either. The existing DEM rasters are 16-bit and integer-metre: `skadi_srtm_hgt` (SRTM HGT, different objects in the same bucket) and `nasa_pds_mola_megdr_i16` (Mars). Downstream 32-bit has only point or tabular elevations (`geonames_dem_i32`, `geonames_elevation_i32`, `tabular_elevation_f32`). Novelty kind: new content in a known modality.

## Source and rights

- Bucket: `s3://elevation-tiles-prod` (AWS Open Data, us-east-1), anonymous HTTPS. Objects are `terrarium/12/<x>/<y>.png?versionId=<id>`, from terrain tiles v1.1 (Last-Modified 2017-11).
- 324 objects are pinned by S3 versionId, size and single-part MD5 ETag in `sources.tsv`. The pinned download is 35,762,458 bytes, and sizes run from 52,729 to 140,318 bytes per tile.
- License: the AWS registry entry (`awslabs/open-data-registry` `datasets/terrain-tiles.yaml`) names `tilezen/joerd/docs/attribution.md` as the License. That document states: "All 3DEP products available through The National Map are in the public domain and may be used without restriction". Credit line: "United States 3DEP (formerly NED) … terrain data courtesy of the U.S. Geological Survey."
- Every pinned tile's `x-amz-meta-x-imagery-sources` header lists only `ned13/` images, so no other source's terms apply.
- Caveat: the tile product itself has no separate formal licence file. `skadi_srtm_hgt` from the same bucket was accepted on the same basis.

## Shape and conversion

Tile selection is deterministic and documented in `discover.sh`, which uses HEAD requests only:

1. A z12 lattice with x = 628 + 16i and y = 1400 + 16j over the CONUS bounding box: 966 tiles.
2. Keep tiles whose header lists only `ned13/` sources: 422.
3. Keep PNGs of at least 50,000 bytes, which drops flat hydro-flattened water tiles: 401.
4. Keep tiles whose four lattice neighbours are all US NED land, about a 1° buffer: 326.
5. Drop two border tiles by an explicit list (12/836/1672 lies inside Mexico, 12/916/1720 is near the Rio Grande): 324.

Decoding is strict and pure-stdlib:

- signature and every chunk CRC are checked
- IHDR must be exactly 256x256, depth 8, colour type 2, non-interlaced
- IDAT chunks must be contiguous and are concatenated
- the zlib stream must inflate to exactly 256·769 bytes
- PNG filters 0–4 are reversed with bpp = 3

Each pixel becomes `code = R*65536 + G*256 + B − 8388608`. This is the documented Terrarium formula `elev = R*256 + G + B/256 − 32768` scaled by 256, so it is lossless with no rescaling. Codes are written as little-endian int32, row-major (north→south, west→east), one 256x256 raster per tile, which is the natural record.

The series is declared `derived_operational_numeric` because joerd resampled NED onto the Web-Mercator grid. Values occupy 3 of the 4 bytes: the signed 24-bit code sits in an int32 container and the top byte is always 0.

## Accepted output

- Primary samples: 324 (`terrarium_elevation_i32`), 65,536 values and 262,144 bytes each
- Primary values: 21,233,664
- Primary bytes: 84,934,656
- Download kept: 35,762,458 bytes, all of it
- Elevation range: 4.67 – 3,711.45 m (codes 1,196 – 950,132)
- Distinct codes per tile: 1,525 – 58,806 (median 23,956)
- Largest single-value share in a tile: 17.3% (a reservoir); median 0.03%
- Whole-metre pixels (low byte 0) per tile: 0.22–1.8% (median 0.40%, uniform would be 0.39%)
- Most frequent low byte corpus-wide: 0.446%
- PNG filter rows in the source: Sub 4,187, Up 7,988, Paeth 70,769
- Aggregate SHA-256 over the samples in sorted-name order: `8e554eea0ea532028c1c18789a4e6755d1d120cece027ae34f0d0aa2a858c13f`
- Strict v2 (driver): verdict OK; best_bf 3.08 (`zl.range_pack`); gap −5.67%
  - nearest family: `tr_train:active_matter_concentration_f32`
  - fdist 0.137, but d_bf 0.577 and c_top3 0.624, so it is not a clone
  - no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate:** `gate.py` PASS with no warnings; the figures match the manifest.
- **verify.sh:** re-ran it myself and it passed in 23 s, comparing an independent re-decode of all 324 tiles byte for byte.
- **build.sh:** reads only pinned local PNGs and makes no network calls. The driver's download log shows 324 tiles and 35,762,458 bytes with size and MD5 matched and check-png OK.
- **Third decoder:** my own stdlib PNG decoder reproduced six samples (spread across the sorted list) exactly.
- **Elevations match the real terrain:**
  - Oregon Cascades 792–1767 m
  - Idaho Salmon River Mountains 1823–3028 m
  - Wyoming 1561–2198 m
  - Nebraska Sandhills 919–1001 m
  - Wisconsin 240–299 m
  - Maine 72–171 m
  - the highest tile is in the San Juan Mountains at 3711 m
- **Flattest tiles are real water:** 996/1480 (minimum 201.3 m) is Lake Pepin and 820/1432 (minimum 683.7 m) is Fort Peck Lake.
- **Tile structure:** no zero fill, no identical adjacent rows, no seam steps at the edges, and all 324 payload hashes are distinct.
- **Source purity:** HEAD probes of two pinned tiles matched ETag, versionId, size and the ned13-only header. The mixed ned19+ned13 tile 980/1560 is correctly excluded.
- **Border buffer:** the southernmost tiles are about 75–100 km from the Rio Grande and the northernmost is about 63 km south of 49°N.
- **Licence:** I read the AWS registry YAML (License points to joerd attribution.md) and the attribution text with its 3DEP public-domain statement.
- **Novelty:** novelty.py (URL and terms), `--vocabulary` and `--type/--instrument/--archive` show no 32-bit DEM raster anywhere, locally or downstream.
- **Non-blocking nits:**
  - the `build.sh` header comment still says "326 local Terrarium PNG tiles"; the code enforces 324
  - eastern CONUS is under-represented (45 tiles east of 90°W) because excluding 1/9″ lidar patches for source purity removes many eastern tiles

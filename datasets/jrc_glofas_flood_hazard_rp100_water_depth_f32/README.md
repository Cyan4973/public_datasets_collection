# jrc_glofas_flood_hazard_rp100_water_depth_f32

Copernicus Emergency Management Service / JRC **Global river flood hazard
maps v2.1.2**: the modelled **100-year return-period inundation water depth**
in metres, as native float32, over normally-dry land (permanent water bodies
removed).

- Model chain: GloFAS v4 LISFLOOD reanalysis flows drive LISFLOOD-FP
  hydraulics on MERIT-DEM / MERIT-Hydro, at 3 arcsec (~90 m).
- Source: `RP100/<IDn>_<lat>_<lon>_RP100_depth.tif`, one 10x10-degree tile per
  file (11999 x 11999 pixels). These are classic little-endian GeoTIFFs: one
  float32 band, Deflate, 256 x 256 blocks, sparse empty blocks, and
  `GDAL_NODATA -9999`.
- Auxiliary: `Permanent_WaterBodies/<IDn>_<lat>_<lon>_permanent_water.tif`,
  the matching uint8 mask on the same grid (1 = permanent water,
  `GDAL_NODATA 255`). It is used only to drop pixels and is never emitted.
- Sample: one per tile. It holds every valid depth pixel of the tile that
  lies outside the permanent-water mask, in raster row-major order (north
  row first, west column first), as raw little-endian float32. 30 tiles are
  pinned.
- License: CC BY 4.0 (`copyright.txt`). README A02 also names ODbL 1.0.

## Missing-value policy

1. Nodata (`-9999.0`) is **dropped**. Sparse blocks (TileByteCount 0) count
   as nodata. Padding beyond row/column 11999 in the edge blocks is clipped.
2. Pixels flagged **permanent water** (mask value 1) are **dropped**. The
   publisher README describes the mask as "the permanent water bodies used to
   patch the flood hazard maps", and the patch is a constant **1.000 m**.
   On ID195 (build phase, 2026-12-20), 5,152,226 valid depth pixels inside
   the mask were exactly 1.000, against 518 outside it. In the unmasked first
   build, exact 1.000 was the most common value in 28 of 30 tiles, with a
   share of up to 0.49. Its 0.999 and 1.001 neighbours were 40-200x rarer, so
   it is a fill, not a modelled depth. Mask values 0 and 255 and sparse mask
   blocks mean not water.
3. The sample is therefore the flooded-land pixel sequence of the tile in
   raster order, not a 2-D grid. The index records `nodata_dropped` and
   `permanent_water_dropped` per sample. With `value_count`, they sum to
   11999².
4. NaN, inf and negative values are fatal. Exact zeros are kept but more than
   1% is fatal. None were found.

## What the values look like

Unmasked first build (30 tiles, 129,094,124 values, 2026-12-20):
- every value lies on the 0.001 m lattice;
- the minimum is 0.100 m (the documented cutoff) and the maximum 138.712 m;
- there are 55,946 distinct values;
- 17.1% of values are exactly representable in binary16, mostly because of
  the 1.000 patch;
- 253 values are ≥ 100 m.

The README warns that very high depths can come from DEM sinks. They are
kept as published and counted (`ge_10m_count`, `ge_100m_count`).

The masked numbers (see below) are in `filtered/<id>/build_stats.json` and in
the "Realized output" section below.

Width: the values are 3-decimal metres that the publisher stores natively as
float32. This is the same situation as the accepted
`mpc_gnatsgo_nccpi3all_crop_productivity_f32` (0.001 lattice). Depths reach
tens of metres and most are not f16-exact.

## Selection (`discover.sh`, pinned in `sources.tsv` / `sources_pwb.tsv`)

1. Band: the 46 RP100 depth tiles with 5,000,000 ≤ size < 12,000,000 bytes.
   All 271 tiles total 3.6 GB. The largest is 75 MB, and outliers such as
   ID217 are avoided.
2. For each band tile, 6 Deflate blocks were sampled with probability
   proportional to block size. This estimated the valid-pixel count and the
   share of the exact value 1.000 m.
3. Eligible: tiles with an estimated 1.000 share ≤ 0.25 (36 tiles). This
   drops 10 tiles dominated by lakes or the Arctic: ID46, ID52, ID120,
   ID179, ID213, ID214, ID225, ID237, ID246 and ID256.
4. The eligible tiles were sorted by numeric ID (west to east). 30 were taken
   at index floor((2j+1)·36/60).
5. The matching Permanent_WaterBodies tile of each selected tile was then
   pinned (build phase).

The probe in step 2 ran before the mask was adopted. Its 6-block estimate
under-read some Arctic tiles: the realized unmasked 1.000 share was 0.49 for
ID195 and 0.37 for ID204. The mask now removes the patch everywhere, so the
pinned selection was kept unchanged rather than re-drawn.

The 30 tiles cover the following regions:
- North America: ID16, ID17, ID28, ID29, ID39, ID47, ID55;
- Atlantic / West Africa / Iberia: ID103, ID107, ID108, ID109, ID111, ID115, ID117;
- Africa / Middle East: ID148, ID153, ID160, ID170;
- Siberia / Central and South Asia: ID187, ID193, ID195, ID196, ID199, ID204,
  ID207, ID208, ID215;
- Australia / New Guinea: ID236, ID242, ID261.

Download bytes: 282,576,932 for depth tiles, 20,797,784 for masks, and about
99 KB of docs.

## Realized output

Masked build (2026-12-20), from `build_stats.json`, re-derived by `verify.sh`:

- 30 samples, 79,320,441 float32 values, 317,281,764 bytes (manifest
  `total_size_bytes`). Per tile, 1,316,365 (ID107) to 4,274,695 (ID109)
  values, with a median of about 2.55 M.
- 49,773,683 permanent-water pixels dropped in total, from 5,491 (ID170) to
  7,990,501 (ID204).
- Every value lies on the 0.001 m lattice; the minimum is 0.100 m (the
  documented cutoff); there are no zeros, NaN or negatives.
- Maximum 132.435 m (ID199). 2,469,035 values are >= 10 m and 71 are
  >= 100 m (DEM-sink depths, kept as published).
- 47,674 distinct values overall, from 10,508 to 35,238 per tile.
- Only 0.84% of values are exactly representable in binary16, so the data
  is not f16 in disguise. As integer millimetres the values would fit in
  uint32 (or int32), but the publisher stores them as float32 and the
  recipe keeps that encoding (precedent: gNATSGO, 0.001 lattice).
- The aggregate dominant value is 0.109 m at a share of 0.07%. The largest
  per-tile dominant shares are 1.06% (ID17, 2.378 m) and 1.00% (ID115,
  1.685 m), which may be flat-water plateaus in the model; they are kept.
- Residual fill check: after masking, exact 1.000 m is 23,009 values
  (0.029%), as common as its 0.999 and 1.001 neighbours in every tile, so
  the patch is removed.
- Strict v2 (`zlsim.py gate`): verdict OK, no redundant series, no sibling
  clones, no fill or interleave warnings. Best ratio 3.35
  (`zl.tokenize_numeric_sorted`). The nearest family is
  `tr_train:wine_sulphates` (fdist 0.24, d_bf 0.43).

## Scripts

- `download.sh` runs these steps:
  1. the decoder self-test;
  2. the docs (README, copyright, CHANGELOG, tile_extents.geojson), with
     semantic checks of version 2.1.2, the CC BY 4.0 grant, units and the
     30 tile names;
  3. per depth tile and per mask, a HEAD check of the pinned size and ETag
     (drift is fatal), then a resumable `curl -C -` with
     `--speed-limit/--speed-time`;
  4. `check-file --kind depth|mask`: pinned size, pinned header SHA-256
     (24,576 B, including the block offset and count tables), pinned
     stored-block count and bytes, and every block inflating to the right
     size. Mask values must be in {0, 1, 255}. The depth tiles' full-file
     SHA-256 is pinned in `sources.tsv`.
  5. SHA-256 receipts: `download_receipts.tsv` and
     `download_receipts_pwb.tsv`.
- `build.sh` checks the receipts. It then decodes each tile with decoder A,
  which masks per block with whole-block integer arithmetic and filters per
  block-row segment. It writes the samples, `samples.jsonl` and
  `build_stats.json`.
- `verify.sh` re-decodes each tile with decoder B and byte-compares it with
  the sample. Decoder B stitches whole image rows of depth and mask, drops
  water with `itertools.compress`, and filters nodata in C. verify.sh also
  recomputes the statistics and drop counts from the stored float32, and
  checks degeneracy, duplicates, stray files and the manifest totals.

Pure standard library, in `scripts/glofas_depth.py`. The self-test builds
synthetic tiled float32 Deflate TIFFs and a uint8 mask. They include sparse
blocks, stored all-nodata blocks, a fully-water block, edge padding (0.0 in
depth, 1 = water in the mask, both of which must be clipped), a sparse mask
block, rejected layouts and an out-of-range mask value. On real data, A and B
agree with an independent cross-tabulation for ID195: 3,196,929 kept and
7,337,769 water pixels dropped.

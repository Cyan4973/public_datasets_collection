# mpc_gnatsgo_nccpi3all_crop_productivity_f32

USDA-NRCS gNATSGO (July 2020) **National Commodity Crop Productivity Index v3,
all crops** (`nccpi3all`) rasters over the conterminous US, from the Microsoft
Planetary Computer `gnatsgo-rasters` collection (CC0-1.0). The values are native float32.

- 48 samples, each 2048 x 2048 float32 little-endian (16,777,216 bytes), for
  805,306,368 bytes total.
- One sample per gNATSGO CONUS tile (163.84 km square, NAD83 CONUS Albers).
  The sample is the tile COG's **own published reduced-resolution overview
  IFD 3** (80 m). The recipe does not resample anything itself.
- Values are dimensionless ratings in [0, 1] on a 0.001 lattice (e.g. 0.824,
  0.832). They are piecewise-constant per soil map unit polygon.
  `-9999` is nodata (water, urban land, rock, outside CONUS) and is kept in place.

## Why IFD 3

The natural record is one published tile. At full resolution (IFD 0,
16384 x 16384 at 10 m) one tile is 1.07 GB of float32, which exceeds the corpus
budget for a single record. The COG publishes overviews at 1/2 to 1/32
resolution. IFD 3 (1/8) keeps the polygon structure at 80 m and fits 48 tiles
under 1 GB.

GDAL overviews can be averaged; the `aws0_100` asset in the same files is
averaged, for example. Every sample is therefore checked so that every
non-nodata value v satisfies `float32(round(v*1000)/1000) == v`. Any
off-lattice pixel is fatal in `download.sh`, `build.sh` and `verify.sh`.

Probes on 2026-12-19 found no off-lattice pixel:
- full IFD 3 of 3 tiles (Iowa, Great Basin, Appalachia): 536, 165 and 734
  distinct values, 0 off-lattice;
- IFD 5 of all 82 probed tiles: 0 off-lattice.

Distinct-value counts in IFD 3 match those in IFD 5 (531 vs 536 for the Iowa
tile). This is consistent with nearest-neighbour overviews. Only one IFD level
is used.

## Selection (pinned in `sources.tsv`)

`discover.sh` / `scripts/discover.py` resolved the plan on 2026-12-19:

1. It took the STAC listing (502 items in one page; 357 `conus_*`) and kept
   the 348 conus items that have the `nccpi3all` asset and the full
   `proj:shape` [16384, 16384].
2. It sorted them north to south, then west to east, by `proj:bbox`.
3. For k = 0..47 it started at index floor(k*348/48) and took the first unused
   tile whose IFD 5 (one 512 x 512 tile) has nodata ≤ 0.40 and is fully
   on-lattice. 82 tiles were probed, 34 skipped (mostly coastal and border tiles
   with large no-data areas), and 48 kept.

The 48 tiles spread over the whole CONUS tile grid, from the west coast to
the east coast and from the northern border to the Gulf. The IFD-5 fill estimate ranges 0.009–0.398 (mean 0.124).
The real IFD-3 fill is recorded per sample in the index and must be ≤ 0.50.

`sources.tsv` pins, per tile:
- item id, href and file size;
- sha256 of the first 65,536 header bytes;
- IFD-3 geometry, plus the 16 tile offsets and byte counts and their
  contiguous span.

## Download (`download.sh`)

`download.sh` runs these steps in order:

1. It runs the parser self-test on a synthetic multi-IFD COG with IFDs beyond
   64 KB, edge-tile cropping, and tag rejection.
2. Rights: it fetches the STAC collection JSON and requires `license` =
   `CC0-1.0`, USDA-NRCS listed as licensor, and the documented `nccpi3all`
   asset.
3. Scope: it fetches the field-projected STAC search page and requires
   exactly 357 conus items. Every pinned item must still have the same href,
   `file:size` and shape.
4. It gets an anonymous SAS from `/api/sas/v1/token/soils/gnatsgo` for each
   run and refreshes it every 20 min. The SAS is never logged or saved;
   without it the blob returns 409.
5. For each tile it makes two range GETs:
   - the header: must return HTTP 206 with exact length, match the pinned
     sha256, and reparse to the pinned IFD-3 offsets;
   - the IFD-3 span: must return 206 with exact length; every tile must
     inflate to 1,048,576 bytes and pass the lattice, fill and degeneracy
     checks.

Expected transfer: 3,145,728 header bytes + 63,646,179 span bytes, plus about
0.5 MB of STAC JSON, so about 67 MB. That is about 4.6% of the 1.44 GB the
full COGs would weigh. Receipts with sha256 values go to
`downloads/<id>/download_receipts.tsv`.

## Build and verify

`build.sh` uses local files only:
- it inflates the 16 Deflate tiles (Predictor 1, so no un-differencing);
- it stitches them row-major (north row first);
- it writes the float32 bytes unchanged to
  `samples/<id>/nccpi3all_f32/<item_id>.bin`.

The index rows carry:
- the standard fields, plus `float_format = "ieee754"` and
  `sample_shape` [2048, 2048];
- item id, href, `source_ifd` = 3, bbox, CRS and header sha256;
- fill fraction, distinct count, min/max (from stored float32, nodata
  excluded), top-value fraction, vertical-neighbour equality, and the sample
  sha256.

`verify.sh`:
- re-checks the rights JSON;
- runs its own self-test;
- re-decodes every sample with a separate TIFF reader
  (`scripts/verify_samples.py`, which shares no code with the build) and
  byte-compares the result;
- recomputes all content checks and the index statistics;
- checks the manifest `sample_count` / `total_size_bytes`.

## Homogeneity and novelty

**Homogeneity.** The recipe covers one variable (`nccpi3all`) and one release
(july2020). It uses one IFD level, one CRS and grid, and CONUS only. The other
gNATSGO assets are not used:
- the per-crop NCCPI sub-indices (corn, soy, small grains, cotton);
- AWS, SOC, thickness, and the opaque `mukey` IDs.

Western rangeland tiles have low values (max around 0.2–0.5). Corn Belt tiles
reach 0.99. This is the same quantity on the same lattice, not a different
regime.

**Novelty.** `novelty.py --terms gnatsgo nccpi ssurgo statsgo` finds no
matches in recipes, the registry or downstream. The nearest local soil family
is the ISRIC SoilGrids clay i16 recipe, which holds smooth ML-predicted 16-bit
values. Here the data is a polygon-rasterized soil-survey interpretation:
long constant runs, a 0.001 lattice, and native float32.

## Caveats

- The samples are the overview level, not full resolution. Near-boundary
  pixels within a map-unit polygon are subsampled, not averaged.
- The values could in principle be stored as u16 x 1000. The source dtype is
  float32 and the recipe keeps it.

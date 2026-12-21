# Landsat 8/9 C2 L2SP surface-temperature cloud distance (ST_CDIST), int16

Complete Landsat 8 and Landsat 9 OLI-TIRS Collection 2 Level-2 Science Product
(L2SP, Tier 1) **ST_CDIST** rasters from the Microsoft Planetary Computer
`landsat-c2-l2` collection (asset `cdist`). There is one sample per WRS-2 scene, written
as raw little-endian int16 in source row-major order (north row first). The
fill value -9999 is kept in place.

| | |
|---|---|
| Series | `landsat89_c2_l2sp_st_cdist_i16` (primary, int16 LE) |
| Samples | 8 complete scenes (natural record = one ST_CDIST scene raster) |
| Values / bytes | 484,152,248 / 968,304,496 |
| Download | 8 COGs, 149,265,025 bytes (cdist asset only) |
| Unit | 0.01 km per count (km = value x 0.01); 0 = cloud pixel; -9999 = fill |

## What ST_CDIST is (and why it is not an "auxiliary mask")

USGS Collection 2 surface temperature (ST) processing derives, for every 30 m
pixel, the **distance to the nearest cloud pixel**, using the CFMask cloud
classification. It distributes that field as its own science band, `ST_CDIST`,
in kilometres with scale factor 0.01 (STAC `raster:bands`: int16, unit
`kilometer`, scale 0.01, nodata -9999). The band is one of the
documented inputs to the ST uncertainty band `ST_QA`, because ST error grows
near clouds. It is distributed to users next to `ST_ATRAN`, `ST_EMIS`, `ST_TRAD`
and the other ST intermediate bands.

- It is a **physical quantity with magnitude meaning**: a Euclidean distance
  transform. It is 0 inside clouds, rises along cones and ramps away from
  cloud edges, and has ridges on the Voronoi boundaries between clouds. On a
  30 m grid the field is 1-Lipschitz: probes of live tiles show that adjacent
  valid pixels never differ by more than 3 counts (0.03 km), horizontally or
  vertically. build.sh and verify.sh enforce that bound as a decode-correctness
  guard.
- It is **not a bitfield or class mask**. QA_PIXEL, the CFMask bitfield, was
  screened out of this pipeline for exactly that reason. ST_CDIST is a
  different file, holding a continuous derived measurement. Values reach
  thousands (tens of km) in low-cloud scenes.

## Rights

The grant chain is the same as for the accepted `mpc_landsat_c2_l1_mss_dn_u8`:

1. **USGS-managed AWS Open Data Registry, "USGS Landsat"**
   (https://registry.opendata.aws/usgs-landsat/, Managed By United States
   Geological Survey), License field: *"There are no restrictions on Landsat
   data downloaded from the USGS; it can be used or redistributed as desired.
   We do request that you include a statement of the data source when citing,
   copying, or reprinting USGS Landsat data or images."*
2. **USGS data policy** (https://www.usgs.gov/emergency-operations-portal/data-policy):
   *"Most of the satellite images supplied by U.S. Federal civil agencies are
   public domain (such as Landsat or ASTER). ... All public domain imagery may
   be used, shared, transferred, or redistributed without restriction."*

The Planetary Computer `landsat-c2-l2` collection JSON lists NASA and USGS as
`licensor`s and gives DOI 10.5066/P9OGBGM6. However, its STAC `license` field
reads `proprietary`, and it carries **no `rel=license` link**, unlike the L1
collection. It is captured for provenance only and is not claimed as a grant.

`download.sh` captures the collection JSON (required) and at least one of the
two USGS documents, and phrase-checks them with `scripts/rights_check.py`
before any raster transfer. usgs.gov answered one authoring-time curl probe
with a CloudFront 403. That is why either document is accepted on its own. In the
driver's download run (2026-12-21) all three documents were fetched with HTTP
200 and passed their checks: the collection JSON (18,624 B, sha256 3ea30e98…f11b5),
the USGS data policy (89,631 B, sha256 7d636754…54380) and the AWS registry page
(17,150 B, sha256 ca58f97d…e24fa). Receipts (URL, HTTP code, size, sha256) go to
`downloads/<id>/rights_receipts.tsv`. `build.sh` and `verify.sh` re-run the checks
offline.

Attribution: *Landsat data courtesy of the U.S. Geological Survey.*

## Scene selection (pinned in `sources.tsv`, resolved by `discover.sh`)

The eight fixed WRS-2 path/rows below cover distinct cloud regimes and
biomes, and each has its own target cloud cover. For each path/row, the STAC
search takes `landsat-c2-l2` items with platform landsat-8 or landsat-9, L2SP,
Tier 1, collection 02, datetime 2023-2025 and 3 <= `eo:cloud_cover` <= 30,
plus a `cdist` asset. The item with the smallest |cloud - target| is taken,
with ties broken by earliest datetime and then id. TM and ETM+ are excluded:
Landsat 4-7 L2SP CDIST comes from a different sensor/processing line and is
kept out to preserve homogeneity. L2SR items have no ST bands.

The overview columns are selection-time estimates from the 1/8 overview
(range-read, about 200 KB per scene). The build recomputes every statistic at
full resolution and records it in the index.

| region | path/row | item | cloud % | shape (rows x cols) | ovr fill | ovr zero | ovr >255 | ovr max |
|---|---|---|---|---|---|---|---|---|
| Great Sand Sea, Egypt-Libya (hyper-arid) | 181/040 | LC08_L2SP_181040_20230122 | 5.72 | 7681 x 7541 | 0.297 | 0.047 | 0.478 | 3459 |
| Gangetic plain / Terai, India-Nepal | 143/041 | LC09_L2SP_143041_20240514 | 7.90 | 7731 x 7591 | 0.305 | 0.064 | 0.458 | 5158 |
| Southern Tablelands / Canberra, Australia | 091/084 | LC09_L2SP_091084_20241227 | 9.82 | 7871 x 7821 | 0.331 | 0.073 | 0.436 | 5791 |
| SF Bay and Pacific coast, California (marine stratocumulus) | 044/034 | LC09_L2SP_044034_20251103 | 15.52 | 7791 x 7671 | 0.317 | 0.115 | 0.315 | 4556 |
| Central Amazon near Manaus (broken convective cumulus) | 231/062 | LC08_L2SP_231062_20231206 | 15.19 | 7761 x 7611 | 0.310 | 0.129 | 0.049 | 931 |
| Highveld, South Africa (summer convection) | 170/078 | LC08_L2SP_170078_20250725 | 19.88 | 7841 x 7751 | 0.328 | 0.145 | 0.377 | 7027 |
| Cook Inlet / Alaska Range, Alaska (boreal) | 069/017 | LC08_L2SP_069017_20250806 | 19.53 | 8081 x 8021 | 0.370 | 0.138 | 0.171 | 2000 |
| Eastern Ireland / Irish Sea (maritime frontal) | 206/023 | LC09_L2SP_206023_20230622 | 25.38 | 7891 x 7801 | 0.334 | 0.184 | 0.161 | 3320 |

Realized full-resolution statistics (build 2026-12-21, matched exactly by
`verify.sh`). Here the zero fraction is of *valid* pixels. Every scene has 0
neighbour pairs that differ by more than 3 units, and the maximum neighbour
difference is exactly 3.

| path/row | bytes | fill | zero / valid | > 255 | max | distinct valid |
|---|---|---|---|---|---|---|
| 181/040 | 115,844,842 | 0.2987 | 0.0796 | 0.4766 | 3467 | 3462 |
| 143/041 | 117,372,042 | 0.3071 | 0.1095 | 0.4569 | 5163 | 5158 |
| 091/084 | 123,118,182 | 0.3332 | 0.1225 | 0.4353 | 5804 | 5798 |
| 044/034 | 119,529,522 | 0.3185 | 0.1832 | 0.3135 | 4561 | 4555 |
| 231/062 | 118,137,942 | 0.3123 | 0.2600 | 0.0485 | 939 | 934 |
| 170/078 | 121,551,182 | 0.3295 | 0.2294 | 0.3762 | 7029 | 7024 |
| 069/017 | 129,635,402 | 0.3714 | 0.2504 | 0.1701 | 2008 | 2003 |
| 206/023 | 123,115,382 | 0.3363 | 0.3203 | 0.1597 | 3330 | 3322 |
| all | 968,304,496 | 0.3266 | — | 0.3026 | 7029 | — |

Fractions are of all pixels, fill included. Fill (off-footprint corners)
covers 30-37 % of every scene. That is the largest single value, but well
below 80 %. Each scene is 116-130 MB of int16. Eight complete scenes is what
fits under the 1e9-byte primary cap, and scenes are not tiled or cropped
(collect, don't prepare).

**Width honesty.** Scenes at 3-30 % cloud were chosen because clear areas push
distances to thousands of counts (tens of km), which needs the high byte.
Overall about 30 % of all stored values exceed 255, and the build enforces a
minimum of 15 % across the dataset. The Amazon scene is the exception
(broken cumulus everywhere, so only about 5 % of its values exceed 255). It is
kept as a genuine regime of the same field.

## Conversion

`scripts/cdist_cog.py` (build) and `scripts/cdist_independent_decode.py`
(verify) are pure-stdlib TIFF readers that share no code. They require
BitsPerSample 16 (tag 258), SampleFormat 2 (339), Compression 8 Deflate
(259), Predictor 1 (317), PlanarConfiguration 1, GDAL_NODATA '-9999' (42113)
and no sparse tiles. Any other value is a hard error. Each reader inflates
every 256 x 256 tile, checks that it yields exactly 131,072 bytes, places it in
the row-major grid and crops the right/bottom edge padding to the IFD-0
width/height. The tile bytes are already little-endian int16, so the output
bytes are the source samples unchanged. Both decoders are self-tested on
synthetic tiled int16 TIFFs whose edge-tile padding is garbage. The self-test
also checks that 8-bit, unsigned, LZW, predictor-2, wrong-nodata, sparse and
big-endian inputs are rejected.

Index min/max (`min_value_stored` / `max_value_stored`) are computed from the
stored int16 values, so `min_value_stored` = -9999.

## Scripts

- `discover.sh` (optional, metadata only): STAC search, HEAD for size and
  Content-MD5, a 128 KiB header probe and a 1/8-overview probe. Writes
  `downloads/<id>/discovered_sources.tsv`. Its 2026-12-21 output is
  `sources.tsv`.
- `download.sh`: plan check (`scripts/plan_check.py`), rights capture, then
  resumable curl per COG (`-C -`, `--speed-limit 1024 --speed-time 120`, no
  `--max-time`, `.part` then rename) with an anonymous SAS. The SAS is
  refreshed every 15 min or after a failed transfer and never logged. Each
  file gets an exact size, Content-MD5 and full tile-inflate validation, and
  sha256 receipts are written.
- `build.sh`: local files only. Decodes, computes statistics (value histogram,
  joint neighbour-pair histograms), enforces `scripts/cdist_bounds.py`, and
  writes the samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh`: re-checks the rights and the plan, re-decodes every scene with
  the independent decoder and byte-compares it with the sample. It recomputes
  the statistics through different code paths (`array.count`, raw high-byte
  counts, per-row `map(operator.sub)` difference histograms), requires them to
  match the index exactly, re-applies the bounds and checks the manifest
  totals.

## Novelty and nearest families

According to `novelty.py` in the scout run, nothing in the local recipes, the
registry, the pipeline ledger or the downstream mirror matches `landsat-c2-l2`,
`st_cdist` or cloud-distance fields. The nearest local items are:

- `mpc_landsat_c2_l1_mss_dn_u8`: a different collection (L1 MSS), a different
  quantity (radiance DN) and a different width.
- The screened-out `mpc_landsat_c2_l2_oli_glacier_qa_pixel_u16`: a bitfield.
- The 16-bit geophysical rasters (MODIS LST/NDVI/GPP/ET, LCMAP, ArcticDEM
  dates). These are smooth or noisy fields or date codes, not
  Euclidean-distance cones.

The novelty kind is "new quantity" in a known modality (Earth-observation
rasters). The Strict v2 byte-level gate decides redundancy at build time.

## Known caveats

- There are only 8 samples, because each natural scene holds 116-130 MB and
  the cap is 1e9 bytes. This is low against the soft count guidance, by
  construction.
- Fill covers 30-37 % of each sample, and zeros (cloud pixels) cover 8-32 %
  of the valid pixels (about 5-21 % of all pixels). A compressor will see long fill runs at the scene corners.
- Sizes and Content-MD5 are pinned. sha256 is recorded at download time in the
  receipts and the index, not pinned in advance, so that the authoring step
  did not download the payload.

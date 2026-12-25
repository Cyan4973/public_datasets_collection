# Terra MODIS MOD11A1 daytime view zenith angle uint8 development

## Outcome

Accepted `mpc_modis_mod11a1_day_view_zenith_angle_u8`. It contains complete Terra MOD11A1 Collection 6.1 daily 1 km `Day_view_angl` grids: the per-pixel sensor view zenith angle of the daytime swath observation behind each land-surface-temperature cell, kept as the native uint8 layer.

It is the corpus's first view-zenith family at any width and its first 8-bit satellite view-geometry raster. The two existing view-geometry families are 16-bit azimuth layers: `mpc_modis_mod13q1_relative_azimuth_angle_i16` and `mpc_hls2_s30_view_azimuth_vaa_centideg_u16`. No recipe uses the MOD11A1 product. The 8-day `mpc_modis_mod11a2_lst_day_u16` is a different product file and a different quantity.

## Source and rights

- **Source:** Microsoft Planetary Computer STAC collection `modis-11A1-061`, which mirrors NASA LP DAAC MOD11A1.061 as COGs. Files come from the container `modiseuwest/modis-061-cogs`.
- **Access:** an anonymous SAS token from `/api/sas/v1/token/modiseuwest/modis-061-cogs`, requested at runtime and never pinned.
- **Pinned objects:** 216 `MOD11A1.A2023DDD.hXXvYY.061.<production>_Day_view_angl.tif` files, totalling 21,739,131 bytes. `sources.tsv` pins each file's size and Azure Content-MD5, and the download writes SHA-256 receipts.
- **License:** CC0-1.0. The NASA Earthdata Data Use Guidance says: "Unless the content is marked with a use restriction or license, data provided from a NASA-led mission are licensed as Creative Commons Zero (CC0)."
- **CMR record:** collection C1748058432-LPCLOUD (MOD11A1 061, Terra, DOI 10.5067/MODIS/MOD11A1.061) has AccessConstraints "None" and only the Data Use Policy LicenseURL.
- **MPC license field:** the STAC `license: proprietary` field is the same MPC MODIS 6.1 placeholder as in the accepted `mod11a2`, `mod13q1`, `mod15a2h`, `mod10a1` and `mod21a2` recipes.

## Shape and conversion

- **Natural record:** one MOD11A1 sinusoidal tile-day, 1200×1200 = 1,440,000 values.
- **Decode:** a pure-stdlib reader decodes IFD0 only, under strict checks:
  - uint8, 1 band, Deflate 8/32946, predictor 1, 512×512 tiles, GDAL nodata 255;
  - embedded HDF-EOS metadata: MOD11A1 v61 Terra, granule, tile and date, the DOI, the daytime `long_name`, `valid_range` 0..130, `scale_factor` 1, `add_offset` −65.
- **Output:** the 9 tiles are inflated with exact-length checks and the edge padding is cropped. The grid is written row-major (y, x) with no rescale, offset removal or remap. Overview IFDs are ignored.
- **Fill:** DN 255 (no clear-sky daytime retrieval) stays in place. Any value from 131 to 254 is fatal.
- **Scope:** 26 arid or semi-arid candidate tiles × the 15th of each month of 2023, Terra only.
  - A fixed rule keeps a tile-day iff its decoded fill fraction is ≤ 0.50. Tile-days that fail are dropped, never substituted.
  - 216 of 312 were kept. Atacama h11v11 drops entirely because most of the tile is ocean.
  - Build and verify re-apply the rule, and build also requires each fill fraction to match the probe value.
- **Excluded:** Night_view_angl, Day_view_time, LST, QC and Aqua MYD11A1.

## Accepted output

| Item | Value |
|---|---|
| Series | `modis_mod11a1_terra_day_view_zenith_angle_u8` (one primary series) |
| Samples | 216 |
| Tiles | 25 (5–12 samples per tile) |
| Dates | 12 (14–23 samples per date) |
| Primary values | 311,040,000 |
| Primary bytes | 311,040,000 |
| Sample size | 1,440,000 values each (median 1,440,000) |
| Fill (255) values | 83,648,545 (26.89% overall) |
| Fill per sample | 0.000 to 0.498 (median 0.279) |
| Distinct valid DN per sample | 34 to 131 (median 87) |
| Valid DN range | 0..130 (123 samples reach 0, 112 reach 130) |
| Source COG sizes | 46,754 to 230,816 bytes |
| Aggregate decoded SHA-256 (samples in index order) | `fe9ad51daf34aa39973cfde0240c899b977b5bb25cfb96248d520f1b3c533a71` |

Strict v2 breadth is STRONG:
- best_bf 49.12 with top op `zl.range_pack`;
- the nearest family is `local:middlebury_stereo_2005_2006_fullsize_gt_disparity_u8` (fdist 0.306, d_bf 0.92, c_top3 0.77);
- production gap is −16.99%;
- there are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** I ran `gate.py` myself. PASS with no warnings: 311,040,000 values, 216 samples, width 8.
- **Verify:** I ran `verify.sh` myself and it succeeded.
  - The independent TIFF reader byte-matched all 216 grids against the local COGs.
  - Index statistics were recomputed and matched.
  - Consecutive dates of a tile change 0.605–0.9999 of their pixels.
  - `build.sh` and `verify.sh` read only local `.data` files.
- **Download log:** plan_ok, 216 files validated and 216 passing the header and range check, 21,739,131 bytes, no WARN or FATAL.
- **Bytes** (stdlib inspection of 6 samples in depth and 11 more for min/max):
  - Horizontal neighbour differences between valid pixels are almost entirely 0 or +1. That is a monotonic cross-track scan ramp, with seam jumps of ±97..126 where the composite switches overpass.
  - Columns drift by about 1 deg per 120 rows.
  - Mean angle per sample ranges from −41.5 to +33.2 deg.
  - Index min/max equal the stored bytes.
  - Adjacent tiles on the same date share at most 13% of pixel values, so there are no near-duplicates.
  - uint8 is native, with no widening.
- **Rights:** I fetched the Earthdata guidance page and confirmed the CC0 sentence. I queried the CMR collection record myself. No SAS signature or credential is committed in any recipe file.
- **Novelty:** `novelty.py --terms` found no hits outside this candidate. `novelty.py --url` crashes inside the tool (ValueError "Invalid IPv6 URL" on an existing manifest URL); this is a tool bug to fix separately. As a replacement I grepped all manifests for `modis-11A1-061`, `modis-061-cogs/MOD11A1`, `MOD11A1` and `MYD11A1`. The only hit is `esacci_permafrost`, which names MOD11A1 only as a model input. The downstream `transformer/source_data/u8` has no view-angle family.
- **Is this auxiliary metadata?** I considered whether view geometry is auxiliary rather than a measurement. It is a physical angle with magnitude and sign, and it fits the precedent of accepted view-geometry families (MOD13Q1 relative azimuth, HLS VAA) and lidar scan-angle families (i8, i16).

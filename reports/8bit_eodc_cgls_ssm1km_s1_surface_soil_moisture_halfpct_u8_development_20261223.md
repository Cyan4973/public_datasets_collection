# CGLS SSM1km V1.1.1 Sentinel-1 surface soil moisture uint8 development

## Outcome

`eodc_cgls_ssm1km_s1_surface_soil_moisture_halfpct_u8` is accepted. It comes from the Copernicus Global Land Service Surface Soil Moisture 1 km product over Europe, version V1.1.1, as mirrored by EODC. The product is TU Wien's change-detection retrieval from Sentinel-1 C-band SAR (IW VV backscatter).

This is the first soil-moisture **grid** at 8 bits. Other local soil-moisture families:

- `esacci_sm_combined_daily_soil_moisture_f32`: 32-bit, 0.25°, radiometer/scatterometer merge.
- `fao_wapor3_l1_dekadal_relative_soil_moisture_permille_i16`: 16-bit, root-zone model.
- `dwd_cdc_derived_soil_daily_grass_topsoil_moisture_nfk_u8`: also 8-bit, but modelled 1-D station time series.

None comes from this source. Strict v2 puts it as novel (OK); the nearest family is `tr_ood:olci_wfr_chl_oc4me_log10_code_u8` at fdist 0.183.

## Source and rights

- **Objects:** anonymous EODC Swift container `https://objectstore.eodc.eu:2222/swift/v1/AUTH_68e13833a1624f43ba2cac01376a18af/cgls_ssm_1km/`, catalogued by the STAC collection `CGLS_SSM_1KM`.
- **Listing of 2026-12-23:** 4,158 objects in all.
  - 3,826 are V1.1.1, over 52 tiles and 89 dates from 2019-04-10 to 2022-04-04.
  - The other versions are excluded: V1.0.1 (2018-12..2019-02) and V1.1.2 (3 dates).
- **Pinned:** 524 objects, 119,677,059 bytes, each with its Swift MD5 and size. SHA-256 is recorded at download.
- **Licence:** Copernicus data policy (Reg. (EU) 1159/2013 and 377/2014).
  - PUM CGLOPS1_PUM_SSM1km-V1 I1.30 (sha256 `fdcc661e2e81e8e0c4a565fa169a6eeabcc352d9224f3c720c89ae23edde0bc4`), §4.5, grants free and open access to Global Land Service products for reproduction, distribution, communication to the public, and adaptation/modification.
  - Required attribution: "Copernicus Service information [Year]", or "Contains modified ..." for modified products.
  - The CLMS data policy page restates "full, open and free access" with source attribution.

## Shape and conversion

- **Natural record:** one COG per Equi7Grid EU 1 km T6 tile per day. One sample is the full 600x600 raster, row-major (rows north to south).
- **Decoding:** the build parses IFD 0 with `struct` and checks the pinned layout:
  - 600x600, uint8, LZW, predictor 1, 256x256 tiles, GDAL_NODATA 255;
  - Equi7 EU projection centre and tile tie point;
  - GDAL block leaders and trailers.
- Each of the 3x3 tiles is LZW-decoded by a pure-stdlib decoder, then the raster is cropped to 600x600.
- **Codes are kept unchanged** (PUM tables 4 and 5):
  - 0..200: SSM × 0.5 %
  - 241 ExceedingMin, 242 ExceedingMax
  - 251 WaterMask, 252 SensitivityMask, 253 SlopeMask
  - 255: no data
- **Selection rules:**
  - Only V1.1.1 objects of at least 160,000 bytes, on tiles with at least 4 such objects (30 tiles).
  - 20 evenly spaced target dates per tile over 2019-04..2022-04.
- **Content rule**, identical in build and verify: at least 25 % retrieved SSM cells, mode share under 80 %, at least 50 distinct codes. All 75 skips are for SSM fraction 0.208–0.250.

## Accepted output

| | |
|---|---|
| Pinned source objects | 524 (119,677,059 bytes, 30 tiles) |
| Primary samples | 449, over 27 tiles, 2019-04-10 to 2022-04-04 |
| Values per sample | 360,000 (min = median = max) |
| Primary values and bytes | 161,640,000 |
| Retrieved SSM cells | 38.98 % |
| No data (255) | 47.89 % |
| Flags | 251: 10.04 %, 253: 2.21 %, 241: 0.43 %, 252: 0.31 %, 242: 0.15 % |
| Per-sample SSM fraction | 0.251–0.698 |
| Per-sample mode share | maximum 0.733 |
| Strict v2 | OK; best_bf 3.39 (zl.range_pack), gap_pct −3.74, nearest fdist 0.183, no redundant, sibling, fill or interleave flags |

## Judge checks

- **gate.py:** PASS, no warnings.
- **verify.sh:** I ran it myself and it passed:
  - 449 samples re-derived byte-exact from 524 objects;
  - 53 objects cross-checked by the bit-serial decoder;
  - manifest totals matched.
- **Independent decode:** I wrote a from-scratch TIFF/LZW decoder in /tmp. It decoded 6 random source COGs (E048N024T6_20201101, E036N024T6_20220220, E054N006T6_20211209, E060N018T6_20200522, E030N012T6_20200622, E036N012T6_20191122). All 6 were byte-identical to the emitted samples. The tags confirmed predictor 1, SampleFormat 1, nodata 255 and the tile-matched tie points.
- **Spatial sanity:** mean |diff| between adjacent SSM cells is 13.79 across tile seams vs 13.57 at inner columns, so the tiles are placed correctly.
- **Distribution:** all 201 SSM codes occur, in a broad unimodal histogram peaking at codes 100–140. There are no undocumented codes.
- **Near-duplicates:** consecutive same-tile samples share the same SSM value in only 0.6 % of co-retrieved cells (median; maximum 6.2 %). The cells that do repeat come from static water/slope masks and overlapping no-data.
- **Reproducible selection:** `discover.sh`, run against today's listing, reproduces `sources.tsv` exactly. `build.sh` and `verify.sh` use local files only and contain no credentials.
- **Rights:** I fetched the PUM (sha256 matches the pin) and the CLMS policy page, and confirmed the §4.5 grant and the code tables.
- **Novelty:** `novelty.py --url` crashes on an existing corpus URL (a tool bug, which the scout also hit). The other checks found nothing from this source:
  - `--terms` and a grep of all manifests: the EODC host appears in no other manifest;
  - `--type`, `--instrument` and `--archive`: 0 matches each;
  - the downstream registry has only ESA CCI SM f32.
- **Correction to the builder's summary:** it says there is no other local soil-moisture family. In fact `dwd_cdc_derived_soil_daily_grass_topsoil_moisture_nfk_u8` exists at 8 bits, but it is station time-series model output, a different modality.

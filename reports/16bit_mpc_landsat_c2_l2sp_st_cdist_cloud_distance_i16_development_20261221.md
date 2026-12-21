# Landsat 8/9 C2 L2SP ST_CDIST cloud-distance int16 development

## Outcome

Accepted `mpc_landsat_c2_l2sp_st_cdist_cloud_distance_i16`. The recipe holds complete Landsat 8 and Landsat 9 OLI-TIRS Collection 2 Level-2 Science Product (L2SP, Tier 1) **ST_CDIST** rasters from the Microsoft Planetary Computer `landsat-c2-l2` collection (asset `cdist`).

ST_CDIST is the USGS-computed distance from each 30 m pixel to the nearest CFMask cloud pixel, distributed as its own science band (int16, 0.01 km, nodata -9999). It is one of the inputs to the surface-temperature uncertainty band ST_QA. The field is a Euclidean distance transform: 0 inside clouds, cones and ramps away from cloud edges, and ridges on the Voronoi boundaries between clouds. It is a physical distance with magnitude meaning, not a bitfield. That distinguishes it from the screened-out QA_PIXEL candidate.

This is the first distance-transform raster in the corpus at any width. It is new to the corpus as a quantity within the Earth-observation raster modality.

## Source and rights

- Source: Planetary Computer `landsat-c2-l2` STAC (POST `/api/stac/v1/search`). Blobs are on `landsateuwest/landsat-c2` and are read with an anonymous short-lived SAS from `/api/sas/v1/token/landsateuwest/landsat-c2`, which needs no account or key.
- Products: USGS Landsat 8-9 OLI/TIRS C2 L2 (DOI 10.5066/P9OGBGM6), 8 pinned product ids in `sources.tsv`.
- Download: 8 COGs, 149,265,025 bytes (cdist asset only). Size and Azure Content-MD5 are pinned per file, and sha256 is recorded in the download receipts and the sample index.
- License: public domain (USGS Landsat). Grants:
  1. The AWS Open Data Registry entry "USGS Landsat", managed by the United States Geological Survey, which covers Level-1 and Level-2 scenes: "There are no restrictions on Landsat data downloaded from the USGS; it can be used or redistributed as desired."
  2. The USGS data policy: "Most of the satellite images supplied by U.S. Federal civil agencies are public domain (such as Landsat or ASTER). ... All public domain imagery may be used, shared, transferred, or redistributed without restriction."

  Both documents were captured with HTTP 200 on 2026-12-21 (17,150 B and 89,631 B, sha256 in `rights_receipts.tsv`). The MPC collection JSON reads STAC `license: proprietary` and has no `rel=license` link. It is kept for provenance only and is not claimed as a grant. This is the same grant chain as the accepted `mpc_landsat_c2_l1_mss_dn_u8`.

## Shape and conversion

- Natural record: one complete WRS-2 scene ST_CDIST raster. There is one sample per scene, written row-major (north row first) as raw little-endian int16, with no tiling or cropping.
- Decode: two pure-stdlib TIFF readers that share no code. They parse IFD 0 and require 16 bps, SampleFormat 2, Deflate, predictor 1, chunky planar configuration, GDAL_NODATA '-9999' and no sparse tiles. They inflate every 256x256 tile (exactly 131,072 bytes each) and crop the edge-tile padding. The tile bytes are written unchanged: no scaling, reprojection, masking or fill remap.
- Missing values: the source-native -9999 fill outside the rotated scene footprint is kept in place. Index `min_value_stored` = -9999 for every sample.
- Scene selection: deterministic. Each of 8 fixed path/rows has its own cloud target. The rule takes Landsat 8/9, L2SP, T1, 2023-2025 and 3-30% cloud, then picks the smallest |cloud − target|, breaking ties by earliest datetime and then id. TM/ETM+, L2SR and Tier 2 are excluded.
- Eight complete scenes is the number that fits under the 1e9-byte primary cap.

## Accepted output

- Series: `landsat89_c2_l2sp_st_cdist_i16` (primary, int16 LE, native_numeric)
- Samples: 8
- Primary values: 484,152,248
- Primary bytes: 968,304,496
- Minimum sample: 57,922,421 values (181/040, Great Sand Sea)
- Median sample: 60,270,176 values
- Maximum sample: 64,817,701 values (069/017, Cook Inlet)
- Fill fraction (all values): 0.3266; per scene 0.299-0.371
- Values > 255: 0.3026 of all values; per scene 0.048 (Amazon) to 0.477 (Sahara)
- Valid max per scene: 939-7029 (9.4-70.3 km); distinct valid values per scene: 934-7024
- Zero (cloud) fraction of valid pixels: 0.080-0.320
- 4-neighbour valid pairs differing by more than 3 units: 0 in every scene; maximum difference exactly 3
- Strict v2: STRONG. Nearest is `local:noaa_crw_5km_degree_heating_week_i16` at fdist 0.601 (d_bf 2.4%, c_top3 8.6%, gap 16.7 vs −4.81). There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS with no warnings.
- `bash staging/<id>/verify.sh`, re-run by the judge: exit 0. It runs the self-tests, re-checks the rights offline, re-decodes all 8 scenes with the independent decoder, byte-compares them, matches every statistic against the index, and checks the manifest totals.
- Own decode: a separate struct/zlib reader parsed IFD 0 of each COG. It confirmed 16 bps, SampleFormat 2, Deflate, predictor 1, nodata '-9999' and no GDAL scale/offset metadata. It matched 64 tiles (8 per scene: corner, last, right edge and 5 random) byte for byte against the samples.
- Lattice fingerprint: in all 8 samples the values absent below 40 are exactly {1, 2, 5, 10, 14, 29}. That is what round(3·√(dx²+dy²)) predicts for sums of two squares; truncation would predict {1, 2, 5, 7, 11, 14}. This confirms a genuine rounded Euclidean distance transform in 0.01 km on the 30 m grid, correctly decoded and with no remapping.
- Fill topology: -9999 occurs only as a per-row prefix or suffix, with 0-4 interior pixels per scene at jagged footprint edges. There are no negative non-fill values.
- Width: the high byte spans 0-27 plus 0xD8 (fill), 30% of values exceed 255, and the type is signed because of the -9999 fill. The width is honest.
- Rights: I opened the saved AWS registry and USGS policy texts and confirmed the grant sentences, the USGS management, and the Level-2 coverage. No credentials appear in any script, and no SAS token appears in the logs.
- Novelty: `novelty.py` crashes on a malformed URL in the corpus ("Invalid IPv6 URL"; this needs a tooling fix), so I ran it through a /tmp wrapper. There are no URL, term, type, instrument or archive matches beyond other MPC collections and the screened-out QA_PIXEL row. The downstream Covertype `cov_*_dist` columns are tabular, not raster fields.
- Sample count: 8 is below the soft ~20 guidance. It is the 1 GB cap applied to complete 116-130 MB natural scenes, and accepted precedents with complete records limited by the cap include `sentinel2_l2a_reflectance_cogs_u16` (6), `ctrees_ca2020_naip_tree_height_u8` (7) and `ncei_pad_awi_fram_f5_sonovault_hydrophone_pcm24_i32` (8).

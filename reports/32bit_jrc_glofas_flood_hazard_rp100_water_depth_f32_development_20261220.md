# JRC GloFAS flood hazard RP100 water depth float32 development

## Outcome

Accepted `jrc_glofas_flood_hazard_rp100_water_depth_f32`. It is the first modelled river-flood inundation depth family in the corpus: the Copernicus Emergency Management Service / JRC Global river flood hazard maps v2.1.2, 100-year return period, raw water depth in metres.

Comparable lattice-valued float32 geo rasters exist (gNATSGO NCCPI, G-LiHT CHM). The quantity is new: LISFLOOD-FP hydraulic depth along river corridors, with a 0.1 m floor and a heavy DEM-sink tail. Novelty kind: `new_quantity`.

## Source and rights

- Source: the official JRC open-data server, `https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/CEMS-GLOFAS/flood_hazard/`, anonymous HTTPS.
- Depth tiles: 30 `RP100/<IDn>_<lat>_<lon>_RP100_depth.tif`, 282,576,932 bytes. Each is pinned by size, ETag, Last-Modified, block count and bytes, a 24,576-byte header SHA-256, and a full-file SHA-256 (`sources.tsv`).
- Masks: the 30 matching `Permanent_WaterBodies/<tile>_permanent_water.tif`, uint8, 20,797,784 bytes, pinned in `sources_pwb.tsv`. They are auxiliary and never emitted.
- Version: v2.1.2 (CHANGELOG 2026-01-12); files dated 2025-12-18.
- License: CC BY 4.0. `copyright.txt` (sha256 `f20723519a58...`) says "Any copyright and/or sui generis right on the dataset is licensed under the Creative Commons Attribution 4.0 International (CC BY 4.0) licence." The copy in `flood_hazard/` and the `CEMS-GLOFAS/` parent copy that README A03 links to are byte-identical. README A02 also names ODbL 1.0, which is likewise permissive.
- Citation: Baugh et al. (2024).

## Shape and conversion

- Natural record: one published 10x10-degree tile file. Each is 11999x11999 at 3 arcsec, a classic LE GeoTIFF with float32 values (SampleFormat 3), Deflate, Predictor 1, 256x256 blocks, sparse empty blocks, and GDAL_NODATA -9999.
- Decoding is pure stdlib: IFD parse, then zlib per block, then the float32 bit patterns are copied unchanged. Edge padding is clipped.
- Missing-value policy:
  - -9999 pixels are dropped, and sparse blocks count as nodata.
  - Pixels flagged 1 in the publisher's permanent-water mask are dropped. README F02 describes that layer as "the permanent water bodies used to patch the flood hazard maps". Those pixels carry a constant 1.000 m fill plus flat lake plateaus.
  - The sample is therefore flood depth over normally-dry land, in raster row-major order. This is consistent with the publisher's categorized maps, which exclude the "Permanent water" class.
  - 2-D adjacency is not preserved. The index records `nodata_dropped` and `permanent_water_dropped`, which sum with `value_count` to 11999² for every sample.
- Selection, deterministic and pinned:
  - Start from the 46 depth tiles of 5-12 MB.
  - Drop 10 lake/Arctic tiles by a pre-mask 1.000-share estimate.
  - From the remaining 36, take 30 evenly spaced by tile ID.
  - The resulting regions are North America, Atlantic/West Africa/Iberia, Africa/Middle East, Siberia/Central Asia and Australia/New Guinea.

## Accepted output

| Item | Value |
|---|---|
| Samples | 30 (one per tile) |
| Primary values | 79,320,441 float32 |
| Primary bytes | 317,281,764 |
| Per-sample values | 1,316,365 (ID107) to 4,274,695 (ID109); median 2,549,372 |
| Permanent-water pixels dropped | 49,773,683 |
| Value range | 0.100 to 132.435 m (ID199) |
| Lattice | 100% on 0.001 m; 0 NaN, inf, negative or zero values |
| Values >= 10 m / >= 100 m | 2,469,035 / 71 (kept as published) |
| Distinct values | 47,674 overall; 10,508-35,238 per tile |
| f16-exact | 0.84% |
| Aggregate dominant value | 0.109 m at 0.07% |
| Largest per-tile dominant share | 1.06% |
| Residual exact 1.000 m | 23,009, vs 22,754 at 0.999 and 22,814 at 1.001 |
| Strict v2 | OK: best_bf 3.35 (`zl.tokenize_numeric_sorted`); nearest `tr_train:wine_sulphates` fdist 0.24 / d_bf 0.43; gap -6.93% |

## Judge checks

- **Gate and verify:** `gate.py` passes with no warnings. I ran `verify.sh` myself and got `verify_ok samples=30 bytes=317281764`. That run byte-compares an independent decoder B against every sample and re-checks the source and mask SHA-256 receipts.
- **Local-only build:** `build.sh` uses only local files. `glofas_depth.py` has no network code, and no script contains credentials.
- **Rights:** I fetched both `copyright.txt` copies live; both match the pinned hash and both grant CC BY 4.0.
- **Bytes:** I inspected 8 samples with `array`/`struct`:
  - quantiles are plausible for flood depth (p50 0.5-2.9 m, p99 7-27 m);
  - exponents span 2^-4..2^7;
  - the consecutive-equal share is 0.06-0.26;
  - top values hold at most about 1%;
  - local millimetre-residue patterns reflect flat water surfaces over a 0.1 m DEM;
  - samples are not concatenations or near-duplicates.
- **Fill removal:** I counted 0.999/1.000/1.001 in all 30 samples. Exact 1.000 is no more common than its neighbours anywhere.
- **Mask policy:** On ID17, my own struct/zlib decode counts 952,063 valid pixels under the mask, exactly the index value. 41% are exactly 1.000 and the rest are lake plateaus. Only 551 exact 1.000 values fall outside the mask.
- **Width honesty:** the values are the publisher's native float32. As integer millimetres the maximum (132,435) would not fit u16, and integerizing would be a local remap. The accepted `mpc_gnatsgo_nccpi3all_crop_productivity_f32` (0.001 lattice) is the precedent.
- **Novelty:** `novelty.py` (via a /tmp wrapper, because the repo copy crashes on a malformed corpus URL) finds no flood, inundation, GloFAS or LISFLOOD material locally, in the registry or downstream. The type, instrument and archive queries all return 0.
- **Caveats (documented, not blocking):**
  - The 1.000-share selection pre-filter predates the mask.
  - The 5-12 MB band leaves South America unrepresented.
  - Desert tiles (ID109, ID160, ID170) carry many flooded pixels from model wadis; they are kept as published.

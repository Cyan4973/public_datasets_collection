# Terra MODIS MOD10A2 v061 8-Day Snow Chronology (`Eight_Day_Snow_Cover`), UInt8

Complete 2400x2400 tiles of the native uint8 `Eight_Day_Snow_Cover` layer
of NASA/NSIDC **MOD10A2 Collection 6.1** (MODIS/Terra Snow Cover 8-Day L3
Global 500 m SIN Grid), read from the Microsoft Planetary Computer COG
mirror. Values are written **exactly as stored**, one raw uint8 sample per
granule tile-period.

## The quantity

MOD10A2 composites eight MOD10A1 daily snow granules. `Eight_Day_Snow_Cover`
(SDS long_name "Eight day snow cover chronobyte", units `bit`,
valid_range 0..255, `_FillValue` 0) records, per 463 m cell, **which days of
the period had snow observed**. The embedded `Key` reads:

> Snow occurrence in chronological order.  Day in period ordered as 87654321
> corresponds to bit order of 76543210.  Bit value of 1 means snow was
> observed. Bit value of 0 means snow was not observed.

So bit 0 is day 1 and bit 7 is day 8. A value of 128 means snow on the last
day only (onset), 1 means snow on the first day only (melt), 255 means snow
on all eight days, and so on.

### Why this is a primary science layer, not QA

- It is one of the two science SDSs of MOD10A2. The other,
  `Maximum_Snow_Extent`, is a class summary derived from it (snow if any day
  was snow). The product description says "A bit flag index is used to
  track the eight-day snow/no-snow chronology for each 500 m cell". The
  chronology is the product's day-resolved snow record. It is not a quality
  flag, pointer or bookkeeping band. The PC mirror exposes only these two
  layers for MOD10A2, plus the HDF file and metadata.
- The byte is ordinal in time (bit position = day order). The spatial
  structure is snow onset and melt fronts sweeping across the tile, and
  cloud gaps on individual days.
- The recipe keeps the layer as the producer encoded it: no unpacking into
  per-day arrays, no popcount, no merge with `Maximum_Snow_Extent`
  (protocol rule 2). Primary payload means the stored uint8 plane.

### Fill / zero

The layer has no fill code separate from data: `_FillValue = 0`, GDAL nodata
`0`, valid_range `0, 255`. **0 is also the genuine value "snow not observed
on any of the 8 days".** That covers snow-free land, and cells that were
cloud, night, ocean, inland water or missing on every day. The recipe
preserves 0 in place. It does not edit tiles dominated by 0; it excludes
them with a fixed rule (below).

## Relation to existing recipes

- `mpc_modis_mod10a1_ndsi_snow_cover_u8` (accepted) is a **sibling product,
  not a duplicate**. It is MOD10A1 daily `NDSI_Snow_Cover`: 100 x NDSI in
  0..100 plus in-band flag codes 200-255, from different source files
  (MOD10A1 vs MOD10A2 granules). MOD10A2 is computed from MOD10A1, but its
  chronobyte is a different quantity with a different value lattice: all
  256 bit patterns, dominated by single-bit and contiguous-run values such
  as 128, 192, 208, 224 and 248, with no 101-199 gap. It uses the same
  archive and the same COG decode path.
- Other MPC MODIS recipes (`mpc_modis_mod15a2h_fpar_u8`,
  `mpc_modis_mod21a2_tes_emissivity_u8`, `modis_active_fire_mask_u8`,
  `mpc_modis_mod13a1_ndvi_i16`, `mpc_modis_mod16a3gf_annual_et_u16`) share
  the archive only.
- `noaa_ims_snow_ice_cover_u8` and `earthsearch_s2c1_l2a_snow_probability_u8`
  are other snow products: a class map and a probability.
- The candidate card's `novelty.py --terms MOD10A2 Eight_Day_Snow_Cover
  modis-10A2` found no match in recipes, registry, ledger or downstream.
  Novelty kind: new quantity in a known modality (MODIS snow rasters). The
  Strict v2 byte gate is the real test.

## Scope and selection (fixed before download)

**Pool**: every Terra MOD10A2.061 item in MODIS sinusoidal rows **v02-v04**
(about 40-70 N; the product has 60 land tiles there, h06-h29). Six 8-day
periods, every fourth period, 32 days apart, across the 2023/24 snow season:

| period start | DOY | end |
|---|---|---|
| 2023-11-01 | 305 | 2023-11-08 |
| 2023-12-03 | 337 | 2023-12-10 |
| 2024-01-01 | 001 | 2024-01-08 |
| 2024-02-02 | 033 | 2024-02-09 |
| 2024-03-05 | 065 | 2024-03-12 |
| 2024-04-06 | 097 | 2024-04-13 |

This gives 360 items. All 360 passed the structure and metadata checks, and
all have 8 input days.

**Stage 1 (download plan, `scripts/select_plan.py`)**: keep an item when its
300x300 overview zero fraction is <= **0.40**.

**Stage 2 (`build.sh`, full resolution)**: keep an item when its zero
fraction is <= **0.60**, its most common value covers **< 80%** of cells,
and it holds **>= 32** distinct values.

Both stages apply to every item. There is no ranking, capping or
hand-picking. Items that fail stage 2 are listed with the reason in
`filtered/<id>/ingest_stats.json`.

Why two stages, and how the thresholds were set:

- The COG overview pyramid is **average-resampled**. A test against the full
  grid showed no nearest-neighbour match, and invented bit combinations
  appear. Averaging any nonzero cell into a block gives a nonzero result,
  so the overview zero fraction is a lower bound of the true one. On 12
  full-resolution calibration tiles it read 0.03-0.25 below the full grid.
  Examples (overview / full): h23v03 Nov 0.009 / 0.182, h25v03 Apr
  0.272 / 0.475, h14v02 Feb 0.399 / 0.615, h13v04 Dec 0.607 / 0.671. The
  overview alone cannot decide the screener's "zero fraction <= 0.6" rule.
  Stage 2 therefore evaluates that rule on the real grid. Stage 1 is a
  cheap necessary pre-screen that avoids downloading tiles that cannot pass.
- The header attribute `SNOWCOVERPERCENT` (percent of *land*) was considered
  and rejected as a predictor. Ocean dominates the zero fraction: h15v03 Apr
  has SNOWCOVERPERCENT 95 but 99.9% zeros.
- The stage-1 threshold of 0.40 was chosen **after** inspecting the
  header/overview probe table. It bounds the output by construction:
  148 x 5,760,000 = 852,480,000 bytes, under the 1 GB cap, even if every item
  passes stage 2. Thresholds of 0.50 or 0.60 would allow 182 or 207 items
  (up to 1.19 GB).

Stage 1 result: **148 items on 34 tiles**, 304,032,389 bytes (0.65-3.96 MB
per file). Per period: 27 / 21 / 21 / 32 / 28 / 19. Per row: v02 40, v03
63, v04 45. Tiles cover North America (h09-h14), Europe (h18-h21) and Asia
(h21-h27). On the four calibration tiles that fall in the plan, 3 passed;
build.sh fails if fewer than 50 pass.

Realized output (build 2026-12-16): **120 samples** of 5,760,000 bytes,
691,200,000 bytes total, on 30 tiles across 6 periods. 28 of the 148
planned items were dropped, all for full-grid zero fraction > 0.60 (none
for the most-common-value or distinct-count rules). Per period
(2023-11-01 .. 2024-04-06): 19 / 15 / 17 / 27 / 26 / 16. Per row: v02 39,
v03 55, v04 26. Kept items have a zero fraction of 0.011-0.596, a most
common value of at most 59.6% of cells, and 170-256 distinct values. On
the 90 consecutive-period pairs of the same tile, 48-99.5% of cells change
value (median 86%).

## Decode

Each file is a classic little-endian TIFF. IFD0 is 2400x2400, uint8
(BitsPerSample 8, SampleFormat 1), Deflate (8), predictor 1, 512x512 tiles
(25 tiles), GDAL nodata `0`. Three overview IFDs follow (1200, 600, 300) and
are ignored. `scripts/mod10a2_cog.py` (pure stdlib) checks the structure
and the GDAL_METADATA identity:

- SHORTNAME MOD10A2, VERSIONID 61, Terra
- LOCALGRANULEID, tile numbers, RANGEBEGINNINGDATE / RANGEENDINGDATE
- `Number of input days` 8, DOI 10.5067/MODIS/MOD10A2.061
- long_name, units, Key, _FillValue, valid_range

It then inflates each tile with exact-length checks and crops the edge
padding of the last tile row and column (2400 = 4x512 + 352). The grid is
written row-major (y, x) to
`samples/<id>/modis_mod10a2_eight_day_snow_chronology_u8/<tile>_A<YYYYDDD>_2400x2400.u8.bin`.
The decoder was self-tested on a synthetic 1000x700 tiled TIFF (crop and
tile order) and on 12 real tiles.

`verify.sh` uses an independent minimal TIFF reader. It:

- re-derives `sources.tsv` from the committed probe table;
- re-decodes **every** downloaded item and re-applies stage 2;
- requires the kept set to equal the index and the dropped set to equal
  `ingest_stats.json`;
- requires byte-identical samples, matching statistics (zero count,
  distinct count, min/max/sum, top value, per-day bit counts), every day bit
  present in each sample, no duplicate grids, >= 5% changed cells between
  consecutive periods of one tile, >= 50 samples, and manifest totals.

## Access

Anonymous only. `download.sh` asks
`https://planetarycomputer.microsoft.com/api/sas/v1/token/modiseuwest/modis-061-cogs`
for a short-lived read SAS signature. The signature stays in a shell
variable and is never written to disk or logged. It is refreshed every 20
minutes and after failures. Files are fetched resumably with curl (`.part`
+ `-C -`, stall-based abort, no hard time limit) and validated against the
pinned size and Azure Content-MD5, the TIFF magic and the full header
check. SHA-256 receipts go to `downloads/<id>/download_receipts.tsv`.

## License

CC0 per NASA Earthdata Data Use Guidance; NSIDC DAAC data are "openly
shared, without restriction". The PC collection `modis-10A2-061` names NSIDC
as producer/licensor (STAC `license: proprietary` with no license link; the
MOD10A1 collection of the same mirror links the NSIDC page
https://nsidc.org/data/data-programs/nsidc-daac/citing-nsidc-daac). Cite:
Hall, D. K. and G. A. Riggs. 2021. MODIS/Terra Snow Cover 8-Day L3 Global
500m SIN Grid, Version 61. NSIDC DAAC. https://doi.org/10.5067/MODIS/MOD10A2.061

## Files

- `sources.tsv`: 148 pinned items (period, tile, item ID, production time,
  size, MD5, overview zero fraction, header snow/cloud percent, URL).
- `scripts/probe.py`: how the pool was resolved (STAC search + 16 KiB header
  and overview range reads; documentation only).
- `scripts/probe_candidates_20261216.tsv`: all 360 pool items.
- `scripts/select_plan.py`: stage-1 rule (imported by verify).
- `scripts/mod10a2_cog.py`: header checks and decoder (download and build).
- `scripts/build_samples.py`, `scripts/verify_samples.py`: build and
  independent verification.

## Caveats

- Rows v02 in December/January are mostly polar night (no observation, so
  value 0). Few such tiles pass, so mid-winter periods are weighted toward
  v03/v04.
- The stage-1 threshold was set with knowledge of the probe table (header
  and overview only, no full-resolution pixels of the pool except the 12
  calibration tiles). The stage-2 thresholds are the screener's
  pre-registered values (zero <= 0.6, top < 80%, >= 32 distinct).
- 0 is overloaded (fill and "no snow seen"); this is the producer's
  encoding and is kept.

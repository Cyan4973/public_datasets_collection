# usgs_lcmap_conus_v13_scstab_spectral_stability_days_u16

USGS LCMAP CONUS Collection 1.3, **Spectral Stability Period (SCSTAB)**, product
year 2021: per 30 m pixel, the number of days the pixel has been in its
current CCDC spectral state as of 2021-07-01. One complete 5000x5000 Landsat
ARD tile (150 km x 150 km) per sample, stored as native little-endian uint16.

- Source: Microsoft Planetary Computer collection `usgs-lcmap-conus-v13`
  (blob container `landcoverdata/lcmap`), mirroring USGS EROS LCMAP CONUS v1.3
  (DOI 10.5066/P9C46NG0).
- License: US Government work, public domain. Every product ships an FGDC XML
  with `<accconst>none</accconst>` and `<useconst>none</useconst>`. The STAC
  collection lists USGS as licensor. Its generic `license` field reads
  `proprietary` and has no link, so the recipe relies on the FGDC constraints
  and USGS public-domain status.
- Scope: 18 tiles × 25,000,000 values × 2 bytes = 900,000,000 primary bytes.
  Download is 573,596,643 bytes (18 COGs).

## Quantity

LCMAP runs CCDC (Zhu & Woodcock 2014) over every clear Landsat 4-9 ARD
observation from 1982 to 2021. Each pixel's record is segmented into harmonic
model segments separated by detected breaks. SCSTAB is the time from the
start of the segment, or non-model period, that contains July 1 of the
product year to that date. Segment starts are Landsat acquisition dates, so
values fall on a lattice of acquisition dates:

- Undisturbed forest, rangeland and stable cropland sit on large plateaus
  near the full record, about 13,400–14,110 days (max 14,110 ≈ 1982-08,
  the first Landsat 4 TM observations).
- Recently changed pixels take short values: tens to a few thousand days.
  These include irrigated or dryland rotations, harvest, fire and development.

Units are days. The upper physical bound is 14,426 days (1982-01-01 to
2021-07-01). In the built output, exactly 101 pixels sit on that bound: 85 in
002006, 13 in 009007, 2 in 026012 and 1 in 023014. Most likely these are
non-model periods anchored at the record start. They are kept as published,
and no value is above the bound.

## Tile selection (`scripts/probe.py`, `scripts/probe_screen_20261220.tsv`)

1. STAC `/search` for collection `usgs-lcmap-conus-v13`, datetime 2021 → 422
   items, one per ARD tile. 306 have a full square footprint (5-vertex
   polygon), so the tile lies entirely inside the CONUS processing area and
   has no outside-area fill.
2. 38 of those, spread over eleven land-use regions, were screened on three
   full-resolution 512x512 TIFF tiles each (indices 23, 55, 76). The COG
   overviews are average-resampled, which was checked on 018007: only 1% of
   the overview values occur in the matching full-resolution block. So the
   overviews cannot estimate plateau shares.
3. Tiles with a screened dominant-value share above 0.55 were excluded:
   020008 (0.70), 016006 (0.64) and 019013 (0.72). 18 tiles were then pinned
   so that every region is covered:

| region | tiles |
|---|---|
| corn_belt | 018007, 019008 |
| plains | 014008, 015011 |
| southern_plains | 012013, 011014 |
| western_range | 006008, 009007 |
| rocky_forest | 005004 |
| pacific_nw | 003002, 002006 |
| southwest | 008012 |
| eastern_forest | 024011, 026009 |
| southeast | 023014, 026012 |
| delta | 019014 |
| central_valley | 002009 |

The screened mode share across the pinned tiles is 0.04–0.43. The share of
values below 3,650 days is 0.02–0.87; agricultural Plains and Texas tiles are
short-heavy, forests and the Corn Belt are plateau-heavy. Every sample is the
same product, unit, algorithm, product year and grid geometry.

Realized full-tile statistics (build 2026-12-20):

- mode share 0.052–0.507 (highest is 009007, Great Basin rangeland, at
  13543 days)
- 1,762–3,415 distinct values
- share below 3,650 days 0.018–0.801
- zero share 0–0.00013 (overall 0.000014)
- range 0–14,426

## Missing values

The COGs carry no GDAL nodata tag, and the pinned tiles contain no
outside-CONUS area. Value 0 lies below the FGDC-declared range (`rdommin` 1),
and its meaning is not documented; most likely it marks a pixel with no CCDC
segment covering the reference date. It is rare (screen share ≤ 0.0004),
kept in place and counted per sample. Build and verify fail when:

- a tile's share of 0 is above 0.01
- any value is above 14,426
- the largest single-value share is above 0.80
- a tile has fewer than 500 distinct values
- two grids are duplicates

## Conversion

The decoder parses IFD0 of the classic little-endian TIFF and checks it:
5000x5000, 16-bit, SampleFormat 1, Deflate, Predictor 1, 512x512 tiles,
100 tile entries. It inflates each tile, checking the exact length, crops
the 120-pixel overhang of the last tile row and column, and writes the grid
row-major (north→south, west→east) as LE uint16. There is no rescaling,
masking or resampling, and overview IFDs are ignored. `verify.sh` re-decodes
every source with an independent reader, requires byte identity, and
recomputes every index statistic.

## Not collected

- Sibling SCLAST, SCTIME, SCMAG and SCMQA layers. They are other quantities,
  and SCLAST would likely be a near-clone of SCSTAB.
- Land-cover layers.
- Other product years. Each year is another snapshot of the same segments,
  so adding years would only add near-duplicates.

## Scripts

- `download.sh` validates the plan and fetches an anonymous SAS token from
  `https://planetarycomputer.microsoft.com/api/sas/v1/token/landcoverdata/lcmap`
  at run time, refreshing it every 20 minutes. It downloads with resumable
  curl (`-C -`, stall-based speed limits), checks size, MD5 and the TIFF
  header and georeferencing, and writes SHA-256 receipts.
- `build.sh` → `scripts/build_samples.py`, which uses the decoder in
  `scripts/lcmap_cog.py`.
- `verify.sh` → `scripts/verify_samples.py`, the independent decoder and
  checks.

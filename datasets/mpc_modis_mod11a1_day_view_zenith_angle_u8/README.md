# mpc_modis_mod11a1_day_view_zenith_angle_u8

Terra MODIS MOD11A1 Collection 6.1 daily 1 km LST/emissivity product, layer
**Day_view_angl**: the per-pixel sensor view zenith angle of the daytime
observation behind each LST cell. It is native uint8, stored as `DN = angle_deg + 65`
(DN 0..130 = -65..+65 deg in 1 deg steps), with `255` = no clear-sky daytime
retrieval. One complete 1200x1200 sinusoidal tile-day per sample, row-major,
unchanged. Fill stays in place.

- Source: Microsoft Planetary Computer STAC collection `modis-11A1-061`
  (mirror of NASA LP DAAC MOD11A1.061), container
  `modiseuwest/modis-061-cogs`, read with the anonymous SAS token endpoint.
- License: CC0-1.0 under the NASA Earthdata data-use guidance for NASA-led
  mission data. CMR record C1748058432-LPCLOUD has no use restriction and
  links only to the EOSDIS Data Use Policy. The MPC STAC `license:
  proprietary` field is the same boilerplate found on all MPC MODIS 6.1
  collections (see `manifest.toml`).
- Scope: 216 tile-days in one series, 311,040,000 bytes. They cover 25 arid
  and semi-arid land tiles × the 15th of each month of 2023, after the
  clear-fraction rule. Download is 216 COGs, 21,739,131 bytes.

## Why this layer

The quantity is view geometry, which this corpus has only at 16 bits (HLS
VAA, MOD13Q1 relative azimuth). The 8-bit view-zenith raster has a distinctive
structure: cross-track linear ramps (-65..+65) within each orbit segment,
sharp seams where the daily composite switches overpass, and cloud holes (255)
cut out of the ramps.

## Selection rule (written down, applied mechanically)

1. Candidates: 26 arid/semi-arid land tiles (`scripts/candidate_tiles.tsv`)
   × 12 dates (2023-MM-15). Terra items only (`platform=terra`, ID prefix
   `MOD11A1.`).
2. `scripts/probe.py` resolved each item through one STAC search per date,
   fetched its Day_view_angl COG, recorded size and Content-MD5 (checked
   against the bytes), and decoded it strictly. All 312 decoded. Every value
   was in 0..130 or 255, and every file spanned the full 0..130
   (`scripts/probe_screen_20261224.tsv`).
3. `scripts/select_plan.py` keeps a tile-day iff its **decoded** fill (255)
   fraction is <= 0.50. Failing tile-days are dropped. They are never
   substituted, cropped or patched. 216 of 312 kept. h11v11 (Atacama) drops
   on every date because the Pacific covers most of the tile. The highest kept
   fill is 0.498, so no value reaches the 80% single-value gate warning.
4. `build.sh` and `verify.sh` re-apply the 0.50 rule to the downloaded grids
   and fail on any violation.

## Exclusions

Night_view_angl, Day_view_time, LST_Day_1km, QC and emissivity layers of the
same items are not fetched. Aqua MYD11A1 is not used. The overview IFDs
(600, 300) inside each COG are ignored: only IFD0 is decoded.

## Scripts

- `download.sh`: validates the pinned plan offline, gets a SAS token with
  curl (refreshed every 20 min and after any failure), fetches each COG with
  `curl -C -` plus stall detection, and checks size, MD5 and TIFF magic. It then
  runs `scripts/mod11a1_cog.py --check-headers`, which does a full strict
  decode: IFD0 structure (uint8, 1 band, Deflate 8/32946, predictor 1,
  512x512 tiles, nodata 255), HDF-EOS metadata (MOD11A1 v61 Terra, granule,
  tile, date, DOI, daytime long_name, valid_range 0..130, offset -65), and
  any value 131..254 is fatal. It writes SHA-256 receipts.
- `build.sh` → `scripts/build_samples.py`: local files only. Decodes IFD0,
  crops edge padding (1200 = 2×512 + 176) and writes raw uint8. Writes
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` → `scripts/verify_samples.py`: an independent minimal TIFF reader
  re-decodes each source and requires byte equality. It recomputes all
  statistics, re-applies the fill rule and the 0..130/255 range, and
  rejects duplicates, grids with fewer than 20 distinct values, and pairs of
  consecutive dates of a tile that differ in fewer than 5% of pixels. It also
  checks manifest totals.
- `scripts/probe.py`, `scripts/select_plan.py`: document how `sources.tsv` was
  resolved. They are not run by build or verify.

## Known caveats

- View geometry can be called auxiliary metadata. It is a physical angle in
  degrees, with the same standing as the accepted 16-bit view-geometry families.
- The ramps are highly compressible (COGs are 47–231 KB for 1.44 MB grids).
  This is native behaviour, not a defect.
- If LP DAAC reprocesses a granule, its production timestamp changes and the
  pinned URL returns 404. Re-pin with `probe.py` + `select_plan.py`.

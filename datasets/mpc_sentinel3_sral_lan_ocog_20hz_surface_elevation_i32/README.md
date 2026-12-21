# Sentinel-3 SRAL Level-2 Land: 20 Hz OCOG (ice-1) surface elevation (int32)

This recipe collects the native `elevation_ocog_20_ku` variable from 240
Sentinel-3A/3B SRAL **SR_2_LAN** (Level-2 land altimetry) granules that cross
the Antarctic or Greenland ice sheet. SRAL is the Ku/C-band SAR radar
altimeter on Sentinel-3. The variable is the 20 Hz Ku-band corrected surface
elevation above the WGS84 ellipsoid from the OCOG / ice-1 retracker. It is
stored as packed signed int32:

    elevation_m = elevation_ocog_20_ku * 1e-4    (add_offset 0)
    2147483647  = _FillValue

The stored integers are emitted, not the unpacked metres. Over the ice
sheets, values run from 1e7 to 4.1e7 counts (1,000-4,100 m), so the upper
bytes of the int32 are in use. Sea-ice, ocean and coastal segments of the
same pass sit near 0.

## Scope

- Product: SR_2_LAN, NT (non-time-critical) timeliness, processing baseline
  **004**, `standard_measurement.nc`. The IPF version is `IPF-SM-2 06.19`
  for granules processed at centre LN3 (up to mid-2022) and `06.20` for
  PS1/PS2. Each index row records the version (`ipf_source`,
  `processing_centre`). Both are baseline 004, with the same product format
  and variable attributes.
- One natural record is one SR_2_LAN granule: the land, continental-ice and
  adjacent-sea segments of a ~50-minute half-orbit, in along-track time
  order. A granule holds roughly 10k-35k 20 Hz records (16.6k-29.4k in the 18 probed files). The product leaves out
  open-ocean stretches, so `time_20_ku` has gaps. Fill records are dropped
  and counted. One granule is one sample, roughly 40-140 KB of int32.
- 240 granules, 10 per month for 24 months (2021-07 .. 2023-06), 5 from S3A
  and 5 from S3B. All are distinct half-orbits. They are drawn from days 1-10
  of each month and spaced evenly in start time, mixing ascending and
  descending passes and Antarctic and Greenland crossings.
- Selection is at the STAC level (`discover.sh`,
  `scripts/select_granules.py`): `s3:continental_ice >= 30`, NT,
  `s3:sar_mode == 100`, baseline `_O_NT_004`. Repeat processings of the same
  half-orbit are dropped, keyed on platform, cycle, relative orbit and orbit
  state. The relative orbit counts full orbits, so the ascending and
  descending halves are distinct.
- Not included:
  - `elevation_ice_sheet_20_ku`, a near-clone over ice
  - other retrackers (ocean, sea-ice, OCOG on C band)
  - `range_*` variables, which overlap the accepted Jason-2 range recipe in
    kind
  - all 1 Hz variables
  - baselines 002/003 and the 2020-01..06 files, which have a different size
    profile
  - the enhanced and reduced files

  Older baselines would be a different processing regime.

## Realized output (build 2026-12-20)

- 240 samples, 5,110,622 int32 values, 20,442,488 bytes. Per granule:
  7,702-32,664 values (median 20,875), 30.8-130.7 KB.
- 230,953 fill records were dropped (fill fraction 0.14%-12.3% per granule).
- Fraction of values above 1,000 m: 0.185-0.519 per granule, so no granule
  has `low_ice_flag`.
- Stored range: -1,569,228 to 56,757,075 (-156.9 m to 5,675.7 m). The
  extremes are OCOG outliers and are kept as stored.
- IPF sources: 89 granules from LN3 (06.19), 151 from PS1/PS2 (06.20).
  Orbit states: 132 descending, 108 ascending.
- In 8 granules, `time_20_ku` does not increase at a few steps (up to 16 per
  granule). These are source records, and they are kept in file order.
- Strict v2: verdict OK. The nearest family is
  `era5_geopotential_pressure_levels_f32` at fdist 0.232, d_bf 0.21. Own
  best_bf is 2.17 (top op `zl.sparse_num`).

## Source and decode

- STAC: `https://planetarycomputer.microsoft.com/api/stac/v1/collections/sentinel-3-sral-lan-l2-netcdf`,
  asset `standard-measurement`. The collection ends in 2023-08.
- Blob: `https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_LAN___/<yyyy>/<mm>/<dd>/<product>_O_NT_004.SEN3/standard_measurement.nc`.
  A fresh anonymous SAS comes from
  `https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel3euwest/sentinel-3`.
  `download.sh` refreshes it every 30 minutes and on every retry.
- Pins (`sources.tsv`): item id, URL, exact size and MD5 per file. The STAC
  `file:checksum` equals the Azure `Content-MD5`; `discover.sh` checked this
  with HEAD requests. Total download is **2,740,687,285 bytes**. Transfers
  use `curl -fL -C - --retry 10 --speed-limit 1024 --speed-time 120` into
  `.part` files, then rename. There is no `--max-time`.
- Range-fetching only the elevation chunks is not practical. The variable is
  stored in ~1,000 chunks of 20 records each, interleaved with 237 other
  variables across most of the file (in a probe, an 11 MB file spread the
  62 KB of elevation chunks over 7.3 MB). The full standard file is the
  smallest public unit, so the extraction ratio is about 0.7%.
- `scripts/s3lan.py validate`, run by `download.sh`, checks:
  - `product_name` equals the `.SEN3` directory and ends `_O_NT_004.SEN3`
  - `source` starts with `IPF-SM-2` and `references` names the Level 2
    Land format
  - `elevation_ocog_20_ku` is little-endian signed int32, rank 1, with at
    least 1,000 records and filters shuffle+deflate
  - its attributes are `_FillValue` 2147483647, `scale_factor` 1e-4,
    `add_offset` 0.0, `units` m, and the exact long_name
  - `time_20_ku`, `surf_type_20_ku` and `instr_op_mode_20_ku` have the same
    length

  Any other file is rejected.
- Decode is pure standard-library Python:
  - `scripts/h5lite.py` is copied unchanged from the accepted Sentinel-3
    waveform recipe.
  - The chunk decoder in `scripts/s3lan.py` (inflate, reverse the shuffle,
    assemble with edge-chunk crop) is copied from that recipe's `s3wf.py`.
  - `build.sh` runs a synthetic self-test first, covering int32 shuffle,
    deflate, filter mask, the padded edge chunk, a missing chunk, a short
    chunk and fill dropping.
  - The reader was checked on a 2023 PS1 granule (IPF 06.20) and a 2021 LN3
    granule (IPF 06.19).

## Missing values and checks

- Records equal to `_FillValue` 2147483647 are dropped and counted per
  sample (`fill_count`, `fill_fraction`, `fill_by_surf_type`). In the probe
  granules fill was 2.4-2.9%, mostly over continental ice.
- build and verify both fail a granule in any of these cases:
  - fewer than 1,000 fill-free values
  - a fill fraction above 0.5
  - fewer than 1,000 distinct values
  - a constant sample
- A granule with fewer than 5% of its values above 1,000 m gets
  `low_ice_flag` in the index and the log; it is not dropped. verify fails
  if more than 25% of granules carry that flag.
- Index min/max are computed from the stored int32 values.
- `verify.sh` (`scripts/verify_lan.py`) re-decodes every file on a second
  path:
  - the creation-order link index instead of the name index
  - streaming inflate
  - lane-wise un-shuffle into `array('i')`
  - element-indexed placement

  It re-checks the packing attributes, drops fill, and byte-compares each
  sample. It also recomputes counts, min/max, distinct values, the 1,000 m
  fraction and flag, plan order, uniqueness of half-orbits, platform balance
  (120/120) and the manifest totals.

## Novelty

`novelty.py --terms 'sral ocog sentinel-3 altimetry'` matches only the
accepted `mpc_sentinel3_sral_sar_ku_waveform_u16` (SR_2_WAT marine echo
waveforms, uint16), the OLCI recipes, and an unrelated "ocog" hit. The
`--url` mode crashes on these URLs ("Invalid IPv6 URL"), so only the terms
check was run.

No local recipe holds an altimetric surface elevation. The nearest local
neighbours are:

- `ncei_jason2_gdr_d_ku_20hz_altimeter_range_i32`: a satellite-to-surface
  range above a 1,300 km offset, over the ocean
- `ncei_jason3_sgdr_ku_power_waveform_i32`: echo power

This recipe is a different product (SR_2_LAN) and a different quantity: a
retracked, corrected surface height over ice sheets. In an early Strict v2
feature check on one decoded granule, the nearest 32-bit family was at fdist
0.223 (`era5_geopotential_pressure_levels_f32`), above the 0.15 clone
threshold. The full gate runs after the build.

## License

Copernicus Sentinel data are free, full and open under Regulation (EU)
No 377/2014 and Delegated Regulation (EU) No 1159/2013. The legal notice
(https://sentinels.copernicus.eu/documents/247904/690755/Sentinel_Data_Legal_Notice)
grants reproduction, distribution, communication to the public, and
adaptation/modification/combination. Attribution: "Contains modified
Copernicus Sentinel data [2021-2023]". The STAC license field says
`proprietary` and is not relied on.

## Scripts

- `discover.sh`: metadata-only STAC selection and blob HEAD checks that
  produced `sources.tsv` (no payload).
- `download.sh`: resumable curl with SAS refresh, then size/MD5/structure
  validation, into `downloads/<id>/nc/<item_id>.nc`.
- `build.sh`: self-test, then decode to
  `samples/<id>/s3_sral_lan_ocog_elevation_20hz_i32/<item_id>.bin` and
  `index/<id>/samples.jsonl` (plus `filtered/<id>/build_summary.json`).
- `verify.sh`: independent re-decode and checks.

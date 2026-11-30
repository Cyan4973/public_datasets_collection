# ITS_LIVE v02 Landsat-8 image-pair glacier velocity components (vx, vy), int16

NASA MEaSUREs ITS_LIVE Level-2 image-pair ice-flow products over
central-west Greenland. JPL's autoRIFT feature tracking measures how far
surface features moved between two Landsat-8 OLI scenes and reports it as
velocity components on a 120 m polar-stereographic (EPSG:3413) grid. The
recipe collects the two components, `vx` and `vy`, which are stored natively
as signed int16 in metres per year (`_FillValue` -32767, no scale factor).

- Source: public bucket `its-live-data` (AWS Registry of Open Data
  `its_live`), anonymous HTTPS.
- License: CC0 1.0. Bucket README, section *License*: "The use of the ITS_LIVE
  data falls under the terms and conditions of the Creative Commons Zero (CC0)
  1.0 Universal license." The AWS registry yaml says the same. Citation as a
  courtesy: Gardner et al. 2018 (The Cryosphere 12, 521) and Lei et al. 2021
  (Remote Sensing 13, 749).

## Selection

`discover.sh` lists `velocity_image_pair/landsatOLI/v02/N60W050/LC08_L1TP_*`
(about 37,000 granules), then keeps the pairs where:

- both scenes are Landsat-8 Collection-2 **L1TP Tier 1** on the **same WRS-2
  path/row**;
- the acquisitions are **exactly 16 days** apart (one repeat cycle, so the
  displacement-to-velocity noise regime is the same for every sample);
- the STAC item has `platform` LC08, EPSG:3413, version 002, `date_dt` 16.0,
  and **`percent_valid_pixels` >= 90**.

For each path/row it then takes the **2** granules with the highest
`percent_valid_pixels` (ties broken by key). The result is pinned in
`scripts/granules.tsv` (key, size, S3 ETag, path/row, dates,
percent_valid), and the SHA-256 of that file is pinned in
`scripts/itslive_pairs.py`.

Tile N60W050 covers Jakobshavn Isbræ (Sermeq Kujalleq) and the other Disko
Bay outlet glaciers, the Kangerlussuaq sector, and the Nuuk fjord glaciers
(Kangiata Nunaata Sermia). The frames therefore range from fast tidewater
outlets to slow interior ice.

Excluded: Sentinel-1/2, Landsat 4/5/7 and Landsat-9 (LC09) pairs; L1GT or
Tier-2 scenes; cross-path pairs; every other date separation; other tiles.

## Output

There is one sample per granule per component: `vx` → `itslive_l8_pair_vx_i16`
and `vy` → `itslive_l8_pair_vy_i16`. Each sample holds the **valid cells** of
the granule's native grid. Every `_FillValue` -32767 cell is dropped and the
remaining stored int16 values are written unchanged as raw little-endian
int16, in stored row-major order (y as stored, x eastward). Values are not
scaled, rounded or remapped. Each `samples.jsonl` row keeps the native grid
`shape`, `native_value_count` (rows x cols), `native_fill_count` and
`native_fill_fraction`, so the dropped share stays documented.
`value_count` is the valid-cell count and `sample_size_bytes` is
2 x `value_count`.

**Realized build:** 26 granules, so 52 samples (26 vx + 26 vy). Each series
has 31,764,906 values (63,529,812 bytes), so the total is 63,529,812 int16
values and 127,059,624 bytes. Valid cells per sample range from 463,656 to
2,171,257 (median 1,158,250). Native grid shapes (rows x cols, number of
granules): 1536x1536 2, 2048x1536 5, 2048x2048 2, 2048x2560 1, 2560x1536 1,
2560x2048 5, 2560x2560 6, 3072x2048 2, 3072x2560 2. Valid vx spans
-22,269..3,088 m/yr and valid vy spans -14,218..11,852 m/yr. vx and vy share
the same fill mask in every granule, so their valid-cell counts are equal.
All 26 pinned granules are the newer v2-object-header flavour. The v1 flavour
is supported and covered by the self-test, and it was exercised on a probe
granule, but it does not appear in the pinned set.

**Why fill is dropped:** in the native grids, fill is 75.9% of all cells
(64.1-85.3% per grid), even though `percent_valid_pixels`, which is relative
to the ROI, is 90-98%. About 70.3% of all cells are margin padding: each grid
is a box padded to 512-pixel multiples around the rotated scene-pair
footprint and clipped to the land-ice ROI. Another 5.7% are in-ice no-match
holes. Kept in place, the samples would mostly encode a geometric mask. The
compaction follows the valid-cell compaction of the accepted
`esacci_sm_combined_daily_soil_moisture_f32` and
`hydrosheds_v1_flow_accumulation_30s_u32`. Totals and per-series native fill
fractions are in `filtered/<id>/ingest_stats.json`.

## Decoding

ITS_LIVE v02 granules come in two HDF5 flavours:

- newer re-writes (h5netcdf 1.6, HDF5 1.14): v2 object headers, dims
  (time=1, y, x), 512x512 chunks;
- older originals (h5netcdf 1.0, HDF5 1.10): v1 object headers, a
  symbol-table root group, dims (y, x), 512-row chunks.

`scripts/h5lite.py` is the reader from the accepted recipe
`noaa_cdr_oisst_v21_sst_i16`, copied unchanged. `scripts/itslive_h5.py` adds v1
object headers, symbol-table groups, fill-value messages and multi-chunk int16
assembly (inflate, then undo the 2-byte shuffle).
`scripts/selftest_itslive_h5.py` builds synthetic v1-flavour files (ragged
chunks, a missing chunk, a decoy variable) and checks both unshuffle routes
plus five corruption cases. It also checks that both fill-compaction routes
return the row-major valid cells.

## Scripts

- `discover.sh`: metadata only. Lists the tile, fetches the STAC JSON of each
  candidate, writes `granules.discovered.tsv` and diffs it against the pinned
  inventory.
- `download.sh`: resumable curl for the pinned `.nc` files, each checked by
  size and S3 ETag (plain MD5, or MD5-of-part-MD5s for multipart objects). Every granule is then decoded and checked
  (`check-downloads`).
- `build.sh`: self-test, then decode, drop fill (int16 array filter), then
  samples, `samples.jsonl` and `ingest_stats.json`.
- `verify.sh`: self-test, then an independent re-decode (interleave
  unshuffle) and re-compaction (raw byte-pair mask with
  `itertools.compress`), byte comparison, a check that no -32767 or -32768
  is left, recomputed index rows and aggregates, and the
  manifest-totals check.

Logs are written to `$DATA_DIR/logs/itslive_landsat8_greenland_velocity_pair_vxvy_i16/`.

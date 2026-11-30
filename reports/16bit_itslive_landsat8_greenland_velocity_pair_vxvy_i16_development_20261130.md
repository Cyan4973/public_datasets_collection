# ITS_LIVE v02 Landsat-8 image-pair glacier velocity (vx, vy) int16 development

## Outcome

Accepted `itslive_landsat8_greenland_velocity_pair_vxvy_i16` after one repair cycle.

The recipe collects NASA MEaSUREs ITS_LIVE v02 Level-2 image-pair ice-surface velocity: the two native int16 components `vx` and `vy`, in m/yr on a 120 m EPSG:3413 grid, from JPL autoRIFT feature tracking between Landsat-8 OLI scenes taken 16 days apart. No glacier surface-velocity family exists locally or downstream at any width. The only related entry is the rejected `its_live_v2_glacier_velocity_mosaic_f32`, which was a different product (static annual mosaic), quantity (speed magnitude) and width. The closest vocabulary type is `dense_vector_field` (optical flow f32, PIV f64), so the honest label is `new_quantity`.

Repair cycle 1 changed the missing-value policy. The first build kept the -32767 fill in place, and fill was 75.9% of all cells: 70.3% margin padding around the rotated scene footprint and land-ice ROI, 5.7% in-ice no-match holes. The breadth fingerprint was then fill-driven (mode share 0.864). The fill cells are now dropped in stored row-major order, as the accepted `esacci_sm_combined_daily_soil_moisture_f32` and `hydrosheds_v1_flow_accumulation_30s_u32` recipes do. Re-measured mode share is 0.086.

## Source and rights

- Source: public bucket `its-live-data` (AWS Registry of Open Data `its_live`), prefix `velocity_image_pair/landsatOLI/v02/N60W050/`, anonymous HTTPS, not requester-pays.
- License: CC0 1.0. The bucket README's License section reads: "The use of the ITS_LIVE data falls under the terms and conditions of the Creative Commons Zero (CC0) 1.0 Universal license." The same README lists `velocity_image_pair/` as bucket data. The awslabs registry yaml also says CC0 1.0. Citing Gardner et al. 2018 and Lei et al. 2021 is a courtesy.
- Inventory: `scripts/granules.tsv` (26 rows; key, size, S3 ETag, WRS-2 path/row, both dates, STAC percent_valid_pixels), pinned by SHA-256 `2407563195a8bcc97606af8d5b1eef158e17f535ac1d26ac336e8fcbd46002e7`. Every file is checked against its size and S3 ETag: plain MD5, or MD5 of the part MD5s for the 3 multipart objects.
- Download: 140,979,840 bytes.

Selection, reproduced by `discover.sh`: the tile listing has 37,088 `.nc` keys and 100 name-level candidates. A candidate needs both scenes LC08 C2 L1TP T1 on the same path/row, dates exactly 16 days apart, and a name P-value of at least 89. 86 of them pass STAC (platform LC08, EPSG:3413, version 002, date_dt 16.0, percent_valid_pixels >= 90), across 17 path/rows. The recipe keeps the 2 highest percent_valid_pixels per path/row (ties broken by key), which gives 26 granules from 2014 to 2026.

## Shape and conversion

- Natural record: one image-pair granule. Each granule gives one sample per component, one series per component (`itslive_l8_pair_vx_i16`, `itslive_l8_pair_vy_i16`).
- Decode: `scripts/h5lite.py` (copied from the accepted `noaa_cdr_oisst_v21_sst_i16`) plus `scripts/itslive_h5.py`, both pure stdlib. Each chunk of the v1 B-tree is inflated, the 2-byte shuffle is undone, and the 512x512 chunks are placed on the grid. Per-granule checks: datatype LE signed 2-byte, filters exactly shuffle+deflate, units meter/year, _FillValue -32767, no scale_factor/add_offset, satellite and image ids, date_dt 15.5-16.5, EPSG 3413, 120 m GeoTransform.
- Compaction: the grid is walked in stored row-major order. Every -32767 cell is dropped and the remaining int16 values are written unchanged as raw little-endian. `samples.jsonl` keeps the native `shape`, `native_value_count`, `native_fill_count` and `native_fill_fraction`.
- The derived speed `v`, `v_error`, `chip_size_*` and `interp_mask` are not emitted.
- Build and verify use different routes. Build: strided-slice unshuffle and an int16 array filter. Verify: interleave unshuffle and a byte-pair mask with `itertools.compress`. Both run a synthetic HDF5 self-test first.

## Accepted output

- Granules: 26 (17 WRS-2 path/rows, all v2 object headers)
- Primary samples: 52 (26 vx + 26 vy)
- Values per series: 31,764,906 (63,529,812 bytes)
- Primary values: 63,529,812
- Primary bytes: 127,059,624
- Sample size: minimum 463,656 values, median 1,158,250, maximum 2,171,257
- Native cells per series: 131,858,432. Fill dropped: 100,093,526 (75.9%; 64.1-85.3% per grid)
- Native grid shapes: 1536x1536 (2), 2048x1536 (5), 2048x2048 (2), 2048x2560 (1), 2560x1536 (1), 2560x2048 (5), 2560x2560 (6), 3072x2048 (2), 3072x2560 (2)
- Valid vx: -22,269 to 3,088 m/yr. Valid vy: -14,218 to 11,852 m/yr
- vx and vy have identical valid masks in every granule
- zlsim: OK. vx nearest `chbmit_fz_cz_1d_var` at 0.0838 (loss 0.0037), vy nearest at 0.0901, mode share 0.086

## Judge checks

- `gate.py`: PASS with no warnings. 63,529,812 values, 127,059,624 bytes, 52 samples, median 1,158,250.
- `verify.sh`: run by me, exit 0 in 88 s. All 52 samples byte-matched after the independent decode and compaction; index rows, aggregates and manifest totals were recomputed.
- Local-only build: build.sh and verify.sh contain no network code. download.sh (07:39) is older than its successful log (07:40, `check-downloads ok granules=26`).
- Bytes (stdlib `array('h')` over all 52 samples): sizes are consistent, there are no -32767 or -32768 values and no duplicate hashes. h0 is 5.2-9.1 bits, delta entropy 5.5-7.7 bits, and distinct values 553-11,404 per sample. The largest mode share is 0.208: exact zeros in 009013_20170625. The stored `v` is also 0 at those cells, so this is a native slow-ice value, not fill.
- Alignment: on 3 granules (009013_20170625, 010011_20230329, 087231_20210623) I decoded the stored `v` and dropped its fill. Its cell count equals the vx and vy sample lengths, and |hypot(vx,vy) - v| <= 1.18 m/yr on 100% of cells. Row-major spatial correlation is kept: mean |delta| at lag 1 is 22.8/31.7/46.4, against 40.8/315.7/72.8 at lag 997.
- Rights: I fetched the bucket README License section and the awslabs registry yaml myself (both say CC0 1.0). The scripts hold no credentials.
- Novelty: `novelty.py` URL and term searches match only this candidate and the rejected f32 static mosaic. `--type/--instrument/--archive` returns 0/0/0, and `--vocabulary` shows dense_vector_field only at 32 and 64 bits.

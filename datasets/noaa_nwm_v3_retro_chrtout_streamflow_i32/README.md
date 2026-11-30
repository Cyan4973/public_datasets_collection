# NOAA NWM v3.0 CONUS retrospective: hourly channel streamflow (packed int32)

Simulated river discharge from the NOAA National Water Model v3.0
retrospective run: WRF-Hydro v5.3 with Muskingum-Cunge channel routing on the
NHDPlus v2 network, forced by AORC v1.1, with no data assimilation. The run
covers 1979-02 to 2023-01, hourly. Each sample is the CONUS-wide snapshot of the
`streamflow` variable from one hourly `CHRTOUT_DOMAIN1` NetCDF4 file. It holds
the **stored packed int32** values (units of 0.01 m3/s) of the 2,709,580
non-fill reaches, in stored `feature_id` order.

- Source: `s3://noaa-nwm-retrospective-3-0-pds/CONUS/netcdf/CHRTOUT/` (anonymous
  HTTPS, NOAA Open Data Dissemination program, not requester-pays)
- License: AWS Open Data registry entry `nwm-archive.yaml` (NOAA-managed):
  "License: Open Data. There are no restrictions on the use of this data."
  US government open data. download.sh refetches the yaml and checks the
  sentence.
- Output: 40 samples x 2,709,580 int32 = 108,383,200 values, 433,532,800 bytes
- Download: 40 files, 1,874,689,147 bytes (about 4.3:1 download-to-kept, since each
  file also carries five other packed variables plus coordinates)

## Scope and selection

40 valid hours chosen by a fixed rule (`selected_times` in
`scripts/nwm_chrtout.py`): for i = 0..39, month index 10 + 13*i from 1979-02,
day 1 + (11*i mod 28), hour 7*i mod 24. This gives 1979-12-01T00 ... 2022-03-10T09,
roughly one per 13 months. Every calendar month appears 3-4 times, so seasonal
low and high flow are both sampled, and every hour of day appears. `discover.sh`
resolved each key with S3 ListObjectsV2 into `scripts/inventory.tsv` (key,
size, ETag, LastModified), whose SHA-256 is pinned.

Only CONUS `CHRTOUT_DOMAIN1` and only `streamflow` are used. Not used: velocity,
q_lateral, qSfcLatRunoff, qBucket, qBtmVertRunoff, coordinates, the AK/HI/PR
domains, the other output types and the Zarr store. Each sample is about
10.8 MB, which is enough. 40 samples (434 MB) stay well under the 1 GB cap and
sit above the ~100 MB downstream selection size.

## Decode

Pure standard-library Python. `scripts/h5lite.py` is copied from
`datasets/esacci_sm_combined_daily_soil_moisture_f32` (superblock v2, v2
object headers, dense links and attributes through fractal heaps and v2
B-trees, v1 chunk B-trees, lookup3 checksums).

Structure of each real file, confirmed on 1979, 1995, 2011, 2018 and 2023
files:

- `streamflow`: dataspace (2,776,734,), signed LE int32, deflate level 2 only
  (no shuffle), 3 chunks of 925,578 elements
- attributes: `scale_factor` float32(0.01), `add_offset` 0, `_FillValue` =
  `missing_value` = -999900, `valid_range` [0, 5000000], units `m3 s-1`
- history: `ncap2 -s streamflow=pack_int(streamflow,0.01,0.0)` (NCO 5.1.4)
- `feature_id`: int64, ascending NHDPlus v2 ComIDs (101 ... 1,180,001,804). It is
  byte-identical in every file and pinned by SHA-256.

The values are kept as stored ints. They are not unpacked to float.

## Missing-value policy

The -999900 fill is present at the **same 67,154 reach positions in every
file** (2.42%; mask SHA-256 pinned). These are reaches without routed output.
They are removed, so every sample keeps the same 2,709,580 reaches in the same
order. Fill at an unpinned position, a pinned position without fill, a
negative kept value, a kept value above 200,000,000 (2e6 m3/s), or more than
0.1% of kept values above the nominal `valid_range` max 5,000,000 is fatal.

The `valid_range` attribute is nominal. The model writes routed flows above
it, and those values are kept, not clipped or dropped. Among the 40 pinned
files only 2011-05-12T11 exceeds it: 182 reaches at contiguous stored
positions (from index 1,500,050), with flow rising downstream to 8,464,417
(84,644 m3/s). That is the routed lower Mississippi during the May 2011 flood.
Every index row records `values_above_valid_range`. Build (integer comparison on a
typed array) and verify (32-bit word pattern 0xFFF0BE24) classify fill
independently.

## Value profile (probe files)

| valid time | zero fraction | median | p99 | max | > 65,535 | distinct |
|---|---|---|---|---|---|---|
| 2018-01-01T00 | 0.481 | 1 | 8,242 | 1,552,541 | 5,085 | 25,794 |
| 2011-04-20T18 | 0.386 | 1 | 17,420 | 2,183,597 | 9,052 | 38,002 |
| 1995-07-15T06 | 0.443 | 1 | 13,186 | 2,310,039 | 9,469 | 34,554 |

The material is heavy-tailed. About 40-48% of reaches are exactly 0 (below
0.005 m3/s at the 0.01 packing), most of the rest is below 1,000, and a few
thousand large-river reaches use the third byte. The fourth byte is never
used: the realized maximum 8,464,417 (May 2011) is below 2^24. Reach order is ascending ComID, so
neighbouring values often belong to the same regional network.

## Integrity

- download: size plus full S3 multipart ETag (MD5 of the 8 MiB part MD5s;
  the part size was confirmed on a 2-part object in the bucket), HDF5
  signature, then a full semantic decode of every file
- build/verify: lookup3 checksums of all metadata blocks touched, global
  attributes (retrospective / channel_rt / valid time / packing history),
  `time` equal to the valid time, pinned `feature_id` and fill mask, and exact
  inflated chunk lengths
- verify re-decodes through the creation-order link index with streaming
  inflate, then byte-compares samples, index rows, stats and manifest totals
- `scripts/selftest_nwm_chrtout.py` builds synthetic NetCDF4-like HDF5 files
  (multi-chunk with an edge chunk, decoy variables, both link indexes) and
  checks both routes plus about 40 rejection cases. It runs before build and
  verify.

## Files

- `discover.sh`: author-time inventory resolution (ListObjectsV2 per key)
- `download.sh`, `build.sh`, `verify.sh`: script contract; logs go to
  `$DATA_DIR/logs/noaa_nwm_v3_retro_chrtout_streamflow_i32/`
- `scripts/nwm_chrtout.py`: inventory, plan, check-downloads, build and verify
- `scripts/h5lite.py`, `scripts/selftest_nwm_chrtout.py`, `scripts/inventory.tsv`

Citation: NOAA Office of Water Prediction, NWM v3.0 Retrospective; Cosgrove et
al. (2024), JAWRA, https://doi.org/10.1111/1752-1688.13184.

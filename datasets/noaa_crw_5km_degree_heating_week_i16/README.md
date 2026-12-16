# NOAA Coral Reef Watch v3.1 daily global 5 km Degree Heating Week (int16)

Coral-bleaching heat stress from the NOAA Coral Reef Watch (CRW) Daily Global
5 km Satellite Coral Bleaching Heat Stress Monitoring Product Suite v3.1
(netCDF v1.0, `v3.1_op` archive at NOAA NESDIS STAR). Degree Heating Weeks
(DHW) is the trailing 12-week accumulation of CoralTemp SST HotSpots at least
1 degC above each pixel's maximum monthly mean climatology. It is stored as
int16 in 0.01 degC-weeks (`scale_factor` 0.01, `_FillValue` -32768).

## Scope

- 18 daily global files: **1 April and 1 October of every year 2016-2024**.
  These are the late austral and late boreal heat-stress seasons. The 2016-17
  and 2023-24 global bleaching events are included.
- The dates are six months apart, so the 12-week DHW windows of any two samples
  are disjoint. No sample is a near-duplicate of the day before.
- One series, `crw_dhw_5km_daily_i16`. Each sample is the **full stored
  3600 x 7200 grid** of one file: 25,920,000 int16 values, 51,840,000 bytes.
  The total is 933,120,000 bytes.
- The sample count is bounded by the 1 GB cap: one full grid is 51.84 MB, so
  at most 19 fit. Compaction to ocean pixels was considered and rejected (see
  below).
- Download: 94.3 MB (18 files of 3.9-7.0 MB) plus 18 `.md5` sidecars.

## Why the full grid, not the ocean pixels

The `_FillValue` cells (land, sea ice, missing) are **not static**. The
pixel-class `mask` variable shipped in each file shows that the ice and missing
classes change from day to day, and so do the land counts
(8.67-8.73 M). The probes found 13.24-13.66 M water cells per file. No
fixed compaction mask exists, so the grid is emitted as stored, with
-32768 kept in place (about 48-49% of each sample). The 2D raster geometry
(row stride 7200) stays intact. The fill value is the most common value in
every sample (well under 80%), followed by exact zero (open ocean without heat
stress).

## Conversion

1. `download.sh` fetches the `.md5` sidecars and checks each one against the
   pinned table `scripts/files.tsv`, whose SHA-256 is pinned in
   `scripts/crw_dhw.py`. It then fetches the `.nc` files resumably and checks
   each against its pinned size and MD5. Every file is then decoded, and its
   attributes and value policy are checked.
2. `build.sh` runs the synthetic HDF5 self-test, then decodes
   `degree_heating_week` with `scripts/h5lite.py` and `scripts/itslive_h5.py`.
   Both are copied unchanged from the accepted recipe
   `itslive_landsat8_greenland_velocity_pair_vxvy_i16`, and the variable has the
   same HDF5 layout: superblock v0, v1 object headers, a symbol-table root group,
   a v1 B-tree chunk index, and shuffle(2)+deflate chunks of 1x900x1800.
   The grid is written unchanged as raw little-endian int16: row 0 is
   89.975 N, column 0 is 179.975 W.
   - `scale_factor` is **not** applied.
   - Values above `valid_max` 10000 occur on every 1 October date and on no
     1 April date (11,547 cells in total, up to 20,620 on 2017-10-01). They
     are kept unclipped.
3. `verify.sh` re-decodes the files independently:
   - it assembles the chunks itself and uses an interleave unshuffle;
   - it byte-compares every sample;
   - it requires the -32768 cells to match exactly the cells where the file's own
     `mask` variable is non-zero, and the `time` value to be noon of the date;
   - it re-checks the policy, the index rows, the statistics and the manifest
     totals.

Fatal policy, in build and verify:

- fill fraction between 0.40 and 0.60;
- no negative non-fill values;
- water zero fraction at most 0.90, which rejects near-empty days;
- no single value at 80% or more of a sample;
- at least 500 distinct values and at least 100,000 nonzero water cells;
- no duplicate samples.

## Excluded on purpose

- The sibling CRW products (HotSpot, SST anomaly, Bleaching Alert Area, SST)
  and the auxiliary `lat`/`lon`/`time`/`crs`/`mask` variables. `mask` is only
  used as a check in `verify`.
- Boreal-winter and low-stress dates, which are mostly exact zero. On
  2021-01-01 the whole file is only 1.9 MB.

## License

- The global attribute `license` in every file reads: "The data produced by
  Coral Reef Watch are available for use without restriction, but Coral Reef
  Watch relies on the ethics and integrity of the user to ensure that the source
  of the data and products is appropriately cited and credited. When using these
  data and products, credit and courtesy should be given to NOAA Coral Reef
  Watch."
- The CRW citation page
  (https://coralreefwatch.noaa.gov/satellite/docs/recommendations_crw_citation.php)
  says: "All content on this website is considered to be in the public domain
  and may be distributed freely."
- Please credit NOAA Coral Reef Watch, and cite Skirving et al. 2020, Remote
  Sensing 12, 3856.

## Files

- `discover.sh`: reproduces `scripts/files.tsv` from HEAD requests and the
  `.md5` sidecars.
- `scripts/crw_dhw.py`: the plan, check-sidecars, check-downloads, build and
  verify steps.
- `scripts/selftest_h5.py`: a synthetic HDF5 self-test, adapted from the
  ITS_LIVE recipe. It also checks the verify-route reader.

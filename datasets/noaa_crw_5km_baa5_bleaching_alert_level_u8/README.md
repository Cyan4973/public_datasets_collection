# NOAA Coral Reef Watch v3.1 daily global 5 km Bleaching Alert Area, eight categories (uint8)

Coral-bleaching heat-stress **alert levels** from the NOAA Coral Reef Watch
(CRW) Daily Global 5 km Satellite Coral Bleaching Heat Stress Monitoring
Product Suite v3.1 (netCDF v1.0, `v3.1_op` archive at NOAA NESDIS STAR,
`daily/baa5/`). Bleaching Alert Area (BAA) is CRW's operational,
machine-facing heat-stress classification. Reef managers and downstream
systems consume it as published. Each 5 km ocean pixel carries one ordered
uint8 code:

| code | level | CRW definition |
|---|---|---|
| 0 | No Stress | HotSpot <= 0 |
| 1 | Bleaching Watch | 0 < HotSpot < 1 |
| 2 | Bleaching Warning | HotSpot >= 1 and 0 < DHW < 4 |
| 3 | Bleaching Alert Level 1 | HotSpot >= 1 and 4 <= DHW < 8 |
| 4 | Bleaching Alert Level 2 | HotSpot >= 1 and 8 <= DHW < 12 |
| 5 | Bleaching Alert Level 3 | HotSpot >= 1 and 12 <= DHW < 16 |
| 6 | Bleaching Alert Level 4 | HotSpot >= 1 and 16 <= DHW < 20 |
| 7 | Bleaching Alert Level 5 | HotSpot >= 1 and DHW >= 20 |
| 251 | `_FillValue` | land, sea ice, missing |

(Thresholds are from the CRW product page; DHW is in degC-weeks.)

## Scope

- 36 daily global files on a **fixed calendar grid: every 20th day from
  2024-01-01 to 2025-12-01**. The dates were fixed before any content was
  looked at. They span the 4th global coral bleaching event and both
  hemispheres' heat seasons.
- The grid starts in 2024 because CRW publishes official `.md5` sidecars only
  from 2023-12-04 onward (none for 2022, 28 for 2023). Every pinned file is
  checked against its sidecar.
- One series, `crw_baa5_5km_daily_u8`. Each sample is the **full stored
  3600 x 7200 grid** of one file: 25,920,000 uint8 values, the same number of
  bytes. The total is 933,120,000 bytes.
- Download: 27.5 MB (36 files of 0.59-0.98 MB) plus 36 `.md5` sidecars.
- Only the eight-category `baa5/` daily product is used. The five-category
  `baa/` product and the 7-day and 365-day maximum composites are never read.

## Relation to the DHW recipe, and novelty

`noaa_crw_5km_degree_heating_week_i16` collects CRW Degree Heating Week. That
recipe is 16-bit, reads a different file (`daily/dhw/`) and holds a continuous
0.01 degC-week quantity. BAA is **not** a local remap of that data: it is a
separate, pinned NOAA product file, and its codes are written as distributed.
It is still *derived*: CRW computes BAA from the same CoralTemp HotSpot and
DHW fields, so the two families share their information source. Its novelty
is a new quantity (an ordered, 8-level operational classification) at 8 bits,
not a new instrument or modality.

The early Strict v2 probe ran `zlsim.py gate` on 3 decoded grids:
2024-03-01, 2024-07-15 and 2024-11-01. Verdict `OK`, not redundant. The
nearest family was `dwd_cdc_grids_germany_daily_frost_depth_cm_u8`
(fdist 0.31). The IMS snow/ice, radar hydrometeor-class, Haines-index and
MODIS snow-cover families were all further away, and none met the clone
criteria.

## Fill and level distribution (probe files)

| date | fill (251) | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
|---|---|---|---|---|---|---|---|---|---|
| 2024-03-01 | 49.3% | 6.63M | 3.94M | 0.98M | 0.73M | 0.48M | 0.25M | 0.09M | 0.05M |
| 2024-07-15 | 49.9% | 9.82M | 2.35M | 0.50M | 0.22M | 0.07M | 0.03M | 0.01M | 0.004M |
| 2024-11-01 | 49.3% | 10.84M | 1.86M | 0.06M | 0.04M | 0.06M | 0.06M | 0.09M | 0.13M |

Realized collection (36 samples, 933,120,000 cells, from the full build):
fill 251 = 459,422,993 cells (49.24%; per sample 47.84-50.42%). Water cells
by level: 0 = 339.80M (71.73%), 1 = 90.06M (19.01%), 2 = 16.30M (3.44%),
3 = 10.43M (2.20%), 4 = 6.72M (1.42%), 5 = 4.29M (0.91%), 6 = 2.56M (0.54%),
7 = 3.53M (0.74%). Level 7 is present in all 36 samples. The per-sample
water "No Stress" fraction ranges from 0.50 to 0.90.

The fill value is the most common code in every grid, at about 49%, under the
80% warning. `ingest_stats.json` and the index record the per-sample and
collection-wide level histograms.

## Why the full grid, not the ocean pixels

As in the DHW recipe, the `_FillValue` cells are **not static**. The
pixel-class `mask` variable in each file shows that the ice and missing
classes change from day to day, and so does the land count (8.67-8.70 M on
the probe files). No fixed compaction mask exists, so the grid is emitted as
stored, with 251 kept in place and the raster geometry (row stride 7200)
intact.

## Conversion

1. `download.sh` fetches the `.md5` sidecars and checks each one against the
   pinned table `scripts/files.tsv`. The table's SHA-256 and its 20-day date
   grid are both asserted in `scripts/crw_baa5.py`. The script then fetches
   the `.nc` files resumably (`curl -C -`, stall-based speed limit, no
   `--max-time`) and checks each against its pinned size and MD5. Finally
   every file is decoded and checked:
   - the attributes: the "(Eight Categories)" title, `valid_min` 0,
     `valid_max` 7, `_FillValue` 251, the level legend and the license text;
   - the value set {0..7, 251};
   - fill cells equal to `mask` != 0;
   - the value policy.
2. `build.sh` runs the synthetic HDF5 self-test, then decodes
   `bleaching_alert_area`. The HDF5 container code (`scripts/h5lite.py`,
   `scripts/itslive_h5.py`) is copied unchanged from the DHW recipe. The
   uint8 reader `read_u8_grid` checks:
   - the datatype is unsigned 1-byte;
   - the shape is (1,3600,7200);
   - the pipeline is shuffle(element size 1)+deflate;
   - the HDF5 fill value is 251;
   - all 4 chunks of 1x1800x3600 are present.

   It inflates each chunk, applies the (identity) unshuffle in pipeline order
   and places the chunk rows by offset. The grid is written unchanged: row 0
   is 89.975 N, column 0 is 179.975 W.
3. `verify.sh` re-decodes the files independently:
   - it assembles the chunks itself and uses an interleave unshuffle;
   - it byte-compares every sample;
   - it re-checks the value set with a separate routine;
   - it requires the 251 cells to match the `mask` != 0 cells exactly, and
     the `time` value to be noon of the date;
   - it re-checks the policy, the index rows, the statistics and the manifest
     totals.

Fatal policy, in build and verify:

- any code outside {0..7, 251};
- a fill fraction outside 0.40-0.60;
- one code at 80% or more of a sample;
- a water "No Stress" fraction above 0.95;
- fewer than 4 distinct levels, or fewer than 100,000 water cells at
  level >= 1, in a sample;
- any level absent from the whole collection;
- duplicate samples.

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
- `scripts/crw_baa5.py`: the plan, check-sidecars, check-downloads, build and
  verify steps.
- `scripts/selftest_h5.py`: a synthetic uint8 HDF5 self-test covering:
  - exact 2x2 tiling and ragged edge chunks;
  - both decode routes;
  - the mask cross-check;
  - rejection of int8 and uint16 data, a wrong shuffle size, no shuffle,
    truncated chunks, a filter mask, a missing chunk and a wrong fill value.
- `scripts/h5lite.py`, `scripts/itslive_h5.py`: copied unchanged from
  `noaa_crw_5km_degree_heating_week_i16`.

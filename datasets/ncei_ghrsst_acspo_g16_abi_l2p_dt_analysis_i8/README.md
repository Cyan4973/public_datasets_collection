# GHRSST NOAA/STAR ACSPO v2.70 GOES-16 ABI L2P: native int8 `dt_analysis` full-disk grids (2024, 21 UTC)

## What is collected

`dt_analysis` is the per-pixel deviation of the ACSPO sub-skin SST retrieval
from the SST reference analysis (CMC 0.1° L4, variable attribute
`source = CMC0.1deg-CMC-L4-GLOB-v2.0`; comment: "dt_analysis = SST -
reference SST"). It comes from the GHRSST GDS2 L2P product of NOAA/NESDIS/STAR
for GOES-16 ABI (GOES-East, sub-satellite longitude -75.2°), archived at NOAA
NCEI. The source stores it as signed 8-bit counts: `scale_factor` 0.1 K,
`add_offset` 0, `valid_min/max` -127/127, `_FillValue` -128. It is laid out
on the ABI 2 km fixed grid (`nj` = `ni` = 5424, full disk).

One sample = the complete `dt_analysis` variable of one hourly L2P granule:
5424 × 5424 = 29,419,776 int8 values, stored row-major (nj, ni), written
unchanged (native int8, little-endian is moot at 1 byte). The fill value
-128 stays in place. It marks space outside the Earth disk, land, cloud, ice
and every other pixel without an SST retrieval.

- Series: `dt_analysis_i8` (primary, native_numeric, int8)
- Natural record: one hourly ACSPO L2P full-disk granule (`time` = 1)
- Scope: 23 granules at 21:00 UTC in 2024, one near the 1st and one near the
  15th of every month (see `sources.tsv`)
- Size: 23 × 29,419,776 = 676,654,848 bytes primary. Download is
  1,006,497,365 bytes (23 whole NetCDF4 files, 37.6–53.5 MB each), plus a
  1.5 MB metadata record.

## Selection rule (`discover.sh`, pinned in `sources.tsv`)

1. Candidate dates: the 1st and the 15th of every month of 2024.
2. For each, take the first day in `[date, date+6]` whose NCEI day-of-year
   directory exists and lists the 21:00 UTC granule. Upstream lacks whole
   days and single hours: 2024-01-01 has no 21 UTC file, so 01-02 is used,
   2024-09-01..03 are absent, so 09-04 is used, and 2024-11-15 has no
   21 UTC file, so 11-16 is used. If no unused day exists
   in the window, the date is dropped: 2024-12-01 is dropped because DOY
   329–349 are missing.
3. One fixed hour, never mixed. 21 UTC is mid-afternoon at the
   sub-satellite point. Of the hours probed on 2024-01-15 (00, 03, 06, 09,
   12, 15, 18, 21 UTC), 18–21 UTC had the lowest whole-disk fill (0.794 at
   21 UTC versus 0.843 at 09 UTC). Spot checks on other days (DOY 106, 197,
   289 at 00, 18, 21 UTC) confirmed that 18/21 UTC is lowest or tied.
4. `sources.tsv` pins file name, Content-Length, Apache ETag, Last-Modified
   and the fill fraction measured by a remote range-decode probe
   (`scripts/probe_ranges.py`, about 3 MB of range reads per granule). The
   `sha256` column holds the digests observed by the first verified download
   (2026-12-16, from `sha256.observed.tsv`); later runs must reproduce them. NCEI
   publishes no checksum sidecars for this collection, and the Apache ETag
   is inode/size/mtime, not a content hash.

## Fill dominance (disclosed, intrinsic)

ACSPO reports SST only for clear-sky ocean pixels. On a full disk that is
about 13–21% of the frame. Off-disk space alone is about 21.5%; the rest of
the fill is land, cloud and sea ice. The probe measured whole-sample fill
fractions of 0.794–0.873 at 21 UTC (mean about 0.84; per-granule values in
`sources.tsv` and, after the build, in `samples.jsonl` as `fill_fraction` and
`fill_count`). It is above 80% for most granules, so the Strict v2
`mode_share` fill check may flag it; the local `tools/autocollect/gate.py`
run of 2026-12-16 passed with no warnings. The decision, following the screener,
is to keep the native grid unchanged: no cropping, tiling, or dropping of
fill pixels. Removing fill would invent a new representation with no
position information. Each sample still carries about 3.7–6.1 million
valid retrievals (about 100 million valid values in total). Valid values
span roughly -25..+82 counts (-2.5..+8.2 K); the mode is ±1 count. Their
spatial structure follows the geophysics: diurnal warming, fronts, and
residual cloud leakage.

## Decode path

Pure standard-library Python (no numpy, no netCDF library):

- `scripts/h5lite.py`: HDF5 reader, copied unchanged from
  `datasets/noaa_cdr_seaice_conc_nh_daily_u8`. It covers superblock v0,
  v2 object headers, dense links and attributes in fractal heaps with v2
  B-tree indexes, and v1 B-tree chunk indexes, and it checks the lookup3
  checksum of every metadata block.
- `scripts/acspo_dt.py`:
  - Requires the global attributes `id = ABI_G16-STAR-L2P-v2.7`,
    `platform = GOES-16`, `sensor = ABI`, `product_version = 2.70`,
    `processing_level = L2P`, `gds_version_id = 02.0`,
    `institution = NOAA/NESDIS/STAR`, `title = ABI L2P SST`,
    `naming_authority = org.ghrsst`, and the GHRSST `license` string. It
    also requires `SSP_longitude` ≈ -75.2 (GOES-East slot),
    `start_time`/`time_coverage_start` inside the file-name hour, and the
    int32 `time` variable (seconds since 1981, shuffle(4)+deflate) inside
    that hour.
  - `dt_analysis` must be shape (1, 5424, 5424), little-endian signed int8,
    chunked (1, 2712, 2712) with exactly the filter pipeline shuffle
    (element size 1, a byte-identity) followed by deflate. It must carry
    `scale_factor` float32(0.1), `add_offset` 0, `_FillValue` -128,
    `valid_min/max` -127/127, `units` kelvin, the expected `long_name`,
    `source` and `comment`, and exactly four chunks at the four quadrant
    offsets.
  - Each chunk's filter mask is honoured: a filter flagged as skipped is not
    reversed. Each chunk must inflate to exactly 2712 × 2712 bytes, and the
    chunks are pasted into the 5424 × 5424 grid.
- build: resolves `dt_analysis` through the link-name B-tree and pastes
  chunk rows into a preallocated grid. verify: resolves it through the
  creation-order B-tree, rebuilds each output row by concatenating
  chunk-row slices (a different stitching path), and byte-compares every
  sample.
- `scripts/selftest_acspo.py` runs before download, build and verify. It
  builds synthetic HDF5 files mirroring the layout (both superblocks, dense
  links/attributes, 2×2 int8 chunks, a masked-deflate chunk, a
  shuffle(4)+deflate int32 time variable). It requires exact decodes through
  both link indexes and both stitch paths, and checks 59 rejection cases:
  wrong platform, id, product version, hour, slot, time, scale, offset, fill,
  units, datatype, filter pipelines, truncated, missing, duplicate or
  oversized chunks, bad masks, missing links, and corrupted checksummed
  blocks. It also exercises the profile checks on a full-size synthetic disk.

## Missing-value policy (identical in build and verify)

- `-128` (`_FillValue`) is kept verbatim. Its count and fraction go in the
  index.
- All other values are valid retrievals in -127..127 by construction of
  int8.
- A sample is rejected (fatal) in these cases:
  - all fill;
  - fill fraction above 0.97, or valid fraction below 0.03;
  - fewer than 20 distinct valid values;
  - valid range narrower than -3..3;
  - any of the four frame corners (always off-disk space) not fill;
  - any disk quadrant with fewer than 10,000 valid pixels;
  - any structural or attribute deviation listed above.
- Verify also rejects duplicate samples (identical SHA-256), and mismatches
  between index statistics (`min`, `max`, `fill_count`, `valid_*`,
  `distinct_values`, `fill_fraction`) and a recount from the stored bytes.
  `min`/`max` are computed from the stored int8 values, so `min` = -128
  wherever fill is present. `valid_min`/`valid_max` exclude fill.

## Rights

U.S. Government work produced by NOAA/NESDIS/STAR (`institution` global
attribute; creator Alex Ignatov, NOAA). Each granule carries the global
attribute `license = "GHRSST protocol describes data use as free and open"`.
The NCEI ISO 19115-2 record `gov.noaa.nodc:GHRSST-ABI_G16-STAR-L2P` states
`accessLevel: public`. Its use constraints contain only the citation request
("Cite as: Ignatov, Alexander; Pennybacker, Matthew; Gladkova, Irina;
Petrenko, Boris; Jonasson, Olafur; Kihai, Yury (2019). GHRSST NOAA/STAR
GOES-16 ABI L2P America Region SST v2.70 dataset (GDS version 2) ...
https://doi.org/10.25921/ayf6-c438") plus the standard NOAA/NCEI
distribution and use liability disclaimers. `download.sh` fetches that record
on every run and fails if the citation or `accessLevel: public` disappear, or
if restrictive wording appears. Keep the citation, and do not imply NOAA
endorsement.

## Novelty

There is no GHRSST, ACSPO or L2P SST material in `datasets/`, the registry,
the ledger, or downstream: `novelty.py --terms ACSPO dt_analysis GHRSST`
matches only this candidate's own ledger row. The only local SST family is
`noaa_cdr_oisst_v21_sst_i16`: an L4 absolute SST on a 0.25° grid at 16 bits,
which is a different quantity, processing level and width. The local GOES
ABI families are `mpc_goes18_abi_cmi_c13_fulldisk_u16` (u16 brightness
temperatures) and `noaa_goes_abi_flood_dcom_water_detection_u8` (flood-water
fraction codes); neither is an SST deviation. This is a new quantity at
8 bits (signed geophysical retrieval anomaly), not a new modality. The
Strict v2 gate on the built bytes decides redundancy.

## Excluded on purpose

`sses_bias`, `sses_standard_deviation`, `wind_speed`, `quality_level`,
`sea_ice_fraction`, `satellite_zenith_angle`, `l2p_flags` (other int8
variables in the same files: same source file, not a new family), the int16
SST and brightness temperatures, other hours, GOES-17/18 and VIIRS ACSPO
products.

## Files

- `discover.sh`: regenerates `sources.tsv` (metadata requests only)
- `sources.tsv`: the pinned granules
- `download.sh`: curl, resumable `.part` files with stall-based limits; size
  and ETag pin, full content check
- `build.sh`, `verify.sh`: local only
- `scripts/acspo_dt.py`, `scripts/h5lite.py`, `scripts/selftest_acspo.py`,
  `scripts/probe_ranges.py` (discovery only)

Outputs:

- `$DATA_DIR/samples/<id>/dt_analysis_i8/dt_analysis_<YYYYMMDD>T2100Z.bin`
- `$DATA_DIR/index/<id>/samples.jsonl`
- `$DATA_DIR/filtered/<id>/build_summary.json`
- logs under `$DATA_DIR/logs/<id>/`

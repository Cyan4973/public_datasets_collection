# NOAA CPC Unified Gauge-Based Daily Precipitation over CONUS, V1.0 (1997-2006), float32

One primary series, `cpc_conus_unified_v1_daily_precip_f32`: 3,652 samples,
one per analysis day from 1997-01-01 to 2006-12-31. Each sample is the
120 x 300 float32 `precip` grid (mm) of the CPC Unified Gauge-Based Analysis
of Daily Precipitation over CONUS, V1.0 retrospective product, as distributed
by NOAA PSL. That comes to 36,000 values (144,000 bytes) per sample and
525,888,000 bytes in total.

## Source

- Dataset page: https://psl.noaa.gov/data/gridded/data.unified.daily.conus.html
- Files: `https://downloads.psl.noaa.gov/Datasets/cpc_us_precip/precip.V1.0.{1997..2006}.nc`
  (about 107 MB). The directory also holds V1.0 files back to 1948, `lsmask.nc`
  and `RT/`. `RT/` is the real-time version: a different product title, and it
  overlaps 1948 onward. The recipe uses only the ten V1.0 files 1997-2006. It
  never uses `RT/` or the 0.5-degree global CPC product.
- Pins: size, ETag and Last-Modified for each file, from HEAD requests on
  2026-12-15 (PSL re-stamped the files on 2026-10-13). They live in
  `scripts/cpc_precip.py` `PINS`. PSL publishes no checksums. The first
  complete download (2026-12-15) wrote the observed sha256 values to
  `downloads/<id>/sha256.observed.tsv`, and they are now pinned in `PINS`
  as well. Any change of size, ETag, Last-Modified or sha256 is fatal.

## Licence

This is a US Government work. The PSL disclaimer (https://psl.noaa.gov/disclaimer/)
says: "The information on government servers are in the public domain, unless
specifically annotated otherwise, and may be used freely by the public so long
as you do not 1) claim it is your own ..., 2) use it in a manner that implies an
endorsement or affiliation with NOAA, or 3) modify it in content and then
present it as official government material." `download.sh` fetches the page
and fails if this sentence is missing. The dataset page asks users to
acknowledge PSL: "data provided by the NOAA PSL, Boulder, Colorado, USA, from
their website at https://psl.noaa.gov". The accepted recipe
`noaa_psl_hmt_parsivel_raw_dsd_velocity_counts_u8` uses the same licence
basis.

## File layout (probed with range requests on the 1997, 2000 and 2006 files)

- NetCDF4/HDF5, superblock v2, `_NCProperties = version=2,netcdf=4.6.3,hdf5=1.10.5`.
  history: "originally created V1.0 starting 04/2010 by CAS from data obtained
  from NCEP/CPC / converted to unpacked chunked netCDF4 Aug 2014".
- Root links: `lat` (float32[120], 20.125..49.875, contiguous), `lon` (float32[300],
  230.125..304.875, contiguous), `time` (float64, one 8-byte chunk per day,
  hours since 1800-01-01) and `precip`.
- `precip`: float32 LE, shape (365|366, 120, 300). Each day is one
  (1,120,300) chunk with shuffle(4)+deflate(2), and each chunk inflates to
  exactly 144,000 bytes. There is no scale_factor or add_offset. Attributes:
  `missing_value` is a float32 attribute with raw bytes `00 00 f0 fc`
  (0xFCF00000, -9.96921e36), `valid_range` [0, 700], `units` mm. There is no
  `_FillValue` attribute.
- Probe days of 2000 (Jan 1-3, Dec 30-31): 22,374 fill cells (62.15%, the
  same static domain mask), 11-27% exact zeros, 3,954-9,494 distinct non-fill
  values per day, positive minimum about 0.001 mm, maxima 29-121 mm.

## Conversion

For each yearly file, `scripts/cpc_precip.py`:

1. checks structure, attributes, axes and the time axis. The time axis must
   hold consecutive days from Jan 1, so leap years 2000 and 2004 have 366
   days;
2. inflates each day's chunk and undoes the 4-byte shuffle;
3. writes the 36,000 float32 values unchanged, little-endian, in stored
   row-major order. Rows run south to north and columns west to east. Output:
   `samples/<id>/cpc_conus_unified_v1_daily_precip_f32/<YYYY>/cpc_conus_precip_<YYYYMMDD>.bin`.

Missing values: the fill cells (0xFCF00000) are **kept** as the source's
explicit sentinel. They make up about 62% of each grid, which is below the 80%
single-value limit, so samples stay full rectangular grids. They are not
compacted the way `esacci_sm` compacts its 82-93% fill. Each index row
records the fill and zero shares, the distinct non-fill count, a hash of the
fill mask, and min/max excluding fill, computed from the stored float32
values. `filtered/<id>/ingest_stats.json` gives the min/median/max per-day
fill and zero shares and the number of distinct fill masks.

Fatal checks in both build and verify:

- NaN or ±inf;
- a negative non-fill value, including -0.0;
- a non-fill value above 700;
- fewer than 1,000 non-fill cells, or fewer than 1,000 distinct non-fill
  values, in a day;
- one value, fill included, covering 80% or more of a day's grid;
- a missing day chunk, or any change of structure or attributes.

## Verification

`verify.sh` re-decodes every file by an independent route:

- the creation-order link index instead of the name index;
- zip-interleave unshuffle instead of slice assignment;
- 32-bit-pattern classification of fill, NaN/inf and sign instead of float
  comparison.

It then recomputes every index row, byte-compares every sample, checks for
stale files and duplicates, and checks that the ingest stats and the manifest
`sample_count`/`total_size_bytes` match. Before build and verify run,
`scripts/selftest_cpc_precip.py` builds synthetic NetCDF4-like HDF5 files
(superblock v0 and v2, a two-level chunk B-tree, a leap-day time axis) and
checks that decoding is exact and that bad variants are rejected.

## Realized output (build of 2026-12-15)

- 3,652 samples (365 x 8 + 366 x 2), 131,472,000 values, 525,888,000 bytes;
  aggregate sha256 `0ca06ad2c2b5d42f48c2d76992073536f72e39caae1134bae94e940da52ce412`.
- Fill share per day: min 0.6215, median 0.6215, max 0.622056. There are two
  distinct fill masks: 3,651 days have the 22,374-cell mask, and 2004-09-10
  has 22,394 fill cells (20 more). The largest single-value share on any day
  is 0.622, below the 80% limit, so fill is kept.
- Exact-zero share per day: min 0.0458, median 0.2014, max 0.3449.
- Distinct non-fill values per day: min 1,204 (2004-11-07), median 6,355,
  max 11,965. Seven days have fewer than 1,500 (2001-09-30 .. 2001-10-02,
  2004-03-23, 2004-09-10 at 3,161 is the odd-mask day, 2004-11-07,
  2006-11-19); these are dry days over most of CONUS, not decode defects.
- Non-fill range over all days: 0.0 to 414.719 mm (stored float32).

## Novelty and caveats

- `novelty.py` on the host and the terms `cpc unified`, `gauge-based` and
  `cpc_us_precip` finds only the same host (the PSL Parsivel u8 recipe). There
  is no registry, recipe or downstream match. Existing precipitation material
  in the corpus is different: CMIP6 CESM2 daily `pr` is dense model output
  with no exact zeros or fill, RADOLAN is int16 radar data, and NASA POWER and
  Open-Meteo are point series. No other recipe holds a gridded gauge analysis.
- This is an interpolated analysis product, not raw gauge reports.
- About 62% of every sample is the same sentinel at the same positions (a
  domain mask that is static except for 20 extra cells on 2004-09-10). It is
  kept on purpose, as described above.
- Scope is 10 of the 59 available V1.0 years. That keeps the primary output
  at about 0.53 GB.

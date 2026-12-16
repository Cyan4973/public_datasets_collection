# NOAA CPC Unified CONUS daily precipitation float32 development

## Outcome

Accepted `noaa_psl_cpc_conus_unified_daily_precip_f32`. It holds the daily 0.25-degree CONUS precipitation analysis grids of the NOAA CPC Unified Gauge-Based Analysis of Daily Precipitation over CONUS, V1.0 retrospective, as distributed by NOAA PSL, for 1997-01-01 to 2006-12-31.

This is the corpus's first observation-based, gauge-interpolated precipitation grid. The existing precipitation material is different:

- CMIP6 CESM2 daily `pr` is dense model output with no exact zeros and no fill.
- DWD RADOLAN is int16 radar data.
- NASA POWER, Open-Meteo and ISD are point series, both locally and downstream.

Novelty kind: `new_source`. Strict v2 measured this family STRONG: production gap -12.11%, nearest family fdist 1.135 (`hf_uavsead_px4_actuator_controls_f32:px4_actuator_thrust_f32`), no redundant series, no sibling clones, no fill or interleave warnings.

## Source and rights

- Source: `https://downloads.psl.noaa.gov/Datasets/cpc_us_precip/precip.V1.0.{1997..2006}.nc`. These are ten NetCDF4/HDF5 yearly files (superblock v2, netcdf 4.6.3 / hdf5 1.10.5) totalling 107,031,858 bytes.
- Pins: per-file Content-Length, ETag and Last-Modified (PSL re-stamped the files on 2026-10-13) plus per-file sha256, observed on the first download and now enforced. For example, 2000 is `ea0e23f106b971e88dac9e767c58dbbbcc48ccf1fe627b3a007ab14995a289a3`.
- Excluded: `RT/` (the real-time version, with a different product title), 1948–1996, `lsmask.nc`, the 0.5-degree global CPC product, and the lat/lon/time variables.
- Licence: US Government work, public domain. The PSL disclaimer, fetched and checked on every download run, states: "The information on government servers are in the public domain, unless specifically annotated otherwise, and may be used freely by the public…". The dataset page asks for acknowledgement and imposes no restriction. The accepted recipe `noaa_psl_hmt_parsivel_raw_dsd_velocity_counts_u8` uses the same basis.

## Shape and conversion

One natural record is one analysis day: the `precip` variable's (1,120,300) float32 chunk. The rows run south to north from 20.125°N and the columns west to east from 230.125°E.

The file stores each day as one shuffle(4)+deflate(2) chunk indexed by a v1 B-tree. A pure-stdlib HDF5 reader decodes it and verifies the lookup3 checksum of every metadata block it reads. Each chunk inflates to exactly 144,000 bytes, the 4-byte shuffle is undone, and the values are written bit-for-bit as little-endian float32.

The source applies no scale_factor or add_offset. The variable's float32 `missing_value`, 0xFCF00000 (-9.96921e36), marks the cells outside the analysis domain (ocean, Canada, Mexico). These cells are kept as the native sentinel: 22,374 cells, or 62.15%, of a static mask. This follows the OISST v2.1 and SNODAS precedent.

Build and verify both treat the following as fatal:

- NaN or inf;
- a negative value, including -0.0;
- a value above 700;
- fewer than 1,000 non-fill cells, or fewer than 1,000 distinct non-fill values;
- one value covering 80% or more of the grid;
- a missing chunk;
- any structure or attribute drift.

## Accepted output

- Primary samples: 3,652 (8 × 365 + 2 × 366)
- Primary values: 131,472,000 (36,000 per sample)
- Primary bytes: 525,888,000
- Fill share per day: min 0.6215, median 0.6215, max 0.622056. There are 2 distinct masks: 3,651 days have 22,374 fill cells and 2004-09-10 has 22,394.
- Exact-zero share per day: min 0.045778, median 0.201389, max 0.344944
- Distinct non-fill values per day: min 1,204 (2004-11-07), median 6,355, max 11,965
- Positive cells per day: min 1,208, median 6,376, max 11,978
- Non-fill range: 0.0 to 414.719 mm. The largest days are 1999-09-16 (Floyd), 1997-07-20 (Danny) and 1998-09-28/29 (Georges).
- Aggregate decoded SHA-256: `0ca06ad2c2b5d42f48c2d76992073536f72e39caae1134bae94e940da52ce412`

The README says "seven days" have fewer than 1,500 distinct values. The index actually shows six: 2001-09-30, 2001-10-01, 2001-10-02, 2004-03-23, 2004-11-07 and 2006-11-19. 2004-09-10, which has 3,161, appears in that parenthetical only as the odd-mask day. This is a cosmetic wording slip, not a defect in scope or data.

## Judge checks

- `gate.py staging/noaa_psl_cpc_conus_unified_daily_precip_f32` passed with no warnings. It reports values=131,472,000, bytes=525,888,000, samples=3,652, median 36,000 and widths [32].
- I ran `verify.sh` myself. It exited 0 and reproduced the aggregate sha256 above.
- I cross-checked the decode without the recipe's HDF5 reader. My own script scanned the raw yearly files for zlib streams that inflate to exactly 144,000 bytes and unshuffled them. For 1997, 2004 and 2006 the streams matched the sample files exactly as sets and in order (365, 366 and 365 days). The sha256 values in the index also match the files on disk.
- I read 8 samples across the decade with `struct`:
  - Each has 13,626 non-fill cells.
  - Positive values run from about 0.001 mm to a p99 of 16–84 mm and a maximum of 48–206 mm.
  - The low byte takes all 256 values, so the full float32 mantissa is in use. The width is honest.
  - The row and column fill profiles confirm the south-to-north and west-to-east orientation.
- Rights: I read the downloaded PSL disclaimer and fetched the dataset page. The only term is a request for acknowledgement. The scripts contain no credentials and no network access beyond curl in `download.sh`.
- Novelty:
  - `novelty.py --url` matched only this staging recipe and a same-host recipe for a different product (Parsivel).
  - The terms `cpc unified`, `gauge-based` and `unified gauge` matched nothing in the registry or downstream.
  - The type, instrument and archive checks each returned 0.
  - A search of the downstream `transformer/source_data/le-u32` and `numeric_datasets/32bit` corpora found only point-series precipitation.

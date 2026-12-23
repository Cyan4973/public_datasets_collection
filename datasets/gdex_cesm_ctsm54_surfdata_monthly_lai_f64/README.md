# gdex_cesm_ctsm54_surfdata_monthly_lai_f64

Per-PFT monthly leaf area index (`MONTHLY_LAI`, m2/m2, native NC_DOUBLE) from the
CTSM 5.4 land surface datasets in NSF NCAR GDEX dataset
[d651077 "CESM Input Data"](https://gdex.ucar.edu/datasets/d651077/) (CC BY 4.0,
DOI 10.5065/S5ZA-4Z26). One sample per model grid: the 12 months x 15 PFT
slabs (lsmpft 1-15) x ncell block, as raw little-endian float64.

## Material

`MONTHLY_LAI` is the prescribed phenology input of CLM/CTSM satellite-phenology
mode. CTSM `mksurfdata_esmf` builds it by area-weighted regridding of the
0.25-degree MODIS-derived per-PFT LAI climatology
(`mksrf_pftlai_clm6_histLUH3_2005_c251012.nc`) onto each target grid, using the
year-2000 LUH3 PFT distribution. All 13 files share the same generator version
(`alpha-ctsm5.4.CMIP7.14.ctsm5.3.079`), raw LAI file and raw vegetation file.
download/build/verify check this for every file.

- lsmpft 0 = bare ground, 1-14 = natural PFTs, 15-16 = generic C3 crop
  (rainfed, irrigated). In the 78-pft files, slabs 17-78 hold specific crop
  types (excluded). Slabs 0-16 of a 16-pft file and of its 78-pft twin were
  probed byte-identical (1.9x2.5, July), so only one file per grid is used.
- download.sh fetches the contiguous slabs 0-16 of each month. build emits
  only **slabs 1-15** (14 natural PFTs + generic C3 rainfed crop) because:
  - slab 0 (bare ground) is identically +0.0 in every grid and month
  - slab 16 (C3 irrigated) is byte-identical to slab 15 in every grid and month

  Both properties are checked (fatal) in build and verify before the slabs are
  dropped, so nothing informative is discarded and no clone or constant
  component is emitted. The self-test injects a violation of each and expects
  a failure.
- LAI is defined for every PFT in every land cell, present or not. The
  remaining zeros are structural: cells without land are zero in every slab,
  and deciduous PFTs add some seasonal zeros (realized zero shares below).
- Nonzero values are float64 area averages up to about 7, with last-bit
  rounding variants. About 2-9% of nonzeros are exactly
  float32-representable (float32-origin raw values carried through).
- `MONTHLY_SAI` (a statistical sibling) and `MONTHLY_HEIGHT_TOP/BOT` (per-PFT
  constants) are deliberately excluded.

## Grids (selection.tsv)

Realized output (build of 2026-12-23):

| # | grid | family | ncell | values | sample MB | zero share |
|---|------|--------|------:|-------:|----------:|-----------:|
| 0 | 10x15 | global lat-lon | 456 | 82,080 | 0.66 | 0.391 |
| 1 | 4x5 | global lat-lon | 3,312 | 596,160 | 4.8 | 0.598 |
| 2 | 1.9x2.5 | global lat-lon | 13,824 | 2,488,320 | 19.9 | 0.677 |
| 3 | 0.9x1.25 | global lat-lon | 55,296 | 9,953,280 | 79.6 | 0.717 |
| 4 | 0.125nldas2 | regional lat-lon (N. America) | 103,936 | 18,708,480 | 149.7 | 0.304 |
| 5 | 5x5_amazon | regional 5x5 point grid | 25 | 4,500 | 0.04 | 0.000 |
| 6 | C96 | cubed sphere | 55,296 | 9,953,280 | 79.6 | 0.668 |
| 7 | mpasa480 | MPAS Voronoi | 2,562 | 461,160 | 3.7 | 0.525 |
| 8 | mpasa120 | MPAS Voronoi | 40,962 | 7,373,160 | 59.0 | 0.672 |
| 9 | ne3np4.pg3 | spectral element pg3 | 486 | 87,480 | 0.70 | 0.333 |
| 10 | ne16np4.pg3 | spectral element pg3 | 13,824 | 2,488,320 | 19.9 | 0.632 |
| 11 | ne30np4.pg3 | spectral element pg3 | 48,600 | 8,748,000 | 70.0 | 0.680 |
| 12 | ne0np4.ARCTIC.ne30x4 | SE regionally refined | 117,398 | 21,131,640 | 169.1 | 0.574 |

Total: 13 samples, 82,075,860 values, 656,606,880 bytes; overall zero share
0.565, max 7.0. All 13 are below the 0.80 zero-share limit (highest 0.717).

The selection follows a simple rule: one `surfdata_<grid>_hist_2000_*_c251022.nc`
file for each distinct grid or topology. Several files were excluded:

- 16/78-pft twins of a grid already taken
- other pg2/pg3/np4 variants at a resolution already taken (ne3np4.pg2,
  ne3np4, ne30np4.pg2, ne30np4)
- the 1x1 single-point sites (204 values each)
- grids whose fetched slab exceeds about 200 MB, which keeps the download near 750 MB:
  360x720cru, mpasa60/30/15/3p75, ne120pg3, ne1024pg2, and the POLARCAP
  ne30x4 and ARCTICGRIS/CONUS/NATL ne30x8 refined meshes

The pins in `selection.tsv` (file size, lsmpft, ncell, spatial dims, MONTHLY_LAI
begin, recsize, mesh name) come from 128 KiB header range probes, parsed with
`scripts/cdf5.py` on 2026-12-23. `payload_sha256` is the sha256 of the
concatenated 12-month big-endian slab 0-16 bytes as downloaded. Three were
pinned from end-to-end probes and the other ten were filled in from
`meta/payload_check.tsv` after the first full download (2026-12-23); download
and build fail on a mismatch.

## Access

The THREDDS fileServer honours HTTP Range (206) but throttles: during probing
it returned 429, 503 and 504 responses and "max connections 20".
`download.sh` therefore works as follows:

- requests run strictly sequentially, with `--retry 10 --retry-all-errors
  --retry-delay 20`, an outer 6-attempt backoff loop, and a 3 s pause between
  requests (`REQUEST_PAUSE`)
- it fetches 13 header prefixes (64 KiB each) plus 156 monthly slabs of
  17 x ncell x 8 bytes at `lai_begin + m*recsize`, about 745 MB in total
  (5.8% of the 12.9 GB of whole files)
- every response must be 206, with the exact Content-Range over the pinned
  file size
- finished ranges are kept across re-runs

The `svn-ccsm-inputdata` mirror ignores Range and is not used.

## Layout

The data is CDF-5: 8-byte counts, and record variables interleaved per
record. `MONTHLY_LAI`, `MONTHLY_SAI`, `MONTHLY_HEIGHT_TOP`, `MONTHLY_HEIGHT_BOT`
and `time` share each record, so `recsize` is the sum of their vsizes.
The checks require the following:

- `numrecs` is 12
- the record variables tile each record contiguously
- the first record begin + 12 x recsize equals the file size

## Scripts

- `download.sh` runs the self-test and the license check (landing page must
  link CC BY 4.0), then:
  - checks the catalog listing
  - fetches the headers and runs `check-head` (pins, then the slab plan)
  - fetches the slabs and runs `check-slabs` (decode; finite; within
    [0, 20]; non-constant; max >= 1; nonzero in every month; zero share
    <= 0.80; distinct per grid; sha256 pins)
- `build.sh` re-validates the headers and payloads, checks the trim rule
  (slab 0 all +0.0, slab 16 == slab 15), keeps slabs 1-15, byte-swaps with
  `array.byteswap`, writes `samples/<id>/ctsm54_surfdata_monthly_lai_f64/<NN>_<grid>.f64le.bin`
  and `index/<id>/samples.jsonl`, which carries shape, grid, zero share,
  min/max, sha256, and approximate nonzero distinct and f32-exact shares
  over a 1/16 stride.
- `verify.sh` re-derives every month independently (struct `>d` unpack of
  slabs 1-15, then `<d` pack), re-checks the trim rule, and compares the bytes. It recomputes min/max and the zero
  count, then checks:
  - the same value policy as build
  - uniqueness of every sample
  - the index fields
  - the manifest `sample_count` and `total_size_bytes`

## Diagnostics

The build log reports, per sample, the stride-1/16 share of distinct nonzero
values (0.81-1.00) and of nonzeros that are exactly float32-representable
(0.01-0.12, except 0.53 for the 0.125-degree NLDAS2 grid, whose cells are
finer than or equal to the 0.25-degree raw grid, so many raw float32 values
are carried through unchanged).

The gate scans the head and the exact midpoint of large samples. Before the
trim, both fell in the all-zero bare-ground slab (month 0 and month 6), so the
gate reported 2/13 constant samples. Dropping slab 0 removed this, and also
removed the real degeneracy behind it.

# CONUS404 hourly mixed-layer CAPE fields (float32)

Complete hourly **MLCAPE** (mixed-layer convective available potential energy,
J/kg) fields from **CONUS404**, the NCAR/USGS 4-km WRF long-term regional
hydroclimate reanalysis over the conterminous US (ERA5-driven, spectrally
nudged, WRF v3.9.1.1, 1979-10 to 2024-09). Each sample is one full
1015 x 1367 domain field at one valid hour, copied bit-for-bit as native
little-endian float32.

## Source and license

- Data: USGS HyTEST zarr mirror on the Open Storage Network,
  `https://usgs.osn.mghpcc.org/hytest/conus404/conus404_hourly.zarr/`
  (consolidated zarr v2; `MLCAPE` `<f4`, shape [394488, 1015, 1367], chunks
  [144, 175, 175], zstd level 9, no filters, fill NaN; units `J kg-1`).
- License of record: NCAR GDEX d559000
  (<https://gdex.ucar.edu/datasets/d559000/>): "This work is licensed under a
  Creative Commons Attribution 4.0 International License." The USGS
  ScienceBase release (doi:10.5066/P9PHPK4F, ver. 3.0 June 2026) states use
  constraints "None." OSN is only the cloud mirror.
- Cite: Rasmussen et al. (2023), USGS data release doi:10.5066/P9PHPK4F;
  NCAR GDEX doi:10.5065/ZYY0-Y036; BAMS doi:10.1175/BAMS-D-21-0326.1.

## Scope

Three 144-hour zarr time blocks (block b = hours 144b..144b+143 since
1979-10-01 00 UTC), in different decades and in the warm or transition season,
and every 6th hour within each (00/06/12/18 UTC, so diurnal phases alternate):

| block | hours | dates (UTC) | fields |
|---|---|---|---|
| 348 | 50112..50255 | 1985-06-19 .. 1985-06-24 | 24 |
| 1500 | 216000..216143 | 2004-05-22 .. 2004-05-27 | 24 |
| 2552 | 367488..367631 | 2021-09-02 .. 2021-09-07 | 24 |

72 fields x 1,387,505 values = 99,900,360 float32 values, 399,601,440 bytes.
Download: 144 MLCAPE chunks + 3 time chunks (1,265,875,536 bytes, size + MD5
pinned in `sources.tsv`) + the 140 KB `.zmetadata`.

Cold-season blocks are avoided on purpose: January fields can be mostly exact
zeros. A probe of one interior chunk of block 348 showed 0.4% to 97% zeros per
hour on that 175 x 175 tile; the build logs zero fractions per field and per
block, and rejects a field above 95% zeros or a series at or above 80%.
Realized build: per-field zero fraction 0.32 to 0.58 (domain-wide),
per-block 0.43 / 0.43 /
0.41, series 0.4253; per-field max 2,408 to 4,965 J/kg; 578k to 936k distinct
float32 values per field.

Strict v2 (`tools/autocollect/strict_v2.py gate`, 2026-12-21): verdict OK, no
redundant series, no fill or interleave warnings. The nearest family is the Fermi
GBM response matrix f32 (fdist 0.339, d_bf 0.21). The cpc precip and EDGAR CH4
f32 families are not among the 10 nearest (all of those have fdist >= 0.34).
Own best ratio 2.56 (top op `zl.sparse_num`), gap -2.03%.

## Files

- `sources.tsv`: the 147 pinned objects (kind, block, key, size, MD5 = ETag, URL).
- `download.sh`: liveness range GET, `.zmetadata`, then resumable curl per object
  (`-C -`, stall-based `--speed-limit/--speed-time`), size + MD5 check, prune
  unpinned objects, semantic validation (`scripts/conus404_mlcape.py
  validate-downloads`: layout, zstd frames decompress to exactly
  144*175*175*4 bytes, time coordinate hourly-contiguous).
- `build.sh`: `scripts/selftest_stitch.py` (synthetic padded chunk grid,
  zstd-compressed, checks both stitching paths), then
  `scripts/conus404_mlcape.py build`.
- `verify.sh`: `scripts/verify_conus404_mlcape.py` re-derives every field
  band-wise with a separate assembly routine and the stdlib `compression.zstd`
  decoder (falls back to the zstd CLI), byte-compares, recomputes statistics,
  and checks index rows and manifest totals.

## Conversion

Zarr v2 stores edge chunks full-size: chunk row 5 has 140 valid rows and chunk
column 7 has 142 valid columns, and the rest is NaN padding. The build copies
plane k of each chunk, crops the padding, and writes the field row-major
(south_north, west_east) as raw little-endian float32 to
`samples/<id>/mlcape_f32/conus404_mlcape_h<hour>_<YYYYMMDDTHH>Z.f32`.
Any NaN or infinite value in the stitched field is fatal, since it would mean
padding leaked in or fill values were present. Negative values are also fatal.
Exact 0.0 (no CAPE) is data and is kept.

Requirements: bash, curl, md5sum, the `zstd` CLI, and Python 3 (stdlib;
Python >= 3.14 gives verify its independent `compression.zstd` decoder).

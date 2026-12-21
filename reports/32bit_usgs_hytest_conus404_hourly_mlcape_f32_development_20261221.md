# CONUS404 hourly mixed-layer CAPE float32 development

## Outcome

Accepted `usgs_hytest_conus404_hourly_mlcape_f32`. The recipe yields 72 complete hourly MLCAPE fields from CONUS404, the NCAR/USGS 4-km WRF long-term regional hydroclimate reanalysis over the conterminous US. The values are copied bit-for-bit as native little-endian float32.

The only existing CAPE family is `noaa_hrrr_conus_sfc_cape_grib_codes_u16`. It holds 16-bit GRIB2 packing codes from a different operational model (HRRR, 3 km). This recipe holds native float32 values from a reanalysis WRF run. At 32 bits, the corpus's other `sim_atmos_field` families are WeatherBench2 ERA5 pressure-level state and CMIP6 CESM2 daily precipitation, which are different variables, models and grids. Novelty kind: `new_source`.

## Source and rights

- Source: USGS HyTEST consolidated zarr v2 store on the Open Storage Network, `https://usgs.osn.mghpcc.org/hytest/conus404/conus404_hourly.zarr/`, variable `MLCAPE`.
  - Layout: `<f4`, shape [394488, 1015, 1367], chunks [144, 175, 175], zstd level 9, no filters, fill NaN, units `J kg-1`.
- Pinned objects: 144 MLCAPE chunks plus 3 time chunks, 1,265,875,536 bytes, each pinned by size and MD5 (= S3 ETag) in `sources.tsv`.
  - The `.zmetadata` (140,213 bytes) is validated semantically against the pinned layout.
- License: CC BY 4.0.
  - The NCAR GDEX d559000 page states: "This work is licensed under a Creative Commons Attribution 4.0 International License."
  - The USGS ScienceBase release of the same data (doi:10.5066/P9PHPK4F, v3.0) states use constraints "None." Its FGDC metadata links the HyTEST CONUS404 access page (the OSN mirror) as a distribution path.
  - The release's `wrfout_datadictionary.csv` lists MLCAPE as a float32 `J kg-1` (Time, south_north, west_east) variable.
- Citation: Rasmussen et al. (2023), USGS doi:10.5066/P9PHPK4F; NCAR GDEX doi:10.5065/ZYY0-Y036; BAMS doi:10.1175/BAMS-D-21-0326.1.

## Shape and conversion

Each natural record is one complete MLCAPE domain field at one valid hour: 1015 x 1367 = 1,387,505 float32 values (5,550,020 bytes), row-major (south_north, west_east).

Selection:
- Three zarr time blocks, chosen in different decades and in the warm or transition season:
  - block 348: 1985-06-19..24
  - block 1500: 2004-05-22..27
  - block 2552: 2021-09-02..07
- Every 6th hour within each block (00/06/12/18 UTC).

Conversion:
- Each chunk is decompressed with the zstd CLI to exactly 144x175x175x4 bytes.
- Hour planes are stitched into full fields, and the NaN padding of the zarr edge chunks (y 140 rows, x 142 columns) is cropped.
- No requantisation or unit change.

Missing-value policy:
- Any NaN, inf or negative value is fatal.
- Exact 0.0 means no CAPE and is kept as data.

## Accepted output

- Primary series: `mlcape_f32` (1 series)
- Samples: 72 (3 blocks x 24 hours)
- Values: 99,900,360
- Bytes: 399,601,440
- Median sample: 1,387,505 values
- Value range: 0.0 to 4,965.276 J/kg
- Zero fraction:
  - per field: 0.3207 to 0.5820
  - per block: 0.4274 / 0.4339 / 0.4146
  - series: 0.4253
- Distinct float32 values per field: 577,590 to 936,128
- Aggregate SHA-256 (samples concatenated in index order): `3761d6cefba764e3afd882c0171e48e4c7df1410d10072a0c0446e74ec23dc3b`
- Strict v2: OK.
  - Nearest family: `heasarc_fermi_gbm_trigger_nai_rsp2_response_matrix_f32` (fdist 0.339, d_bf 0.21, c_top3 0.22).
  - Own best_bf 2.56 (top op `zl.sparse_num`), gap -2.03%.
  - No redundant-series, sibling-clone, fill or interleave warnings.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, run by the judge: exit 0, decoder `compression.zstd`. All 72 fields are byte-identical to the band-wise re-derivation, and stats, hashes and totals match.
- Build is local-only: no network calls in `build.sh`, `verify.sh` or `scripts/*.py`, and no credentials anywhere.
- Independent decode from `/tmp`: chunks `1500.3.4` (k=36), `348.0.0` (k=72) and edge chunk `2552.5.7` (k=138) match the samples with 0 mismatches. All 10,745 padding cells of the edge chunk are NaN and are correctly cropped. The MD5 of `1500.3.4` matches `sources.tsv`.
- Byte sanity across 7 fields:
  - Distribution: non-zero p50 24 to 373 and p99 1,874 to 3,232 J/kg.
  - Geography: the southern 200 rows average 280 to 1,180 J/kg versus 0.5 to 24 in the northern rows, and the east is far above the west.
  - No seams: mean absolute differences across chunk-boundary rows and columns equal the interior ones.
  - Genuine float32: all 256 low-mantissa byte values occur and 13 to 14 exponent bytes are in use.
  - No near-duplicates: fields 6 h apart share 0 identical non-zero values, there are no duplicate hashes, and the most common non-zero value occurs only 3 times.
- Rights: I read the GDEX d559000 page (CC BY 4.0) and the ScienceBase FGDC XML (useconst "None.") myself, and confirmed that MLCAPE is a float32 variable in the release's data dictionary.
- Novelty:
  - The URL and term search found no CONUS404, HyTEST or OSN matches in datasets, registry, ledger or downstream. I ran it through a `/tmp` wrapper because a malformed URL elsewhere in the corpus crashes `novelty.py`'s `normalize_url`, a tool defect.
  - `--type/--instrument/--archive`: no shared instrument line or archive.
- Questionable points, judged acceptable:
  - Only 3 temporally clustered blocks, warm or transition season only. This is forced by the 144-hour chunking at about 420 MB per block, and it is documented.
  - 42.5% exact zeros, which is physical for CAPE and well below the fill threshold.
  - The download-to-kept ratio is about 3.2:1.

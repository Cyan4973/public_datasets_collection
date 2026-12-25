# MOM6 tripole → rectilinear ESMF conservative weights float64 development

## Outcome

Accepted `noaa_nws_global_fix_mom6_tripole_esmf_conservative_weight_f64`.

The family holds the sparse remapping weights `S` written by ESMF_RegridWeightGen. Each is a first-order conservative weight with destarea normalization: `S = overlap_area(source tripole T-cell, destination lat-lon cell) / area(destination cell)`. The weights remap MOM6 ocean output from the tripole Ct grid (1/4°, 1/2°, 1°, 5°, 9°) to rectilinear lat-lon grids (0.25° to 9°), as the UFS ocean post-processor does operationally. It is the first regridding-weight family in the corpus. The nearest existing material is generic sparse-matrix value families (SuiteSparse Jacobians and Hamiltonians, Matrix Market, IMRT dose influence).

## Source and rights

- Source: NOAA NODD public bucket `s3://noaa-nws-global-pds`, `fix/mom6/20250128/post/{025,050,100,500}/` and `fix/mom6/20250128/900/`.
- Each request carries `If-Match` with the pinned S3 ETag (scripts/resources.tsv). The 2044-byte CDF-1 header SHA-256 is pinned for all 12 files, and the S SHA-256 for the 4 smallest.
- Rights:
  - The files were produced by NOAA/NCEP EMC: the headers reference `/scratch1/NCEPDEV/.../CPLD_GRIDGEN`. That makes them U.S. Government works.
  - They are distributed through NOAA's NODD bucket, and NOAA-EMC's global-workflow AWS guide names `s3://noaa-nws-global-pds` as a required dataset.
  - The NODD license text ("NOAA data disseminated through NODD are open to the public and can be used as desired ...") is quoted from the sibling registry entry `noaa-gfs-bdp-pds.yaml`.
  - Caveat: `datasets/noaa-nws-global-pds.yaml` does not exist (404). The manifest and README say so, and download.sh re-checks both evidence documents.

## Shape and conversion

- Natural record: one ESMF weight file (one source-grid × target-grid matrix). The sample is its complete `S` vector in stored `n_s` order.
- Decode: pure-stdlib netCDF classic header parser (self-tested on synthetic CDF-1 and CDF-2 files). It checks that `S` is NC_DOUBLE over `n_s` with vsize `8*n_s`, that it is the last variable ending at the object size, and the global attributes (ESMF Offline Regridding Weight Generator, First-order Conservative, destarea). Only the `S` byte range is fetched, then big-endian binary64 is byte-swapped to little-endian with no other change.
- Not emitted: `col`, `row`, `xc/yc`, `xv/yv`, `mask`, `area` and `frac`.
- Exclusions:
  - byte-identical copies: `post/mxNNN` and `20240416`, which share ETags;
  - `20231219` roundoff re-generations of the same geometry;
  - bilinear, neareststod and staggering maps, which are other methods;
  - `fix/datm` consf maps, a different regime;
  - `post/remap.grid_t.*.con.nc`, a separate netCDF4/HDF5 weight generation. The README does not list these; this is a documentation nit only.

## Accepted output

- Primary series: `esmf_conserve_weight_S_f64` (float64, IEEE-754, little-endian, native_numeric)
- Samples: 12
- Primary values: 14,325,356
- Primary bytes: 114,602,848
- Minimum sample: 3,192 values (mx900→9p00)
- Median sample: 535,600 values
- Maximum sample: 5,327,864 values (mx025→0p25)
- Distinct values summed per sample: 9,072,257 (per-file distinct fraction 0.58–0.87)
- Range: 1.56e-23 to 1.0. There are 93 roundoff-level slivers below 1e-15, all in the mx025 files, and 15 exact 1.0 values, all in the mx500 and mx900 files.
- Aggregate SHA-256 of the samples in index order: `e5fe1ef370fbf78b6bf8c08b0410f62af2d8cea21c1a039f6bc556702312c69f`
- Download: 114,627,376 range bytes (out of 1,175,903,216 bytes of full objects) plus two small rights documents.
- Strict v2: STRONG. The production gap is -10.26%. The nearest family is `cfpb_hmda2023_lar_closing_costs_f64:hmda2023_discount_points_f64` at fdist 0.0997, but with d_bf 0.42 and c_top3 0.61 it is not a clone.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS, no warnings.
- `bash staging/<id>/verify.sh`: verify_ok. It decodes again independently through struct and confirms byte equality for all 12 samples.
- My own CDF-1 parser on the mx025→0p25 and mx900→9p00 headers confirms the dims, global attributes and S offset. S is the last variable.
- Byte statistics over all 12 samples (struct):
  - all values in (0, 1];
  - about 0% float32-exact and no zero low-mantissa runs, so the width is honest;
  - not sorted, with no runs;
  - no cross-sample value overlap above 1% and no fill dominance;
  - full-sample zlib 2.2–3.3x. The README's "2.5–3.6x on probed files" is slightly optimistic for the mx025 files; this is descriptive only.
- Population: listings of fix/mom6/20250128, 20240416 and 20231219 confirm 12 distinct conservative Ct→rect ESMF files.
  - I range-fetched the 20231219 mx500→5p00 S vector. 10,112 of its 10,300 values differ from 2025 only by last-bit roundoff (max relative difference 3.3e-12; ESMF v8.4.1), so it is a near-duplicate and its exclusion is correct.
  - The remap.grid_t con files are HDF5 (netCDF4) with a different link count (1,237,482 against 1,969,582 for mx025→1°).
- Novelty:
  - `novelty.py` (patched /tmp copy that skips an unparseable URL in another recipe) finds no URL match outside this staging recipe and no regridding-weight family locally, downstream or in the registry.
  - `--type/--instrument/--archive` returns 0/0/0.
- Rights:
  - The quoted NODD statement is verbatim in the fetched noaa-gfs-bdp-pds.yaml.
  - The global-workflow guide names the bucket.
  - The bucket-specific registry YAML returns 404, as disclosed.
  - No credentials anywhere in the scripts. build.sh and the build/verify code read only local files.

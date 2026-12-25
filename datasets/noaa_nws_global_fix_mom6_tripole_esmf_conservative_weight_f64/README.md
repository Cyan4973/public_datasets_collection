# NOAA NWS global-workflow MOM6 tripole → rectilinear ESMF conservative weights (float64)

## What is collected

The UFS ocean post-processor remaps MOM6 output from the tripole ocean grid to
regular lat-lon grids using precomputed ESMF weight files that NOAA/EMC
publishes in the NODD bucket `s3://noaa-nws-global-pds` under
`fix/mom6/20250128/`. Each file is an `ESMF_RegridWeightGen` output
(netCDF classic CDF-1). The global attributes are `title = "ESMF Offline
Regridding Weight Generator"`, `ESMF_regrid_method = "First-order
Conservative"`, `map_method = "Conservative remapping"` and
`normalization = "destarea"`.

The recipe emits the complete weight vector `S` (dimension `n_s`) of every one
of the **12 distinct** `tripole.mxNNN.Ct.to.rect.RRRR.conserve.nc` files, one
sample per file, as little-endian IEEE-754 float64. The bits are exactly as
stored; only the byte order is swapped.

`S = overlap_area(source tripole T-cell, destination lat-lon cell) / area(destination cell)`

The weights are dimensionless area fractions in (0, 1].

| source grid | target grids | n_s (values) |
|---|---|---|
| mx025 (1/4°, 1440×1080) | 0p25, 0p50, 1p00, 5p00 | 5,327,864 / 2,404,546 / 1,969,582 / 1,635,664 |
| mx050 (1/2°) | 0p50, 1p00, 5p00 | 1,373,452 / 617,440 / 453,760 |
| mx100 (1°) | 1p00, 5p00 | 367,648 / 155,796 |
| mx500 (5°) | 5p00, 9p00 | 10,300 / 6,112 |
| mx900 (9°, key under `fix/mom6/20250128/900/`, not `post/`) | 9p00 | 3,192 |

Realized scope: 12 samples, 14,325,356 values, 114,602,848 bytes. The median
sample is 535,600 values. The three smallest samples (mx500→5p00,
mx500→9p00, mx900→9p00) hold 3–10 k values each, which is still above the
1,000-value per-sample median minimum. This is the full non-duplicate population of
conservative Ct→rect weights in the bucket.

## Value structure (realized build, stored float64)

| file | values | min | median | max | distinct fraction | exact 1.0 | < 1e-15 |
|---|---|---|---|---|---|---|---|
| mx025→0p25 | 5,327,864 | 1.08e-12 | 0.173 | 0.958 | 0.619 | 0 | 0 |
| mx025→0p50 | 2,404,546 | 4.64e-23 | 0.101 | 0.714 | 0.674 | 0 | 59 |
| mx025→1p00 | 1,969,582 | 1.56e-23 | 0.0292 | 0.405 | 0.684 | 0 | 30 |
| mx025→5p00 | 1,635,664 | 3.22e-23 | 0.00139 | 0.0218 | 0.595 | 0 | 4 |
| mx050→0p50 | 1,373,452 | 3.66e-12 | 0.178 | 0.907 | 0.583 | 0 | 0 |
| mx050→1p00 | 617,440 | 2.30e-10 | 0.0962 | 0.668 | 0.659 | 0 | 0 |
| mx050→5p00 | 453,760 | 2.31e-14 | 0.00499 | 0.0824 | 0.596 | 0 | 0 |
| mx100→1p00 | 367,648 | 1.65e-14 | 0.159 | 0.728 | 0.614 | 0 | 0 |
| mx100→5p00 | 155,796 | 1.31e-10 | 0.0141 | 0.187 | 0.731 | 0 | 0 |
| mx500→5p00 | 10,300 | 5.35e-06 | 0.192 | 1.0 | 0.598 | 9 | 0 |
| mx500→9p00 | 6,112 | 9.39e-07 | 0.0946 | 0.99999999999999956 | 0.873 | 0 | 0 |
| mx900→9p00 | 3,192 | 7.35e-05 | 0.216 | 1.0 | 0.780 | 6 | 0 |

The magnitude scale depends on the destination/source area ratio, so the
exponent range differs between target resolutions: about 0.2–0.3 for
same-resolution maps and about 1e-3 for 1/4°→5°. Sliver overlaps usually bottom out
around 1e-10 to 1e-14; the 1/4° source files additionally contain a
handful (93 in total) of roundoff-level slivers down to about 1.6e-23,
which ESMF kept as positive weights and which are emitted as stored. The mantissa regime is the same in every file. The values
are full-precision doubles (essentially none are float32-exact), and the
same geometric overlap recurs as last-bit roundoff variants (for example
0.10830719221137107 / 0.1083071922113709). On the probed files zlib reaches
2.5–3.6x and xz 3.7–5.8x. Exact per-file min, max, distinct count and
distinct fraction are written to `samples.jsonl` at build time; they are
computed from the stored float64 values.

## Pipeline

- `download.sh`: for each file in `scripts/resources.tsv`, range-GETs bytes
  `[0, 2044)` (the CDF-1 header) and `[S.begin, S.begin + 8*n_s)`. `S` is the
  last variable and ends exactly at the object size. Every request sends
  `If-Match: "<pinned ETag>"`, so a changed object gets HTTP 412 and the
  download fails. Partial ranges resume from the bytes already received
  (stall-based `--speed-limit/--speed-time`, no `--max-time`). Validation
  covers the header SHA-256, the CDF-1 magic, the global attributes, dims
  n_a/n_b/n_s, and that `S` is `NC_DOUBLE` over `n_s` only, with
  `vsize == 8*n_s` and `begin` equal to the pinned offset. It also checks
  the payload size and that every weight is finite and in (0, 1+1e-9]. The
  four smallest S payloads also have pinned SHA-256 values. The download
  fetches 114,627,376 bytes plus two small rights documents, instead of the
  1,175,903,216 bytes of the full objects. It also re-fetches the NODD
  registry YAML and the global-workflow AWS guide and fails if the quoted
  statements are gone.
- `build.sh`: re-validates the header, decodes big-endian doubles with
  `array.byteswap`, re-checks the domain, rejects byte-identical or constant
  samples, and writes
  `samples/<id>/esmf_conserve_weight_S_f64/<file>.conserve.S.f64le.bin` and
  `index/<id>/samples.jsonl`.
- `verify.sh`: decodes independently with `struct` (`>d` then `<d`) and
  requires byte equality with the samples. It re-checks the domain,
  non-constancy, distinct fraction ≥ 0.05, no duplicate samples, every index
  field (min and max come from the stored values), the manifest
  `sample_count` and `total_size_bytes`, the expected realized totals, and the 1 GB cap.
- `scripts/ncclassic.py`: a pure-stdlib CDF-1/CDF-2 header parser. CDF-2 is
  handled with 8-byte `begin` offsets, and the magic is checked per file.
  Running it directly self-tests it on synthetic CDF-1 and CDF-2 files.

## Exclusions and duplicates

- `post/mxNNN/` copies have the same ETags as `post/NNN/`, so they are
  byte-identical. The `fix/mom6/20240416/` copies have the same ETags as
  20250128. The `20231219` variants are a superseded
  generation (objects 36 bytes smaller, different ETags). All of these are excluded.
- Not included: bilinear and neareststod weight files (other methods),
  Ct↔Bu/Cu/Cv staggering maps, and `fix/datm` `consf` maps (a Gaussian source
  coarser than the destination, dominated by exact 1.0). Only `S` is
  emitted. `col`, `row`, `area_*`, `frac_*`, coordinates and masks are
  neither downloaded nor emitted.

## Rights

- No bucket-specific AWS Open Data Registry entry exists for
  `noaa-nws-global-pds`: `datasets/noaa-nws-global-pds.yaml` returned 404 on
  2026-12-25.
- The blanket NOAA Open Data Dissemination statement is quoted from the
  sibling NODD entry `noaa-gfs-bdp-pds.yaml`: "NOAA data disseminated through
  NODD are open to the public and can be used as desired. ... NOAA requests
  attribution for the use or dissemination of unaltered NOAA data. However,
  it is not permissible to state or imply endorsement by or affiliation with
  NOAA."
- The NOAA-EMC global-workflow user guide (AWS cluster build page) lists
  `s3://noaa-nws-global-pds` as a required dataset for running the workflow.
- The files were generated by NOAA/NCEP EMC staff (the header source paths
  are under `/scratch1/NCEPDEV/...`), so they are U.S. Government works.

## Caveats

- These weights are model-configuration artifacts computed by ESMF, not
  observations. They are, however, genuine double-precision geometric
  magnitudes that an operational system consumes directly.
- There are only 12 natural samples, with very unequal sizes: the 1/4°
  source files dominate the bytes.

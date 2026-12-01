# NASA GSFC GRACE/GRACE-FO RL06 v2.0 mascon EWH anomalies (float64)

All 258 monthly global solutions (April 2002 to June 2026) of the NASA GSFC RL06 v2.0
GRACE/GRACE-FO mascon product, OBP-ICE6GD variant. Each sample is one monthly
solution: the vector of 41,168 one-arc-degree equal-area mascon surface-mass
anomalies, in cm of equivalent water height, stored as native little-endian
IEEE float64 in fixed source mascon order.

- Source page: https://earth.gsfc.nasa.gov/geo/data/grace-mascons
- File: `GSFC.glb_.200204_202606_RL06v2.0_OBP-ICE6GD.h5` (174,165,410 bytes, sha256
  `2078d0ac3bce7bd0d6a04ed3160c54399e9148b4332bbfac568e52f198bca3e7`,
  Last-Modified 2026-10-27, ETag `a618da2-65ed57dcc6497`)
- Format doc: https://earth.gsfc.nasa.gov/sites/default/files/2022-05/gsfc_mascons_hdf5_format_rl06v2.pdf
- Citation: Loomis, Luthcke & Sabaka (2019), J Geod 93, 1381-1398,
  doi:10.1007/s00190-019-01252-y

## License

NASA Earthdata data-use guidance says: "Unless the content is marked with a use
restriction or license, data provided from a NASA-led mission are licensed as
Creative Commons Zero (CC0)." It also says: "NASA material is not protected by
copyright within the United States, unless noted." GRACE (NASA/DLR) and GRACE-FO
(NASA/GFZ) are NASA-led missions, and NASA GSFC authors and hosts this product.
The GSFC page states no restriction and only asks users to cite Loomis et al.
(2019). The accepted `gracefo_l1b_ach1b_transplant_accelerometer_f64` family
was approved on the same CC0 basis.

## What the HDF5 contains (probed with range requests, 2026-11-30)

| path | dims | type | layout | used |
|---|---|---|---|---|
| `/solution/cmwe` | [41168, 258] | f64 LE | contiguous @1928, unfiltered | **primary** |
| `/uncertainty/noise_2sigma` | [41168, 258] | f64 LE | contiguous | excluded: rank-1 |
| `/uncertainty/leakage_2sigma`, `leakage_trend` | [41168, 1] | f64 | contiguous | excluded: per-mascon constants |
| `/time/yyyy_doy_yrplot_middle` | [3, 258] | f64 | contiguous | time tags (index fields) |
| `/time/ref_days_{first,middle,last}`, `n_ref_days_*` | [1, 258] | f64 | contiguous | `ref_days_middle` in index |
| `/time/list_ref_days_solution` | [1, 7586] | f64 | contiguous | no |
| `/size/N_mascons`, `N_mascon_times`, `N_arcs` | [1, 1] | f64 | contiguous | shape cross-check |
| `/mascon/*` | n/a | n/a | dense link storage | no (coordinates, area, basin) |

The stored order is mascon-major: row `i` holds the 258 monthly values of
mascon `i`, so a month is a strided column. The MATLAB example in the format
doc reads it transposed as `cmwe(month, mascon)`. Sampled rows are smooth in
time (for example, mascon 0 goes from +57.7 cm in 2002 to about -105 cm),
which confirms the orientation.

`noise_2sigma` is excluded because it is exactly rank-1:
`noise[m, t] = a[m] * b[t]`. The ratio row 0 / row 5000 is 3.803 for every
month, so each of its monthly vectors is a scaled copy of the others. That
makes it near-duplicate material, not an independent quantity.

## Missing values

Months without a solution, including the July 2017 to May 2018
GRACE/GRACE-FO gap, are simply absent: the 258 epochs jump from 2017 DOY 161
to 2018 DOY 167, and no column is filled. No fill sentinel exists. Any NaN or
Inf is fatal. So is a month vector that is constant, has fewer than half
distinct values, or repeats the previous month.

## Decode

`scripts/gsfc_h5.py` is a pure-stdlib HDF5 subset reader. The file pairs a v0
superblock and v1 object headers with new-style compact groups: link messages
plus a Link Info message with no fractal heap. Object-header continuation
blocks are scattered through the file, so the root group's links continue
after the 85 MB `cmwe` block. That is why older repo walkers rejected the file.
The reader rejects filters, chunking, dense link storage on needed paths,
and soft or external links. `/mascon` uses dense storage, but it is not needed,
so walk() only notes it. `scripts/selftest.py` writes a synthetic file in the
same style (compact link groups, continuation blocks, a symbol-table group,
compact and contiguous layouts, a dense group and a filtered dataset) and
checks the reader and both extraction paths against a naive transpose.

- build: `array('d')` of the whole block, then `values[j::258]` for each month,
  written as LE f64. `cmwe_s<idx>_<year>_doy<doy>.bin`, 41,168 values
  (329,344 bytes) each, 258 files, 84,970,752 bytes in total.
- verify: re-extracts each month from a strided `memoryview` of the mmap'd
  source, one byte lane at a time, then byte-compares and re-checks the index
  fields, time tags and manifest totals.

## Scope

The whole product: every monthly solution in the file and every mascon. The
SLA variant, the half-degree NetCDF and the trend products are not used. The
SLA variant is the same inversion with the ocean mean GAD removed, so mixing
it in would duplicate material.

## Updating

GSFC replaces the file under a new name when months are added. A newer file
means a recipe update: new URL, size, sha256 and month count (`N_MONTHS` in
`scripts/mascons.py`).
The sha256 `2078d0ac…a3e7` was pinned from the first driver download
(2026-11-30) in `download.sh` and `manifest.toml`.

## Risks

- Breadth: smooth full-mantissa f64 has often come out zlsim-WEAK against
  `gfz_gracefo_fgm_acal_bnec_f64`. Each mascon vector is regionally blocky,
  with small ocean values and large trending land/ice values, which may make
  it distinct, but that is unproven until the gate runs.
- Rights rest on the NASA CC0 default for NASA-led missions. The GSFC page
  shows no explicit licence of its own.

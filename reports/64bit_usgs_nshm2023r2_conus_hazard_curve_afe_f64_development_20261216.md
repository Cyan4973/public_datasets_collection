# USGS NSHM CONUS 2023.R2 hazard-curve AFE float64 development

## Outcome

Accepted `usgs_nshm2023r2_conus_hazard_curve_afe_f64` from the USGS data release
*1.2 CONUS 2023.R2 hazard curves and uniform-hazard ground motion values*
(Revised 2023 U.S. 50-State National Seismic Hazard Model), doi:10.5066/P14VGAV4.

The family holds probabilistic seismic hazard analysis (PSHA) output: the long-term
mean annual frequency of exceedance (AFE, 1/yr) of a ground-motion intensity measure
at 20 fixed intensity levels, for every 0.05-degree CONUS grid site. The local
corpus already has seismic material, but none of it is this quantity:
- `opensha_ucerf3_fm31_branch_rupture_rates_f64` holds an input rupture-rate
  source model.
- `usgs_shakemap_ground_motion_f32` holds per-event ground-motion rasters.

There is no downstream match. The novelty kind is `new_quantity`.

The first judge pass asked for a text-only repair of three wrong claims: the
citation authors, the IML-header claim, and the realized value range. All three were
fixed without touching scripts or samples.

## Source and rights

- Source: ScienceBase item `691dfb9ad4be02142cbce6d8`, official `publishedS3Uri`
  bucket `prod-is-usgs-sb-prod-publish`
- Model: nshm-conus 6.1.3, nshmp-haz 2.6.18, nshmp-lib 1.7.14; archives
  Last-Modified 2026-03-13
- Archives used: 4 per-Vs30 ZIPs (scB-vs1080, scBC-vs760, scD-vs260, scE-vs150),
  1.885–1.954 GB each, pinned by size and S3 ETag
- Bytes fetched: 519,890,882 (exact local-header + DEFLATE ranges of 12
  `curves.csv` members, CRC32 and sizes pinned from the central directories)
- License: U.S. Government work, public domain. FGDC record
  `CONUS_2023.R2-Revised_2023_US_50-State_NSHM.xml` (MD5
  `dd69198d9e3c64399ee35be8e486d80c`): `accconst` None; `useconst` requests
  acknowledgment of the USGS National Seismic Hazard Mapping Project only.
- Citation: Altekruse, J.M., Powers, P.M., and Milner, K.R., 2026, U.S. Geological
  Survey data release, https://doi.org/10.5066/P14VGAV4.

## Shape and conversion

Each natural record is one complete `curves.csv`: the full gridded hazard-curve map
for one site class (Vs30) and one intensity measure type (IMT). Each row is
`lon,lat` followed by 20 AFE values printed with 9 significant digits. Those 20
columns are converted with `float()` and packed little-endian `<d`, site row by
site row in source order, so value `20*r+k` is the AFE of site `r` at level `k`.
lon/lat and the IML header are kept in the index as metadata only.

The IML grid depends only on the IMT and is identical across the four site classes:
- PGA: 0.00233–5.17 g
- SA0P2: 0.00333–7.38 g
- SA1P0: 0.0025–5.54 g

Excluded from the build:
- `curves-truncated.csv`, `map.csv` and `uhrs-*.csv`
- PGV
- the other periods and site classes
- the test-sites zip
- the AK/HI releases

The missing-value policy is shared by build and verify. These are fatal: an empty,
NaN/Inf or negative field, a wrong field count, an off-lattice site, or a
non-monotone curve. Exact `0.0` tail values are kept verbatim.

## Accepted output

- Primary samples: 12 (site classes B, BC, D, E x PGA, SA0P2, SA1P0)
- Sites per sample: 358,466 (identical grid in all files)
- Values per sample: 7,169,320 (57,354,560 B)
- Primary values: 86,031,840
- Primary bytes: 688,254,720
- Per-file maximum: 1.18–2.52 /yr
- Smallest non-zero value: 5.23e-26 /yr (scB PGA)
- Exact zeros: 5 of 12 files, 0.43%–1.59% of values
- Values below 1e-15: at most 0.0487% of any file. Apart from 2 values in scBC
  SA1P0, they occur only in the zero-bearing files.
- Float32 round-trip of non-zero values: 0.000%
- Strict v2: STRONG. Nearest family is FENDL elastic cross sections (fdist 0.5618,
  d_bf 0.78, not a clone). best_bf is 1.2748 via `zl.sparse_num`; production gap
  is −1.7%.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: run by the judge, rc=0 in 45 s. It compares every stored float64 bit
  for bit against an independent whole-buffer inflate and csv re-parse, re-applies
  the missing-value and monotonicity policy, checks the manifest scope, and confirms
  an identical site grid in all 12 files. build.sh and verify.sh make no network
  calls.
- Bytes: all 12 files were read with stdlib `array`/`struct`.
  - min/max, zeros, sub-1e-15 counts, the exponent field (952–1024), the share of
    distinct values (0.990–1.000) and the per-level medians are all consistent with
    9-digit PSHA AFE.
  - I inflated the scD SA0P2 member independently and 7 rows matched the stored
    values exactly.
  - No two samples share a bit-equal value at the same position.
- Repair claims re-checked against the bytes:
  - The IML header has 1 distinct version per IMT across site classes.
  - The non-zero minima match the README.
  - The builder's correction holds: scBC SA1P0 has exactly 2 sub-1e-15 values and
    no zeros.
- Rights: I fetched the ScienceBase item JSON and the FGDC XML myself. The MD5
  matches; the FGDC origin authors match the corrected citation; accconst is None
  and useconst asks only for acknowledgment. No credentials appear in any script.
- Novelty: `novelty.py` on the DOI, item and S3 URLs and on hazard/PSHA terms
  matched nothing outside this staging recipe. `--type`, `--instrument` and
  `--archive` returned 0. The Strict v2 lists of redundant series, sibling clones,
  fill warnings and interleave warnings are all empty.

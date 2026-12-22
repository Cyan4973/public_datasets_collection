# NOAA UFS Marine Reanalysis (NG-GODAS 1°, 3DVar): CICE6 restart aicen, float64

Each sample is the CICE6 prognostic **per-thickness-category sea-ice area
fraction** `aicen[ncat=5][nj=320][ni=360]` taken whole from one regular
monthly restart file `YYYYMM0112/ctrl/iced.YYYY-MM-01-43200.nc` (12Z on the
1st) of the NOAA UFS Marine Reanalysis 1979-2019 3DVar cycle
(UFS-DATM-MOM6-CICE6 coupled model with JEDI-SOCA NG-GODAS assimilation, mx100
1-degree tripolar grid). The upstream netCDF-3 `NC_DOUBLE` big-endian values
are byte-swapped to little-endian float64, bit-exact.

- Source: NOAA Open Data Dissemination bucket `s3://noaa-ufs-rnrmarine-pds`,
  prefix `ng-godas-1deg/3dvar/rst/` (anonymous HTTPS).
- License: NOAA NODD open data terms, quoted in `manifest.toml`: "NOAA data
  disseminated through NODD are open to the public and can be used as
  desired... NOAA requests attribution... not permissible to state or imply
  endorsement". The evidence is the AWS Open Data Registry entry
  `datasets/noaa-ufs-marinereanalysis.yaml`.
- Scope: all **116** regular monthly restarts in the ten published yearly
  archives. That is 12 per year for 1979, 1980, 1985, 1990, 1995, 2000, 2005,
  2010 and 2015, plus 8 for 2019 (January to August, where the reanalysis
  ends). The bucket publishes no other years under `3dvar/rst/`.
- Output: 116 × 576,000 float64 values = 534,528,000 bytes.

## What is excluded and why

- The free run `ng-godas-1deg/noda/` is a different generation process (no
  assimilation), so it is never fetched.
- The off-cycle 2019 restarts `2019031912_save`, `2019032012_save_noda`
  (a free-run fork) and `2019083112` are excluded by the selection regex.
- `cice.res.nc`, `MOM.res.nc` (HDF5 ocean state), `DATM_*.cpl.r` and
  `ice.restart_file` are other members of the same archive and are not used.
- The other per-category CICE fields in the same file (`vicen`, `vsnon`,
  `Tsfcn`, `iage`, `FY`, pond, enthalpy and salinity layers) share aicen's
  ice mask. They are sibling series from the same source file and are left
  out on purpose.

## Forcing switch

The data-atmosphere forcing changes from CFSR to GEFS. The registry text says
"CFSR from 1979 to 1999 and GEFS from 2000 to 2019". However, the DATM
restart members inside the archives (`DATM_CFSR.cpl.r.*` vs
`DATM_GEFS.cpl.r.*`, recorded per member in `members.tsv` and in the index as
`datm_forcing`) show CFSR for all of 2000 and GEFS from 2005. The result is 72
CFSR-forced and 44 GEFS-forced samples. The ice model, grid, variable, units,
restart time and file representation are identical on both sides. Only the
atmospheric boundary forcing differs, so this is one material.

## Pipeline

1. `download.sh` fetches a 64 KiB suffix of each archive. It requires the
   pinned size and ETag, parses the ZIP64 EOCD and central directory, and
   requires the central-directory SHA-256 pin. It re-derives the selection,
   which must be byte-identical to `zip_archives.tsv` and `members.tsv`.
   Then, for each member, it range-GETs the local header plus a 7 MiB DEFLATE
   prefix, using manually resumable chunks with stall-based curl limits and
   no `--max-time`. It inflates the prefix with raw zlib to the end of aicen,
   using the begin and vsize read from the member's own header (CDF-1 and
   CDF-2 are both handled). The prefix is extended by 2 MiB whenever it falls
   short. Each prefix is validated (header, attributes, values) and kept as
   `prefixes/<year>/<member>.zprefix`.
2. `build.sh` (local only) re-inflates every prefix, re-validates it and
   writes `samples/.../aicen_YYYY-MM-01T12.f64le.bin` plus `samples.jsonl`.
   Each index row carries the restart time, source member, CRC-32, forcing,
   `istep1`, netCDF begin, min/max, zero share, distinct count and SHA-256.
3. `verify.sh` runs `scripts/verify_samples.py`, a separate ZIP/netCDF reader
   that shares no code with the build. It re-derives every sample, requires
   byte equality, and re-checks [0,1], no NaN, category sum ≤ 1, a non-zero
   share in [0.08, 0.30], no all-zero category, no constant or duplicate
   samples, the per-year counts, and the index and manifest totals.
4. `discover.sh` regenerates the pinned tables from the live bucket (metadata
   only).

Member CRC-32s are pinned but cannot be checked from a prefix: they cover the
whole 152 MB member. Integrity rests on the pinned archive ETag and size, the
central-directory SHA-256, the local-header name, a valid DEFLATE stream and
the full header and value validation.

## Data character and caveats

- **Zero inflation (fill warning).** In the realized 116 samples, 80.1-86.6%
  of values (mean 82.6%) are exactly 0.0: open ocean, land, and thickness
  categories without ice. Strict v2 reports a mode share of 0.857 (median
  sample), which is above the 80% one-value advisory.
  This is intrinsic to sea-ice category state; restarts have no fill value.
  Precedents for zero-inflated, model-native f64 are the ClimSim cloud
  condensate family and the GEOS-Chem restart species family. The non-zero
  part is genuine full-mantissa doubles: 77,118-114,522 distinct values per sample,
  including tiny positive fractions below 1e-10, which are kept.
- **Model state, not observation.** This is a reanalysis restart, i.e. the
  model state after data assimilation. It is a native machine-facing f64
  artifact.
- **1979-01-01 restart.** It has `istep1 = 12`, i.e. 12 hours after the
  reanalysis start, so it is close to the initial condition. It is kept
  because it is a regular cycle restart with the same representation.
- **Strict v2 pre-check.** On four probe samples (1979-01, 1995-09, 2005-03,
  2019-08-31) the verdict was STRONG. The nearest family was
  `hf_qualikiz_imas_jet_linear_growth_rate_f64` at fdist 0.82, and no family
  was a clone. Production compression is about 6.1x (`zl.sparse_num`).
- **Strict v2 on the realized output (116 samples).** STRONG, no redundant
  series, no sibling clones, fill warning only. Nearest families:
  `hf_qualikiz_imas_jet_linear_growth_rate_f64` (fdist 0.834, d_bf 0.17),
  `tr_ood:ibc_zmap_f64` (0.834, d_bf 0.27), `neurovault_ibc_single_subject_zmap_f64`
  (0.834, d_bf 0.70). best_bf 5.58 (`zl.sparse_num`), production geomean
  5.69, gap +0.29%.

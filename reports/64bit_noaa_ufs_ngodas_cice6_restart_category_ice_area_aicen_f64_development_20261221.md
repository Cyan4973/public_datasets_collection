# NOAA UFS Marine Reanalysis CICE6 restart aicen float64 development

## Outcome

Accepted `noaa_ufs_ngodas_cice6_restart_category_ice_area_aicen_f64`.

The recipe takes the CICE6 prognostic per-thickness-category sea-ice area fraction `aicen[ncat=5][nj=320][ni=360]` whole from every regular monthly restart of the NOAA UFS Marine Reanalysis 1979–2019 3DVar cycle.
- Model: UFS DATM-MOM6-CICE6 with JEDI-SOCA NG-GODAS assimilation.
- Grid: mx100 1-degree tripolar.

It is the first sea-ice *model state* in the corpus at any width. The only same-type family is `cmip6_gfdl_cm4_historical_siday_siconc_f32`, a 32-bit CMIP6 daily-mean history diagnostic from a different model. Every other accepted sea-ice family is observational: u8, i8, i16 or u16.

Novelty kind: `new_source`. Strict v2 verdict: STRONG.

## Source and rights

- Source: NOAA Open Data Dissemination bucket `s3://noaa-ufs-rnrmarine-pds`, prefix `ng-godas-1deg/3dvar/rst/`, read over anonymous HTTPS.
- The prefix holds exactly ten yearly ZIP64 archives: 1979, 1980, 1985, 1990, 1995, 2000, 2005, 2010, 2015 and 2019.
  - Their sizes run from 7,147,764,922 to 7,820,087,523 B, 74,247,465,015 B in total.
  - All were last modified on 2021-11-11.
  - S3 ETags, sizes and central-directory SHA-256 are pinned in `zip_archives.tsv`.
- License: the AWS Open Data Registry entry `datasets/noaa-ufs-marinereanalysis.yaml` says "NOAA data disseminated through NODD are open to the public and can be used as desired". NOAA requests attribution and forbids stating or implying endorsement. The entry's resource ARN is the exact bucket fetched.

## Shape and conversion

**Natural record.** One monthly CICE6 restart file, `YYYYMM0112/ctrl/iced.YYYY-MM-01-43200.nc`.
- Each is a 152,066,692-byte netCDF-3 CDF-1 file, stored with DEFLATE in the yearly archive at 18.9–27.7 MB compressed.
- One sample is the whole `aicen` variable in stored C order: 576,000 values.

**Selection.**
- Kept: central-directory names matching `^YYYYMM0112/ctrl/iced.YYYY-MM-01-43200.nc$`, which gives 12 per year in 1979–2015 and 8 in 2019 (January–August).
- Excluded:
  - the off-cycle 2019 `_save`, `_save_noda` and 2019-08-31 restarts;
  - the `noda` free run;
  - the `cice.res.nc`, `MOM.res.nc`, `DATM_*` and `ice.restart_file` members;
  - the sibling per-category CICE fields (`vicen`, `vsnon`, …), which share aicen's ice mask.

**Download (`download.sh`).**
- Fetches a 64 KiB suffix of each archive, then parses the ZIP64 EOCD and central directory. Both tables are re-derived from the live central directories and must byte-match `zip_archives.tsv` and `members.tsv`.
- Then range-GETs the local header plus a 7 MiB DEFLATE prefix for each member. Every 206 response must carry the pinned ETag and size.
- Total fetched: 852,137,020 B, with 0 prefix extensions.

**Build.**
- Inflates each prefix with raw zlib up to `begin + vsize`, both read from the member's own netCDF header (begin 23,042,692 in all 116).
- Requires:
  - dims ni=360, nj=320, ncat=5;
  - aicen dims (ncat, nj, ni), type NC_DOUBLE, vsize 4,608,000;
  - global attributes month = MM, mday = 1, sec = 43200.
- Byte-swaps big-endian doubles to little-endian, bit-exact. Nothing is masked, clipped or rounded.

**Forcing switch.** The data-atmosphere forcing changes from CFSR to GEFS. The archives' own DATM members show CFSR through 2000 and GEFS from 2005, which gives 72 CFSR and 44 GEFS samples. The ice model, grid, variable and representation are the same on both sides.

## Accepted output

| field | value |
|---|---|
| series | `cice6_aicen_category_ice_area_fraction_f64` |
| samples | 116 (12 × 9 years + 8 in 2019) |
| values per sample | 576,000 (5 × 320 × 360) |
| primary values | 66,816,000 |
| primary bytes | 534,528,000 |
| dtype | little-endian IEEE-754 float64 |
| zero share per sample | 0.801–0.866 (mean 0.826) |
| distinct values per sample | 77,118–114,522 |
| max category sum | 1.0000000000000002 |
| Strict v2 | STRONG; best_bf 5.58 (`zl.sparse_num`), gap +0.29%, nearest `hf_qualikiz_imas_jet_linear_growth_rate_f64` fdist 0.834 / d_bf 0.17 |

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I re-ran `verify.sh` and got errors=0. Its verifier is an independent ZIP/netCDF reader that re-derives every sample from the prefixes and requires byte equality.
- **Reproducibility:**
  - The download log (18:22–18:26) post-dates the last script edits (18:18–18:19).
  - `build.sh` reads only local prefixes.
  - No Python network code or credentials appear anywhere in the recipe.
- **Population:** I listed the S3 prefix myself. It holds exactly the ten pinned archives, and ETags and sizes are identical to `zip_archives.tsv`. The 116 samples are the complete regular-restart population.
- **Bytes:** I decoded 8 samples spanning 1979-01 to 2019-08 with `struct`.
  - Byte order: little-endian reads give sane fractions; the same bytes read big-endian give values around 1e57.
  - Range: all values are in [0,1], with no NaN, −0.0 or subnormals.
  - Precision: 0 float32-exact non-unit values, so these are genuine doubles, not widened float32. Only 0.0 and 1.0 repeat.
  - Per category: each of the 5 planes holds 12k–23k non-zeros. Non-zeros are skewed toward small ice-edge fractions, with a second mode near full cover.
- **Near-duplicates:**
  - Consecutive months share at most 54 identical non-zero positions out of about 100k.
  - The mean absolute difference over the ice union is 0.07–0.16.
  - All 116 SHA-256 digests are unique.
- **Fill warning (mode share 0.857, value 0.0):** justified.
  - 76.4% of positions are zero in all 116 samples: land and never-ice ocean on a global grid.
  - CICE restarts carry no fill value, so 0.0 is the physical no-ice state.
  - The remaining 85k–115k non-zero values per sample are full-precision state.
  - Precedent: the DSEC disparity judge accepted 81.6% native zeros.
- **Homogeneity:** CFSR and GEFS samples have matching statistics.

  | forcing | samples | mean zero share | mean distinct values |
  |---|---|---|---|
  | CFSR | 72 | 0.8245 | 101k |
  | GEFS | 44 | 0.828 | 99k |

  The seasonal cycle in zero share is mild (0.810 in December, 0.836 in March). The 1979-01 restart (istep1 = 12) is close to the initial condition but not degenerate.
- **Rights:** I fetched the registry YAML myself. The NODD License field covers the bucket ARN that the recipe fetches.
- **Novelty:**
  - `novelty.py --url` crashes on a malformed URL elsewhere in the corpus (tooling issue). A manual grep of `datasets/`, the registry, the ledger and the audit for `rnrmarine`, `ng-godas` and `noaa-ufs` finds only this candidate.
  - `--terms`, `--type`, `--instrument` and `--archive` find no comparable 64-bit material locally or downstream.

# Argo GDAC AOML APEX (Argos) Rtraj JULD float64 development

## Outcome

Accepted `argo_gdac_aoml_apex_rtraj_measurement_juld_f64`. Each sample is the full measurement-event time history (`JULD`) of one Argo float. The floats are Argos-positioned Teledyne Webb APEX floats (Argo profiler type 846) processed by the AOML data assembly centre. The values come from the floats' real-time trajectory files (`<wmo>_Rtraj.nc`).

This family is distinct from the accepted `argo_gdac_ctd_profiles_f32` recipe on three counts:

- **Files:** that recipe reads profile files (`*_prof.nc`); this one reads trajectory files.
- **Quantity:** that recipe holds CTD pressure, temperature and salinity; this one holds the times of cycle events and Argos satellite fixes.
- **Width:** 32-bit there, 64-bit here.

The corpus already has other float64 event-time families, such as neural spike times, so this is new content in a known modality rather than a new modality.

## Source and rights

- **Source:** the official Argo GDAC node at Ifremer, `https://data-argo.ifremer.fr/dac/aoml/<wmo>/<wmo>_Rtraj.nc`.
- **Selection:** discovery started from the GDAC trajectory index snapshot `20261219150957` (sha256 `b3122134…dbe`). It kept the 1,634 AOML/846 Rtraj rows with `date_update` before 2026-01-01. One 24 KiB header probe per file then kept 923 files and rejected 571 GPS/Iridium files and 140 files with fewer than 1,000 records.
- **Download:** 923 files, 663,781,848 bytes.
- **Pinning:** Argo publishes no upstream checksums. Each file is pinned in `download_plan.tsv` by exact size, `numrecs`, `FORMAT_VERSION`, `PLATFORM_NUMBER` and in-file `DATE_UPDATE`. A per-file SHA-256 lock is recorded at download time, and `build.sh` and `verify.sh` enforce it.
- **Licence:** argo.ucsd.edu/data/acknowledging-argo says "Argo data are freely available without restriction" and requests acknowledgement. The SEANOE Global GDAC snapshot (doi:10.17882/42182), which is the full `dac/` tree, links CC BY 4.0. The accepted Argo CTD recipe uses the same licence block.

## Shape and conversion

- **Natural record:** one float's real-time trajectory file.
- **Sample:** `JULD` over `N_MEASUREMENT` in file order, with `_FillValue` 999999.0 slots dropped and counted.
- **Decoding:** a pure-stdlib classic netCDF-3 reader (`scripts/nc3.py`) reads the native big-endian `NC_DOUBLE` value at `begin + r*recsize`. Values are written little-endian `<d` with no scaling, sorting or dedup.
- **Schema checks:** files whose units are not exactly `days since 1950-01-01 00:00:00 UTC`, or whose fill value differs, are rejected.
- **Event codes:** the kept values are launch (code 0), descent start (700), first and last Argos message (702/704) and Argos location fixes (703).
- **No QC:** JULD_QC is not applied. Real-time artifacts are kept as published, including one value of -9696.26 days (1923) in float 1900955.
- **Auxiliary series:** int32 `MEASUREMENT_CODE`, aligned 1:1 with the primary. It does not count toward acceptance.
- **Floor:** files with fewer than 1,000 non-fill values are excluded (123 files, listed in `filtered/<id>/ingest_stats.json`).

## Accepted output

| Item | Value |
|---|---|
| Files validated | 923 |
| Files excluded (fewer than 1,000 non-fill values) | 123 |
| Primary samples | 800 |
| Primary values | 2,234,657 |
| Primary bytes | 17,877,256 |
| Minimum sample | 1,000 values |
| Median sample | 2,439.5 values |
| Maximum sample | 9,103 values |
| Fill slots dropped in emitted files | 1,797,131 of 4,031,788 records |
| Auxiliary MEASUREMENT_CODE | 800 samples, 8,938,628 bytes |

- **Measurement-code mix:** 703 = 1,732,793; 700 = 167,023; 702 = 167,026; 704 = 167,015; 0 = 800.
- **Aggregate decoded SHA-256:** `1a238f139530d6f4ce0fb39de7372a7872944bd832e31db581f265b7181ef0fc`
- **Strict v2:** verdict OK. best_bf 3.23x (top op `zl.delta_int`), gap_pct 8.5. The nearest family is `local:jpl_gnssro_cosmic1_l1b_excess_phase_f64` at fdist 0.298 (d_bf 0.58). There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Reproducibility:** I ran `verify.sh` and it passed: 800 verified, 123 excluded. `build.sh` and `verify.sh` read only local files. The scripts contain no credentials.
- **Independent decode:** I wrote a separate netCDF-3 header and record parser in `/tmp/autocollect/<id>/`. For 12 randomly chosen source files, the fill-filtered JULD and MEASUREMENT_CODE values matched the emitted samples exactly.
- **Width honesty:** only 77 of 2,234,657 values are float32-exact, and the trailing-zero mantissa bits sit mostly in the 0–3 range. This is genuine float64, not a widened float32.
- **Value range:** values run from 19,232 to 26,752 days (2002 to 2023), apart from the one documented outlier. The share of distinct values per file ranges from 0.965 to 1.0.
- **Deltas:** 1.35 M are under 1 h (Argos-pass fixes), 647 k under 1 day, and 166 k of 1 day or more (cycle gaps). 0.5% are exact repeats and 1.25% are negative.
- **Provenance:** JULD_STATUS is 4 (satellite-determined) for the 703/702/704 values and 2 or 3 (transmitted by the float, or computed from transmitted data) for the 700 values. Only the launch time is estimated (status 1).
- **Real-time artifacts:** about 0.05% of values carry JULD_QC=4, and about 9.5% of descent-start times precede the previous last-message time. These are natural real-time errors kept as published, not defects of the recipe.
- **Homogeneity:** every file has the same event-code mix, and park-phase lattice codes make up 0%. Format versions are 3.1 (904 files) and 3.2 (19 files).
- **Novelty:**
  - `novelty.py --terms` found no trajectory or JULD family locally, in the registry, the ledger or downstream.
  - The three breadth keys have no matches.
  - `novelty.py --url` crashes on a malformed URL elsewhere in the corpus, so I grepped hosts by hand. `data-argo.ifremer.fr` is used only by the f32 CTD-profile recipe, which reads different files.
- **Rights:** I opened the Argo acknowledgement page ("freely available without restriction") and the SEANOE record (CC BY 4.0).
- **Documentation nit, not blocking:** the README's "1,797,131 fill slots out of 4,217,593 records" counts records from all 923 files. The 800 emitted files hold 4,031,788 records.

# Argo GDAC AOML APEX (Argos) Rtraj measurement times JULD float64

This recipe collects the trajectory event times `JULD` from Argo real-time
trajectory files (`<wmo>_Rtraj.nc`). It is limited to Teledyne Webb APEX floats
(Argo profiler type 846) that use Argos positioning and are processed by the
AOML data assembly centre. Each sample is one float's complete measurement-time
history, as native float64 days since 1950-01-01 UTC. The samples are in file
order, with the `_FillValue` (999999.0) slots removed.

For these floats the kept times are:

- the launch time (MEASUREMENT_CODE 0)
- the descent start (700)
- the first and last Argos message times (702, 704)
- the times of all Argos satellite location fixes (703), most of the values.

All of these are clock or satellite-system times. None are nominal schedule
values.

## Scope and homogeneity

- Only the AOML DAC, profiler type 846 (`WMO_INST_TYPE`/`PLATFORM_TYPE` APEX),
  `POSITIONING_SYSTEM = ARGOS`, format 3.1/3.2.
- AOML/846 floats that use GPS/Iridium positioning are excluded. Their files
  are dominated by hourly park-phase samples (MEASUREMENT_CODE 290) on a
  nearly nominal 3600 s lattice. That is a different compression regime: a
  probe measured zlib 2.2-2.5x and xz 3.5-4.6x, against zlib 1.2-1.28x and xz
  1.59-1.66x for Argos files.
- Other DACs are excluded. Coriolis ARVOR files, for example, put park samples
  on a 3 h lattice.
- Only the stable population is used: index `date_update` before 2026-01-01.
  The 2,238 AOML/846 Rtraj files with a 2026 `date_update` (2026
  reprocessing waves) are excluded.
- Files with fewer than 1,000 measurement records are skipped at discovery.
  `build.sh` also drops any file with fewer than 1,000 non-fill JULD values,
  and lists the dropped files in `filtered/<id>/ingest_stats.json`.

Discovery (`discover.sh` → `scripts/discover.py`) started from GDAC index
snapshot `20261219150957`. It found 1,634 pre-2026 AOML/846 Rtraj rows. One
24 KiB range probe per file kept 923 files (663,781,848 bytes) and rejected
571 GPS files and 140 files with fewer than 1,000 records. The result is pinned
in `download_plan.tsv`, with the path, the index and in-file `DATE_UPDATE`, the
exact size, `numrecs` and `FORMAT_VERSION`.

## Integrity

The Argo index publishes no checksums, and GDAC files are rewritten in place.
`download.sh` therefore checks each file against the plan:

- the exact size
- the `CDF` magic

`scripts/argo_traj.py validate-download` then checks, for each file:

- the classic netCDF header parse
- the pinned `numrecs`, `FORMAT_VERSION`, `PLATFORM_NUMBER` and `DATE_UPDATE`
- APEX/846/AO/ARGOS
- JULD is a `NC_DOUBLE` record variable whose units are exactly
  `days since 1950-01-01 00:00:00 UTC` and whose `_FillValue` is 999999.0
- MEASUREMENT_CODE is a `NC_INT`.

It then writes `downloads/<id>/sha256_lock.tsv`. `build.sh` and `verify.sh`
refuse local files that do not match the lock. If an upstream file was
rewritten after the plan was pinned, the download fails with a clear message
rather than silently changing scope.

## Conversion

`scripts/nc3.py` is a pure-stdlib netCDF-3 reader. It handles:

- CDF-1 and CDF-2 (64-bit offsets); CDF-5 and HDF5 are rejected
- streaming `numrecs` 0xFFFFFFFF
- the record stride: the sum of record-variable `vsize`, or the unpadded size
  when there is only one record variable.

It was self-tested on synthetic files covering all these cases. JULD is read
as `>d` at `begin + r*recsize` and written as `<d` unchanged. `verify.sh`
re-reads the JULD and MEASUREMENT_CODE slots directly from each source file and
compares them with the emitted bytes, the index (counts, `fill_dropped`,
min/max of the stored values) and the manifest totals. It also rejects
constant or duplicate samples and checks the floors.

An auxiliary int32 series stores MEASUREMENT_CODE, aligned 1:1 with the kept
JULD values. It is bookkeeping only and does not count toward acceptance.

## Run

```bash
bash staging/argo_gdac_aoml_apex_rtraj_measurement_juld_f64/download.sh
bash staging/argo_gdac_aoml_apex_rtraj_measurement_juld_f64/build.sh
bash staging/argo_gdac_aoml_apex_rtraj_measurement_juld_f64/verify.sh
```

Logs go to `.data/logs/argo_gdac_aoml_apex_rtraj_measurement_juld_f64/`.

## License

The Argo page states: "Argo data are freely available without restriction.
However, to track uptake and impact, we ask that where Argo data are used in a
publication or product, an acknowledgement be given."
(https://argo.ucsd.edu/data/acknowledging-argo/). Cite: Argo (2000). Argo
float data and metadata from Global Data Assembly Centre (Argo GDAC). SEANOE.
https://doi.org/10.17882/42182

## Novelty

The nearest local family is `argo_gdac_ctd_profiles_f32`, which uses
different files (`*_prof.nc`), a different quantity (PRES/TEMP/PSAL) and a
different width. No trajectory-file or JULD recipe exists in `datasets/`,
`attempts/` or `pipeline/candidates.tsv`.

An early Strict v2 gate ran on 6 probe Argos files and returned verdict OK.
The nearest neighbour was `tr_train:jpl_cad_jd` at fdist 0.267, with d_bf 0.67
and best_bf 3.68x, against 1.88x for that family. The next neighbours were
COSMIC-1 excess phase and Exploris m/z, at fdist 0.34 and above. There were no
clones.

## Realized output (build 2026-12-20)

- 923 files downloaded (663,866,296 bytes on disk, including the lock and logs).
  800 samples emitted; 123 files had fewer than 1,000 non-fill JULD values and
  were dropped (listed in `filtered/<id>/ingest_stats.json`).
- Primary: 2,234,657 float64 values, 17,877,256 bytes. Per file: median 2,439.5
  values, min 1,000, max 9,103. 1,797,131 fill slots dropped out of 4,217,593
  records.
- MEASUREMENT_CODE mix of the kept values: 703 (Argos fixes) 1,732,793; 700
  167,023; 702 167,026; 704 167,015; 0 800. The park-phase codes
  (290/296-298/301) make up 0% of the values.
- One kept value lies outside 1990-2030: -9696.26 days (1923), a descent-start
  time (code 700) in float 1900955. It is a real-time encoding error, kept as
  published under the no-QC policy.
- Strict v2 (`zlsim.py gate` on the full output): verdict OK, no redundant
  series and no sibling clones. best_bf 3.23x (top op `zl.delta_int`). Nearest
  neighbours: COSMIC-1 excess phase f64 (fdist 0.298, d_bf 0.58), PRIDE
  Exploris MS1 m/z (fdist 0.316, d_bf 0.012, c_top3 0.25), `tr_train:jpl_cad_jd`
  (fdist 0.322, d_bf 0.54), Allen Neuropixels spike times (fdist 0.375,
  d_bf 0.003). All neighbours are at fdist at least 2x the 0.15 threshold.

## Caveats

- Primary volume is modest: about 2.2 M values (17.9 MB) behind a 664 MB
  download. The record variables are interleaved, so only about 3% of each
  file is JULD and range fetches are impractical.
- Real-time files: times are not delayed-mode QC'd, and duplicate or slightly
  non-monotone Argos fix times occur as published (including the one 1923
  outlier noted above).

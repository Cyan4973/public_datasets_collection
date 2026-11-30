# GMN meteor trajectory and orbit solutions 2019-2022 (float64)

Per-meteor solutions from the [Global Meteor Network](https://globalmeteornetwork.org/data/)
(GMN). Low-light RMS video cameras observe each meteor from several stations, and
the WMPL solver triangulates its trajectory, radiant and heliocentric orbit. GMN
publishes the results as semicolon-separated monthly trajectory-summary tables
with 86 columns. This recipe takes the 48 monthly tables 2019-01..2022-12
(670,144,070 bytes at the 2026-11-30 probe) and emits **14 physical columns as
float64**, one sample per column per month (672 samples).

## License

The GMN data page (https://globalmeteornetwork.org/data/) says: "All high-level Global
Meteor Network data products (radiants, orbits, magnitudes and masses) are public
and are updated every 6 hours." and "The data are released under the CC BY 4.0
license", linking to the CC BY 4.0 deed. `download.sh` re-fetches the page and stops
if this statement is missing. To attribute, cite the web site and Vida et al. 2021,
MNRAS 506, 5046 (arXiv:2107.12335).

## Kept columns (series)

| series | GMN column | unit | decimals |
|---|---|---|---|
| beg_julian_date_tdt_f64 | Beginning Julian date (TDT) | day | 12 |
| ra_geo_deg_f64 | RAgeo | deg | 5 |
| lam_geo_deg_f64 | LAMgeo | deg | 5 |
| lam_hel_deg_f64 | LAMhel | deg | 5 |
| semi_major_axis_au_f64 | a | AU | 6 (exponent form when abs(a) >= 1000) |
| inclination_deg_f64 | i | deg | 6 |
| arg_perihelion_deg_f64 | peri | deg | 6 |
| asc_node_deg_f64 | node | deg | 6 |
| ra_app_deg_f64 | RAapp | deg | 5 |
| radiant_azimuth_deg_f64 | Azim +E of N | deg | 5 |
| lat_beg_deg_f64 / lon_beg_deg_f64 | LatBeg / LonBeg | deg | 6 |
| lat_end_deg_f64 / lon_end_deg_f64 | LatEnd / LonEnd | deg | 6 |

### Why these columns and not others

The goal is a float64 family that is honest about width. I measured three probe
months (201901 in full, plus the first 2 MB of 202108 and of 202212). For each
numeric column, I checked whether the published decimal text survives storage
as float32.

- **Dropped because always float32-exact (100% in the probes):** DECgeo, BETgeo,
  Vgeo, BEThel, Vhel, e, q, n, TisserandJ, DECapp, Elev, Vinit, Vavg, HtBeg, HtEnd,
  Peak Ht, Duration, Peak AbsMag, F, Mass, Qc, MedianFitErr. These columns have
  at most 7 significant digits or 3-significant-digit exponent forms. Storing them
  as f64 would be a widening mirror.
- **Dropped as closed-form re-expressions of other columns:** Pi (= peri + node),
  Q (= a(1+e)), T and n (functions of a), the anomalies f and M (M and T are `None`
  for hyperbolic orbits), b, App LST (a function of JD and longitude), and Sol lon
  (solar longitude, a function of the beginning JD only; the 2026-11-30 judge
  review interpolated it from JD neighbours with a median residual of 3.5e-7 deg,
  below its 1e-6 print step).
- **Dropped as proxies or metadata:** the trajectory ID, UTC string, IAU number
  and code, FOV booleans, station count and station list.
- **Dropped:** every sigma (`+/-`) column.

Share of values that need float64 (they do not survive a float32 round trip),
measured on the full built output (721,921 rows, 48 months; `verify.sh` prints
these): JD 100%, peri 84.3%, node 79.0%, lat 65.7%, i 55.0%,
lon 44.6-44.7%, RAgeo/RAapp 22.4%, LAMhel 22.0%, LAMgeo 19.2%, azimuth 19.0%,
**a 7.6%**. The same full-data pass confirmed that every dropped measured
column listed above is float32-recoverable in 100% of rows. The semi-major
axis is the weakest case: most values have 7 or fewer significant digits, and only values
with abs(a) >= 10 AU carry 8-9 digits. I keep it because it is the defining
orbital element, but a judge may reasonably drop it. `verify.sh` fails any series
in which fewer than 2% of values need float64.

Hyperbolic solutions (e >= 1) have **negative a**. When abs(a) >= 1000 AU the source
prints a in `%.2e` form (e.g. `-3.39e+03`, `1.17e+03`). Both are kept as published,
with no sentinels. In the realized output, 57,537 of 721,921 values (8.0%) are
negative, 1,382 have abs(a) >= 1000 AU, and the range is -1.83e6 to 1.56e6 AU.

## Natural record and layout

One natural record is one calendar month's trajectory-summary table. Each series
gets one sample per month, `samples/<id>/<series>/YYYYMM.bin`, holding raw
little-endian float64 values in source row order (ascending beginning JD). All 14
series of a month cover the same set of meteors, in the same order. The months
2019-01..2019-07 hold about 500 to 2,000 meteors each, and later months about
5k to 45k.

Realized output from the 2026-11-30 download: 721,921 meteors, 0 rows dropped,
672 samples, 5,775,368 bytes per series, and 80,855,152 bytes in total. The
median sample holds about 11.2k values, and the largest month is 2022-10 with
48,360 meteors.

## Missing values

A data row is dropped from **all** series when any of the 14 kept tokens is
`None`, blank, nan or inf, or cannot be parsed. Build and verify both stop with an
error if more than 5% of a month's rows are dropped. Values out of range (angles
outside 0-360 or ±90/±180, inclination outside 0-180, JD outside the month ±1 day)
are fatal. The 2026-11-30 build dropped 0 of 721,921 rows.

## Upstream drift

GMN regenerates the summaries. Files 2019-10..2022-12 were rewritten on
2026-10-30, while 2019-01..2019-09 have been unchanged since 2023-06-16. No frozen
snapshot exists (Zenodo holds only event-specific GMN records). For this reason
`download.sh` does not pin SHA-256 and instead validates structure:

- header column names and units must match the pinned 86-column schema;
- every row must have 86 fields, and each file at least 300 rows;
- at most 0.1% of rows may have a UTC month outside the file's month;
- kept columns must be finite and in range;
- each file's size must stay within 0.7x-1.5x of the probe-time Content-Length
  (`resources.tsv`).

It writes each file's SHA-256 and its "Summary generated on" stamp to
`downloads/<id>/fetched_checksums.tsv` for provenance. A resumed transfer that
spans an upstream regeneration usually breaks a row; when a file fails
validation it is deleted and fetched again once. After a fresh download, the
manifest's `total_size_bytes` may change; `sample_count` (672) does not.

## Scripts

- `download.sh` fetches the license page and the 48 monthly files using
  `curl -C -` with `--speed-limit` and `--speed-time`, then validates each file
  with `scripts/gmn_traj.py validate`.
- `build.sh` runs `scripts/gmn_traj.py build`, which writes the samples,
  `index/<id>/samples.jsonl` and `filtered/<id>/build_stats.json`.
- `verify.sh` runs `scripts/verify_gmn.py`, an independent parser that finds
  columns by their header name and unit. It re-derives every sample byte for
  byte, then checks the index fields, sha256 and min/max, equal per-month lengths,
  non-constant samples, at least 1000 distinct values per series, the share of
  values that need float64, and the manifest totals.

Logs are written to `${DATA_DIR:-.data}/logs/gmn_meteor_trajectory_orbit_summary_f64/`.

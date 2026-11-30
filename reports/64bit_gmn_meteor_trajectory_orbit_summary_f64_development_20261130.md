# GMN meteor trajectory and orbit solutions float64 development

## Outcome

Accepted `gmn_meteor_trajectory_orbit_summary_f64` after one repair cycle.

The family collects per-meteor solutions from the Global Meteor Network (GMN). GMN's RMS low-light video cameras observe each meteor from several stations, and the WMPL trajectory solver triangulates it. The kept quantities are:
- geocentric, heliocentric and apparent radiant coordinates;
- the heliocentric orbital elements a, i, peri and node;
- the begin and end geodetic latitude and longitude;
- the beginning Julian date (TDT).

No GMN or meteor-orbit family exists locally or downstream at any width. The nearest local type, `space_event_catalog` (jpl_close_approaches, DONKI CME/flare), holds small-body close approaches and space-weather events, not per-meteor trajectory solutions.

**Repair round 1.** It dropped `sol_lon_deg_f64`. Solar longitude is the Sun's ecliptic longitude at the meteor time, a function of the beginning JD alone: interpolated from its JD neighbours, it leaves a median residual of 3.5e-7 deg, below its 1e-6 print step. The same round corrected the JD-resolution statement (2^-31 day, about 40 µs at JD 2.46e6) and the missing-value text.

## Source and rights

- **Source:** https://globalmeteornetwork.org/data/traj_summary_data/monthly/, the 48 files `traj_summary_monthly_201901.txt` .. `traj_summary_monthly_202212.txt`.
- **Downloaded bytes:** 670,144,070 (probe 2026-11-30).
- **License:** CC BY 4.0. The GMN data page says: "All high-level Global Meteor Network data products (radiants, orbits, magnitudes and masses) are public ... The data are released under the CC BY 4.0 license." Its "GMN data" link points to `traj_summary_data/`, the exact directory used. `download.sh` re-checks the statement on every run.
- **Citation:** the GMN web site and Vida et al. 2021, MNRAS 506, 5046.

**Upstream drift.** GMN regenerates the files: 2019-10..2022-12 were rewritten 2026-10-30, while 2019-01..09 have been unchanged since 2023-06-16. No frozen snapshot exists, so SHA-256 is recorded for information only. Acceptance instead relies on structural validation:
- the pinned 86-column name and unit header;
- 86 fields on every row;
- a row-count floor;
- UTC-month consistency;
- finite, in-range kept columns;
- a 0.7×-1.5× size band around the probe-time size.

`sample_count` (672) is fixed; `total_size_bytes` may drift after a fresh download.

## Shape and conversion

One natural record is one monthly trajectory-summary table. Each kept column of each month is one sample of little-endian IEEE-754 float64, in source row order (ascending beginning JD). Each decimal token is parsed once with `float()`.

A row is dropped from all 14 series if any kept token is None, blank or non-finite. More than 5% dropped in a month is fatal, and so is any out-of-range value. 0 of 721,921 rows were dropped.

Excluded columns:
- columns that always survive float32 (DECgeo, Vgeo, e, q, heights, magnitudes, mass and others);
- closed-form re-expressions (Pi, Q, T, n, f, M, b, App LST, Sol lon);
- proxies (trajectory ID, UTC string, IAU code, FOV flags, station count and list);
- every sigma column.

| series | column | unit | decimals | needs float64 |
|---|---|---|---|---|
| beg_julian_date_tdt_f64 | Beginning Julian date | day (TDT) | 12 | 100% |
| ra_geo_deg_f64 | RAgeo | deg | 5 | 22.4% |
| lam_geo_deg_f64 | LAMgeo | deg | 5 | 19.2% |
| lam_hel_deg_f64 | LAMhel | deg | 5 | 22.0% |
| semi_major_axis_au_f64 | a | AU | 6 / %.2e | 7.6% |
| inclination_deg_f64 | i | deg | 6 | 55.0% |
| arg_perihelion_deg_f64 | peri | deg | 6 | 84.3% |
| asc_node_deg_f64 | node | deg | 6 | 79.0% |
| ra_app_deg_f64 | RAapp | deg | 5 | 22.4% |
| radiant_azimuth_deg_f64 | Azim +E of N | deg | 5 | 19.0% |
| lat_beg_deg_f64 / lon_beg_deg_f64 | LatBeg / LonBeg | deg | 6 | 65.7% / 44.7% |
| lat_end_deg_f64 / lon_end_deg_f64 | LatEnd / LonEnd | deg | 6 | 65.7% / 44.6% |

## Accepted output

- **Monthly tables:** 48 (2019-01..2022-12)
- **Meteors:** 721,921 (0 dropped)
- **Primary series:** 14 float64
- **Primary samples:** 672 (48 per series)
- **Primary values:** 10,106,894 (721,921 per series)
- **Primary bytes:** 80,855,152 (5,775,368 per series)
- **Sample size:** smallest 537 values (2019-03), median 11,234, largest 48,360 (2022-10). Only 2019-01, 2019-03 and 2019-04 have fewer than 1,000 values (the early, small network).
- **Breadth (zlsim):** OK. Nearest distances are 0.043-0.077. The two below 0.05 (lat_beg 0.0487, lat_end 0.043, vs downstream `sao_sdec0_sharded`) have compression loss 0.42, so they are not compression-equivalent.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I ran it myself and it passed in 72 s. It re-derived all 672 samples byte for byte with its independent header-name parser, and checked index sha256, min/max, equal lengths, distinct counts, the float64-need share (at least 2%) and the manifest totals.
- **Sample tree:** exactly 14 series directories under samples/; the stale sol_lon samples are gone.
- **Bytes** (struct, months 201901, 202008 and 202212, all series):
  - Every series stays inside its unit range, and JD is strictly ascending.
  - No float64 value has its low 32 bits all zero; these are decimal-parsed values, not widened float32.
  - The largest single-value share is at most 0.0018 (one value in 564).
  - Across all 48 months, every JD falls inside its UTC month and no JD repeats.
- **Redundancy** (202001 source, 7,539 rows):
  - LAMgeo vs a J2000 rotation of (RAgeo, DECgeo): median residual 4.9e-4 deg.
  - Azimuth vs (RAapp, DECapp, App LST, LatBeg): median 1.0e-4 deg.
  - Node vs sol_lon (or sol_lon+180): median 2.2e-3 deg.
  - All of these are well above the 1e-5 / 1e-6 print steps, so none is a print-precision re-expression. Pi = peri + node holds exactly and is correctly excluded.
- **Rights:** I read the downloaded GMN data page. The CC BY 4.0 grant covers the radiant and orbit products, and its "GMN data" link targets `traj_summary_data/`. No credentials appear in any script, and no personal fields are emitted.
- **Novelty:**
  - `novelty.py --url` matches only this candidate.
  - Terms, the registry and downstream show no meteor-orbit material.
  - `--type/--instrument/--archive` returns 0 matches.
  - MPC / asteroid / orbital-element terms find only jpl_cad_* close approaches.
- **Precedent:** the JD event-time series as primary is consistent with accepted event-time families (`jpl_cad_jd`, Fermi GBM photon arrival times, DANDI spike times).
- **Residual caveats, all documented:**
  - `a` is the weakest float64 case (7.6%) and has heavy, signed tails.
  - The begin and end positions are strongly correlated pairs.
  - The radiant coordinate series are physically related, though not closed-form.

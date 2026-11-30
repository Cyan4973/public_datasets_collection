# Global Meteor Network (GMN) Multi-Station Meteor Trajectory and Heliocentric Orbit Solutions: Monthly Trajectory Summary Tables 2019-2022, Float64

- Candidate id: `gmn_meteor_trajectory_orbit_summary_f64`
- Width: float64
- Quantity: Per-meteor physical solutions from triangulated multi-station video (WMPL solver). Kept as separate series, one column each: beginning Julian date (TDT, 12 decimals); solar longitude; geocentric and apparent radiant RA/Dec, ecliptic radiant and geocentric/heliocentric velocity (km/s); heliocentric orbital elements a (AU), e, i, peri, node, q, Q, Tisserand; begin/end geodetic latitude, longitude and height (km); initial and average velocity; peak absolute magnitude and photometric mass (kg). Fixed-decimal text values, typically 7-12 significant digits, decoded to float64.
- Source: https://globalmeteornetwork.org/data/traj_summary_data/monthly/
- Resources: https://globalmeteornetwork.org/data/traj_summary_data/monthly/, https://globalmeteornetwork.org/data/traj_summary_data/monthly/traj_summary_monthly_202001.txt, https://globalmeteornetwork.org/data/
- License: CC BY 4.0
- License evidence: https://globalmeteornetwork.org/data/
- License quote: All high-level Global Meteor Network data products (radiants, orbits, magnitudes and masses) are public and are updated every 6 hours. The data are released under the CC BY 4.0 license
- Natural record: One monthly trajectory-summary file (all meteors solved in that calendar month) = one sample per kept column. The suggested pinned scope is the 48 months 2019-01..2022-12, about 10k-40k+ meteors per month.
- Estimated samples: 48
- Estimated primary values: 17,000,000
- Estimated download bytes: 640,000,000
- Estimated primary bytes: 136,000,000
- Decode path: Semicolon-separated text. Skip '#' header lines (86 columns, header names on two lines), split on ';', strip, parse the chosen numeric columns with float(), and map 'None' or blank to a documented missing policy (drop row or NaN-free filter per column). Write '<d' per column per month. Pure stdlib.
- Novelty kind: new_source
- Measurement type: meteoroid_trajectory_orbit_solutions
- Instrument line: GMN RMS low-light video cameras, multi-station triangulation (WMPL trajectory solver)
- Archive collection: globalmeteornetwork.org/data traj_summary_data
- Novelty evidence: novelty.py --url for the monthly dir: no URL match. Terms meteor, meteoroid, radiant and 'global meteor' match only unrelated weather recipes and GLM. The same type, space_event_catalog, holds only baseline jpl_close_approaches (64-bit) and DONKI CME/flare catalogs (32-bit, sparse event lists), none at the per-object trajectory or orbit-solution level with millions of rows. No GMN or meteor-orbit family exists locally or downstream.
- Homogeneity: One network, one camera class (RMS video) and one solver/pipeline version family. Each series is a single column with one unit, and months differ only in count. Exclude IDs, IAU codes, UTC strings, FOV booleans, station counts and lists (proxies), and keep the sigma columns out unless separately justified. The fixed decimal precision of each column is stable across files.
- Risks: Monthly files are regenerated every few hours or days (2020-01 Last-Modified 2026-10-30), so byte checksums drift: pin row counts and value ranges loosely and validate structurally, or pin the yearly files. Download-to-kept ratio is about 4.5:1 (text, many columns dropped), with large absolute kept signal. Decimal-text values have f64 honesty: several columns need more than 7 significant digits (JD to 12 decimals, lon to 6 decimals), but some (Vgeo to 5 decimals, mass with 3 significant digits) are short, so the builder should drop columns whose values round-trip through float32. zlsim could pair some columns with downstream jpl_cad_* catalog columns, but the gate rejects only if every series is redundant, and the JD and solar-longitude series are distinctive.
- Probe evidence: Listing of monthly/: 96 files 2018-12..2026-11, 5.55 GB total, 2019-2022 about 640 MB (yearly files 44M/111M/187M/297M). HEAD of traj_summary_monthly_202001.txt: 6,999,377 B, Accept-Ranges bytes. A 12 KB range of 201901 showed the 86-column header and a full row (JD 2458484.655843813438, RAgeo 82.06117, Vgeo 16.32928, a 2.639062 AU, e 0.684078, LatBeg 35.150884, HtBeg 96.4426, Mass 1.07e-03). CC BY 4.0 statement on /data/.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_64bit/scout.20261130_075035_118961.jsonl`).

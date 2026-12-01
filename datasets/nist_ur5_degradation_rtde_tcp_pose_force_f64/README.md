# NIST UR5 robot-arm degradation runs: controller actual TCP pose (float64)

The dataset id keeps the candidate name (`..._tcp_pose_force_f64`), but only
the **pose** is emitted. The wrench was dropped; see "Scope decisions".

## Source

- NIST Engineering Laboratory, "Degradation Measurement of Robot Arm Position
  Accuracy" (Guixiu Qiao), doi:10.18434/M31962, RMM ark:/88434/mds11fxs51,
  ediid 754A77D9DA1E771AE0532457068179851962, version 1.0.0.
- Landing page:
  https://www.nist.gov/el/intelligent-systems-division-73500/degradation-measurement-robot-arm-position-accuracy
- License: NIST open license, https://www.nist.gov/open/license. This is
  declared in the RMM record, and `download.sh` re-checks it. It covers US
  Government work not subject to US copyright, plus a worldwide
  non-exclusive grant to "print, publish, prepare derivative works and
  distribute the NIST data".

A UR5 (CB3) runs one preprogrammed trajectory that approaches and stops at
random workspace locations. There are 18 runs:
- warm (non-cold-start) runs: {half, full} speed × {1.6 lb, 4.5 lb} payload
  × 3 replicates;
- cold-start runs: {half, full} speed × 4.5 lb × 3 replicates.

The controller's real-time outputs were logged every 8 ms. Each run is one
CSV-named text file, 9.2 to 15.1 MB, 220,364,905 bytes in total. Each line is
the Python repr of a 13-tuple of lists with CRLF line ends:
`([time], [6 target_q], [6 actual_q], ..., [6 tcp_pose], [6 tcp_force], [6 temps])`.

`ur5testresult_header.xlsx` names the groups. Columns BD-BI are
`ROBOT_CARTESIAN_COORD_TOOL (x,y,z,rx,ry,rz)`, group 10, type double.
Columns BJ-BO are `ROBOT_TCP_FORCE`, group 11.

The card claimed the full-speed 1.6 lb replicate 1 was missing. It is not: it
is linked as `/document/ur5testresultfullspeedpayload16lb1csv-0`, which
serves `ur5testresult_fullspeed_payload1.6lb_1_1.csv`. All 18 runs are
collected. NIST provides no checksums, so `sources.tsv` pins each file's
size and the sha256 recorded at the first download (2026-11-30); re-runs of
`download.sh` and `verify.py` enforce both.

Not used: the deviation workbook, which holds the external 7-D measurement
results (8 KB of aggregates). Also not used, as the screener instructed: the
separate NIST workcell UR5RTDE/UR3RTDE recordings (mds2-2361), which belong to
a different experiment.

## Output

Series `tcp_pose` (primary, float64 little-endian) has one sample per run,
`samples/<id>/tcp_pose/<run_id>.bin`:
- shape `[rows, 6]`, row-major: x, y, z (m) and rx, ry, rz (rad);
- every row in file order, 6,487 to 10,440 rows per run (median 8,508);
- realized: 18 samples, 921,948 values, 7,375,584 bytes.

The values are the controller's doubles. Python's float repr round-trips
exactly, and the probe found 0% float32-exact values and about 99.9% distinct
values.

## Scope decisions

- **ROBOT_TCP_FORCE dropped.** A zlsim gate pre-check on 13k probe rows (8
  ranges from 8 runs) gave these results:
  - `tcp_wrench`: redundant. MACE MLP weights at distance 0.033 with 1.6%
    loss; GRAVITY closure phase at distance 0.043 with 0.2% loss. Own ratio
    1.16.
  - `tcp_pose`: OK. Nearest family is GMN meteor longitudes at distance
    0.047, but cross-compression loss is 27%. Own ratio 1.41.

  Following the screener, the redundant series is dropped rather than padded.
  On the full build, `zlsim.py gate` returns OK (not STRONG) for `tcp_pose`:
  own ratio 1.48; nearest family is the MINFLUX kinesin localization xy
  (f64) at distance 0.048 with 7.8% loss, then the MRO bus angular rate at
  0.069 with 7.0% loss.
- Not emitted:
  - actual current, control current and joint temperatures: widened float32
    (100% float32-exact in the scout probe).
  - All joint-space groups: target/actual joint positions, velocities,
    accelerations, torques and target current. The screener scoped this
    recipe to the Cartesian TCP outputs. The joint positions are logged in
    degrees, a logger-side conversion of the controller's radians (the card
    reports about 17% of actual_q being float32-exact in radians).
  - ROBOT_TIME: a strict 8 ms grid, checked but not emitted.

  Correction to the card: the card calls the velocity groups zero and
  target_q low-entropy. In 12,934 probe rows, target_qd is non-zero in 8,082
  rows and actual_qd in 12,019, and target_q has 42,634 distinct values. So
  these groups are left out only for scope, not because they are degenerate.
  They could be a separate joint-space extension if the judge wants one.
- The lanes mix m and rad, but they form the controller's single 6-vector
  record. Every run uses the same robot, trajectory and software, and only
  the experiment's design factors vary.

## Scripts

- `download.sh` does the following:
  - checks the RMM record (license, accessLevel, title, doi);
  - fetches the header xlsx (size and sha256 pinned) and checks its column
    names;
  - fetches the 18 runs via `curl -fL -C -` from the `/document/` slugs,
    with size pins and sha256 pins once recorded;
  - parses every line strictly (13 groups shaped [1, 6×12], finite numbers,
    increasing time, at least 5,000 rows);
  - writes `sha256sums.txt`.
- `build.sh` runs the parser self-test, then `scripts/build.py`, which
  emits the samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/build_stats.json`.
- `verify.sh` runs the self-test, then `scripts/verify.py`, which:
  - re-parses with `ast.literal_eval`;
  - requires byte-identical samples, the exact index and the manifest totals;
  - rejects constant or low-distinct lanes, float32-widened samples,
    one-value domination and duplicate runs.

Expected download: about 220.4 MB.

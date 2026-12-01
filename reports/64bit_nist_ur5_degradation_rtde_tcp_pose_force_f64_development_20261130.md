# NIST UR5 degradation-run controller TCP pose float64 development

## Outcome

Accepted `nist_ur5_degradation_rtde_tcp_pose_force_f64`. It holds the actual tool-centre-point (TCP) pose that a Universal Robots UR5 (CB3) controller reports every 8 ms, across all 18 runs of the NIST experiment "Degradation Measurement of Robot Arm Position Accuracy".

This is the corpus's first family of real industrial-manipulator controller telemetry. Comparable 6-DoF pose and robot-state float64 families already exist:
- `tum_rgbd_groundtruth_pose_f64`: mocap camera pose;
- `robomimic_v15_mujoco_sim_states_f64`: simulated Franka Panda state;
- `comma2k19_global_pose_ecef_positions_f64`: vehicle pose.

The novelty is therefore a new source, not a new modality.

The dataset id keeps the candidate's `force` suffix, but only the pose is emitted. An author-phase zlsim pre-check found the estimated TCP wrench (ROBOT_TCP_FORCE) redundant: MACE MLP weights at distance 0.033 with 1.6% loss, and GRAVITY closure phase at distance 0.043 with 0.2% loss. The manifest and README document the drop.

## Source and rights

- Source: NIST Engineering Laboratory, Intelligent Systems Division. G. Qiao (2017), doi:10.18434/M31962, RMM ark:/88434/mds11fxs51, ediid 754A77D9DA1E771AE0532457068179851962, version 1.0.0 (modified 2018-09-07).
- Files: 18 `ur5testresult_*.csv` run logs (220,364,905 bytes) and `ur5testresult_header.xlsx` (14,915 bytes). They are served from `www.nist.gov/document/<slug>` (302 to `/system/files/documents/2017/11/09/`).
- Pinning: NIST publishes no checksums. Sizes and the sha256 recorded at the driver's first download are pinned in `sources.tsv`. `download.sh` and `verify.py` enforce them.
- License: NIST open license (https://www.nist.gov/open/license), declared in the dataset's RMM record with accessLevel=public. `download.sh` re-asserts both.
  - Works of NIST employees are not under US copyright (17 USC 105).
  - Elsewhere, NIST grants a worldwide "non-exclusive irrevocable and unconditional right to print, publish, prepare derivative works" and distribute.
  - Attribution to NIST is requested, and modified works should say they were changed.
  - Same basis as the accepted `nist_ammt_overhang_x16_meltpool_camera_u8`.
- Safety: laboratory robot telemetry, no personal data, no credentials.

## Shape and conversion

Each natural record is one test run: one continuous logger file in which the arm executes the preprogrammed approach-and-stop trajectory under one condition. The 18 runs are the full design:
- warm runs: {half, full} speed × {1.6, 4.5} lb payload × 3 replicates;
- cold-start runs: {half, full} speed × 4.5 lb × 3 replicates.

The card thought the full-speed 1.6 lb replicate 1 was missing. It is served as `ur5testresult_fullspeed_payload1.6lb_1_1.csv` through slug `-0` and is a distinct run.

Each line is the Python repr of 13 lists: `[time]` followed by 12 six-value groups. The header workbook (sheet2 row 12) defines columns BD-BI as `ROBOT_CARTESIAN_COORD_TOOL`, type double: "Actual Cartesian coordinates of the tool: (x,y,z,rx,ry,rz), where rx, ry and rz is a rotation vector representation of the tool orientation". This is group 10.

Conversion:
- A strict regex parser takes group 10 of every line, in file order.
- `float()` recovers the logged double exactly, because the text is a shortest round-trip repr.
- Each row is packed with `struct.pack('<6d')`, giving one row-major `[rows, 6]` sample per run.
- There is no filtering, resampling or unit change.

What is left out, and why:
- ROBOT_TIME is checked (strictly increasing, exact 8 ms grid, zero gaps) but not emitted.
- Current, control current and temperature groups are float32-widened.
- Joint-space groups are outside the Cartesian scope, and they are largely other views of the same encoder data.

## Accepted output

- Primary series: `tcp_pose` (float64, little-endian, ieee754)
- Samples: 18
- Primary values: 921,948
- Primary bytes: 7,375,584
- Rows per sample: 6,487 to 10,440
- Values per sample: minimum 38,922, median 51,051, maximum 62,640
- Value range: -1.3599 to 0.7574. By lane: x -0.97..-0.39 m, y 0.014..0.51 m, z 0.358..0.757 m, rx -1.34..-0.885 rad, ry -1.36..-1.04 rad, rz -0.215..0.312 rad
- Float32-exact share: 0.000 in every sample. Distinct share: 0.9948 to 0.9985.
- Aggregate SHA-256 of the sample bytes concatenated in sorted run_id order: `c008cfd2515944ecd4559c1d12bdd97e45a8b82fab4072e8e1657d84db40b5be`
- zlsim (driver, full build): OK. Own ratio is 1.48. The nearest family is `bia_sbiad608_minflux_kinesin_localization_xy_f64`, at distance 0.0483 but with 7.75% cross-compression loss, so it is not compression-equivalent. Next comes the MRO bus angular rate, at 0.069 with 7.0% loss.

## Judge checks

- `tools/autocollect/gate.py staging/<id>`: PASS, no warnings.
- `bash staging/<id>/verify.sh`, run by me: PASS. Parser self-test, ast.literal_eval re-derivation byte-identical for all 18 runs, sha256 pins, index fields and manifest totals.
- `build.sh` uses only `.data/downloads/<id>/` and `sources.tsv`; no network.
- Bytes, inspected with struct on all 18 samples:
  - full-mantissa doubles; the low 16 bits are about 94% distinct per lane;
  - no consecutive identical rows, because encoders jitter at rest by about 1e-5 m;
  - 30-43% of rows are below 1 cm/s (dwell phases);
  - peak speed is 0.41 m/s at half speed and 0.76-0.79 m/s at full speed;
  - no rotation-vector wrap;
  - mode share 0.0001;
  - exact value overlap between runs at most 0.34%.
- Independent regex spot-check of CSV rows (first, 1/3, last) of `cold_halfspeed_4p5lb_r2`: group 10 equals the sample doubles exactly.
- Header workbook read with zipfile and ElementTree: the BD-BI mapping and the 'double' type are confirmed.
- Rights: I opened the NIST license page and the downloaded RMM record myself. The license URL, accessLevel=public, title, doi and ark all match the exact dataset.
- Novelty:
  - `novelty.py --url`: only the same host (other NIST AM recipes) and the staging recipe itself.
  - `--terms` (UR5, RTDE, robot arm, Universal Robots, TCP pose, manipulator): no hits in recipes, registry or downstream.
  - `--type`, `--instrument`, `--archive`: 0 members.
  - The vocabulary shows the related pose and robot families listed above, so the label is new_source rather than the card's new_modality.
- Volume: modest (7.4 MB). It is still the complete population of runs for this quantity, and 18 natural samples is within the limited-source guidance.
- Known cosmetic issue: the id contains `force` but the output has no force. It is documented and cannot be changed inside the recipe.

# Missouri S&T overground pHRI robot handle force/torque and angles float64 development

## Outcome

Accepted `dataverse_mst_phri_robot_handle_force_torque_f64`. It collects every usable trial of the Missouri S&T overground physical human-robot interaction experiment. Five de-identified participants each guided a mobile robot through its handle in 48 trials, and an NI cRIO 9045 logged the handle sensor and the robot angles at 1 kHz.

Three native float64 series are emitted, one sample per trial each:
- the handle force triplet
- the handle torque triplet
- the robot angle triplet

This is new content in a known modality. Six-axis force/moment signals already exist at 32 bits (Fukuchi force plates) and robot pose already exists at 64 bits (`nist_ur5_degradation_rtde_tcp_pose_force_f64`, which dropped its controller-estimated wrench). No robot-handle F/T sensor family exists locally or downstream.

## Source and rights

- Source: Harvard Dataverse doi:10.7910/DVN/CC355J, version 1.0, RELEASED 2022-10-21 (Regmi, Burns, Song). Article: PLOS ONE 17(11): e0276980. The article confirms the ATI Mini45 sensor, the 1 kHz recording and the cRIO 9045 controller.
- License: CC0 1.0 (`latestVersion.license.rightsIdentifier = CC0-1.0`, SPDX). termsOfUse and termsOfAccess are null, and all 240 files are unrestricted. I checked this in both the downloaded version JSON and a live API probe on 2026-11-30.
- Files: 239 original xlsx uploads fetched via `api/access/datafile/<id>?format=original`, pinned by datafile id, originalFileSize and MD5 in `sources.tsv`. They total 418,751,871 bytes.
- Excluded: subject_04/block_01_case_02.xlsx (datafile 4977316, 6,209 bytes). The depositor describes it as "Corrupted file - Discard this file!! While exporting the data after trial, the data did not get exported properly."

## Shape and conversion

Natural record: one trial workbook. Each workbook is a single worksheet with the header `Time (mSec) | Fx Fy Fz (N) | Tx Ty Tz (Nm) | Th1 Th2 Beta (rad) | Cases` and one numeric row per 1 ms tick.

A stdlib reader (zipfile plus ElementTree iterparse) parses each workbook. It resolves the worksheet through the workbook rels and requires:
- the exact header
- 11 finite numeric cells per row
- contiguous row numbers
- integer, strictly increasing time

`float(cell text)` recovers each Excel-stored IEEE double exactly. Values are packed `<d` row-major `[rows, 3]` in file order, with no rounding, resampling or deduplication. Time and the Cases phase label are not emitted.

Width: the logger rounded values to 6 decimals before Excel stored them as doubles. The material is therefore a 1e-6 decimal lattice held in float64, which matches the accepted precedents exomol, DCDB CSB and HamSCI. The float32-exact share is 0.0001.

Native quirks kept:
- F/T sample-and-hold: every second row repeats, because the sensor updates at about 500 Hz inside the 1 kHz log.
- Rare 2, 6 and 7 ms time gaps.
- A startup transient in the first row.

Beta is an undocumented angle channel (in radians). The paper does not name Th1/Th2 either; the manifest's description of them as the five-bar arm encoder angles is an inference, and is flagged as such.

## Accepted output

- Trials validated and kept: 239 (0 dropped by the fewer-than-50-distinct-values lane rule)
- Rows: 4,875,410 (16,340-28,621 per trial, median 20,183)
- Series and units:

| series | units | samples | bytes |
| --- | --- | --- | --- |
| `force_xyz_f64` | N | 239 | 117,009,840 |
| `torque_xyz_f64` | Nm | 239 | 117,009,840 |
| `joint_angles_f64` | rad | 239 | 117,009,840 |

- Primary samples: 717
- Primary values: 43,878,690
- Primary bytes: 351,029,520
- Median sample: 60,549 values
- Time-step histogram: 1 ms × 4,874,905; 2 ms × 27; 6 ms × 5; 7 ms × 234
- zlsim breadth: OK. Nearest per series:
  - force 0.0918 (globalcmt_mrr_f64, loss 0.45)
  - torque 0.080 (har_body_gyro, loss 0.03)
  - angles 0.1025 (gtfs_stops_lat_lon_f64)

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py` PASS, no warnings.
- **Verify:** I ran `bash verify.sh` myself: exit 0 in 3 min 50 s. The independent regex-tokenizer re-parse of all 239 workbooks gave byte-identical samples, an exact index, matching manifest totals and no duplicates.
- **Local build:** `build.sh` makes no network calls (selftest, local metadata check, local build). No credentials appear in any script.
- **Column mapping:** I compared raw `sheet1.xml` row 1001 of subject_03/block_02_case_12 with the sample bytes; columns B-D, E-G and H-J map exactly to force, torque and angles.
- **Bytes, 5 trials across all 5 subjects:**
  - Ranges: force within about ±13 N, torque about -2.1 to +0.44 Nm, angles 0.44-1.81 rad.
  - Distinct values: 8-12k per F/T lane and 15-21k per angle lane per trial.
  - Lattice: essentially every value sits on the 1e-6 lattice; the rest are 1-ULP neighbours carried from the source doubles.
  - Repeats: F/T run lengths are {1: 3, 2: 13562}, strict alternation, native. Angle repeats are 0.6-11%.
- **Near-duplicates:** no 500-row prefix collisions across 239 trials. The largest value-set overlap over a 3000-row window between any two trials is 0.19 (force) and 0.22 (angles).
- **Rights:** CC0 confirmed in the local and live Dataverse JSON; 0 restricted files.
- **Novelty:**
  - `novelty.py --url/--terms` matched only the same Dataverse host and paths (other DOIs) and nist_ur5 via the word "wrench".
  - `--type robot_handle_force_torque`, `--type robot_joint_angles` and `--instrument`: 0 families.
  - Downstream lists have no robot F/T family.

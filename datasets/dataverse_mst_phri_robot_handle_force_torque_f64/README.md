# Missouri S&T overground pHRI robot: handle force/torque and robot angles (float64)

Source: Harvard Dataverse doi:10.7910/DVN/CC355J, version 1.0 (released
2022-10-21), "Experiment dataset for the journal - A Robot for Overground
Physical Human-Robot Interaction Experiments" (Regmi, Burns, Song; Missouri
University of Science and Technology). License CC0 1.0 (Dataverse
`latestVersion.license`, empty `termsOfUse`). Article: PLOS ONE 17(11):
e0276980 (2022).

## Material

Five de-identified participants (subject_01..05) each did 48 trials (4 blocks
x 12 cases; cases = vision on/off x 3 background stiffnesses x 2 perturbation
forces) while physically guiding an overground mobile robot by its handle.
An NI cRIO 9045 LabVIEW program logged one row per 1 ms tick:

`Time (mSec) | Fx Fy Fz (N) | Tx Ty Tz (Nm) | Th1 Th2 Beta (rad) | Cases`

Force/torque come from the ATI Mini45 sensor under the handle. Th1/Th2 are
the angles of the two-motor five-bar arm, from the Kollmorgen AKM32E encoders.
Beta is an undocumented third angle on the same logger. Cases is a per-row
phase marker (0, then 1, a single 2 at the event, then 1 for 5,000 rows).

Each trial is one workbook of 16,340-28,621 data rows (median 20,183). The original upload is an
xlsx; Dataverse also exposes an ingested `.tab`, which this recipe does not
use. One file, subject_04/block_01_case_02.xlsx (datafile 4977316), was never
ingested and carries the depositor note "Corrupted file - Discard this file!!",
so it is excluded. That leaves 239 trials.

Realized output: 239 trials kept, 0 dropped, 4,875,410 rows; 3 series x 239
samples x 117,009,840 bytes each, 351,029,520 bytes in total.

## Output

One sample per trial for each series, `samples/<id>/<series>/<subject>_<block>_<case>.f64`,
raw little-endian float64, row-major `[rows, 3]`:

| series | columns | unit |
| --- | --- | --- |
| `force_xyz_f64` | Fx, Fy, Fz | N |
| `torque_xyz_f64` | Tx, Ty, Tz | Nm |
| `joint_angles_f64` | Th1, Th2, Beta | rad |

Force and torque are kept apart because their units and scales differ. Time
and Cases are not emitted; build_summary.json records each trial's first and
last time and its dt histogram.

## Width

The xlsx cells hold IEEE doubles, which Excel writes as decimals of up to 17
significant digits (`0.54159299999999999`, `-1.9000000000000001E-4`).
`float()` recovers each stored double exactly, and the double is packed
unchanged. The logger rounded values to 6 decimals before Excel stored them,
so the content is a 6-decimal lattice held in doubles. That lattice is the
source's native stored type: in the probes the float32-exact share was 0.0000
to 0.0001. verify.sh enforces a float32-exact share of at most 0.5.

## Native quirks kept

- The F/T channel updates at half the log rate: in the realized output exactly
  50% of force and torque rows repeat the previous row (the sensor value is
  held for two 1 ms ticks), leaving about 8-12k distinct values per lane per
  trial. The angle rows almost never repeat (0-2.5%).
- The time column steps by 1 ms with a rare 2 ms or 7 ms gap (the first
  step of a trial is often 7 ms).
- The first row can carry a transient F/T value.

Nothing is deduplicated, resampled or rounded.

## Scripts

- `scripts/discover.py`: regenerates `sources.tsv` from the version JSON. It
  records how the pins were resolved and is not run by the recipe.
- `download.sh`: runs the parser self-test, re-validates the license, version
  and all 239 pins (id, folder, original name, original size, MD5,
  unrestricted), then fetches each `api/access/datafile/<id>?format=original`
  with resumable curl (`-C -`, `--speed-limit/--speed-time`, no `--max-time`).
  It checks size and MD5, fully parses each workbook before accepting it, and
  ends with a final size/MD5 pass. Expected bytes: 418,751,871 of workbooks
  plus about 219 KB of metadata.
- `build.sh`: local only. Stdlib xlsx reader (`scripts/phri_xlsx.py`: zipfile
  plus ElementTree iterparse, worksheet resolved through workbook rels,
  shared-string header, cell references resolved, missing `r` attributes
  handled). The reader is self-tested on synthetic workbooks, including
  rejection cases.
- `verify.sh`: re-checks size/MD5. `scripts/verify_phri.py` then re-parses
  every workbook with an independent regex tokenizer and requires
  byte-identical samples, an exact index, the same drop policy (a trial is
  dropped from all series if any lane has fewer than 50 distinct values; at
  most 5% may be dropped), matching manifest totals and no duplicate samples.

## Pre-screen

A zlsim feature fingerprint was computed on 4 probe trials against the 64-bit
library. Nearest percentile distances: force 0.087 (UCI HAR total
acceleration), torque 0.089, angles 0.104. Distances to the in-flight
`nist_ur5_degradation_rtde_tcp_pose_force_f64` draft (TCP pose) were 0.18 to
0.29.

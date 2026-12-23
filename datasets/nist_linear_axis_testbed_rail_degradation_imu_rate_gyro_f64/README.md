# NIST Linear Axis Testbed, Rail Degradation Experiment 01: IMU rate-gyroscope Y angular velocity (float64)

This recipe collects the pitch-rate (Y angular velocity, rad/s) channel of the
triaxial MEMS rate gyroscope in NIST's custom IMU. The IMU rides on the
carriage of a machine-tool linear-axis testbed. One sample is one complete
carriage traverse of the 322 mm axis. The recipe takes all 14 published
degradation folders (2017-04-18 .. 2017-05-18), both directions, the three
speeds (0.5, 0.1 and 0.02 m/s) and runs 01–50: 4,200 samples, about 65.6 M
values and about 525 MB. The values are the LabVIEW `%.16E` text parsed to
IEEE float64, unchanged.

- Dataset: Vogl, G. W. (2018), *Linear Axis Testbed - Rail Degradation
  Experiment 01*, NIST, doi:10.18434/T4/1502585, ark:/88434/mds1081gnt,
  RMM ediid `6EF435207EF17114E0532457068155831934`, version 1.1.1.
- License: the NIST open license (<https://www.nist.gov/open/license>). This is
  a US-Government work under 17 U.S.C. §105. The RMM record declares the license
  URL and `accessLevel: public`, and `download.sh` re-checks both.

## Material

README.pdf describes the setup: a linear axis with two rails, four trucks and
a carriage that carries the IMU. Its rate gyroscope has a 0–200 Hz bandwidth
and 35 µrad/s/√Hz noise. The inner raceway of Rail 1 was ground by hand to
simulate spalling, and the zone was lengthened stage by stage, from none
(stage 1) to about 75 mm (stage 15). At each stage, 50 IMU runs were logged in
each direction at each speed.

- Published folders: README.pdf describes 15 stages, but the record publishes
  14 dated zips (20170418 … 20170518). The recipe does not guess which stage
  each date is. Samples carry the date and `folder_ordinal` 1–14.
- Member layout, verified for all 14 central directories:
  `<date>/Test 01/Sensor Box Data/X/<Positive|Negative>/Run NN/<Fast|Moderate|Slow>/Rate Gyroscopes.txt`.
  Each zip has exactly 300 such members, all deflated, with no zip64 and no
  anomalous paths.
- `Rate Gyroscopes.txt` has CRLF lines of 5 tab-separated `%.16E` fields:
  time (s, LabVIEW epoch), then X, Y and Z angular velocity (rad/s), then
  temperature (°C). README.pdf, "Sensor Box Data Formats", gives this layout.
  The frame is X along the travel axis and Z up, so Y is the pitch axis.
- Rows come every ~1.0028 ms. The build found 9,615–9,618 rows per Fast run,
  12,186–12,187 per Moderate run and 25,031–25,032 per Slow run.

### Width honesty

The values are integer multiples k of the gyro's 0.005 deg/s resolution,
expressed in rad/s: `k * 8.7266462599716482e-5`. The recipe emits the decoded
double, not k:

- No integer code is published anywhere in the files. The logged quantity is
  the rad/s double, printed with 17 significant digits, so `float()` recovers
  it exactly.
- The step equals the double `0.005*pi/180` = `0x1.6e05a695f8191p-14`. Its
  53-bit mantissa is odd, so none of `k*step`, 1 ≤ |k| ≤ 5000, is
  float32-exact (checked by enumeration). Only zeros are float32-exact.
- Author-phase probe of 42 members (one per folder × speed): every value of
  columns 1–3 lies on the lattice. The column-2 float32-exact share is
  0.1–4.1% per member (mean 2.0%), all of it zeros. LabVIEW prints most of
  these zeros as `-0.0000000000000000E+0`, and the sign bit is kept.
- Realized build (all 4,200 samples, 65,567,649 values): float32-exact share
  2.18% overall, per-sample median 2.23% and max 4.32%, all of it zeros
  (1,431,594 of them negative zeros). Between the 5th and 95th percentiles, the
  per-sample code minima and maxima run from about −980 to +920. Outside the
  15 start-up-glitch samples described below, codes span [−1,408, +1,524],
  that is [−0.1229, +0.1330] rad/s.
  Distinct levels per sample: median 363 (Fast), 278 (Moderate) and 147 (Slow),
  minimum 113.
- This is the same affine-lattice float64 pattern as the accepted
  `nrel_mois_azura_wec_mooring_load_cell_lc2_f64` and
  `dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64`. `verify.py`
  enforces at most 25% float32-exact values per sample and at most 10%
  overall.

### Why the Y column, and only one column

Distinct levels per member in the 42-member probe:

| column | Fast | Moderate | Slow | value-weighted | f32-exact |
| --- | --- | --- | --- | --- | --- |
| 1 X (roll) | 417 | 291 | 101 | 216 | 0.01% |
| 2 Y (pitch) | 358 | 272 | 149 | 224 | 2.0% |
| 3 Z (yaw) | 341 | 201 | 81 | 166 | 11.1% |

The three axes come from one instrument, with the same lattice, unit and
process, so they are sibling series. The recipe emits Y, the axis with the
most levels per value, as the single representative. Time and temperature
(about 15 levels per run) are dropped, and so are Accelerometers.txt (generic
noisy floats) and Position.txt. Neither of those files is downloaded.

## Acquisition (`download.sh`)

The recipe never fetches whole zips (4.42 GB, mostly JPG photos and
accelerometer text). Instead, `download.sh` does the following:

1. Fetches the RMM record. `scripts/check_record.py` asserts identity, DOI,
   license and accessLevel, and requires the 14 zip components (size, sha256,
   downloadURL) to equal `sources.tsv`.
2. For each zip:
   - checks that the published `<date>.zip.sha256` equals the pin (version
     pin);
   - resolves the data.nist.gov 302 once, to the public S3 cache object;
   - range-reads bytes `cd_offset..size-1`, the central directory plus EOCD,
     about 150 KB, whose length and sha256 are pinned in `sources.tsv`.
3. `scripts/members.py plan` parses that tail with `scripts/zipcd.py`, which
   locates the EOCD and handles a zip64 locator and zip64 extra fields. It
   checks that offset + size of the central directory match, and writes
   `members.tsv` for the 300 gyro members. The layout and member set must be
   exactly 2 × 50 × 3.
4. Members are range-read 8 in parallel with curl. Each range covers the
   30-byte local header, the name, 256 bytes of slack for a local extra field
   (observed: 0) and the compressed data.
5. `members.py validate` checks the local header (signature, method,
   encryption flag, name) and slices the data at 30 + name + extra length. It
   inflates with `zlib.decompressobj(-15)`, checks size and CRC32 against the
   central directory and checks the first-line shape. Only the raw deflate
   bytes are kept, as `<date>/gyro/<member_id>.deflate`. Bad parts are
   deleted and refetched for up to 5 rounds. The per-zip byte total must
   equal `sources.tsv`.

- Expected transfer: 743,315,055 member bytes, plus about 2 MB of
  central directories and slack.
- Re-runs resume at member granularity. The parts are small (≤ ~600 KB), so
  they use `--speed-limit/--speed-time` instead of `-C -`. A `--max-filesize`
  guard rejects a server that ignores the range.

## Build and verify

- `build.sh` runs the self-test first. It then inflates each member, parses it
  strictly (`scripts/gyro_text.py`: 5 finite fields, increasing time,
  full-precision `%.16E` gyro token, lattice membership) and writes column 2
  as `<f8` to `samples/<id>/gyro_y_rate/<date>_<direction>_runNN_<speed>.bin`.
  Finally it writes `index/<id>/samples.jsonl` and
  `filtered/<id>/build_stats.json`, which holds per-sample distinct levels,
  the LSB-code range, the float32-exact count, negative zeros and the zlib
  ratio.
- `verify.sh` runs the self-test, then re-derives every sample independently
  (one-shot `zlib.decompress`, `binascii.crc32`, `csv.reader`, a residual
  lattice test) and requires byte identity. It also checks the index (paths,
  sizes, counts, sha256, stored-dtype min/max) and the manifest totals. It
  rejects degenerate samples (< 1,000 values, < 20 distinct, constant),
  duplicate samples and high float32-exact shares.
- `scripts/selftest.py` builds a synthetic zip with a stored member, a
  deflated member and a member carrying a zip64 local extra field. It
  re-wraps that zip in zip64 EOCD form and checks central-directory parsing,
  local-header slicing, CRC failure, truncation and a bad offset. It also
  checks end-to-end member validation, bit-exact agreement of both text
  parsers on LabVIEW-formatted text (including -0.0), and 7 malformed-input
  rejections.

## Scope and caveats

- Size: 4,200 samples, 524,541,192 bytes (realized). This is the whole natural population; nothing is thinned. The
  50 runs per condition are replicates of the same motion, so samples within
  a condition are statistically similar but not identical.
- Speeds change run length and level count but not unit or lattice. The
  recipe keeps them in one family because the generation process is the same.
- Missing stage: the README describes 15 stages, but only 14 folders are
  published.
- Start-up glitch kept as logged: in 15 of the 4,200 samples, rows 4 and 5
  (counting from 0) hold an identical large negative value, k ≈ −12,040 to
  −12,070 (≈ −1.05 rad/s), and in one sample (20170518 negative run 39 slow)
  k = −17,918 (≈ −1.56 rad/s). The value then returns to normal noise. These
  are genuine logged values on the lattice. They are neither removed nor
  clipped, so the overall LSB range is [−17,918, +1,524].
- Strict v2 (`tools/autocollect/strict_v2.py gate`, build of 2026-12-23):
  verdict STRONG, no redundant series. The nearest families are
  cloudnet_warsaw_halo_stare_doppler_velocity_f64 (fdist 0.44, d_bf 0.54) and
  zenodo_gia_stress_component_f64 (fdist 0.47). The affine-lattice f64
  references nrel_mois_azura_wec_mooring_load_cell_lc2_f64,
  dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64 and
  monado_msd_valve_index_imu_f64 (gyro) are in the reference library but not
  among the 10 nearest (fdist > 0.60). Best depth-3 ratio 11.11 against a
  production geomean of 11.66 (gap −0.2%).

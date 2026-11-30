# UAV-SEAD PX4 actuator-control float32 development

## Outcome

Accepted `hf_uavsead_px4_actuator_controls_f32` after repair cycle 1 of 2.

The family holds real closed-loop flight-controller commands: the PX4 multicopter rate controller's `actuator_controls_0` output. `control[0..3]` are the normalized roll, pitch and yaw torque demand and the collective thrust that feed the mixer, as logged in PX4 ULog flight logs from the curator's own fleet of custom multirotors. Nothing comparable exists in the local or downstream corpus. The nearest concepts are measured vehicle bus channels (u8/u16), IMU waveforms, and simulated Tennessee Eastman process variables (f64).

Repair cycle 1 fixed two defects:

- **Mixed cadence.** 26 flights recorded by the ~10 Hz low-rate logger profile were mixed in with full-rate logs. They are now rejected by a cadence rule based on the timestamp read from the 'F' format.
- **Disarmed log.** One flight whose thrust maximum was a denormal (1.4e-31) got through. The thrust floor is now `max >= 0.01`.

## Source and rights

- Source: Hugging Face dataset `jzx5496/uav-flight-anomaly-dataset` (UAV-SEAD, Kabaoglu & Sariel), pinned at revision `b82785102cd780dc3b36e7d9053c2560fa606b09`, ungated.
- Selection: of the 3,968 `.ulg` files, `discover.sh` and `select` drop non-LFS files, duplicate LFS blobs (14), non-ASCII paths (2) and files under 1 MB (606). That leaves 3,274 eligible files, from which 400 are taken at even size-rank intervals: 1.0–101.4 MB, folders 2018-05 to 2023-08, 3,638,319,108 bytes. Each file is pinned by size and Git-LFS SHA-256 in `sources.tsv`.
- License: CC BY 4.0. The pinned dataset card (sha256 `e76f14dba2ff7b11121aecd7f3d59c94dcda17bc49d1ea1c105b32f2b221e439`, re-checked by `download.sh`) declares `license: cc-by-4.0` and states "License: Creative Commons Attribution 4.0 International (CC BY 4.0)", "Curated by: Aykut Kabaoglu" and "Data was harvested from a fleet of custom-built, PX4-based UAVs."
- Citation: Kabaoglu, A. and Sariel, S., *UAV-SEAD: State Estimation Anomaly Dataset for UAVs*, arXiv preprint, 2026.

## Shape and conversion

**Natural record.** One natural record is one flight log. Each kept flight gives one sample per channel: the `control[k]` values of every `actuator_controls_0` multi-instance-0 'D' message, in log order. The IEEE-754 binary32 bytes are copied bit-exactly as little-endian.

**Decoding.**
- A pure-stdlib ULog v1 walker reads the 'F' formats and the 'A'/'R' subscriptions dynamically.
- The `control[]` offset (16) and the uint64 `timestamp` offset (0) come from the format string, with type checks.
- `control[4..7]` (constant 0/-1 on multirotors), `actuator_outputs` (PWM) and all sensor and estimator topics are excluded.
- Thrust has its own series because its range and step-hold structure differ from the torque channels.

**Flight policy.** A flight is rejected, in both build and verify, when any of these holds:
- the topic is missing
- it has fewer than 1,000 records
- the parse stops before 90% of the file
- a channel has a non-finite value
- a channel is constant
- the median timestamp step is above 10,000 us (low-rate logging)
- the thrust maximum is below 0.01
- its four-channel stream duplicates an earlier flight's

`verify_uavsead.py` is an independent walker that does not import the build module.

## Accepted output

- Sources downloaded and parsed to EOF: 400. All use the format `uint64_t timestamp;uint64_t timestamp_sample;float[8] control;`.
- Rejected: 57 (26 `too_few_records`, 26 `low_rate_logging` at 9.8–10 Hz, 3 `no_positive_thrust`, 2 `constant_channel`).
- Kept flights: 343. Realized cadence: median interval 3,240.5–4,006 us (249.6–308.6 Hz); 301 flights at ~250 Hz, 38 at ~308 Hz, 4 in between.
- Series: `px4_actuator_roll_torque_f32`, `px4_actuator_pitch_torque_f32`, `px4_actuator_yaw_torque_f32`, `px4_actuator_thrust_f32`. Each has 343 samples, 11,904,035 values and 47,616,140 bytes.
- Primary total: 1,372 samples, 47,616,140 values, 190,464,560 bytes.
- Values per sample: min 2,126, median 29,133, max 428,804.
- Overall ranges: roll -6.15..6.46, pitch -4.27..5.57, yaw -2.06..1.93, thrust 0..1.

## Judge checks

- **Gate.** `tools/autocollect/gate.py` passed with no warnings.
- **verify.sh.** Re-run by the judge: exit 0, 0 errors, same counts and cadence as `build_summary.json`, 57.5 s. Build and verify make no network calls.
- **Bit-exactness and continuity.** My own minimal ULog walker (in `/tmp`) re-decoded 13 flights: 12 random plus the 428,804-record largest. All four channels were bit-identical to the samples. Timestamps never step backward. Gaps of 0.1–5.5 s are natural logger dropouts, so each sample is one continuous session. `control[4..7]` were confirmed as (0,0,0,-1).
- **Bit patterns.**
  - Torques: exponents 116–124, no zeros or denormals, per-flight unique fraction median 1.000, no exact repeats. Lag-1 autocorrelation median 0.42 (roll) and 0.72 (yaw), consistent with noisy D-term rate-controller output.
  - Thrust: 88% exponent 126 (hover plateau). Per flight, a median 15% of values are unique and 84.5% repeat the previous value. The -0.0 values and denormals are native.
  - Width is honest (full float32 mantissas). There are no widened codes.
- **Degeneracy and duplicates.** 0 of 23,969 sampled 8-value windows were shared across flights. 4 of 343 flights are short (~10 s) and mostly on the ground; they are natural logs above the thrust floor. No fill warnings (thrust mode share 0.08).
- **Rights.** Opened the pinned dataset card myself; the CC BY 4.0 grant covers the dataset files. No credentials in any script. No personal data is emitted.
- **Novelty.** `novelty.py` checked `--url`, `--terms` (PX4/ULog/actuator/controller/drone vocabulary), `--type/--instrument/--archive` (0/0/0) and `--vocabulary`. Nothing comparable at any width. Labelled `new_source`: the first real flight-controller command family, while control-command streams exist elsewhere in simulated or pedal form.
- **Breadth (zlsim, measured).** Verdict OK. Thrust is novel (nearest `owid_energy_mix_f32` at 0.104). The three torque series fall within the redundancy thresholds of downstream `h1_etads_d` (distance 0.032–0.046, loss 0.4–2.2%). Policy only rejects all-redundant recipes, and byte neighbours routinely cross domains (calibration report Finding 3). Recorded here for downstream selection.
- **Homogeneity.** One unit (normalized mixer input), one controller, one fleet, one format. The 25x-slower low-rate regime is now excluded, and that exclusion is enforced in verify. The 250 vs 308 Hz spread is one full-rate regime.

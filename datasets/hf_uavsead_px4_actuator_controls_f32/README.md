# UAV-SEAD PX4 multirotor actuator control commands (float32)

Native float32 **closed-loop flight-controller commands** from PX4 multirotors:
the rate controller's `actuator_controls_0` output, `control[0..3]` =
normalized roll, pitch, yaw torque demand and collective thrust, as logged in
PX4 ULog (`.ulg`) flight logs of the UAV-SEAD dataset (Kabaoglu & Sariel).

Four primary series, one sample per flight per channel, values in log order,
bytes copied bit-exactly from the ULog payload:

| series | source field | typical range |
|---|---|---|
| `px4_actuator_roll_torque_f32` | `actuator_controls_0.control[0]` | per-flight median extremes -0.63 / 0.56; overall -6.15 .. 6.46 (unsaturated mixer input) |
| `px4_actuator_pitch_torque_f32` | `control[1]` | median extremes -0.43 / 0.51; overall -4.27 .. 5.57 |
| `px4_actuator_yaw_torque_f32` | `control[2]` | median extremes -0.13 / 0.15; overall -2.06 .. 1.93 |
| `px4_actuator_thrust_f32` | `control[3]` | 0 .. 1, median flight max 0.80 (lowest 0.011); per flight a median 15% unique values and 84% repeats of the previous value |

All kept flights are full-rate rate-controller logs: the per-flight median
interval between `actuator_controls_0` timestamps is 3,240.5-4,006 us
(about 250-308 Hz). Flights logged with the ~10 Hz low-rate logger profile are
excluded.

Thrust is kept separate from the torque channels: it has a different range and
a distinct repeated-value structure. `control[4..7]` are constant on these
multirotors (0 / -1) and are dropped. `actuator_outputs` (integer-valued PWM
microseconds) and all sensor/estimator topics are excluded.

## Source and license

- Hugging Face dataset `jzx5496/uav-flight-anomaly-dataset`, pinned at revision
  `b82785102cd780dc3b36e7d9053c2560fa606b09`, ungated.
- The dataset card (pinned by revision and SHA-256, re-checked by `download.sh`)
  declares `license: cc-by-4.0` and states "License: Creative Commons
  Attribution 4.0 International (CC BY 4.0)", "Curated by: Aykut Kabaoglu",
  and "Data was harvested from a fleet of custom-built, PX4-based UAVs."
- Citation: Kabaoglu, A. and Sariel, S., *UAV-SEAD: State Estimation Anomaly
  Dataset for UAVs*, arXiv preprint, 2026.

## Selection

`discover.sh` pages the HF tree API (`Link: rel="next"` cursors, 5 pages, 4,758
entries) at the pinned revision. `scripts/uavsead_ulog.py select` then applies
the following rule:

- 3,968 `.ulg` files totalling 29.87 GB; 72 are small non-LFS files and are dropped
- de-duplicate by Git-LFS SHA-256, keeping the first path (14 duplicate blobs dropped)
- drop 2 non-ASCII paths
- drop 606 files below 1,000,000 bytes (a 204 KB probe log had only 39 records)
- from the 3,274 eligible files, take **400 at even size-rank intervals**:
  1.0 MB .. 101.4 MB, median 6.4 MB, folders 2018-05 .. 2023-08,
  **3,638,319,108 bytes**

`sources.tsv` pins path, size, SHA-256 and the revision-pinned URL for each file.
ULog cannot be decoded from a byte prefix, so whole files are downloaded.

## Decode

`scripts/uavsead_ulog.py` contains a pure-stdlib ULog v1 walker:

1. Check the magic `ULog\x01\x12\x35` and skip the 16-byte header.
2. Read `<HB size,type>` messages. 'F' messages give format strings, 'A'
   subscriptions map a msg_id to (topic, multi_id), and 'R' removes a
   subscription.
3. Take `actuator_controls_0` (or the legacy `actuator_controls`), multi_id 0.
4. Compute the `control[]` byte offset from the format string: 16 with
   `timestamp_sample`, 8 without.
5. Copy `control[0..3]` from every matching 'D' message.

The parser stops at an unknown message type or a truncated final message.

Flight-level policy: a flight is rejected for all four channels when any of
these holds:

- the topic is missing
- it has fewer than 1,000 records
- the parse stops before 90% of the file
- any of the four channels contains a non-finite value
- any channel is constant (a single bit pattern)
- the median interval between consecutive `actuator_controls_0` `timestamp`
  values (uint64 us; offset read from the 'F' format, 0 in every file) is
  above 10,000 us, i.e. below 100 Hz (`low_rate_logging`). A ~10 Hz low-rate
  logger profile has 25x fewer samples per second, and consecutive torque values
  are nearly unrelated, so it is a different temporal regime. Added in repair
  cycle 1.
- the maximum thrust is below 0.01 (`no_positive_thrust`): a disarmed ground
  log whose thrust holds only +/-0.0, denormal-tiny values or negatives. The
  build phase used `> 0.0`; repair cycle 1 raised it to `>= 0.01` after a
  flight with thrust max 1.4e-31 got through.
- its four-channel stream duplicates an earlier flight's

Rejections are counted by reason in
`filtered/<id>/build_summary.json`, and each flight's outcome is recorded in
`flights.jsonl`.

`build.sh` runs a synthetic self-test first. It covers current and legacy
layouts, trailing `_padding` fields, multi-instance filtering and a truncated
tail. `verify.sh` uses `scripts/verify_uavsead.py`, an independent walker that
does not import the build module. It re-hashes every source, re-decodes, and
re-applies the policy. It then checks sample bytes, index fields, stored
min/max, stray files, manifest totals and the median floor.

## Probe evidence (author phase)

Eight 2 MB range-prefixes, stratified by size, parsed cleanly. They span PX4
1.7.3 .. 1.10, FMU v2 and v5 hardware, and folders 2018-05 .. 2023-08. All use
`uint64_t timestamp;uint64_t timestamp_sample;float[8] control;`.

`actuator_controls_0` takes 10-30% of the log bytes, about 2,700-5,800
records per MB. Torque channels are nearly all unique values; thrust has
many repeats. With 16 kept bytes per record, the expected primary output was
about 150-330 MB.

## Realized output (after repair cycle 1)

- 400 sources downloaded (3,638,319,108 bytes); every file parsed to EOF.
- **0 files lacked the topic**; every file uses the `timestamp_sample` layout
  (`uint64_t timestamp;uint64_t timestamp_sample;float[8] control;`), so the
  legacy layout path is covered only by the synthetic self-test.
- Rejected 57:
  - 26 `too_few_records` (253-999 records)
  - 26 `low_rate_logging` (median interval 100,098-101,597 us, about 9.8-10 Hz):
    all 23 selected `2023-08/*` flights, plus 2018-06-12/19_44_57,
    2018-07-09/18_56_32 and 2018-09-05/2016-02-11/19_41_03
  - 3 `no_positive_thrust` (thrust max 0.0, -0.0 and 1.4e-31)
  - 2 `constant_channel` (thrust)
- Kept **343 flights x 4 series = 1,372 samples**, 11,904,035 values per
  series, 47,616,140 bytes per series, **190,464,560 bytes primary**.
  Records per flight: min 2,126, median 29,133, max 428,804.
- Realized cadence of kept flights: median interval 3,240.5-4,006 us
  (249.6-308.6 Hz). The value is stored per flight in `flights.jsonl` and in
  every index row (`median_interval_us`).
- A few kept flights are mostly on the ground (thrust 0 for most records).
  They are kept because thrust does rise above 0.01.

## Run

```bash
bash staging/hf_uavsead_px4_actuator_controls_f32/download.sh   # ~3.64 GB
bash staging/hf_uavsead_px4_actuator_controls_f32/build.sh
bash staging/hf_uavsead_px4_actuator_controls_f32/verify.sh
```

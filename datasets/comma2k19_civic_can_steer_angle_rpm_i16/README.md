# comma2k19 Honda Civic raw CAN: steering angle (int16) and engine RPM (uint16)

This recipe decodes two native 16-bit CAN bus signals from the raw CAN logs of
the 2016 Honda Civic in [comma2k19](https://huggingface.co/datasets/commaai/comma2k19).
A comma grey panda logged every frame on the car's buses. comma2k19 publishes
them per one-minute segment as four NumPy arrays under
`processed_log/CAN/raw_can/`: `src` (bus, `<i8`), `address` (CAN id, `<i8`),
`data` (8-byte payload, `|S8`) and `t` (log time in seconds, `<f8`).

| series | CAN frame | DBC signal | bytes | type | physical value |
|---|---|---|---|---|---|
| `civic_steer_angle_raw_i16` | 0x14A (330) STEERING_SENSORS, from EPS | `STEER_ANGLE : 7\|16@0- (-0.1,0)` | 0-1, big-endian | int16 | -0.1 deg x code |
| `civic_engine_rpm_raw_u16` | 0x17C (380) POWERTRAIN_DATA, from PCM | `ENGINE_RPM : 23\|16@0+ (1,0)` | 2-3, big-endian | uint16 | 1 rpm x code |

One sample is one segment's sequence of codes for one signal, about 6,000
values (100 Hz x 60 s), written as raw little-endian 16-bit integers:
`samples/<id>/<series>/<dongle>_<route-start>_seg<NN>.bin`. The codes are
emitted unchanged (only byte-swapped from big-endian), with no rescaling.

## Why these two signals, and why 16-bit

Both are the car's own 16-bit fields as put on the wire by the electronic
power steering and the powertrain control module. This is their native width,
not a widening.

- **Steering angle**: a 0.1-degree lattice. Highway driving makes it
  run-heavy: about 80-90% zero deltas in the probes, about 115 distinct codes
  per minute, ranges like -81..51. Lane changes and ramps cause excursions.
- **Engine RPM**: a 1-rpm lattice with a different regime: gear-shift steps,
  throttle ramps and cruise plateaus. About 45% zero deltas, 300-1,000
  distinct codes per minute, highway values about 1,200-3,500.

They are different physical quantities from different ECUs, so each is its
own primary series. Sibling signals were left out on purpose:
STEER_WHEEL_ANGLE (same frame, a near-copy of STEER_ANGLE),
STEER_ANGLE_RATE, the four symmetric wheel speeds (0x1D0), and
transmission speed.

## Scope

- Source: `commaai/comma2k19` on Hugging Face, pinned to commit
  `4bff77c7254c654c28d4c2726186b4e825adccee`, `raw_data/Chunk_3.zip` …
  `Chunk_10.zip` (ZIP64, 9.3-9.9 GB each).
- The upstream README states: "Chunks 1-2 of the dataset are of the RAV4 and
  the rest is the civic. … that of the civic is `99c94dc769b5d96e`." Chunks
  1-2 (RAV4: other car, other DBC) are excluded. The planner rejects any
  segment directory in chunks 3-10 that does not belong to dongle
  `99c94dc769b5d96e`; the central directories show all 1,653 segments do.
- All 1,653 Civic segments are planned (202/205/211/206/201/208/210/210 per
  chunk). Every segment has all four raw_can members.
- Realized output: 1,640 steering samples (19,638,160 B, 9,819,080 values)
  and 1,652 RPM samples (19,780,648 B, 9,890,324 values), 3,292 samples and
  39,418,808 B in total, from 136 routes. Median sample is 6,000 values
  (range 1,095-6,007). The degenerate rule dropped 13 steering samples (12
  constant: a parked car, including 7 consecutive minutes of route
  2018-06-09--19-18-40 at code -131; 1 with 969 frames, which is the short
  last segment of route 2018-11-15--01-02-09) and 1 RPM sample (the same short
  segment, 925 frames). No frame failed the checksum, no segment needed
  reordering by `t`, and no gap exceeded 100 ms. Honda COUNTER breaks
  (8,842 steering, 21,627 RPM over all samples, i.e. about 0.1-0.2% of frames)
  are recorded per sample, not repaired.

## Decode and integrity

1. Bus: only `src == 0` frames are used. In the probes both messages appear
   only on src 0, except chunk 10, which also logs a src-130 copy; that copy
   is excluded.
2. DLC: the `|S8` array always stores 8 bytes, so a shorter frame padded with
   zeros could not be told apart. Both messages are 8-byte frames in the DBC,
   with `COUNTER : 61|2` and `CHECKSUM : 59|4` in byte 7. Every selected frame
   must pass the opendbc Honda checksum (address nibbles plus payload nibbles,
   excluding the checksum nibble, `(8 - sum) & 0xF`). A padded or mis-addressed
   frame would fail it with probability about 15/16. In three probe segments
   (chunks 3, 6, 10) 36,001 of 36,001 frames passed. Failing frames are
   excluded and counted.
3. Order: frames are sorted stably by `raw_can/t`. In the probes `t` was
   non-decreasing in every segment, so the sort was a no-op. Any reorder is
   flagged in the index (`reordered_by_t`) and in the stats.
4. Gaps and counters: inter-frame intervals (median about 10.8 ms), gaps over
   100 ms, and Honda 2-bit COUNTER breaks are recorded per sample. They are
   never repaired.

**Degenerate-series rule.** Build and verify apply the same rule per segment
and signal. The sample is dropped (and listed in `ingest_stats.json`) when
more than 1% of the selected frames fail the checksum, when fewer than 1,000
valid frames remain, or when every value is equal (for example, engine off for
the whole minute). Duplicate payloads within a series are fatal.

## How the download works

The eight archives total ~76 GB, but the recipe needs ~1.77 GB of them.
`download.sh` does all network I/O with curl:

1. Fetch seven small evidence files (`small_files.tsv`: HF card, comma2k19
   GitHub LICENSE and README, opendbc LICENSE, and the Civic DBC with its two
   imports at opendbc commit `8dfad633`). Check their SHA-256, the MIT grants,
   the Civic statement, and the exact `BO_`/`SG_` lines the decode uses.
2. For each chunk, check the resolve `HEAD` (`x-repo-commit`,
   `x-linked-size`, `x-linked-etag` = LFS SHA-256). Fetch the 4 KiB ZIP64
   tail and check the EOCD. Fetch the central directory (1.9-2.0 MB, SHA-256
   pinned). Derive the segment plan, whose SHA-256 is pinned too. The four
   raw_can members of a segment are always adjacent in the archive, so the
   plan has one byte range per segment (local header of the first member up
   to the next entry's local header).
3. Fetch the 1,653 ranges (0.6-3 MB each, 1,751,712,758 B in total) with
   `curl --range`, 6 in parallel, with retries and `--max-filesize`.
   Exact-length files are kept, so re-runs resume.
4. Validate every range: local headers against the central directory, raw
   inflate ending at the member boundary, CRC32, NPY descr/order/shape, and
   equal length of the four arrays. Transport-corrupt ranges are deleted and
   refetched, for up to 6 rounds. A contract violation in a CRC-valid member
   is fatal.

Expected download: 1,751,712,758 B (ranges) + 15,517,332 B (central
directories) + about 0.8 MB (tails, headers, plans, small files), about
1.77 GB. `raw_can/t` accounts for 0.73 GB of the ranges. It is fetched so the
order of the frames and the time gaps can be checked, not just assumed.

## Build and verify

`build.sh` works from local files only. It re-inflates each range, re-checks
the DBC lines, decodes both signals, applies the degenerate rule, and writes
the samples, `.data/index/<id>/samples.jsonl`, and
`.data/filtered/<id>/ingest_stats.json`. The index records per-sample
min/max/distinct, checksum failures, COUNTER breaks, t-range, median and
maximum interval, gap count, source member and CRC32s.

`verify.sh` re-derives the segment set straight from the downloaded central
directories (separate code path), re-inflates with `zlib.decompress`, and
re-parses NPY headers with a regex parser. It re-decodes every frame with a
separate checksum implementation and `int.from_bytes`, re-applies the
degenerate rule, and compares every sample byte. It then reconciles the index,
the build stats (per-series aggregate SHA-256 and rejection counts) and the
manifest `sample_count`/`total_size_bytes`.

```bash
bash staging/comma2k19_civic_can_steer_angle_rpm_i16/download.sh
bash staging/comma2k19_civic_can_steer_angle_rpm_i16/build.sh
bash staging/comma2k19_civic_can_steer_angle_rpm_i16/verify.sh
```

`python3 scripts/comma2k19_can.py selftest` (run first by `download.sh`)
covers several checks on synthetic inputs and real probe frames: ZIP64, the
contiguous-range planner, inflate, CRC, NPY, Honda checksum, signal decode,
t-sorting, the degenerate rules, and the Civic-only guard.
`COMMA2K19_PARALLEL` sets the range concurrency.

## License

MIT. The official `commaai` HF dataset card at the pinned revision declares
`license: mit`. The upstream GitHub repository `commaai/comma2k19` (commit
`4c7f1a6e`) has `MIT License, Copyright (c) 2018 comma.ai`. The DBC files are
from `commaai/opendbc` (MIT, `Copyright (c) 2020, Comma.ai, Inc.`) and are
used only as layout evidence. Cite: Schafer, Santana, Haden, Biasini,
*A Commute in Data: The comma2k19 Dataset*, arXiv:1812.05752 (2018).

## Novelty and nearest families

- `comma2k19_global_pose_ecef_positions_f64` reads the same archives, but
  different members (`global_pose/frame_positions`), a different quantity
  (fused ECEF positions) and a different width (f64). It is not the same
  source file or column.
- `hf_comma_steering_control_audi_a3_lateral_dynamics_f64`: different
  dataset, car and quantity (openpilot float64 lateral-control outputs at
  10 Hz).
- `openf1_belgium_2023_car_data_native` / downstream `openf1_rpm`: Formula 1
  engine RPM at about 4 Hz. Different vehicle class and sampling. The 100 Hz
  road-car PCM stream with gear-shift steps is a different regime.
- `ibl_bwm_wheel_encoder_position_rad_f64`: mouse-behaviour rotary encoder in
  float64 radians.
- comma2k19 also publishes `processed_log/CAN/steering_angle/value`, comma's
  own float decode of the same steering angle. This recipe uses the raw bus
  code instead, at its native 16-bit width.

- `zenodo_aegis_obd_pid_u8`: OBD-II diagnostic PID responses (polled,
  low-rate, decoded to one byte per value) from other vehicles. These are
  diagnostic query replies at 8-bit width, not the native 16-bit broadcast
  frames of the ECUs.

No accepted recipe holds vehicle CAN-bus broadcast signal codes.

Strict v2 (`tools/autocollect/zlsim.py gate`, run at build time) gives the
verdict STRONG, with no redundant series, sibling clones or fill warnings.
- Steering: best_bf 19.76, production gap -1.96%. The nearest family is
  `tr_train:suitesparse_bcsstk14_gap` at fdist 0.55.
- RPM: best_bf 5.44, gap +0.69%. The nearest family is
  `tr_train:appl_temp` at fdist 0.29 with nearly the same best ratio
  (d_bf 0.008). That is not a clone (fdist >= 0.15), but it is the closest
  neighbour in the recipe.
- The two series are not clones of each other.

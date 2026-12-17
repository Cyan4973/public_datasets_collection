# comma2k19 Honda Civic raw CAN steering angle (int16) and engine RPM (uint16): development report

## Outcome

Accepted `comma2k19_civic_can_steer_angle_rpm_i16`. The recipe emits two native 16-bit CAN bus signals from the 2016 Honda Civic in comma2k19:
- `STEERING_SENSORS.STEER_ANGLE` (0x14A, signed, -0.1 deg per code), from the electric power steering;
- `POWERTRAIN_DATA.ENGINE_RPM` (0x17C, unsigned, 1 rpm per code), from the powertrain control module.

There is one sample per one-minute segment per signal, at about 100 Hz.

This recipe is distinct from the accepted `comma2k19_global_pose_ecef_positions_f64`. That recipe reads the `global_pose/frame_positions` members (fused ECEF positions, f64). This one decodes the `processed_log/CAN/raw_can` members into on-the-wire 16-bit ECU signal codes.

Novelty is `new_content_same_modality`. The `vehicle_telemetry` type already holds OpenF1 uint16 RPM (Formula 1, about 4 Hz), the commaSteeringControl Audi f64 lateral-dynamics outputs, and AEGIS OBD-II PIDs (u8). The steering angle is a new quantity at 16 bits. The 100 Hz road-car RPM stream measures far from the existing families.

## Source and rights

- Source: `commaai/comma2k19` on Hugging Face, pinned to commit `4bff77c7254c654c28d4c2726186b4e825adccee`, `raw_data/Chunk_3.zip` … `Chunk_10.zip` (ZIP64, 9.29-9.90 GB each).
- Archive identity: each archive's LFS SHA-256 and size are checked against the resolve headers. Central directories (1.89-2.00 MB each) and the derived segment plans are SHA-256 pinned in `chunks.tsv`.
- Civic only: the upstream README states that chunks 1-2 are the RAV4 and gives the Civic dongle `99c94dc769b5d96e`. All 1,653 segment directories in chunks 3-10 belong to that dongle.
- Download: 1,653 contiguous byte ranges covering `raw_can/{src,data,t,address}`, totalling 1,751,712,758 B, plus central directories and small files. 1,768,028,336 B on disk, instead of about 76 GB of whole archives.
- License: MIT.
  - The pinned HF dataset card YAML says `license: mit`.
  - The comma2k19 GitHub LICENSE (commit `4c7f1a6e`) reads "MIT License Copyright (c) 2018 comma.ai".
  - The opendbc LICENSE is MIT. Its DBC files (commit `8dfad633`) are used only as signal-layout evidence.
  - All seven evidence files are SHA-256 pinned in `small_files.tsv`.
- Safety: only steering angle and engine speed are emitted. No video, GNSS, positions or VIN appear; the anonymous dongle id is published by the dataset itself.

## Shape and conversion

The natural record is one comma2k19 one-minute segment's raw CAN log.

1. Each range is split into its four ZIP members, inflated (raw deflate), and checked for CRC32 and size against the central directory.
2. The NPY headers must read `<i8`/`|S8`/`<f8`/`<i8` with equal lengths.
3. Frames are selected on bus `src == 0` at address 0x14A or 0x17C. Each must pass the opendbc Honda checksum (address and payload nibbles, byte-7 low nibble). This stands in for a DLC check, which the `|S8` field cannot provide.
4. Frames are stable-sorted by `raw_can/t`. The sort was a no-op in every segment.
5. Bytes 0-1 are decoded as `>h` (STEER_ANGLE, DBC `7|16@0- (-0.1,0)`) and bytes 2-3 as `>H` (ENGINE_RPM, DBC `23|16@0+ (1,0)`). The codes are written little-endian with no rescaling.

Gaps over 100 ms and Honda 2-bit COUNTER breaks are recorded per sample in the index and never repaired.

Degenerate rule, identical in build and verify: a sample is dropped if more than 1% of its frames fail the checksum, if fewer than 1,000 valid frames remain, or if the series is constant.

Left out on purpose:
- STEER_WHEEL_ANGLE, a near-copy of STEER_ANGLE;
- STEER_ANGLE_RATE;
- the four symmetric wheel speeds;
- transmission speed;
- the chunk-10 src-130 bus copy.

## Accepted output

- Segments planned: 1,653 (202/205/211/206/201/208/210/210 per chunk), from 136 routes and one dongle.
- `civic_steer_angle_raw_i16`:
  - samples, values and bytes: 1,640 samples, 9,819,080 values, 19,638,160 B;
  - codes -3,943..4,091;
  - 13 samples dropped: 12 constant parked minutes (7 of them in route 2018-06-09--19-18-40 at code -131), and one 969-frame final segment;
  - aggregate SHA-256 `e13a64cf3c80e30455ae73ca0ddf625cb9b88744b501abcbd4d520ecd60691b6`.
- `civic_engine_rpm_raw_u16`:
  - samples, values and bytes: 1,652 samples, 9,890,324 values, 19,780,648 B;
  - codes 204..5,498 rpm;
  - 1 sample dropped: the same final segment, with 925 frames;
  - aggregate SHA-256 `2afc38387863f431e378187441c0e2374e6241b4bdcf37f5a81e7bd1a6b248f4`.
- Total: 3,292 samples, 19,709,404 values, 39,418,808 B. Median 6,000 values per sample (min 1,095, max 6,007).
- Integrity:
  - 0 checksum failures;
  - 0 segments reordered by `t`;
  - 0 gaps over 100 ms;
  - COUNTER breaks: 8,842 steering and 21,627 RPM.
- Strict v2: STRONG.
  - Steering: best_bf 19.76, gap -1.96%, nearest `tr_train:suitesparse_bcsstk14_gap` at fdist 0.554.
  - RPM: best_bf 5.44, gap +0.69%, nearest `tr_train:appl_temp` at fdist 0.286 (d_bf 0.008, c_top3 0.31).
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I re-ran it myself. It passed in 1m39s with the aggregate SHA-256s above. Verify is an independent path: central-directory re-derivation, `zlib.decompress`, regex NPY parser, hex-nibble checksum, `int.from_bytes`, exact byte comparison, and index/stats/manifest reconciliation.
- **Local-only build:** build.sh calls only the local `build` subcommand, and the module has no network imports.
- **Bytes:** I read all 3,292 samples with `array` and matched len/min/max to the index.
  - Steering: median 122 distinct codes and 0.88 zero-delta fraction per minute. Per-sample mode-share median is 0.074. Parking excursions reach about ±400 deg with a max per-frame jump of 86 codes, so there is no wraparound.
  - RPM: median 618 distinct codes and 0.50 zero-delta fraction; idle plateaus near 700-720 rpm; no sample has mode share ≥0.8.
  - Per-chunk statistics are consistent across chunks 3-10.
- **Raw frames:** I decoded three raw segments independently. Each address carries about 6,000 frames per minute on src 0, with no consecutive identical frames. The COUNTER breaks are the logger storing two same-timestamp (one USB batch) frames in swapped order. That is a property of the source, a few tenths of a percent of frames. It is recorded, not invented away.
- **DBC:** the pinned DBC lines match the byte offsets, signedness and scales used.
- **Rights:** I opened the pinned license and card files (SHA-256 verified), and re-fetched the live card at the pinned revision: `license: mit`. No credentials appear in any script.
- **Novelty:**
  - `novelty.py --terms` finds only the global_pose recipe for comma2k19.
  - `--vocabulary` shows an existing `vehicle_telemetry` type. The card's `new_modality` label was relabelled `new_content_same_modality`, and the breadth keys were aligned to the existing vocabulary.
  - `novelty.py --url` crashes on an unrelated manifest URL (IPv6 bracket parsing), so the source host was covered by term search instead.
- **Minor note:** the README calls the RPM changes "gear-shift steps", but the 2016 Civic Touring has a CVT. This affects the description only, not the data.

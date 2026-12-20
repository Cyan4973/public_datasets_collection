# comma2k19 Toyota RAV4 CAN accelerator-pedal uint8 development

## Outcome

Accepted `comma2k19_rav4_can_gas_pedal_u8`. It decodes the native 8-bit accelerator-pedal position (GAS_PEDAL.GAS_PEDAL, CAN 0x2C1, data byte 6) of the 2017 Toyota RAV4 from the raw CAN logs of comma2k19 chunks 1-2, which hold the whole RAV4 part of the release.

This family is distinct from the two accepted comma2k19 recipes:
- `comma2k19_civic_can_steer_angle_rpm_i16` uses Civic raw_can members from chunks 3-10 (100 Hz steering angle and RPM).
- `comma2k19_global_pose_ecef_positions_f64` uses global_pose members.

No accepted recipe had read the RAV4 raw_can members. The quantity (driver throttle) exists downstream only as F1 racing telemetry (`openf1_throttle_u8`, about 3.7 Hz), so this is new content in a known modality.

## Source and rights

- **Source:** `commaai/comma2k19` on Hugging Face, revision `4bff77c7254c654c28d4c2726186b4e825adccee`:
  - `raw_data/Chunk_1.zip`: 8,731,252,405 B, LFS sha256 `b7f18b77…7e30`
  - `raw_data/Chunk_2.zip`: 9,054,474,112 B, LFS sha256 `8a3f1272…3c45`
- **Access:** HTTP range requests only. That covers the 4 KiB ZIP64 tails and the central directories (1,725,354 B and 1,806,386 B, SHA-256 pinned, the same pins as the global-pose recipe). It also covers one contiguous range per segment holding the four `processed_log/CAN/raw_can/{src,data,t,address}` NPY members (418,871,452 B in total).
- **Layout:** openpilot tag v0.5.13 (commit `e47a2e6e…`), `opendbc/toyota_rav4_2017_pt_generated.dbc`, `BO_ 705 GAS_PEDAL` / `SG_ GAS_PEDAL : 55|8@0+ (0.005,0)`. The message is absent from current opendbc master.
- **License:** MIT. The HF card front matter reads `license: mit`, and the comma2k19 GitHub LICENSE reads "MIT License Copyright (c) 2018 comma.ai". The openpilot files are also MIT. All seven evidence files are SHA-256 pinned in `small_files.tsv`.

## Shape and conversion

- **Natural record:** one comma2k19 one-minute drive segment.
- **Decode:** for each segment, the four raw_can members are inflated and checked against their CRC32. The NPY headers are parsed (`<i8` src/address, `|S8` data, `<f8` t).
- **Selection:** frames on src 0 at address 0x2C1 whose Toyota checksum `(0x02+0xC1+8+sum(b0..b6)) & 0xFF == b7` validates are kept and sorted stably by t.
- **Output:** byte 6 is written unchanged as one uint8 per frame. No scaling or offset is applied.
- **Degenerate-series rule** (identical in build and verify): a segment is dropped when more than 1% of its frames fail the checksum, when fewer than 1,000 frames remain, when it is constant, or when its payload duplicates an earlier one.

## Accepted output

- Segments planned and decoded: 382 (42 routes, one dongle `b0c9d2329ad1606b`)
- 0x2C1 frames decoded: 720,753
- Checksum failures: 0
- Other-bus copies: 0
- t-reorders: 0
- Gaps over 100 ms: 0
- Dropped segments: 173 (172 constant 0 for the whole minute, 1 short final segment with 645 frames)
- Primary samples: 209, covering all 42 routes
- Primary values and bytes: 395,018
- Values per sample: 1,888 minimum, 1,890 median, 1,891 maximum
- Value range: 0-200 (84 frames at 200 = full pedal); 61.1% of values are 0
- GAS_RELEASED (0x2C1 byte 0 bit 3): set on 128,108 frames, all with pedal code 0
- Aggregate SHA-256: `f9fd0ad20fe278e2b347e22387699616771fbe70dd117146177a0a447a60a4a3`
- Strict v2: STRONG. The nearest family is `nrcs_snotel_hourly_snow_depth_u8` at fdist 0.70 (d_bf 1.04); OpenF1 throttle is at 0.77. Best ratio is 10.36 via `zl.delta_int`, with gap -11.8%. There are no redundant series and no sibling clones.

**Limitations:**
- The family is small (0.395 MB, about 1/1,070 of the 422.6 MB range download), but it is the whole population of RAV4 minutes that are not constant, and it is raw per-frame material, not an aggregate.
- The fill warning (mode share 0.87 in one of six sampled files) reflects genuine foot-off-pedal intervals.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself. It passed and reproduced the aggregate SHA-256 above.
- **Scripts:** build and verify read only local files; I found no network calls and no credentials.
- **Bytes**, inspected with stdlib Python across all 209 samples:
  - All payloads are distinct.
  - 87.4% of deltas are 0, and most of the rest are ±1-3.
  - Traces show zero runs and smooth press and release ramps. The 38 jumps of 40 codes or more are quick pedal taps.
  - The median frame period is 31.1-32.8 ms in every sample.
- **Is byte 6 the pedal?** I decoded independent signals from the same raw_can logs across all 382 segments:
  - **PCM_CRUISE (0x1D2) GAS_RELEASED**, the bit openpilot uses for "gas pressed": byte 6 > 0 matches GAS_RELEASED = 0 on 99.7% of frames (153,086 vs 579 when pressed; 565,491 vs 1,278 when released).
  - **SPEED (0xB4)**, with cruise off and speed above 5 kph: the speed change over the next second correlates with the pedal code at Pearson 0.61. The mean rises monotonically, from -2.09 kph at code 0 to +2.29 kph for codes 90-200.
  - **Scale:** saturation at exactly 200 supports the 0.005-per-code claim.
- **Rights:** I opened the pinned HF card (`license: mit`), the GitHub LICENSE (MIT, comma.ai 2018), and the README's RAV4 chunk and dongle statement.
- **Novelty:** `novelty.py --url` crashed on another recipe's URL (a tool-side IPv6 parse error), so I used `--terms` and a manifest grep instead. Neither found any existing use of the RAV4 raw_can members; the downstream throttle family is a different regime and is far in feature space.

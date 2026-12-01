# commaSteeringControl AUDI A3 (3rd gen) lateral dynamics, float64

comma.ai's [commaSteeringControl](https://huggingface.co/datasets/commaai/commaSteeringControl)
publishes ~12,500 hours of openpilot-engaged driving as per-platform ZIPs of
one-minute CSV segments at 10 Hz. This recipe collects one platform,
`AUDI_A3_3RD_GEN` (3,500 segments, 190 MB ZIP), and emits two float64 primary
series, one sample per segment each:

| series | channels (channel-major) | unit | values per 600-row segment |
|---|---|---|---|
| `lateral_accel_m_s2_f64` | latAccelSteeringAngle, latAccelDesired, latAccelLocalizer | m/s^2 | 1,800 |
| `steer_command_f64` | steer, steerFiltered | dimensionless, [-1, 1] | 1,200 |

## Source and license

- Repository revision `647fe063d1a955ed0acb3601c2e71e108fdce18b` (last modified 2024-04-05).
- `data/AUDI_A3_3RD_GEN.zip`: 189,985,909 B, SHA-256 / LFS oid
  `5404ed37fdb336817338788af27ec8b10aab1ef1a7213e34c014f261df43265f`; plain ZIP,
  3,500 DEFLATE members `AUDI_A3_3RD_GEN/NNNNN.csv`.
- License: the dataset card at that revision (6,369 B, SHA-256 `c193fb65…e562`)
  declares `license: mit` in its YAML front matter; the HF API reports
  `gated: false`. download.sh re-checks both the hash and the line.

## Format facts (probed)

Header: `vEgo,aEgo,steeringAngleDeg,steeringPressed,steer,steerFiltered,latActive,roll,t,latAccelSteeringAngle,latAccelDesired,latAccelLocalizer,epsFwVersion`.
Cells are Python float repr strings (e.g. `-0.2832175967432732`), so `float()` is
exact. `epsFwVersion` is a Python bytes literal (`b'\xf1\x875Q0909144T …'`); it is
handled by the csv module and never parsed as a number. Probed segments have
600 rows. Stationary or disengaged stretches appear as 0.0 / -0.0 runs (e.g.
segment 03061 has ~260 such rows); they are kept as published. On engaged
stretches the primary columns are full-mantissa doubles (0/600 float32-exact in
segment 00000); stationary zeros are trivially float32-exact.

## Choices

- **Homogeneity.** One platform only: steer normalization depends on each car's
  torque scaling, so other platforms are different regimes. Each series holds
  one unit. vEgo (m/s) and aEgo (m/s^2) are not combined into a series and are
  dropped, as are roll, t, latActive, steeringPressed, steeringAngleDeg (partly on
  a 0.1-degree float32 lattice) and epsFwVersion.
- **Published artifact.** comma interpolated the message signals onto the 10 Hz
  time base before publishing ("All values from different messages are
  interpolated and synced to time t"). The recipe stores those published
  doubles bit-for-bit and does no re-interpolation.
- **Missing values.** Segment-level drop, never fill: fewer than 500 rows, a
  ragged row, an empty/unparseable/NaN/infinite primary cell, or a constant
  sample in either series drops the segment from both series. Reasons go to
  `filtered/<id>/ingest_stats.json`; verify.sh re-derives the same set.
- **Natural record.** One CSV member = one 60 s segment = one sample per series.
  Each column alone (600 values) is below the 1,000-value median floor, so
  same-unit channels of the same segment are stored channel-major in one
  sample. Segments are never concatenated.

## Scripts

- `download.sh`: curl the card and the ZIP (resumable `.part`, stall-based
  limits), check sizes, SHA-256s, the license line, 3,500 member names, DEFLATE,
  and the CSV header.
- `build.sh` → `scripts/comma_steer_build.py`: zipfile + csv, `struct.pack('<d')`,
  writes `samples/<id>/<series>/<segment>.bin`, `index/<id>/samples.jsonl`
  (with min/max from the stored doubles) and `filtered/<id>/ingest_stats.json`.
- `verify.sh` → `scripts/verify_samples.py`: independent ZIP reader
  (central directory + zlib, CRC32), re-implemented policy, byte comparison of
  every sample, index/min/max/finite/non-constant checks, no stray files,
  manifest totals.

The parsers were self-tested on a synthetic archive built from three real
probed segments plus short, NaN, inf, empty-cell, ragged, constant-steer and
quoted-epsFwVersion members (all bad members dropped with the right reason,
the quoted one kept), and verify detects a one-bit change in a sample.

## Realized output (build 2026-12-01)

- All 3,500 segments kept, none dropped. Rows per segment range from 581 to 603
  (1,727 have 599 rows, 1,708 have 600 rows, 65 have other counts).
- `lateral_accel_m_s2_f64`: 3,500 samples, 6,294,507 values, 50,356,056 B.
  0.39% of the values are exact zeros (the zeros are the only float32-exact
  values), and no sample is mostly zeros.
- `steer_command_f64`: 3,500 samples, 4,196,338 values, 33,570,704 B.
  8.8% of the values are exact zeros and 1.3% are exactly ±1.0 (saturation).
  10.8% are float32-exact. 2 samples are more than half zeros: these segments
  are mostly disengaged, and they are kept as published.
- verify.sh passes (byte-exact re-derivation), and so does gate.py, with no
  warnings.
- Nearest accepted family: `comma2k19_global_pose_ecef_positions_f64`. It comes
  from the same company but measures a different quantity (ECEF GNSS/pose
  positions, not lateral control signals).

## Risks

- Byte-level redundancy against other processed full-mantissa float64 families
  is the main risk (zlsim gate).
- Stationary segments contribute zero runs; a sample dominated by zeros is
  possible but the whole-segment constant case is dropped.

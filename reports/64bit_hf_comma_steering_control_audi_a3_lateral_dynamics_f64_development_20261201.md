# commaSteeringControl AUDI A3 lateral dynamics float64 development

## Outcome

Accepted `hf_comma_steering_control_audi_a3_lateral_dynamics_f64`. It covers all 3,500 one-minute segments of the `AUDI_A3_3RD_GEN` platform in comma.ai's commaSteeringControl release, which logs openpilot-engaged driving.

The recipe emits two float64 primary series, one sample per segment each:

- `lateral_accel_m_s2_f64`: the lateral-acceleration triple in m/s^2. The three channels are the steering-angle vehicle model, the planner request and the sensor-fusion localizer.
- `steer_command_f64`: the normalized EPS steer-torque pair, raw and rate-limited, dimensionless in [-1, 1].

This family is distinct from the accepted `comma2k19_global_pose_ecef_positions_f64`. That recipe uses a different comma dataset (comma2k19) and a different quantity (ECEF camera positions). This recipe captures the steering-command → lateral-acceleration control loop. The corpus had no comparable vehicle-control material at 64 bits: vehicle_telemetry existed only at 8 and 16 bits.

## Source and rights

- Source: Hugging Face `commaai/commaSteeringControl`, pinned revision `647fe063d1a955ed0acb3601c2e71e108fdce18b` (last modified 2024-04-05).
- Archive: `data/AUDI_A3_3RD_GEN.zip`, 189,985,909 bytes, SHA-256 `5404ed37fdb336817338788af27ec8b10aab1ef1a7213e34c014f261df43265f`. This equals the HF LFS oid. It is a plain ZIP with 3,500 DEFLATE CSV members, 551,039,962 bytes uncompressed.
- License: MIT. The dataset card in the same repository (6,369 B, SHA-256 `c193fb65…e562`) declares `license: mit` in its YAML front matter. The HF API reports `cardData.license = mit`, `gated = false` and `private = false`. download.sh re-checks the card's hash and the license line.
- Safety: the CSVs contain only dynamics signals on a relative 0-60 s time base. There is no GPS, wall-clock time, device or route ID, or video. The `epsFwVersion` firmware string is dropped.

## Shape and conversion

The natural record is one CSV member, one 60 s segment of 581-603 rows at 10 Hz. The time column `t` sits on an exact 0.1 s grid.

Comma publishes each cell as a Python `repr` double, after interpolating its message signals onto `t`. The card states this; it is the published artifact, not a local transform. Each cell is read with `float()`, which is exact, and written with `struct '<d'`, which is bit-for-bit and keeps `-0.0`.

Each column alone is about 600 values, below the 1,000-value floor. So the same-unit channels of one segment are stored channel-major in one sample, and segments are never concatenated.

- Lateral: `[latAccelSteeringAngle | latAccelDesired | latAccelLocalizer]`, 3 × rows.
- Steer: `[steer | steerFiltered]`, 2 × rows.

Dropped columns: vEgo and aEgo (a separate unit regime), roll, t, latActive, steeringPressed, steeringAngleDeg (partly on a 0.1° float32 lattice) and epsFwVersion.

Missing-value policy, applied at segment level and never filling: a segment is dropped from both series if it has fewer than 500 rows, a ragged row, an empty, NaN or infinite primary cell, or a constant sample. No segment was dropped.

## Accepted output

| Series | Samples | Values | Bytes | Min / median / max values per sample | Aggregate SHA-256 (sorted concat) |
|---|---|---|---|---|---|
| `lateral_accel_m_s2_f64` | 3,500 | 6,294,507 | 50,356,056 | 1,743 / 1,797 / 1,809 | `25b92258…7766` |
| `steer_command_f64` | 3,500 | 4,196,338 | 33,570,704 | 1,162 / 1,198 / 1,206 | `d1a45be8…ca6d` |
| Total | 7,000 | 10,490,845 | 83,926,760 | gate median 1,474.5 | |

- Rows per segment: 599 (1,727 segments), 600 (1,708), and 65 segments with other counts between 581 and 603.
- Lateral acceleration:
  - Each channel has 0.39% exact zeros, and these are its only float32-exact values. They are standstill rows: 8,164 of 8,169 latAccelDesired zeros have vEgo = 0.
  - Mean |x| is 0.31-0.33 m/s^2 across channels. A median of 100% of each channel's values are distinct.
  - Three published vehicle-model spikes (up to 114 m/s^2, all with openpilot disengaged) out of 2.1 M rows are kept as published.
- Steer command:
  - steer ranges over [-1.002, 1.003]; steerFiltered over exactly [-1, 1].
  - Zeros: 8.7% for steer and 9.0% for steerFiltered, and 99.8% of steer zeros fall on disengaged rows.
  - The two channels are bitwise equal on only 8.8% of rows (their shared zeros), so they are distinct signals.
  - The largest per-sample mode share is 0.48, below the 0.8 fill threshold.
- No two samples are byte-identical.
- Breadth (zlsim): verdict **OK**.
  - `steer_command_f64` is novel: nearest family is `bkg_igs_galileo_broadcast_ephemeris_f64` af0, distance 0.0881, loss 14.3%.
  - `lateral_accel_m_s2_f64` is individually redundant: nearest is `hf_coilstellaration_coilset_field_error_curvature_f64` desc_coil_curvatures, distance 0.0336, loss 2.65%. Full-mantissa processed doubles compress at only about 1.18× under OpenZL.
  - It is kept under the partial-redundancy precedent (`grail_lgrs_kbr1c_ka_band_ranging_f64`, `mpc_modis_mod21a2_tes_emissivity_u8` band 29, the ESO VLTI T3PHI series). It is the response quantity of the same coherent lateral-control material, not an arithmetic duplicate of another series.

## Judge checks

- `gate.py` re-run: PASS, no warnings.
- `verify.sh` run myself: PASS in 19 s. It uses an independent ZIP reader with CRC32 checks, re-derives the drop policy (3,500 kept, none dropped), byte-compares every sample, and checks min/max and manifest totals. build.sh reads only the local ZIP.
- On-disk SHA-256s of the ZIP and the card match the pinned values. HF API paths-info confirms the LFS oid. The revision API confirms MIT and ungated access.
- Full struct scan of all 7,000 samples: per-channel zero, -0.0, float32-exact and distinct-value fractions, ranges, duplicate hashes, and steer/steerFiltered equality.
- Raw-CSV scan of all 3,500 members: t grid, outlier rows, and how zeros line up with vEgo = 0 and latActive.
- `novelty.py` checks on the URL and terms, `--vocabulary`, and `--type/--instrument/--archive`: no prior use of commaSteeringControl locally or downstream. The only overlap is the same HF org as comma2k19 (a different dataset and quantity).
- Scripts grepped for credentials: none found.

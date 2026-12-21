# GrandTour ANYmal D ANYdrive joint position float32 development

## Outcome

Accepted `hf_grandtour_anymal_anydrive_joint_position_f32` from the ETH Zurich
Robotic Systems Lab GrandTour dataset on Hugging Face
(`leggedrobotics/grand_tour_dataset`, pinned revision
`af6b6dd6f91696f8ec8c98134e195514834911b2`).

Each sample holds the measured joint-side angle of one of the 12 ANYdrive
series-elastic actuators of the ANYmal D quadruped, over one complete field
mission, at the actuator-state rate. Every value is the drive's own float32
product `f32(k * f32(2*pi/2^18))` for an integer encoder tick `k`.

This family differs from the accepted 32-bit humanoid joint-state family
(`hf_unitree_g1_dex3_teleop_joint_state_f32`): different robot, different
actuator and encoder, a 400 Hz vs 30 Hz stream, an exact 18-bit tick lattice,
and standstill runs. Strict v2 measures them as far apart. The only earlier
GrandTour attempt (`hf_grandtour_anymal_foot_contact_wrench_force_f64`) used a
different topic at 64-bit and was rejected as a clone.

## Source and rights

- Source: HF dataset `leggedrobotics/grand_tour_dataset`, not gated or private.
  It has 51 mission directories, and 48 of them carry
  `data/anymal_state_actuator.tar` (297-440 MB each, 16,387,379,200 bytes in
  total).
- Pins: each tar's size and Git-LFS sha256 are listed in `missions.tsv` and
  re-checked against the HF `paths-info` API before fetching. A sha256 ledger
  records every fetched range.
- License: the project website https://grand-tour.leggedrobotics.com/ says
  "All data is licensed under the Creative Commons Attribution-ShareAlike 4.0
  International (CC BY-SA 4.0)", allowing academic and commercial use. Software
  is MIT. The HF card metadata says `license: mit`. The manifest follows the
  stricter data license and credits RSL/ETH Zurich.
- Safety: actuator telemetry only. No camera, lidar, location or personal data
  is read.

## Shape and conversion

- Natural record: one mission x one actuator, i.e. the complete 1-D zarr v2
  array `anymal_state_actuator/NN_state_joint_position` (NN = 00..11).
- Download: tar headers are walked with windowed range GETs. Only the 12
  chunk members `NN_state_joint_position/0` per tar are fetched (892,200,512
  bytes in total), never the whole tars.
- Decode: pure-stdlib tar member parsing; a `.zarray` contract check (`<f8`,
  `[N]`, one chunk of 33,554,432, blosc lz4, shuffle=1, fill 0.0); c-blosc v1
  plus LZ4 block decode of only the blocks that cover `N*8` bytes. The zero
  padding is validated and the blocks must tile the frame exactly.
- Conversion: f64 -> f32 narrowing, asserted exact for every value of every
  sample, written as little-endian float32 in time order. Values are not
  converted to integer ticks.
- Excluded: gear_position, joint velocity/acceleration/torque, current,
  statusword, IMU fields, command targets and PID gains.

## Accepted output

- Missions pinned / walked / realized: 48 / 48 / 48 (0 skipped)
- Primary samples: 576 (0 excluded)
- Primary values: 98,373,768
- Primary bytes: 393,495,072
- Sample size: 74,688 min, 163,633.5 median, 384,519 max values
- Lattice fraction: 1.0 in all 576 samples. Ticks span -137,431..119,388.
- Modal value: at most 20.2% of a sample. Repeat-previous: 1.2%-43.6%
  (standstill phases).
- Aggregate SHA-256 of the samples in index order:
  `dabfc3ffc576359986fc4ae7792a3ed94c30cdc24249dfce4cf77b4aae62cffc`
- Strict v2: STRONG. Nearest family is `usgs_shakemap_ground_motion_f32:shakemap_psa_f32`
  (fdist 0.503, d_bf 0.46). Own best ratio is 4.98, against a production gap of
  -17.4%. There are no redundant series, sibling clones, fill or interleave
  warnings.

## Judge checks

- `gate.py staging/<id>`: PASS with no warnings.
- `verify.sh` (run by the judge): `verify_ok samples=576 excluded=0 missions=48`.
  It re-decodes all members from the downloaded ranges and checks bytes,
  sha256 and min/max. `build.sh` reads only local files.
- Independent decode: for 3 members (2024-10-01_00, 2024-11-11_05,
  2024-12-09_11), I parsed the tar and blosc frames myself, decoded the LZ4
  streams with the system `lz4` CLI and unshuffled the bytes. The narrowed
  output was byte-identical to the sample files, the padding was zero, and the
  narrowing was f32-exact.
- Bytes (struct): checked 7 samples in detail and all 576 for step jumps.
  - No non-finite values and no zeros.
  - The low mantissa byte takes 253-256 distinct values, so the float32 width
    is fully used.
  - The sign and range pattern matches ANYmal D joint conventions: front knees
    negative, hind knees positive, front HFE positive, hind HFE negative.
  - The largest step in any sample is 5,496 ticks (0.13 rad), so there are no
    wraps or concatenation seams.
  - All 576 sha256 values are distinct, and an anchored 32-value window search
    found no subsequence shared between samples.
- Rights: I fetched the project page and the HF card at the pinned revision
  myself. No credentials appear in any script.
- Novelty: `novelty.py` was run through a /tmp wrapper, because one corpus URL
  makes urlparse fail. Robot joint angles already exist at 32 bits (Unitree
  G1), so this is labelled `new_content_same_modality`. The encoder-lattice
  measurement type exists only at 64-bit (IBL wheel).
- Unverified descriptive claim: the ~400 Hz rate. Timestamps were not
  fetched, but N per mission (3-16 min at 400 Hz) is consistent with it.

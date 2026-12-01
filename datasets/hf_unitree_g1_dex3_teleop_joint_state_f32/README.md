# Unitree G1 + Dex3 teleoperation joint state (float32)

This recipe collects the measured joint angles of the Unitree G1 humanoid during
human teleoperation of tabletop manipulation tasks. Each episode is one natural
record, emitted as a `[frames, 28]` row-major little-endian float32 matrix, in
one of two primary series split by repository `robot_type` (see Homogeneity). The
values come from the `observation.state` column of Unitree's real-robot LeRobot
v3.0 datasets on Hugging Face and are copied byte-for-byte. Columns 0-13 are the
two 7-DoF arms (shoulder pitch/roll/yaw, elbow, wrist roll/pitch/yaw). Columns
14-27 are the two 7-joint Dex3 hands (thumb 0/1/2, middle 0/1, index 0/1; the
right hand lists index before middle, exactly as info.json does). Units are
radians and the rate is 30 Hz.

## Source and scope

There are 13 real-robot repositories named `unitreerobotics/G1_Dex3_<Task>_Dataset`.
This recipe uses 12 of them, each pinned to a commit in `repos.tsv`: BlockStacking,
CameraPackaging, ObjectPlacement, PickApple, PickBottle, PickCharger, PickDoll,
PickGum, PickSnack, PickTissue, Pouring, ToastedBread. They hold
2,851 episodes and 2,306,319 frames, all kept by the build (258,307,728 B of
float32 state, 64,576,932 values, split over two series). The download is
the 13 data parquet files listed in `parts.tsv` (510,302,375 B) plus ~0.5 MB of
metadata. Camera videos are never fetched.

Exclusions:

- `G1_Dex3_GraspSquare_Dataset`: its data parquet is byte-identical to
  BlockStacking's (LFS sha256 `d49fd8e3…1d7b`, 63,247,041 B, 301 episodes and
  281,196 frames), and its dataset card describes the block-stacking task. It is
  an upload duplicate, not new material.
- The other unitreerobotics families are excluded because the hardware, state
  dimension, or generation process differs: `G1_Dex1_*` gripper repositories
  (including `*_Sim` Isaac Lab simulations), `G1_WBT` whole-body, `G1_Brainco`
  hands, `R1_Dex1`, and the Z1 arm.

## Homogeneity

The build gate checks every one of the 12 `meta/info.json` files. Each must be
codebase v3.0 at fps 30, with `observation.state` float32 `[28]` and the same
joint-name list, for both state and action. Each repository's `robot_type` is
pinned in `repos.tsv` and asserted equal to info.json. Of the 12 repositories
used, five say `Unitree_G1` (BlockStacking, CameraPackaging, ObjectPlacement,
Pouring, ToastedBread) and the seven Pick* ones say `Unitree_G1_Dex3`. Six
repositories say `Unitree_G1` only if the excluded GraspSquare is counted.

The robot, joints, order and units are the same, but the arm columns of the two
groups have different numeric regimes. The recipe therefore emits two primary
series, routed by `robot_type`:

| series | repositories | arm columns 0-13 | hand columns 14-27 |
|---|---|---|---|
| `g1_dex3_observation_state_unitree_g1_f32` | 5 `Unitree_G1` | ~75% of values are integer multiples of 2^-22 (an absolute power-of-two grid); smallest steps 25-26 x 2^-21, consistent with float32 cancellation of the ~2*pi/2^19 encoder step | full mantissa; calibration reaches about +-2.1 rad |
| `g1_dex3_observation_state_unitree_g1_dex3_f32` | 7 `Unitree_G1_Dex3` (Pick*) | full-mantissa multiples of ~2*pi/2^19 (smallest step 1.198e-5); few values on the 2^-22 grid | full mantissa; within about +-1.78 rad |

Build and verify share a per-episode lattice assertion. For each kept episode
they compute the share of arm values that are integer multiples of 2^-22 (the
lowest set significand bit sits at absolute position >= -22, and +-0 counts as
on-grid). The run is fatal if a `Unitree_G1` episode has a share below 0.60 or a
`Unitree_G1_Dex3` episode has a share above 0.35. The realized ranges are given
under Realized build. Each index row carries its `arm_lattice_2pow22_share`, and
`ingest_stats.json` records the per-series and per-task min/max. The Pick*
repositories record two cameras instead of four, which does not affect joint
state.

## Licence

Every dataset card has YAML front matter `license: apache-2.0`, and most also
state `**License:** apache-2.0` in the body. The Hugging Face API reports
`cardData.license = "apache-2.0"`, not gated, at every pinned commit.
`download.sh` re-checks all three for every repository.

## Decoding

The decoder is `scripts/minipq.py`, which extends the accepted pure-stdlib reader of
`hf_constellaration_vmecpp_stellarator_equilibrium_fourier_f64` with:

- fixed-width physical types (FLOAT, DOUBLE, INT32, INT64), returned as raw PLAIN bytes
- definition and repetition levels derived from the nested schema
  (`observation.state.list.element`: max_rep 1, max_def 3)
- a PLAIN dictionary page, then RLE_DICTIONARY data pages, then PLAIN fallback
  pages in the same column chunk (the real files use exactly this layout:
  a 262k-entry dictionary, 2 dictionary-coded pages, then PLAIN pages)
- DATA_PAGE v1 and v2

`scripts/selftest_minipq.py` tests every extension on synthetic parquet files. It
covers random hybrid encodings at bit widths 0-19, rows split across page
boundaries, null lists, empty lists, null elements, and both page versions.
`build.sh` and `verify.sh` both run it first. During authoring, the decoder was
also checked on the first 3 MB of the real PickApple file (dictionary page,
2 dictionary pages, 1 PLAIN page). The rows were 28 floats each, and the joint
trajectories were continuous across the dictionary-to-PLAIN page boundary.

## Build and verify policy

- Fatal: schema drift, any null or short state list, non-finite values,
  non-contiguous episodes, `frame_index` not equal to 0..n-1, gaps in the global
  `index`, or per-repository episode or frame totals different from info.json.
- Dropped and recorded in `ingest_stats.json`: episodes with fewer than 2 frames,
  fully static episodes (every frame identical), and episodes whose payload is
  byte-identical to an earlier episode (repository order, then episode order).
- Kept verbatim: rare encoder glitches. A few right-hand joints hold isolated
  values far outside ±2π, for example −3363 in ObjectPlacement. These are recorded
  values and also appear in the upstream `stats.json` min/max. The build counts
  them per task.
- `verify.sh` re-decodes every parquet file with the same `minipq` decoder,
  byte-compares every sample, re-applies the lattice assertion, and rebuilds
  every index row. Re-running the same decoder only shows that the output is
  reproducible. The independent check is a cross-check against each
  repository's upstream `meta/stats.json`, written by LeRobot/pyarrow: per-joint
  min/max (exact), mean and frame count over all decoded frames.
- `verify.sh` requires exactly the two series in the manifest. It checks each
  series' `sample_count`, `total_size_bytes` and `output_path` against that
  series' own index rows, applies the acceptance floor per series, and checks
  that the sample files on disk match the index across both series directories.
- The `action` column (commanded, retargeted joint targets) is not emitted.
- The build reports the fraction of zero deltas (bit-identical consecutive
  values) separately for arm and hand joints, overall and per task.

## Run

```bash
bash staging/hf_unitree_g1_dex3_teleop_joint_state_f32/download.sh
bash staging/hf_unitree_g1_dex3_teleop_joint_state_f32/build.sh
bash staging/hf_unitree_g1_dex3_teleop_joint_state_f32/verify.sh
```

Outputs:

- samples: `.data/samples/hf_unitree_g1_dex3_teleop_joint_state_f32/<series_id>/<Task>/episode_NNNNNN.bin`, where
  `<series_id>` is `g1_dex3_observation_state_unitree_g1_f32` or `g1_dex3_observation_state_unitree_g1_dex3_f32`
- index: `.data/index/hf_unitree_g1_dex3_teleop_joint_state_f32/samples.jsonl`
- statistics: `.data/filtered/hf_unitree_g1_dex3_teleop_joint_state_f32/ingest_stats.json`
- logs: `.data/logs/hf_unitree_g1_dex3_teleop_joint_state_f32/`

## Realized build

| series | repos | samples | frames (min / median / max) | values | bytes | arm 2^-22 share per episode |
|---|---|---|---|---|---|---|
| `g1_dex3_observation_state_unitree_g1_f32` | 5 | 1,441 | 1,109,324 (49 / 721 / 6,791) | 31,061,072 | 124,244,288 | 0.7125 - 0.8529 |
| `g1_dex3_observation_state_unitree_g1_dex3_f32` | 7 | 1,410 | 1,196,995 (297 / 724 / 4,434) | 33,515,860 | 134,063,440 | 0.0623 - 0.2200 |

- 2,851 samples kept out of 2,851 decoded. No episode was dropped: there were no
  byte-duplicate episodes within or across repositories (after excluding
  GraspSquare), no fully static episodes, and none shorter than 2 frames.
- 307 glitch values (|angle| > 2*pi) in 260 frames, 271 of them in PickDoll (in
  the unitree_g1_dex3 series).
- Zero-delta fraction (a joint value equal to the previous frame's): arms 0.067,
  hands 0.071 overall. By task, the hand fraction ranges from 0.056
  (ObjectPlacement) to 0.087 (PickTissue), and the arm fraction from 0.037
  (PickGum) to 0.1225 (ToastedBread).
- `verify.sh` passes. Every sample is byte-identical when re-decoded with the
  same decoder, and per-joint min/max agree exactly with each repository's
  upstream `stats.json`.

# hf_lerobot_aloha_dynamixel_joint_position_f32

Measured arm-joint angles (rad, 50 Hz) of the ALOHA and Mobile ALOHA bimanual
teleoperation rigs. Each rig has two Interbotix ViperX follower arms with ROBOTIS
Dynamixel servos and 12-bit absolute encoders. The data come from 20 real-robot
LeRobot v3.0 datasets in the `lerobot` Hugging Face organisation. Each sample is one
teleoperation episode.

## Source and license

| setup | repos (license) | episodes / frames |
|---|---|---|
| static ALOHA | battery (Apache-2.0), candy, coffee, coffee_new, cups_open (MIT), fork_pick_up (Apache-2.0), pingpong_test, pro_pencil, screw_driver (MIT), tape, towel (Apache-2.0), vinh_cup, vinh_cup_left, ziploc_slide (MIT) | 791 / 481,450 |
| Mobile ALOHA | cabinet, shrimp (Apache-2.0), chair, elevator, wash_pan, wipe_wine (MIT) | 278 / 470,000 |

The license comes from each dataset card's YAML (`license: mit` or
`license: apache-2.0`), and the HF API `cardData.license` agrees. All repos are public
and ungated. `download.sh` re-checks the license, the gating, and the pinned commit for
every repo. Pinned commits, sizes, and sha256 values are in `repos.tsv` and
`parts.tsv`. `discover.sh` documents how they were resolved.

These repos are excluded:
- `aloha_sim_*`: MuJoCo simulation, a different generation process.
- `*_image`: re-exports that only add images.
- `aloha_static_thread_velcro`: all 49 of its episodes are byte-identical to episodes
  of `aloha_static_tape` in a different order. A probe on 2026-12-21 hashed the
  12-joint payloads and found 49/49 matches; the two `meta/stats.json` files also
  share the same minima.

The build applies cross-repo byte-duplicate detection to the remaining repos. It covers
the pairs the screener flagged, coffee vs coffee_new and vinh_cup vs vinh_cup_left.

## Quantity and lattice

`observation.state` has 14 float32 values per frame, in the ALOHA motor order:
`left_waist, left_shoulder, left_elbow, left_forearm_roll, left_wrist_angle,
left_wrist_rotate, left_gripper, right_*`. Values 0–5 and 7–12 are kept. The
grippers (6, 13) are normalized openings that are off the lattice, so they are dropped.

Every arm value equals `float32(k) * float32(2*pi/4096)` for an integer tick k, as a
single float32 product. A probe of 6 repos (1.31 M arm values) found zero exceptions.
Ticks ranged from -1026 to +1083, with about 1,500–2,100 distinct ticks per repo. The
float64-product convention `float32(k*2*pi/4096)` differs from the stored value on
about 32% of values. The lattice predicate therefore uses the float32 product, and
`scripts/selftest_lattice.py` checks it on synthetic input. In the probed repos,
roughly 50% of consecutive same-joint frames repeat the exact value, because joints
hold still. The largest single-value share in any episode was 0.09.

`observation.effort` (Dynamixel present current, 2.69 mA lattice) is left out. It is
absent from 6 of the 20 repos (battery, candy, cups_open, tape, ziploc_slide, and
thread_velcro before exclusion). It is also a different quantity.

## Sample layout

One `.bin` per episode is written to
`samples/<id>/aloha_arm_joint_position_f32/<task>/episode_NNNNNN.bin`. Each file is
little-endian float32 in joint-major order, shape `[12, frames]`: all frames of
left_waist, then left_shoulder, and so on. The bytes are the parquet FLOAT values
unchanged. Mean episode length per repo runs from 300 frames (ziploc_slide) to 3,750 frames (mobile shrimp), which gives about 3,600–45,000 values per sample.

Episode boundaries are contiguous `episode_index` runs. They are cross-checked against
`meta/episodes` (length, dataset_from_index, dataset_to_index), against `frame_index`
running 0..n-1, and against a contiguous global `index`.

## Exclusion policy (identical in build and verify)

An episode is dropped and logged in `filtered/<id>/build_stats.json` if any of these
holds:
- it has fewer than 1,000 arm values
- under 99.9% of its values are exactly on the lattice
- one exact value covers 80% or more of the sample
- it has fewer than 100 distinct values
- its 12-joint payload is byte-identical to an earlier kept episode, in repo order
  then episode order

A non-finite value is fatal. A repo also fails if its gripper columns are 50% or more
on the lattice. That check guards the motor order of battery, tape, and fork_pick_up,
whose `info.json` uses generic `motor_N` names.

## Realized scope (build of 2026-12-21)

The build kept 1,069 episodes: 951,450 frames, 11,417,400 values, and 45,669,600 bytes.
No episode was dropped. The lattice fraction is 1.0 in every episode, and the largest
single-value share in any sample is 0.156. Static: 791 episodes from 14 repos. Mobile:
278 episodes from 6 repos. Samples hold 3,600 to 45,000 values (median 7,200). The
download is 61,757,808 bytes: 58.5 MB of data parquet plus 3.2 MB of metadata. The
duplicate-payload check found no byte-identical episodes across the 20 kept repos,
including coffee vs coffee_new and vinh_cup vs vinh_cup_left.

Episodes per repo: battery 49, candy 50, coffee 50, coffee_new 50, cups_open 50,
fork_pick_up 100, pingpong_test 10, pro_pencil 25, screw_driver 50, tape 50, towel 50,
vinh_cup 101, vinh_cup_left 100, ziploc_slide 56. Mobile: cabinet 85, chair 55,
elevator 20, shrimp 18, wash_pan 50, wipe_wine 50.

Strict v2 (`tools/autocollect/strict_v2.py gate`) returned OK with no sibling clones,
fill warnings, or interleave warnings. The nearest family is
`modelnet10_mesh_vertices_f32` (fdist 0.348, d_bf 0.085, c_top3 0.448), and it is not a
clone.

## Verification

`verify.sh` runs these checks:
1. Re-decodes every episode and compares the sample bytes.
2. Re-applies the policy to the stored float32 values.
3. Checks every index field, with min/max computed from the stored f32.
4. Checks that no two samples are duplicates.
5. Cross-checks per-motor min, max, mean, and count over all decoded frames against
   each repo's pinned `meta/stats.json`.
6. Checks manifest totals and the acceptance floors.

## Nearest families

The nearest families are `hf_grandtour_anymal_anydrive_joint_position_f32` (same kind
of float32-product tick lattice, but 2^18 ticks per turn, 64x finer, at about 400 Hz)
and `hf_unitree_g1_dex3_teleop_joint_state_f32` (continuous high-resolution floats).
This source is coarse: about 1,500 distinct ticks per repo, long runs of repeated
values, and a lattice that is not a power of two.

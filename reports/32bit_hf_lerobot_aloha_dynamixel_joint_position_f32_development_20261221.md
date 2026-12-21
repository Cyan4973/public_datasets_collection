# LeRobot ALOHA Dynamixel arm joint-position float32 development

## Outcome

Accepted `hf_lerobot_aloha_dynamixel_joint_position_f32`. It holds the measured arm-joint angles of the Stanford ALOHA and Mobile ALOHA bimanual teleoperation rigs, from 20 real-robot LeRobot v3.0 datasets published by the `lerobot` Hugging Face organisation.

The family sits in the same modality as the accepted robot joint-state recipes (`hf_unitree_g1_dex3_teleop_joint_state_f32`, `hf_grandtour_anymal_anydrive_joint_position_f32`), but its numeric regime is distinct:
- a coarse, non-power-of-two 12-bit lattice: every value is `float32(k * float32(2*pi/4096))`
- about 1,500-2,100 distinct ticks per repo
- about 50% repeated consecutive values per joint
- 50 Hz sampling

Strict v2 rates it OK, and neither existing joint-state family is among its nearest neighbours.

## Source and rights

- Source: 20 `lerobot/aloha_static_*` (14) and `lerobot/aloha_mobile_*` (6) Hugging Face dataset repos, each pinned to a commit (`repos.tsv`). Each repo contributes one data parquet (`data/chunk-000/file-000.parquet`), pinned by size and Git-LFS sha256 (`parts.tsv`), plus sha256-pinned `meta/info.json`, `meta/stats.json`, `meta/episodes` parquet and `README.md`.
- Download: 61,757,808 bytes, of which 58,525,463 are data parquet. Camera videos are not fetched.
- License: MIT for 14 repos (candy, coffee, coffee_new, cups_open, pingpong_test, pro_pencil, screw_driver, vinh_cup, vinh_cup_left, ziploc_slide, mobile chair, elevator, wash_pan, wipe_wine). Apache-2.0 for 6 repos (battery, fork_pick_up, tape, towel, mobile cabinet, shrimp).
  - The license is declared in each dataset card's YAML front matter and body, and the HF API `cardData.license` agrees.
  - All repos are public and ungated at their pinned revision.
  - `download.sh` re-checks license, gating and revision on every run.
- Excluded:
  - `aloha_sim_*`: MuJoCo simulation, a different generation process.
  - `*_image`: image-only re-exports.
  - `aloha_static_thread_velcro`: all 49 of its episodes are byte-identical to `aloha_static_tape` episodes.

## Shape and conversion

- Natural record: one teleoperation episode (`episode_index`), cross-checked against `meta/episodes` (length, from and to index), `frame_index` running 0..n-1, and a contiguous global `index`.
- Each sample is one `.bin` of little-endian float32 in joint-major layout `[12, frames]`. The 12 arm joints are left and right waist, shoulder, elbow, forearm_roll, wrist_angle and wrist_rotate, taken from `observation.state[0:6]` and `[7:13]`.
- The bytes are the parquet FLOAT values unchanged, decoded by the pure-stdlib `scripts/minipq.py` (identical to the copy in the accepted Unitree recipe). The only changes are the column subset and the reorder from frame-major to joint-major.
- Gripper channels 6 and 13 are excluded: they are normalized openings, off the lattice. A per-repo check requires their lattice fraction to be under 50%, which guards the motor order in the 3 repos that use `motor_N` names; it is 0.0 in every repo. `observation.effort` is excluded because it is a different quantity and absent from 6 repos.
- Drop policy, shared by build and verify, drops an episode for any of:
  - fewer than 1,000 values
  - under 99.9% of values on the lattice
  - one value covering 80% or more
  - fewer than 100 distinct values
  - a payload byte-identical to an earlier kept episode

  Non-finite values are fatal.

## Accepted output

- Repos: 20. Static: 791 samples, 481,450 frames, 23,109,600 B. Mobile: 278 samples, 470,000 frames, 22,560,000 B.
- Primary samples: 1,069 (0 dropped)
- Frames: 951,450
- Primary values: 11,417,400
- Primary bytes: 45,669,600
- Sample size: minimum 3,600, median 7,200, maximum 45,000 values
- Episodes per repo: battery 49, candy 50, coffee 50, coffee_new 50, cups_open 50, fork_pick_up 100, pingpong_test 10, pro_pencil 25, screw_driver 50, tape 50, towel 50, vinh_cup 101, vinh_cup_left 100, ziploc_slide 56, cabinet 85, chair 55, elevator 20, shrimp 18, wash_pan 50, wipe_wine 50
- Tick-lattice fraction: 1.0 in every episode. Largest modal fraction: 0.156. Smallest distinct count per sample: 171.
- Value range: -3.1415927 (a single source glitch frame, see below) to 2.4911849 rad.
- Strict v2: OK.
  - Own best_bf is 8.2263, with top operation `zl.tokenize_numeric_sorted`, and the production gap is +4.43%.
  - The nearest family is `tr_train:modelnet10_mesh_vertices_f32` (fdist 0.3477, d_bf 0.085, c_top3 0.448), and it is not a clone.
  - There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py` passes with no warnings.
- I ran `verify.sh` myself and it passed in 34 s.
  - It re-decodes all 20 parquets, compares every sample byte-for-byte, re-applies the policy to the stored values, and checks every index field.
  - It cross-checks per-motor min, max and count exactly, and the mean to 1e-5, against each repo's LeRobot-generated `meta/stats.json`, for all 14 motors and every frame. This independently corroborates the decoder.
- `build.sh` and `verify.sh` use only local files, with no network calls.
- No credentials appear in any script.
- I opened 6 downloaded dataset cards and their API revision JSON (MIT and Apache-2.0, static and mobile). The license lines and cardData agree, and gated and private are both False at the pinned sha.
- I inspected 8 samples with `struct`.
  - The values are plausible teleoperation angles: shoulders rest at -0.963 rad and elbows at +1.173 rad, the sleep pose, with task-dependent ranges and 20-84% consecutive repeats.
  - The encoding is true IEEE-754 binary32 with full mantissas, not widened codes or bfloat16. The `ieee754` declaration in the manifest and all 1,069 index rows matches the bits.
- Duplicate check:
  - No 40-frame moving window over 4 active joints is shared between any two samples, and no whole joint run repeats.
  - The detector works: a synthetic 7-frame-shifted copy overlapped on 1,020 of 1,027 windows.
  - This rules out shifted or partial copies between coffee and coffee_new, and between vinh_cup and vinh_cup_left.
- Anomaly scan:
  - Frame 341 of `aloha_static_vinh_cup_left` episode 0 has all 6 right-arm joints at tick -2048 (-pi, raw encoder 0), which looks like a single read failure.
  - That is 6 values out of 11.4 M. It is part of the source, is reflected in the source stats.json minimum, and is correctly left unchanged.
  - The other large ticks (about ±1500) are smooth wrist-rotate excursions.
- Novelty:
  - `novelty.py --terms` finds no ALOHA, ViperX or Dynamixel material locally or downstream. `--url` crashes on a known IPv6-parse bug.
  - `--type rotary_encoder_angular_position` lists only GrandTour (f32, 2^18 lattice) and IBL (f64).
  - It is labelled `new_content_same_modality`, because 32-bit robot joint-angle telemetry already exists in the corpus.
